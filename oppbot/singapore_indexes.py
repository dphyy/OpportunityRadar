"""Public Singapore job indexes and city calendars. Never submit search terms."""

import re
from collections import defaultdict
from datetime import datetime
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

from .eligibility import experience_fits, relevant
from .model import Listing, canonical, has, internship_posting
from .profile import configured

INTERNSG = "https://www.internsg.com/jobs"
WELLFOUND = "https://wellfound.com/location/singapore"
CITY_CALENDARS = {
    "https://luma.com/singapore",
    "https://www.meetup.com/find/sg--singapore",
}
REFRESH = {INTERNSG, WELLFOUND} | CITY_CALENDARS


def internsg_page(url):
    """Only follow an explicit, bounded page number on the unfiltered board."""
    dest = urlsplit(url)
    if dest.scheme != "https" or dest.netloc.removeprefix("www.") != "internsg.com":
        return None
    path = dest.path.rstrip("/")
    if path == "/jobs":
        if not dest.query:
            return 1
        number = re.fullmatch(r"(?:page|paged|f_p|p)=([1-9]\d{0,3})", dest.query)
    elif not dest.query:
        number = re.fullmatch(r"/(?:jobs/)?page/([1-9]\d{0,3})", path)
    else:
        return None
    return int(number[1]) if number else None


def internsg_detail(url):
    dest = urlsplit(url)
    return (
        dest.scheme == "https"
        and dest.netloc.removeprefix("www.") == "internsg.com"
        and bool(re.fullmatch(r"/job/[\w-]+/?", dest.path))
        and not dest.query
    )


def board_links(page, anchors, number, day):
    """Spend the small detail-page budget on relevant roles before unrelated links."""
    profile = configured()
    labels = {}
    for url, label in anchors:
        # A repeated "Apply" button should not hide the actual job title.
        if url not in labels or len(label) > len(labels[url]):
            labels[url] = label
    # Some boards publish the index as JSON-LD without duplicating the links
    # in the HTML. Treat these summaries as hints, never as hard constraints.
    cards = {canonical(i.source): i for i in page.items}
    details = {}
    next_page = None
    for link in [*labels, *cards, *page.links]:
        link = canonical(link)
        if number:
            if internsg_page(link) == number + 1:
                next_page = next_page or link
            if not internsg_detail(link):
                continue
        elif not re.fullmatch(r"https://wellfound\.com/jobs/[^/?#]+", link):
            continue
        if link not in details:
            slug = unquote(urlsplit(link).path.rsplit("/", 1)[-1]).replace("-", " ")
            row = cards.get(link)
            if row and row.deadline and row.deadline < day.isoformat():
                continue
            title = (
                (row.title if row else "") + " " + labels.get(link, "") + " " + slug
            ).strip()
            placement = internship_posting(
                title, row.employment if row else "", row.description if row else ""
            )
            category = "internship" if placement else "job"
            card = Listing(
                title,
                row.company if row else "",
                link,
                link,
                description=row.description if row else "",
                category=category,
            )
            # Ordering hints only. The full posting still goes through the
            # ordinary eligibility and topic checks after it is fetched.
            details[link] = (
                category not in profile.categories,
                not experience_fits(profile, card),
                not relevant(profile, card, title + " " + card.description),
                category != "internship",
            )
    page.links = sorted(details, key=details.get)
    if profile.topics or profile.field_of_study or profile.preferred_employers:
        page.priority_links = [url for url in page.links if not any(details[url][:3])]
    if next_page:
        page.links.append(next_page)
    page.indexed = bool(page.links or page.items)
    return page


def board_postings(pages):
    """One candidate per vacancy, with the exact detail ahead of index copy."""
    listings = {}
    closed = set()
    for address, page in pages:
        if internsg_detail(address) and page.quiet:
            closed.add(address)
        index = internsg_page(address) or address == WELLFOUND
        for item in page.items:
            url = canonical(item.source)
            if not url or url in (INTERNSG, WELLFOUND) or internsg_page(url):
                continue
            if not index and url != address:
                # Similar-role widgets are not separate search results.
                continue
            if url in listings and url == address:
                # A detail can omit a structured requirement published on
                # the index. Keep that evidence for the eligibility checks.
                previous = listings[url]
                item.title = item.title or previous.title
                item.location = item.location or previous.location
                item.employment = item.employment or previous.employment
                item.deadline = item.deadline or previous.deadline
                item.date = item.date or previous.date
                item.req = item.req or previous.req
                if (
                    previous.description
                    and previous.description not in item.description
                ):
                    item.description = (
                        item.description + " " + previous.description
                    ).strip()
            if url not in listings or url == address:
                listings[url] = item
    for url, item in listings.items():
        if url not in closed:
            yield item


