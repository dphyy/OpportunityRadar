"""Remove one paused pilot profile so the same owner can repeat /setup."""

import os
import sys

import psycopg
from psycopg.types.json import Jsonb

from scripts.pilot_inspect import pending_binding
from scripts.pilot_saved import saved_profile, verified_settings
from scripts.pilot_setup import check_connection
from scripts.pilot_telegram import PilotError
from scripts.telegram_store import _inspect, _lock_setup, _preferences


def _clear(db, saved):
    _lock_setup(db, saved.owner)
    # Check again under the collector and table locks. Even an edit that
    # restored the original answers must invalidate the previous revision.
    saved_profile(db)
    deleted = db.execute(
        """DELETE FROM opportunity_bot.owner_profile
           WHERE singleton AND revision=%s AND settings=%s""",
        (saved.revision, Jsonb(saved.raw)),
    )
    if deleted.rowcount != 1:
        raise PilotError("The profile changed. Reset cancelled.")
    runtime = db.execute("""
        UPDATE opportunity_bot.runtime_settings SET zone='UTC', mode='basic'
        WHERE singleton AND editable
    """)
    if runtime.rowcount != 1:
        raise PilotError("Initial settings could not be restored. Reset cancelled.")
    pending_binding(db, saved.owner)


def reset_profile():
    if (
        os.getenv("PILOT_ONBOARDING") != "reset-profile"
        or os.getenv("PILOT_RESET_CONFIRMATION") != "RESET PROFILE"
        or os.getenv("GITHUB_RUN_ATTEMPT") != "1"
    ):
        raise PilotError("Choose reset-profile and type RESET PROFILE in a new run.")
    with psycopg.connect(**verified_settings(), autocommit=True) as db:
        with db.transaction():
            check_connection(db)
            _, owner = saved_profile(db, with_owner=True)
            saved = _preferences(db, owner)
        with db.transaction():
            _clear(db, saved)
        # Confirm the same owner can start a new session after commit.
        _inspect(db, saved.owner)


def main():
    try:
        reset_profile()
    except PilotError as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:  # provider errors may include private connection or profile data
        print(
            "Reset unconfirmed. Run the setup check before retrying.", file=sys.stderr
        )
        return 1
    print("Profile reset. Same private owner verified. Run start and send /setup.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
