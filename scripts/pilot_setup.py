"""One-time installation for a NEW, dedicated Supabase project only."""

import os
import re
import sys
from pathlib import Path

import psycopg

from oppbot.feedback import bind_owner
from oppbot.store import install_schema
from scripts.pilot_inspect import inspect_prepared
from scripts.pilot_rehearsal import rehearse
from scripts.pilot_telegram import PilotError, verify_owner


def connection_settings():
    project = os.getenv("PILOT_PROJECT_REF", "")
    host = os.getenv("PILOT_POOLER_HOST", "")
    password = os.getenv("PILOT_DB_PASSWORD", "")
    if not re.fullmatch("[a-z0-9]{20}", project):
        raise PilotError("Supply the new project's 20-character reference.")
    if not re.fullmatch(
        r"aws-\d+-[a-z]{2}(?:-[a-z]+)+-\d+\.pooler\.supabase\.com", host
    ):
        raise PilotError("Use only the Supabase Session pooler hostname.")
    if not password or "\x00" in password:
        raise PilotError("Missing dedicated pilot database password.")
    # No user-supplied DSN, service, hostaddr, TLS options or application credentials.
    if any(key.startswith("PG") and os.environ[key] for key in os.environ):
        raise PilotError("Remove inherited PostgreSQL settings before the pilot.")
    return {
        "dbname": "postgres",
        "user": "postgres." + project,
        "host": host,
        "port": 5432,
        "password": password,
        "sslmode": "verify-full",
        "sslrootcert": str(
            Path(__file__).resolve().parent / "certs" / "supabase-prod-ca-2021.crt"
        ),
        "connect_timeout": 12,
        "prepare_threshold": None,
    }


def check_fresh(db):
    # Metadata only. Never query an existing application's tables.
    db.execute("SET LOCAL search_path TO pg_catalog")
    db.execute("SET LOCAL lock_timeout = '5s'")
    db.execute("SET LOCAL statement_timeout = '20s'")
    if not db.execute(
        "SELECT has_database_privilege(current_database(), 'CREATE')"
    ).fetchone()[0]:
        raise PilotError("The pilot role cannot create a private schema.")
    if db.execute("""
      SELECT EXISTS (
        SELECT FROM pg_namespace
        WHERE nspname !~ '^pg_' AND nspname NOT IN (
         'information_schema','public','auth','storage','realtime','_realtime','vault',
         'pgbouncer','supabase_functions','supabase_migrations','extensions','graphql',
         'graphql_public','net','cron','pgsodium','pgsodium_masks','_analytics'
        )
      ) OR EXISTS (
        SELECT FROM pg_class c WHERE c.relnamespace='public'::regnamespace
        AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid='pg_class'::regclass
            AND d.objid=c.oid AND d.deptype='e')
      ) OR EXISTS (
        SELECT FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
        AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid='pg_proc'::regclass
            AND d.objid=p.oid AND d.deptype='e')
      )
    """).fetchone()[0]:
        raise PilotError(
            "Refusing an existing schema or application. Use an empty, dedicated Supabase project."
        )


def prepare(db, chat):
    # One transaction. No IF NOT EXISTS on the schema, even if a concurrent
    # setup races the freshness check. Any failure rolls the entire install back.
    check_fresh(db)
    install_schema(db, "opportunity_bot", fresh=True)
    if not bind_owner(db, chat):
        raise PilotError("A verified private owner is required.")
    db.execute(
        "INSERT INTO runtime_settings(singleton,zone,editable,mode) VALUES(true,'UTC',true,'basic')"
    )
    if db.execute(
        "SELECT EXISTS(SELECT FROM owner_profile) OR EXISTS(SELECT FROM digests)"
    ).fetchone()[0]:
        raise PilotError("Unexpected initial state. Rolling back.")


def check_connection(db):
    db.execute("SET TRANSACTION READ ONLY")
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    db.execute("SET LOCAL lock_timeout = '5s'")
    db.execute("SET LOCAL statement_timeout = '20s'")
    if not db.pgconn.ssl_in_use or db.execute(
        "SELECT current_database(), current_user"
    ).fetchone() != ("postgres", "postgres"):
        raise PilotError("Unexpected connection identity or TLS status.")


