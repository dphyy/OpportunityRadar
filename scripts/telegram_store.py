"""Owner-bound creation and revision-checked edits. No bot transport."""

import os
import re
from dataclasses import dataclass

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from oppbot.profile import Profile
from scripts.pilot_inspect import EMPTY, pending_binding, verified_binding
from scripts.pilot_setup import check_connection, connection_settings
from scripts.pilot_telegram import PilotError


def require_private_pilot(*, explicit=False):
    """Do not mix a bound pilot session with deployment or challenge credentials."""
    if any(
        os.getenv(key)
        for key in (
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
            "DATABASE_URL",
            "MATCH_PROFILE",
            "MINI_APP_URL",
            "PILOT_PROFILE",
            "PILOT_OWNER_HASH",
            "PILOT_CHAT_ID",
            "PILOT_CHAT_CODE",
            "SEMANTIC_MODE",
        )
    ) or any(
        os.getenv(key) not in (("false",) if explicit else (None, "", "false"))
        for key in ("BOT_ENABLED", "DELIVERY_ENABLED", "FEEDBACK_ENABLED")
    ):
        raise PilotError("Use only dedicated pilot credentials with all delivery off.")


def _inspect(db, expected_hash=None):
    # Verify identity, TLS and the entire prepared state before any write transaction.
    with db.transaction():
        check_connection(db)
        return pending_binding(db, expected_hash)


def read_binding() -> str:
    """Return only the existing private owner digest of a pristine pilot."""
    try:
        with psycopg.connect(**connection_settings(), autocommit=True) as db:
            return _inspect(db)
    except Exception:  # noqa: BLE001 - never surface connection diagnostics
        raise PilotError("Could not verify a private pilot awaiting setup.") from None


def _validate(owner_hash, raw):
    if (
        not isinstance(owner_hash, str)
        or not re.fullmatch("[0-9a-f]{64}", owner_hash)
        or not isinstance(raw, dict)
        or raw.get("version") != 2
        or raw.get("frequency") != "off"
        or ("source_packs" in raw and raw["source_packs"] is None)
    ):
        raise ValueError
    profile = Profile.parse(raw)
    if not (profile.source_packs or profile.custom_sources):
        raise ValueError
    return profile


def _lock(db, owner_hash):
    db.execute("SET LOCAL search_path TO pg_catalog")
    db.execute("SET LOCAL lock_timeout = '5s'")
    db.execute("SET LOCAL statement_timeout = '20s'")
    if db.execute(
        "SELECT pg_try_advisory_xact_lock(hashtext('sg-opportunity-bot'))"
    ).fetchone() != (True,):
        raise PilotError("Another run is active.")
    # Use the same lock as the collector and Mini App before checking ownership.
    if db.execute(
        """SELECT 1 FROM opportunity_bot.owner_binding b
           JOIN opportunity_bot.runtime_settings r USING (singleton)
           WHERE b.singleton AND b.owner_hash=%s AND r.editable
           FOR UPDATE OF b,r NOWAIT""",
        (owner_hash,),
    ).fetchone() != (1,):
        raise PilotError("Private owner or runtime settings changed.")


def _lock_setup(db, owner_hash):
    _lock(db, owner_hash)
    # Empty tables have no rows to lock, so prevent inserts until commit.
    tables = sql.SQL(", ").join(
        sql.Identifier("opportunity_bot", name) for name in ("owner_profile", *EMPTY)
    )
    db.execute(
        sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE NOWAIT").format(tables)
    )


def _insert(db, owner_hash, profile):
    _lock_setup(db, owner_hash)
    pending_binding(db, owner_hash)
    settings = Jsonb(profile.record())
    mode = profile.ai_mode or "basic"
    db.execute(
        "INSERT INTO opportunity_bot.owner_profile(singleton,settings) VALUES(true,%s)",
        (settings,),
    )
    db.execute(
        """UPDATE opportunity_bot.runtime_settings
           SET zone=%s,mode=%s WHERE singleton AND editable""",
        (profile.timezone, mode),
    )
    # Verify the complete stored JSON and runtime projection without returning
    # profile contents or owner identifiers to the Telegram workflow.
    if db.execute(
        """SELECT 1 FROM opportunity_bot.owner_profile p
           JOIN opportunity_bot.runtime_settings r USING (singleton)
           JOIN opportunity_bot.owner_binding b USING (singleton)
           WHERE p.singleton AND p.revision=1 AND p.settings=%s
           AND r.editable AND r.zone=%s AND r.mode=%s AND b.owner_hash=%s""",
        (settings, profile.timezone, mode, owner_hash),
    ).fetchone() != (1,):
        raise PilotError("Profile readback failed.")