def city_detail(url):
    """Only the two reviewed public event routes. No organiser listings."""
    return bool(
        re.fullmatch(
            r"https://(?:luma\.com/[a-z0-9]{8}|(?:www\.)?meetup\.com/[\w-]+/events/\d+)",
            canonical(url),
        )
    )


def event_text(*parts):
    """Combine an event's own description, metadata and topics without repetition."""
    kept = []
    for text in parts:
        text = " ".join(text.split()).strip()
        if not text or text in kept:
            continue
        if text.endswith(("…", "...")) and any(
            prior.startswith(text.rstrip("… .")) for prior in kept
        ):
            continue
        kept.append(text)
    return " ".join(kept)


def event_day(obj):
    """Index and detail timestamps may have different UTC offsets."""
    try:
        stamp = datetime.fromisoformat(obj.get("startDate", ""))
        if stamp.tzinfo:
            stamp = stamp.astimezone(ZoneInfo("Asia/Singapore"))
        return stamp.date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return ""


def local_event(item, obj):
    """Interpret venue-only Place objects on Singapore calendars."""
    place = obj.get("location")
    if not isinstance(place, dict) or place.get("@type") != "Place":
        return
    address = place.get("address") or {}
    if not isinstance(address, dict):
        return
    # A venue name alone is scoped by the city index. Never override a stated
    # address, a separate place with its own coordinates or a virtual venue.
    if (
        place.get("name")
        and "location" not in configured().require_known
        and not address
        and not place.get("geo")
        and not has(
            r"\b(?:singapore|sg|sgp|virtual|online|remote|unknown|tbc|tba|tbd|unconfirmed)\b",
            item.location,
        )
    ):
        item.location += ", Singapore"
        item.note = "Singapore calendar · confirm venue"


def calendar_links(page, anchors, day):
    """Prioritise thin cards while respecting the same small detail budget."""
    profile = configured()
    priorities = {}
    indexed = set()
    teasers = set(page.priority_links)
    for item in page.items:
        url = canonical(item.source)
        indexed.add(url)
        if (
            item.kind != "event"
            or not city_detail(url)
            or (item.date and item.date < day.isoformat())
            or (item.deadline and item.deadline < day.isoformat())
        ):
            continue
        text = item.title + " " + item.description
        wanted = relevant(profile, item, text)
        # A short preview or a keyword by itself is not the event description.
        # Do not spend a request on an already useful, complete card.
        words = len(item.description.split())
        thin = url in teasers or words < 4 or not wanted and words < 16
        if thin or not (item.date and item.title and item.location):
            priorities[url] = min(priorities.get(url, 2), 0 if wanted else 1)
    # Some indexes publish only a schema.org ItemList or event-card anchors.
    # A label helps order requests but cannot become a recommendation itself.
    for url, title in anchors:
        if url in indexed or not city_detail(url):
            continue
        hint = Listing(title, "", url, url, kind="event")
        priorities[url] = min(
            priorities.get(url, 2), 0 if relevant(profile, hint, title) else 1
        )
    for url, _ in page.cancelled_events:
        if url not in indexed:
            priorities.pop(url, None)
    page.links = sorted(priorities, key=priorities.get)
    page.indexed = bool(page.links or page.items)
    return page


def city_events(pages):
    """Reconcile the same dated session before eligibility and model scoring."""
    sessions = {}
    cancelled = set()
    summaries = {}
    dated = defaultdict(set)
    for page in pages:
        for item in page.items:
            if item.kind == "event" and item.date:
                dated[canonical(item.source)].add(item.date)
        for url, day in page.cancelled_events:
            if day:
                dated[url].add(day)
    for page in pages:
        cancelled.update(page.cancelled_events)
        if page.event_summary:
            target, summary = page.event_summary
            summaries[target] = summary
        for item in page.items:
            url = canonical(item.source)
            if item.kind != "event" or not url:
                continue
            if not item.date and dated[url]:
                # Join a missing date only when the URL identifies one session.
                if len(dated[url]) != 1:
                    continue
                item.date = next(iter(dated[url]))
            key = (url, item.date)
            previous = sessions.get(key)
            if previous:
                # Detail pages follow the index. Prefer their explicit constraints,
                # keeping the city's venue hint only for an unchanged venue.
                if not item.location or (
                    previous.note == "Singapore calendar · confirm venue"
                    and previous.location == item.location + ", Singapore"
                ):
                    item.location = previous.location
                    item.note = previous.note
                item.deadline = item.deadline or previous.deadline
                item.title = item.title or previous.title
                item.description = event_text(item.description, previous.description)
            sessions[key] = item
    # Do not assume a description for one session applies to every edition.
    for (url, day), item in sessions.items():
        if (url, day) not in cancelled and (url, "") not in cancelled:
            if url in summaries and len(dated[url]) <= 1:
                item.description = event_text(item.description, summaries[url])
            # Separate events can share a checkout page. The publisher's own
            # detail URL is stable and gives each event a distinct identity.
            if city_detail(url):
                item.url = url
            yield item
