"""Read only the private pilot receipt. Never output listings, IDs or free text."""

from collections import Counter
import sys

import psycopg

from oppbot.delivery import HEAD
from scripts.pilot_saved import verified_settings
from scripts.pilot_setup import check_connection
from scripts.pilot_telegram import PilotError
from scripts.telegram_store import verified_profile

RATINGS = {"yes": True, "pass": False, "clear": None}
SAVES = {"save": True, "unsave": False}
TRACKING = {
    "internship": {"applied", "interview", "offer", "rejected", "withdrawn"},
    "event": {"registered", "attended", "withdrawn"},
}


def _replay(kind, actions):
    saved, rated, tracked = False, None, None
    for index, (expected, action) in enumerate(actions):
        if expected != index:
            return None
        if action in RATINGS:
            rated = RATINGS[action]
        elif action in SAVES:
            saved = SAVES[action]
        elif action in TRACKING[kind] or action == "reset":
            tracked = None if action == "reset" else action
        else:
            return None
    return saved, rated, tracked


def inspect_history(db):
    saved, profile = verified_profile(db)
    if profile.frequency != "off":
        raise PilotError("Pause notifications before checking the private trial.")
    rows = db.execute(
        """
        SELECT d.kind, v.snapshot->>'category', v.saved, r.interested, v.tracking, v.revision,
               coalesce(json_agg(json_build_array(a.expected,a.action) ORDER BY a.expected)
                  FILTER (WHERE a.item IS NOT NULL), '[]'::json)
        FROM opportunity_bot.digests d
        JOIN opportunity_bot.deliveries v ON v.digest=d.id
        LEFT JOIN opportunity_bot.ratings r ON r.opportunity=v.opportunity
        LEFT JOIN opportunity_bot.app_requests a ON a.item=v.item_key
        WHERE d.owner_hash=%s AND d.detail='private-pilot' AND d.state='sent'
          AND d.message_id IS NOT NULL
        GROUP BY d.kind,v.opportunity,r.opportunity
        ORDER BY d.kind DESC,v.display_pos
    """,
        (saved.owner,),
    ).fetchall()
    if not rows:
        raise PilotError("No confirmed private Mini App receipt was found.")
    lines = [
        f"Profile revision={saved.revision} mode={profile.ai_mode or 'basic'} "
        f"interests={len(profile.interests)} time_windows={len(profile.windows)} "
        f"custom_sites={len(profile.custom_sources)} alerts=off runtime=verified"
    ]
    # Telegram restarts numbering at each alert heading, while each database
    # tab can combine several categories (for example, jobs and internships).
    positions = Counter()
    for kind, category, marked, rating, status, revision, actions in rows:
        if (
            category not in HEAD
            or kind not in TRACKING
            or (status is not None and status not in TRACKING[kind])
        ):
            raise PilotError("Unrecognised private trial state.")
        positions[category] += 1
        result = "partial"
        if len(actions) == revision:
            if _replay(kind, actions) != (marked, rating, status):
                raise PilotError(
                    "Stored state differs from the recorded Mini App actions."
                )
            result = "matched"
        verdict = {True: "interested", False: "pass", None: "none"}[rating]
        lines.append(
            f"Trial {category} #{positions[category]} saved={int(marked)} rating={verdict} "
            f"tracking={status or 'none'} revision={revision} replay={result}"
        )
    return lines


def main():
    try:
        with (
            psycopg.connect(**verified_settings(), autocommit=True) as db,
            db.transaction(),
        ):
            check_connection(db)
            lines = inspect_history(db)
    except PilotError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("Unable to verify private Mini App records.", file=sys.stderr)
        return 1
    print(*lines, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