def run(action):
    if action not in ("check-database", "verify", "prepare", "inspect", "rehearse"):
        raise PilotError("Choose a supported pilot action.")
    if any(
        os.getenv(key)
        for key in (
            "DATABASE_URL",
            "TELEGRAM_CHAT_ID",
            "TELEGRAM_BOT_TOKEN",
            "MATCH_PROFILE",
            "MINI_APP_URL",
        )
    ) or any(
        os.getenv(key) not in (None, "", "false")
        for key in ("BOT_ENABLED", "DELIVERY_ENABLED", "FEEDBACK_ENABLED")
    ):
        raise PilotError(
            "Pilot checks require an isolated environment with all delivery controls off."
        )
    settings = connection_settings()
    installed = action in ("inspect", "rehearse")
    if installed:
        owner = verify_owner()
    with psycopg.connect(**settings, autocommit=True) as db:
        with db.transaction():
            check_connection(db)
            if installed:
                inspect_prepared(db, owner)
            else:
                check_fresh(db)
        if installed:
            if action == "rehearse":
                rehearse(db, owner)
                with db.transaction():
                    check_connection(db)
                    inspect_prepared(db, owner)
                print(
                    "Verified three fictional profile revisions, rollback and clean readback."
                )
            print(
                "Verified 19 private tables, API role grants and owner binding. Onboarding pending. No operational data."
            )
            return
        print("Dedicated database passed the read-only check.")
        if action == "check-database":
            return
        chat = verify_owner()
        print("Bot, private owner and empty webhook verified.")
        if action == "prepare":
            with db.transaction():
                prepare(db, chat)
                inspect_prepared(db, chat)
            print(
                "Created private schema with verified owner. Onboarding pending. No delivery enabled."
            )


def database_failure(exc):
    """Translate libpq errors to fixed messages without exposing connection data."""
    if not isinstance(exc, psycopg.Error):
        return "Pilot stopped before completion. Review the pilot runtime."
    problem = str(exc).casefold()
    # Do not print libpq diagnostics, provider messages, hostnames or usernames.
    categories = (
        (
            ("tenant or user not found", "tenant not found", "tenant/user not found"),
            "Supabase could not locate the project and role on this pooler. Check the project reference and Session pooler hostname.",
        ),
        (
            (
                "password authentication failed",
                "invalid password",
                "wrong password",
                "authentication failed",
                "invalid credentials",
                "sasl authentication",
            ),
            "Supabase rejected database authentication. Check the raw password for this project.",
        ),
        (
            ("certificate has expired", "certificate is not yet valid"),
            "PostgreSQL server certificate is outside its validity period.",
        ),
        (
            ("does not match host name", "hostname mismatch"),
            "PostgreSQL server certificate did not match the pooler host.",
        ),
        (
            (
                "root certificate file",
                "system root",
                "sslrootcert",
                "load root certificates",
            ),
            "PostgreSQL client could not load the Supabase CA certificate.",
        ),
        (
            (
                "certificate verify failed",
                "self-signed certificate",
                "unable to get local issuer",
                "certificate verification failed",
            ),
            "PostgreSQL server TLS certificate chain verification failed.",
        ),
        (
            ("ssl error", "tls error", "server does not support ssl", "sslmode"),
            "PostgreSQL TLS negotiation failed.",
        ),
        (
            (
                "name or service not known",
                "resolve",
                "translate host name",
                "getaddrinfo",
            ),
            "PostgreSQL session pooler DNS resolution failed.",
        ),
        (
            ("timeout", "timed out"),
            "PostgreSQL session pooler timed out. Check availability and network restrictions.",
        ),
        (
            (
                "not allowed",
                "not permitted",
                "no pg_hba",
                "blocked",
                "banned",
                "circuit breaker",
            ),
            "Supabase refused access. Check network restrictions and temporary connection limits.",
        ),
        (
            (
                "network is unreachable",
                "connection refused",
                "no route to host",
                "connection reset",
                "server closed the connection",
            ),
            "PostgreSQL session pooler was unreachable or closed the connection.",
        ),
        (
            ("permission denied", "insufficient privilege"),
            "Database role lacks required privileges.",
        ),
        (
            ("too many connections", "maxclients", "remaining connection slots"),
            "Database pool is at its connection limit.",
        ),
    )
    for phrases, message in categories:
        if any(phrase in problem for phrase in phrases):
            return message
    if isinstance(exc, psycopg.OperationalError):
        return "PostgreSQL connection failed. No matching provider diagnostic."
    return "Database statement failed during pilot verification or setup."


def main():
    try:
        run(os.getenv("PILOT_ACTION", "verify"))
    except PilotError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - provider exceptions can contain secrets
        print(database_failure(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
