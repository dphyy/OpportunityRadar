"""Reviewed recurring indexes. A publisher name or a shared host is insufficient."""

from functools import lru_cache
import re
from urllib.parse import parse_qs, urlsplit

from .model import canonical
from .profile import configured
from .source_catalog import DEFAULT_PACKS, pack_rows

# Compatibility export for callers using the general Singapore registry.
SEEDS = list(pack_rows(DEFAULT_PACKS))
DEFAULT_URLS = {canonical(s["url"]) for s in SEEDS}

# Additional broad indexes may be promoted only after discovery and validation.
# Keep these separate from the starting registry. Never approve a whole domain.
REVIEWED = {
    "https://www.eventbrite.sg/d/singapore--singapore/all-events": (
        "Eventbrite Singapore",
        "calendar",
    ),
    "https://sg.indeed.com/": ("Indeed Singapore", "portal"),
    "https://sg.jobsdb.com/": ("JobsDB Singapore", "portal"),
    "https://www.foundit.sg/": ("foundit Singapore", "portal"),
    **{canonical(s["url"]): (s["publisher"], s["purpose"]) for s in SEEDS},
}


@lru_cache(maxsize=32)
def _catalog(packs, custom):
    selected = DEFAULT_PACKS if packs is None else packs
    entries = {canonical(row["url"]): row for row in pack_rows(selected)}
    for url in custom:
        key = canonical(url)
        host = urlsplit(key).hostname
        name, purpose = REVIEWED.get(key, (host, "portal"))
        entries.setdefault(key, dict(url=key, publisher=name, purpose=purpose))
    return entries


def active_seeds():
    profile = configured()
    return _catalog(profile.source_packs, profile.custom_sources)


def reviewed(url):
    """Only enabled pack roots, explicitly approved sites and reviewed discovery indexes."""
    try:
        key = canonical(url)
    except ValueError:
        return None
    row = active_seeds().get(key)
    if row:
        return (row["publisher"], row["purpose"])
    packs = configured().source_packs
    if packs is None or "singapore" in packs:
        # University roots must still be explicitly enabled on a new profile.
        if key not in DEFAULT_URLS:
            return REVIEWED.get(key)
    return None


def sync_registry(store):
    """Reconcile selected roots without deleting receipts or overriding manual pauses."""
    registry = active_seeds()
    seeds = list(registry.values())
    current = store.all("SELECT url,cadence,discovered_from FROM sources")
    retire = []
    reactivate = []
    selected = {s["url"] for s in seeds}
    for row in current:
        url = row["url"]
        # A previously approved URL can differ from a pack's exact spelling
        # by a trailing slash. Keep only the selected root active.
        if url not in selected and (
            not row["discovered_from"]
            or not reviewed(url)
            or canonical(url) in registry
        ):
            if row["cadence"] != "retired":
                retire.append(url)
        elif row["cadence"] == "retired" and url not in selected:
            reactivate.append(url)
    if retire:
        store.db.execute(
            """UPDATE sources SET cadence='retired',status='retired',
            detail='Outside selected source packs',frontier='[]',visited='[]',retry_at=NULL
            WHERE url=ANY(%s)""",
            (retire,),
        )
    if reactivate:
        store.db.execute(
            """UPDATE sources SET cadence='weekly',status='unverified',
            checked_at=NULL,detail='' WHERE url=ANY(%s)""",
            (reactivate,),
        )
    store.db.execute(
        """INSERT INTO sources(url,publisher,purpose,cadence,discovered_from)
        SELECT u,publisher,purpose,CASE purpose WHEN 'directory' THEN 'weekly' ELSE 'daily' END,
           q.parent
        FROM unnest(%s::text[],%s::text[],%s::text[]) AS seeds(u,publisher,purpose)
        LEFT JOIN source_suggestions q ON q.url=u
        ON CONFLICT(url) DO UPDATE SET publisher=excluded.publisher,purpose=excluded.purpose,
           cadence=excluded.cadence,status='unverified',checked_at=NULL,detail='',
           discovered_from=coalesce(excluded.discovered_from,sources.discovered_from)
        WHERE sources.cadence='retired' OR sources.publisher<>excluded.publisher OR sources.purpose<>excluded.purpose""",
        (
            [s["url"] for s in seeds],
            [s["publisher"] for s in seeds],
            [s["purpose"] for s in seeds],
        ),
    )
    store.db.execute(
        """UPDATE source_suggestions SET result='approved',checked_at=now()
        WHERE url=ANY(%s) AND result='awaiting approval'""",
        (list(registry),),
    )


