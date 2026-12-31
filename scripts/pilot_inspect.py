"""Check a newly prepared Supabase pilot, without reading private profile values."""

import hashlib
import hmac
import re

from psycopg import sql

from scripts.pilot_telegram import PilotError

CORE = ("owner_binding", "runtime_settings", "owner_profile")
EMPTY = (
    "sources",
    "source_suggestions",
    "candidates",
    "opportunities",
    "aliases",
    "digests",
    "deliveries",
    "discovery_runs",
    "semantic_scores",
    "programme_checks",
    "ratings",
    "callback_updates",
    "learning_models",
    "learning_state",
    "learning_runs",
    "app_requests",
)

# Require the three Supabase API roles. Check direct, PUBLIC and inherited
# privileges, even dormant object grants that lack schema USAGE today.
PRIVATE = """
SELECT count(*)=3 AND bool_and(
 n.nspowner = current_user::regrole
 AND NOT has_schema_privilege(r.oid,n.oid,'CREATE,USAGE')
 AND NOT EXISTS (
    SELECT FROM pg_catalog.pg_class c
    WHERE c.relnamespace=n.oid AND c.relkind IN ('r','v','m','p','f')
    AND (has_table_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')))
 AND NOT EXISTS (
    SELECT FROM pg_catalog.pg_class c
    WHERE c.relnamespace=n.oid
    AND CASE WHEN c.relkind='S' THEN has_sequence_privilege(r.oid,c.oid,'USAGE,SELECT,UPDATE') ELSE false END)
 AND NOT EXISTS (
    SELECT FROM pg_catalog.pg_proc p
    WHERE p.pronamespace=n.oid
    AND (p.prosecdef OR p.proowner<>current_user::regrole
         OR has_function_privilege(r.oid,p.oid,'EXECUTE'))))
FROM pg_catalog.pg_roles r CROSS JOIN pg_catalog.pg_namespace n
WHERE r.rolname IN ('anon','authenticated','service_role') AND n.nspname='opportunity_bot'
"""


def inspect_prepared(db, chat):
    pending_binding(db, hashlib.sha256(chat.encode("ascii")).hexdigest())


def verified_binding(db, expected_hash=None):
    """Validate private objects before reading the owner or any settings."""
    db.execute("SET LOCAL search_path TO pg_catalog")
    if db.execute(PRIVATE).fetchone() != (True,):
        raise PilotError(
            "Check the private schema, object owners and Supabase API role grants."
        )
    objects = db.execute("""
      SELECT relname,relkind,relowner=current_user::regrole AND relpersistence='p'
      FROM pg_catalog.pg_class
      WHERE relnamespace='opportunity_bot'::regnamespace AND relkind<>'i'
    """).fetchall()
    expected = {(table, "r", True) for table in CORE + EMPTY}
    expected.update(
        (name + "_id_seq", "S", True)
        for name in ("opportunities", "digests", "learning_models")
    )
    if set(objects) != expected:
        raise PilotError("Unexpected private table layout.")
    binding = db.execute("""
        SELECT min(owner_hash) FROM opportunity_bot.owner_binding
        HAVING count(*)=1 AND bool_and(singleton AND length(owner_hash)=64)
    """).fetchone()
    if (
        not binding
        or not isinstance(binding[0], str)
        or not re.fullmatch("[0-9a-f]{64}", binding[0])
        or (
            expected_hash is not None
            and not hmac.compare_digest(binding[0], expected_hash)
        )
    ):
        raise PilotError("Private owner binding differs. Inspection stopped.")
    return binding[0]


def pending_binding(db, expected_hash=None):
    """Only the pristine, owner-bound installation can accept a first profile."""
    owner = verified_binding(db, expected_hash)
    if db.execute("""
      SELECT count(*)=1 AND count(*) FILTER (
          WHERE singleton AND zone='UTC' AND editable AND mode='basic')=1
      FROM opportunity_bot.runtime_settings
    """).fetchone() != (True,):
        raise PilotError("Unexpected initial runtime settings.")
    if db.execute("SELECT count(*) FROM opportunity_bot.owner_profile").fetchone() != (
        0,
    ):
        raise PilotError("Onboarding is no longer pending.")
    check_unused(db)
    return owner


def check_unused(db):
    checks = sql.SQL(" OR ").join(
        sql.SQL("EXISTS (SELECT FROM {})").format(
            sql.Identifier("opportunity_bot", table)
        )
        for table in EMPTY
    )
    if db.execute(sql.SQL("SELECT ") + checks).fetchone() != (False,):
        raise PilotError("Pilot already contains operational data.")
