"""Read a paused pre-collection profile without modifying the hosted pilot."""

import json

import psycopg

from oppbot.profile import Profile
from scripts.pilot_inspect import check_unused
from scripts.pilot_setup import check_connection, connection_settings
from scripts.pilot_telegram import PilotError, verify_bot
from scripts.telegram_io import Bot
from scripts.telegram_store import require_private_pilot, verified_profile


def _guided(profile):
    # Later revisions are eligible only if *every* other field still has its
    # guided default. This checks the settings, not which client saved them.
    return (
        profile
        == Profile(
            university=profile.university,
            graduation_year=profile.graduation_year,
            interests=profile.interests,
            categories=profile.categories,
            full_time_jobs_only="job" in profile.categories,
            experience=profile.experience,
            remote=profile.remote,
            windows=profile.windows,
            ai_mode="smart",
            frequency="off",
        )
        and len(profile.university) <= 200
        and len(",".join(profile.interests)) <= 200
        and len(profile.windows) <= 5
        and all(w.type == "custom" for w in profile.windows)
    )


def saved_profile(db, *, with_owner=False):
    saved, profile = verified_profile(db)
    check_unused(db)
    # A pre-collection preview additionally requires a complete paused snapshot.
    # Earlier pilots may lack the two fields introduced by the work questions.
    if (
        saved.raw.get("frequency") != "off"
        or profile.ai_mode is None
        or (saved.revision > 1 and not _guided(profile))
        or not profile.source_groups
        or not profile.source_packs
        or profile.custom_sources
        or json.loads(json.dumps(profile.record()))
        != {"experience": "early", "full_time_jobs_only": False, **saved.raw}
    ):
        raise PilotError(
            "Expected a paused first save or guided settings and matching runtime."
        )
    return (profile, saved.owner) if with_owner else profile


def _pilot_settings():
    require_private_pilot()
    return connection_settings()


def verified_settings():
    """Check the dedicated pilot configuration and bot without consuming commands."""
    settings = _pilot_settings()
    verify_bot(callbacks=True)  # getMe and getWebhookInfo only, no update queue.
    return settings


def _read(settings, with_owner):
    with psycopg.connect(**settings, autocommit=True) as db, db.transaction():
        check_connection(db)
        return saved_profile(db, with_owner=with_owner)


def read_saved(*, with_owner=False):
    return _read(verified_settings(), with_owner)


def open_digest_session():
    """Verify once at startup. The sender rechecks after collection."""
    settings = _pilot_settings()
    bot = Bot.from_env()  # Verifies the dedicated identity, webhook and callbacks.
    profile, owner = _read(settings, with_owner=True)
    return bot, profile, owner