def suggest(store, parent, proposals):
    """Keep owner review separate from weekly automatic discovery. Never fetch suggestions."""
    if not proposals:
        return
    store.db.execute(
        """INSERT INTO source_suggestions(url,parent,label)
        SELECT page_url,%s,label FROM unnest(%s::text[],%s::text[]) AS pages(page_url,label)
        WHERE NOT EXISTS (SELECT FROM sources WHERE url=page_url)
        AND NOT EXISTS (SELECT FROM source_suggestions WHERE url=page_url)
        LIMIT greatest(0,100-(SELECT count(*) FROM source_suggestions WHERE result='awaiting approval'))
        ON CONFLICT DO NOTHING""",
        (parent, list(proposals), list(proposals.values())),
    )


def listing_page(root, url):
    """Keep follow-up reads on the index, its pagination and individual records."""
    start, target = urlsplit(root), urlsplit(url)
    if (
        any(part in (".", "..") for part in target.path.split("/"))
        or "\\" in url
        or re.search(r"%2e|%2f|%5c", target.path, re.I)
    ):
        return False
    host = start.netloc.removeprefix("www.")
    if start.netloc == "jobs.lever.co" and target.netloc == "api.lever.co":
        # The board adapter generates offsets in batches of 100. Never let a
        # saved cursor change the tenant, endpoint, page size or response type.
        tenant = start.path.strip("/")
        query = parse_qs(target.query, keep_blank_values=True)
        offset = query.get("skip", [""])[0]
        return bool(
            target.scheme == "https"
            and not target.fragment
            and re.fullmatch(r"[a-zA-Z0-9_-]+", tenant)
            and target.path == f"/v0/postings/{tenant}"
            and re.fullmatch(r"[1-9][0-9]{0,2}00", offset)
            and query == {"mode": ["json"], "limit": ["100"], "skip": [offset]}
        )
    if target.scheme != "https" or target.netloc.removeprefix("www.") != host:
        return False
    path = target.path.rstrip("/")
    if path == start.path.rstrip("/"):
        if host == "internsg.com" and re.fullmatch(
            r"(?:paged|f_p)=[1-9][0-9]{0,3}", target.query
        ):
            return True
        return set(parse_qs(target.query, keep_blank_values=True)) <= {
            "page",
            "p",
            "start",
            "offset",
            "cursor",
        }
    if host == "nushackers.org":
        return not target.query and bool(
            re.fullmatch(
                r"/20[0-9]{2}/[0-9]{1,2}/(?:friday-hacks|hackerschool)-[a-z0-9-]+", path
            )
        )
    if host == "nus.edu.sg":
        return bool(
            re.fullmatch(
                r"/cfg/(?:events/details/[\w-]+|calendar/events)|/.*/cfg-event\.min\.js",
                path,
            )
        )
    if host == "luma.com":
        # Vanity slugs can be entire organiser calendars. Extract events
        # from the city index and follow only standard event IDs.
        return bool(re.fullmatch(r"/[a-z0-9]{8}", path))
    if host == "meetup.com":
        return bool(re.fullmatch(r"/[^/]+/events/\d+", path))
    if host == "eventbrite.sg":
        return bool(re.fullmatch(r"/e/[^/]+", path))
    return bool(
        re.fullmatch(
            r"/(?:sg/)?(?:jobs?|internships?|events?|scholarships?|job-listing|opportunities|viewjob|job-detail)/[^/]+"
            r"|/(?:jobs/)?page/\d+|/viewjob|/job/[^/]+/[^/]+",
            path,
        )
    )
