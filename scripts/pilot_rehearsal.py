"""Rehearse initial profile edits inside a transaction that cannot persist them."""

from oppbot.profile import Profile, load_profile, save_profile
from scripts.pilot_inspect import inspect_prepared
from scripts.pilot_telegram import PilotError

# No user data, publisher requests, sequence increments or outbound messages.
EXAMPLES = (
    ("product design", "singapore", "Asia/Singapore", "basic"),
    ("mechanical engineering", "singapore", "Asia/Singapore", "smart"),
    ("marketing", "singapore", "Asia/Singapore", "personalised"),
)


def rehearse(db, owner):
    with db.transaction(force_rollback=True):
        db.execute("SET LOCAL lock_timeout = '5s'")
        db.execute("SET LOCAL statement_timeout = '20s'")
        db.execute("SET LOCAL search_path TO pg_catalog")
        if not db.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext('sg-opportunity-bot'))"
        ).fetchone()[0]:
            raise PilotError("Another run is active. Rehearsal stopped.")
        db.execute(
            "LOCK TABLE opportunity_bot.owner_profile IN SHARE ROW EXCLUSIVE MODE"
        )
        inspect_prepared(db, owner)
        db.execute("SET LOCAL search_path TO pg_catalog, opportunity_bot")
        for number, (interest, pack, zone, mode) in enumerate(EXAMPLES, 1):
            profile = Profile(
                interests=(interest,),
                source_packs=(pack,),
                timezone=zone,
                ai_mode=mode,
                frequency="off",
            )
            save_profile(db, profile.record())
            readback = load_profile(db)
            revision = db.execute(
                "SELECT revision FROM owner_profile WHERE singleton"
            ).fetchone()
            if readback != profile or revision != (number,):
                raise PilotError("Profile rehearsal failed. Rolling back.")
    # The caller inspects the committed state in a new, read-only transaction.
