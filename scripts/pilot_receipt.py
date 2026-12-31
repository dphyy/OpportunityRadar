"""Insert one confirmed private test message into the owner's Mini App history."""

import re
from datetime import date

import psycopg
from psycopg.types.json import Jsonb

from oppbot.delivery import HEAD, MAX_LINKS, safe_notes
from oppbot.model import Listing, canonical, keys
from oppbot.profile import Profile
from scripts.pilot_message import DETAIL
from scripts.pilot_preview import PUBLIC_FIELDS
from scripts.pilot_saved import saved_profile
from scripts.pilot_setup import check_connection, connection_settings
from scripts.pilot_telegram import PilotError
from scripts.telegram_store import _lock_setup


def _groups(items):
    if not isinstance(items, (list, tuple)) or not 1 <= len(items) <= MAX_LINKS:
        raise ValueError
    groups = {}
    seen = set()
    for item in items:
        if not isinstance(item, Listing):
            raise TypeError
        category = item.category or item.kind
        if (
            category not in HEAD
            or len(item.url) > 200
            or not DETAIL.fullmatch(item.url)
        ):
            raise ValueError
        url = canonical(item.url).removeprefix("https://").removeprefix("www.")
        if url in seen:
            raise ValueError
        seen.add(url)
        kind = "event" if category in ("event", "hackathon") else "internship"
        # Store only the preview's public projection. Do not import source pages,
        # full descriptions, free-form notes or private identifiers.
        fields = {key: getattr(item, key) for key in PUBLIC_FIELDS}
        fields.update(
            category=category,
            kind=kind,
            source="",
            note=safe_notes(item),
            employment="FULL_TIME" if item.employment == "FULL_TIME" else "",
        )
        groups.setdefault(kind, []).append(Listing(**fields))
    return groups


def _verify(db, profile, owner_hash):
    if saved_profile(db, with_owner=True) != (profile, owner_hash):
        raise PilotError("Pilot settings changed.")
    return db.execute(
        "SELECT revision FROM opportunity_bot.owner_profile WHERE singleton"
    ).fetchone()


def _record(db, owner_hash, day, message_id, mode, groups):
    for kind, cards in groups.items():
        digest = db.execute(
            """
            INSERT INTO opportunity_bot.digests
                (day,kind,state,message_id,detail,owner_hash,semantic_mode,rating_buttons)
            VALUES (%s,%s,'sent',%s,'private-pilot',%s,%s,false) RETURNING id
        """,
            (day, kind, message_id, owner_hash, mode),
        ).fetchone()[0]
        snapshots = [Jsonb(item.record()) for item in cards]
        # Match returned IDs by URL, never by incidental INSERT RETURNING order.
        by_url = dict(
            db.execute(
                """
            INSERT INTO opportunity_bot.opportunities(data,first_seen,last_seen)
            SELECT item,%s,%s FROM unnest(%s::jsonb[]) AS items(item)
            RETURNING data->>'url',id
        """,
                (day, day, snapshots),
            ).fetchall()
        )
        ids = [by_url[item.url] for item in cards]
        # Identity is limited to the public detail URL. Title/programme aliases
        # can collide between distinct cards and are intentionally omitted.
        aliases = {}
        for item in cards:
            for key in keys(item):
                if (
                    key.startswith(kind + "|url|" + canonical(item.url) + "|")
                    and len(key.encode()) <= 1024
                ):
                    aliases[key] = by_url[item.url]
        if aliases:
            db.execute(
                """
                INSERT INTO opportunity_bot.aliases(key,opportunity)
                SELECT * FROM unnest(%s::text[], %s::bigint[])
            """,
                (list(aliases), list(aliases.values())),
            )
        db.execute(
            """
            INSERT INTO opportunity_bot.deliveries(opportunity,digest,snapshot,display_pos)
            SELECT item,%s,snapshot,pos FROM unnest(%s::bigint[],%s::jsonb[])
            WITH ORDINALITY AS entries(item,snapshot,pos)
        """,
            (digest, ids, snapshots),
        )
        if db.execute(
            """
            SELECT count(*) FROM opportunity_bot.digests d
            JOIN opportunity_bot.deliveries v ON v.digest=d.id
            JOIN opportunity_bot.opportunities o ON o.id=v.opportunity
            JOIN unnest(%s::bigint[],%s::jsonb[]) WITH ORDINALITY AS sent(item,snapshot,pos)
              ON sent.item=o.id AND sent.pos=v.display_pos AND sent.snapshot=v.snapshot
            WHERE d.id=%s AND d.day=%s AND d.kind=%s AND d.message_id=%s
              AND d.owner_hash=%s AND d.semantic_mode=%s AND NOT d.rating_buttons
              AND d.state='sent' AND d.detail='private-pilot' AND o.data=v.snapshot
        """,
            (ids, snapshots, digest, day, kind, message_id, owner_hash, mode),
        ).fetchone() != (len(cards),):
            raise PilotError("Receipt verification failed.")


def save_receipt(profile, owner_hash, day, message_id, items, *, scoring=None) -> None:
    """Call only after confirmed Telegram success, with exactly the cards sent."""
    try:
        if (
            not isinstance(profile, Profile)
            or profile.frequency != "off"
            or not re.fullmatch("[a-f0-9]{64}", owner_hash)
            or type(day) is not date
            or type(message_id) is not int
            or not 0 < message_id < 2**63
            or scoring not in (None, "MiniLM", "rules", "rules fallback")
        ):
            raise ValueError
        semantic = scoring == "MiniLM" or (
            scoring is None and profile.ai_mode in ("smart", "personalised")
        )
        groups = _groups(items)
        with psycopg.connect(**connection_settings(), autocommit=True) as db:
            with db.transaction():
                check_connection(db)
                revision = _verify(db, profile, owner_hash)
            with db.transaction():
                _lock_setup(db, owner_hash)
                if _verify(db, profile, owner_hash) != revision:
                    raise PilotError("Pilot revision changed.")
                _record(
                    db,
                    owner_hash,
                    day,
                    message_id,
                    "hybrid" if semantic else "rules",
                    groups,
                )
    except Exception:  # noqa: BLE001 - never expose PostgreSQL diagnostics or card contents
        raise PilotError(
            "Telegram sent the test digest. Its private receipt could not be confirmed. Do not resend."
        ) from None
