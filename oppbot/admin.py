"""Local setup and owner-only management. Never contact publishers or Telegram."""

import json
import os
import re
from pathlib import Path
import psycopg
from psycopg.conninfo import conninfo_to_dict

from .feedback import app_base
from .profile import Profile, load_profile
from .store import Store

COMMANDS = ("sources", "validate", "setup", "export", "reset-learning", "delete-data")


def validate(*, require_owner=False):
    """Validate locally, including before the very first connection or app launch."""
    source = os.getenv("PROFILE_SOURCE", "environment")
    if source not in ("environment", "database"):
        raise ValueError("PROFILE_SOURCE must be environment or database")
    if source == "environment":
        Profile.parse(os.getenv("MATCH_PROFILE", ""))
    if os.getenv("SEMANTIC_MODE", "rules") not in (
        "rules",
        "basic",
        "smart",
        "personalised",
        "shadow",
        "hybrid",
    ):
        raise ValueError("Check SEMANTIC_MODE")
    for name in (
        "DELIVERY_ENABLED",
        "BOT_ENABLED",
        "FEEDBACK_ENABLED",
        "MINI_APP_SUMMARY",
        "PRIVATE_ARTIFACTS",
    ):
        if os.getenv(name, "") not in ("", "true", "false"):
            raise ValueError(f"{name} must be true or false")
    if (
        os.getenv("MINI_APP_URL") or os.getenv("MINI_APP_SUMMARY") == "true"
    ) and not app_base():
        raise ValueError("MINI_APP_URL must be a valid HTTPS address")
    try:
        db = conninfo_to_dict(os.getenv("DATABASE_URL", ""))
    except psycopg.Error:
        raise ValueError("Invalid DATABASE_URL format") from None
    if not db.get("dbname") or not db.get("host"):
        raise ValueError("Set DATABASE_URL with a host and database")
    if "6543" in db.get("port", "").split(","):
        raise ValueError(
            "Use a session connection on port 5432 instead of the transaction pool"
        )
    # A Unix socket is local. A hostaddr override, including one inherited
    # from libpq's environment, can still route a localhost name to another IP.
    hosts = db["host"].split(",")
    addresses = db.get("hostaddr", os.getenv("PGHOSTADDR", "")).split(",")
    local = all(
        host.startswith("/") or host in ("localhost", "127.0.0.1", "::1")
        for host in hosts
    ) and all(addr in ("", "127.0.0.1", "::1") for addr in addresses)
    if not local and db.get("sslmode") not in ("require", "verify-ca", "verify-full"):
        raise ValueError("Remote DATABASE_URL requires sslmode=require or stronger")
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    live = os.getenv("DELIVERY_ENABLED") == "true"
    if require_owner or chat or live:
        if not re.fullmatch("[1-9][0-9]{0,15}", chat) or int(chat) >= 2**53:
            raise ValueError("Set TELEGRAM_CHAT_ID to a positive private chat ID")
    if live and not re.fullmatch(
        r"[0-9]+:[A-Za-z0-9_-]{20,}", os.getenv("TELEGRAM_BOT_TOKEN", "")
    ):
        raise ValueError("Set a valid TELEGRAM_BOT_TOKEN before enabling delivery")
    return source


def export_data(store, path):
    """Write a new private file, never include provider tokens or callback keys."""
    data = {
        "profile": load_profile(store.db)
        if os.getenv("PROFILE_SOURCE") == "database"
        else Profile.parse(os.environ["MATCH_PROFILE"]),
        "items": store.all("""SELECT d.day,d.kind,v.snapshot AS listing,v.saved,v.tracking,
            r.interested AS rating,r.changed_at AS rated_at FROM deliveries v
            JOIN digests d ON d.id=v.digest LEFT JOIN ratings r USING(opportunity)
            WHERE d.state='sent' AND d.owner_hash=(SELECT owner_hash FROM owner_binding WHERE singleton) ORDER BY d.day,d.kind,v.display_pos"""),
        "history": store.all(
            "SELECT kind,week,stage,decision FROM learning_runs ORDER BY week"
        ),
        "sources": store.all(
            "SELECT publisher,url,status,disabled FROM sources ORDER BY url"
        ),
        "candidates": store.all(
            "SELECT url,parent,label,result FROM source_suggestions ORDER BY url"
        ),
    }
    if data["profile"]:
        data["profile"] = data["profile"].record()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(
        path,
        "x",
        encoding="utf-8",
        opener=lambda name, flags: os.open(name, flags, 0o600),
    ) as out:
        json.dump(data, out, default=str, ensure_ascii=False, indent=2)


def manage_sources(store, args):
    if not args.action:
        if args.url:
            raise ValueError("Use --action with --url")
        rows = store.all("""SELECT url,publisher,status,success_at,checked_at,detail,disabled,discovered_from
            FROM sources WHERE cadence<>'retired' ORDER BY url""")
        pending = store.all("""SELECT url,parent,label FROM source_suggestions
            WHERE result='awaiting approval' ORDER BY url""")
        print(json.dumps({"sources": rows, "pending": pending}, default=str, indent=2))
        return
    if not args.url:
        raise ValueError("Choose an exact --url from the sources report")
    statement = {
        "dismiss": "UPDATE source_suggestions SET result='dismissed',checked_at=now() WHERE result='awaiting approval' AND url=%s",
        "enable": "UPDATE sources SET disabled=false WHERE url=%s",
        "disable": "UPDATE sources SET disabled=true WHERE url=%s",
        "retry": "UPDATE sources SET retry_at=NULL,checked_at=NULL WHERE url=%s",
    }[args.action]
    if not store.db.execute(statement, (args.url,)).rowcount:
        raise ValueError("Source not found")
    store.db.commit()
    print("Source updated.")


def run_admin(args):
    action = args.command
    if os.getenv("GITHUB_ACTIONS") == "true" and action not in ("validate", "setup"):
        raise ValueError("Privacy commands must run locally")
    source = validate(require_owner=action != "validate")
    if action == "validate":
        print(
            "Configuration valid offline. Database connectivity and Telegram credentials have not been tested."
        )
        return 0
    if action in ("reset-learning", "delete-data"):
        if args.confirm != action:
            raise ValueError(
                f"Repeat with --confirm {action} to permanently remove this data."
            )
        if (
            os.getenv("DELIVERY_ENABLED") == "true"
            or os.getenv("BOT_ENABLED") == "true"
        ):
            raise ValueError("Pause delivery and schedules before removing data")
    store = Store(
        os.environ["DATABASE_URL"],
        operation="setup" if action == "setup" else "privacy",
    )
    try:
        if action == "setup":
            print("Private database ready. Owner verified. No messages sent.")
            if source == "database" and load_profile(store.db) is None:
                print("Open the Mini App in Telegram to create the first profile.")
        elif action == "sources":
            manage_sources(store, args)
        elif action == "export":
            export_data(store, Path(args.output) / "private-export.json")
            print("Wrote private-export.json. Store this file securely.")
        else:
            store.db.execute("SELECT purge_owner_data(%s)", (action == "delete-data",))
            store.db.commit()
            print("Data removed. The owner binding is preserved.")
        return 0
    finally:
        store.db.close()
