"""Render one unsent Singapore pilot digest. No profile, database or transport."""

from collections import Counter
from datetime import date
import re

from oppbot.delivery import HEAD, MAX_LINKS, card, heading, label, length
from scripts.pilot_telegram import PilotError

# Match the original URL in full. Never repair or follow an untrusted destination.
DETAIL = re.compile(
    r"https://(?:"
    r"(?:www\.)?internsg\.com/job/[a-zA-Z0-9_-]+"
    r"|wellfound\.com/jobs/[1-9][0-9]*(?:-[a-zA-Z0-9_-]+)?"
    r"|luma\.com/[a-z0-9]{8}"
    r"|(?:www\.)?meetup\.com/[a-zA-Z0-9_-]+/events/[1-9][0-9]*"
    r")/?"
)


def _past(value, day):
    try:
        return date.fromisoformat(value) < day
    except (TypeError, ValueError):
        return False


def format_digest(items, day, *, selected=None):
    """Balance space across categories, retaining the top matches within each."""
    groups = {kind: [] for kind in HEAD}
    seen = set()
    for item in items:
        category = item.category or item.kind
        url = item.url
        if (
            category not in groups
            or not isinstance(url, str)
            or len(url) > 200
            or not DETAIL.fullmatch(url)
            or _past(item.deadline, day)
            or category in ("event", "hackathon")
            and _past(item.date, day)
            or not label(item.title, 155)
            or not label(item.company, 90)
        ):
            continue
        key = url.rstrip("/").removeprefix("https://").removeprefix("www.")
        if key not in seen:
            seen.add(key)
            groups[category].append(item)

    footer = "One-time preview. Alerts remain off."
    remaining = 4096 - length(footer)
    sections = {kind: [] for kind in groups}
    counts = Counter()
    # Reserve room in Telegram's entity budget for headings. Count only visible
    # UTF-16 units, never split a card or skip a higher-ranked item in its section.
    for index in range(MAX_LINKS):
        added = False
        for category, rows in groups.items():
            if (
                index >= len(rows)
                or counts[category] != index
                or counts.total() >= MAX_LINKS
            ):
                continue
            entry = card(rows[index], index + 1)
            if not index:
                entry = heading(category, rows) + "\n\n" + entry
            cost = length(entry) + 2
            if cost <= remaining:
                remaining -= cost
                sections[category].append(entry)
                counts[category] += 1
                added = True
        if not added:
            break
    if not counts:
        raise PilotError("No safe matches for this test digest.")
    if selected is not None:
        for category, rows in groups.items():
            selected.extend(rows[: counts[category]])
    blocks = [entry for section in sections.values() for entry in section]
    return "\n\n".join([*blocks, footer]), dict(counts)