def save_first_profile(owner_hash: str, profile: dict) -> None:
    """Insert a validated, paused profile once. No update or delivery path."""
    try:
        validated = _validate(owner_hash, profile)
    except Exception:  # noqa: BLE001 - validation errors can echo private fields
        raise PilotError("Invalid owner or paused onboarding profile.") from None
    try:
        with psycopg.connect(**connection_settings(), autocommit=True) as db:
            _inspect(db, owner_hash)
            with db.transaction():
                _insert(db, owner_hash, validated)
    except Exception:  # noqa: BLE001 - return only the fixed public diagnostic
        # Even database diagnostics can include private JSON or connection details.
        raise PilotError("Could not confirm the first private profile.") from None


@dataclass(frozen=True, repr=False)
class SavedPreferences:
    owner: str
    revision: int
    raw: dict


def verified_profile(db, expected_owner=None):
    """Verify ownership, then check the profile and its runtime projection together."""
    owner = verified_binding(db, expected_owner)
    rows = db.execute("""
        SELECT p.settings, p.revision, r.zone, r.mode, r.editable
        FROM opportunity_bot.owner_profile p
        JOIN opportunity_bot.runtime_settings r USING (singleton)
        WHERE singleton
    """).fetchall()
    if len(rows) != 1:
        raise PilotError("Expected one saved profile.")
    raw, revision, zone, mode, editable = rows[0]
    try:
        profile = Profile.parse(raw)
    except (TypeError, ValueError, RecursionError):
        # The profile parser can include user-provided field names in errors.
        raise PilotError("The saved profile is invalid.") from None
    if (
        not isinstance(raw, dict)
        or raw.get("version") != 2
        or type(revision) is not int
        or revision < 1
        or editable is not True
        or zone != profile.timezone
        or mode != (profile.ai_mode or "basic")
        or not profile.categories
    ):
        raise PilotError("Expected a saved database profile and matching runtime.")
    return SavedPreferences(owner, revision, raw), profile


def _preferences(db, expected_owner=None):
    saved, _ = verified_profile(db, expected_owner)
    return saved


def _read(db):
    with db.transaction():
        check_connection(db)
        return _preferences(db)


def read_preferences():
    """Read a single editable profile. Never hold a connection while polling."""
    try:
        with psycopg.connect(**connection_settings(), autocommit=True) as db:
            return _read(db)
    except Exception:
        raise PilotError("Could not verify the saved private profile.") from None


def _validate_changes(saved, changes):
    if not changes or not changes.keys() <= {
        "interests",
        "categories",
        "full_time_jobs_only",
        "frequency",
    }:
        raise ValueError
    before = Profile.parse(saved.raw)
    after = Profile.parse(saved.raw | changes)
    if not after.categories or before == after:
        raise ValueError
    # An earlier job search may include unspecified hours. Preserve that setting
    # until the owner explicitly changes work, independently of event choices.
    work = {"job", "internship"}
    if (
        work.intersection(before.categories) != work.intersection(after.categories)
        or before.full_time_jobs_only != after.full_time_jobs_only
    ) and after.full_time_jobs_only != ("job" in after.categories):
        raise ValueError


def save_preferences(saved: SavedPreferences, changes: dict):
    """Patch only the reviewed fields, preserving even omitted advanced keys."""
    try:
        _validate_changes(saved, changes)
        with psycopg.connect(**connection_settings(), autocommit=True) as db:
            if _read(db) != saved:
                raise PilotError("The profile changed during editing.")
            with db.transaction():
                _lock(db, saved.owner)
                if _preferences(db, saved.owner) != saved:
                    raise PilotError("The profile changed during editing.")
                row = db.execute(
                    """UPDATE opportunity_bot.owner_profile
                       SET settings = settings || %s
                       WHERE singleton AND revision=%s AND settings=%s
                       RETURNING revision""",
                    (Jsonb(changes), saved.revision, Jsonb(saved.raw)),
                ).fetchone()
                expected = SavedPreferences(
                    saved.owner, saved.revision + 1, saved.raw | changes
                )
                if (
                    row != (expected.revision,)
                    or _preferences(db, saved.owner) != expected
                ):
                    raise PilotError("Profile readback failed.")
    except Exception:
        raise PilotError(
            "Could not confirm changes. Check for a busy collector or newer profile and reopen settings."
        ) from None
