"""Collection, source health and weekly discovery."""

import re
import time
from collections import deque
from queue import Empty, Queue
from threading import Event, Thread
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from zoneinfo import ZoneInfo
from .profile import configured
from .singapore_indexes import (
    CITY_CALENDARS,
    INTERNSG,
    WELLFOUND,
    REFRESH,
    board_postings,
    city_detail,
    city_events,
    internsg_detail,
    internsg_page,
)
from .source_policy import reviewed, listing_page, suggest
from .source_catalog import public_index
from psycopg.types.json import Jsonb

from .collect import extract, board_endpoint
from .model import canonical, evaluate, has, EVENT, INTERN
from .eligibility import contains
from .routes import (
    TEMASEK,
    SFA,
    PWC_BOARD,
    PWC_NOTIFY,
    PAYMENTS_TRACKER,
    CFG,
    FINANCE_NOTIFY,
    TRACKER_SG,
    QC_STUDENTS,
    ARIA,
    GIC_EVENTS,
    PUBLISHING_PAGES,
    listing_link,
)
from .campus_jobs import job_priority
from .web import Deferred, FetchError, tenant
from .campus_calendar import calendar_script, calendar_uses_post, is_feed


@dataclass
class Scan:
    source: dict
    found: list = field(default_factory=list)
    eligible: list = field(default_factory=list)
    candidates: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    remaining: list = field(default_factory=list)
    visited: list = field(default_factory=list)
    pages: int = 0
    readable: int = 0
    quiet: int = 0
    records: int = 0
    evidence: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    retry_at: datetime | None = None


def priority(url, day):
    path = urlsplit(url).path
    years = [int(y) for y in re.findall(r"\b20\d{2}\b", path)]
    return (
        bool(years and max(years) < day.year),
        not contains(
            path.replace("-", " "), configured().cities + configured().countries
        ),
        not has(EVENT + "|" + INTERN, path),
    )


def scan(source, web, day, pages=12, seconds=50, stop=None):
    report = Scan(source)
    original = canonical(source["url"])
    root = canonical(PUBLISHING_PAGES.get(original, original))

    restricted = reviewed(original)

    def allowed(child):
        if root == INTERNSG and not (internsg_detail(child) or internsg_page(child)):
            return False
        if root in CITY_CALENDARS and child != root and not city_detail(child):
            return False
        return listing_link(root, child) and (
            not restricted or listing_page(original, child)
        )

    frontier = list(dict.fromkeys(source.get("frontier") or [root]))
    frontier = [u for u in frontier if allowed(u)]
    if root == CFG:
        details = sum(
            "/cfg/events/details/" in urlsplit(link).path for link in frontier
        )
        report.evidence.append(
            f"Calendar resumed {len(frontier)} of {len(source.get('frontier') or [root])} links, {details} CFG details"
        )
    visited = source.get("visited", [])
    if (
        root == TEMASEK
        and "Temasek search" not in (source.get("detail") or "")
        and source.get("detail")
        and "via https://jobs.temasek.com.sg" in source["detail"]
    ):
        # Legacy navigation may have visited vacancies without parsing them.
        visited = []
        if root not in frontier:
            frontier.insert(0, root)
    if not frontier:
        frontier, visited = [root], []
    # The old GitHub HTML crawl queued jobs from unrelated countries.
    # On migration, rebuild only this queue using the fresh Singapore file.
    if root == TRACKER_SG and root not in visited:
        frontier, visited = [root], []
    if root == SFA and "dated cards" not in (source.get("detail") or ""):
        # Rebuild the legacy archive queue once from currently upcoming cards.
        frontier, visited = [root], []
    if root == TEMASEK:
        report.evidence.append(f"Temasek search resumed {len(frontier)} URLs")
    if root != original and root not in visited and root not in frontier:
        # A newly configured board can supersede a landing page mid-scan.
        frontier.insert(0, root)
    # Refresh the campus calendar even during a long backlog. Reserve space
    # for resuming the previous queue and let newly announced programmes lead.
    multi_tenant = urlsplit(root).hostname in ("offcycle.net", "www.offcycle.net")
    if (
        (
            root
            in (
                CFG,
                GIC_EVENTS,
                QC_STUDENTS,
                ARIA,
                "https://www.a-star.edu.sg/cfar/talent/internship",
            )
            or root in REFRESH
            or multi_tenant
        )
        and pages > 1
        and root not in frontier
    ):
        frontier.insert(0, root)

    def order(link):
        if root in REFRESH:
            # Preserve the board adapter’s ranking and a saved cursor's order.
            return (link != root,)
        if multi_tenant:
            return (link != root, bool(tenant(link)), priority(link, day))
        if root in (TEMASEK, PWC_BOARD):
            return (link != root, "/job/" not in link, job_priority(link))
        return (link != root, priority(link, day))

    queue = deque(sorted(frontier, key=order))
    known = set(queue) | set(visited)
    seen = set()
    deferred = []
    if source.get("retry_at") and source["retry_at"] > datetime.now(timezone.utc):
        report.retry_at = source["retry_at"]
        report.errors.append(str(Deferred(report.retry_at)))
        if not multi_tenant:
            report.remaining = list(queue)
            report.visited = visited
            return report
        # Previously deferred Workday details wait. Other hosts can still run.
        deferred = [u for u in queue if tenant(u)]
        queue = deque(u for u in queue if not tenant(u))
        if not deferred:
            report.retry_at = None
    start = time.monotonic()
    attempts = 0
    calendar_post = False
    calendar_pages = []
    board_pages = []

    def consider(item):
        verdict = evaluate(item, source["purpose"], day)
        if verdict is not None:
            report.eligible.append((item, verdict))
        if verdict:
            report.found.append(item)
        return verdict

    while queue and attempts < pages and time.monotonic() - start < seconds:
        if stop is not None and stop.is_set():
            break
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        attempts += 1
        try:
            if root == CFG and is_feed(url) and calendar_post:
                link, raw, mime = web.read_calendar()
            else:
                link, raw, mime = web.read(board_endpoint(url))
            if root == CFG and url == CFG and canonical(link) == CFG:
                calendar_post = calendar_uses_post(raw)
                report.evidence.append(
                    "CFG calendar listing via " + ("POST" if calendar_post else "GET")
                )
            page = extract(
                link,
                raw,
                mime,
                source["publisher"],
                source["purpose"],
                url == root,
                day=day,
                city_child=root in CITY_CALENDARS and url != root,
            )
            if restricted:
                page.links = [u for u in page.links if allowed(canonical(u))]
                page.priority_links = [
                    u for u in page.priority_links if allowed(canonical(u))
                ]
            report.pages += 1
            report.records += len(page.items)
            report.checks.extend(page.checks)
            if root == GIC_EVENTS and not (page.items or page.quiet or page.links):
                report.errors.append(
                    f"{urlsplit(url).path} {page.evidence or 'unparsed registration'}"
                )
            if page.evidence:
                report.evidence.append(page.evidence)
            elif not (page.items or page.links or page.quiet) and (
                root in (ARIA, QC_STUDENTS)
                or urlsplit(root).hostname
                in (
                    "www.a-star.edu.sg",
                    "www.dsta.gov.sg",
                    "ids.nus.edu.sg",
                    "careers.shopee.sg",
                    "www.mycareersfuture.gov.sg",
                    "careers.microsoft.com",
                    "www.sea.com",
                )
            ):
                report.evidence.append(
                    f"{urlsplit(link).hostname}: no actionable content ({len(raw)} characters)"
                )
            for item in page.items:
                if has(
                    r"discover citadel|discover singapore|asia possibilities|explore hrt|launchpad|discover gic|fintech foundations|future leaders|goldman sachs",
                    item.title,
                ):
                    report.evidence.append(
                        f"{item.company} {item.title} {item.date or item.deadline} {item.source}"
                    )
            report.quiet += int(page.quiet)
            if (
                page.items
                or (
                    page.indexed
                    and not tenant(root)
                    and root not in (CFG, TEMASEK)
                    # A page of navigation or off-site links alone gives a
                    # registered source no usable route to a listing.
                    and (not restricted or page.links)
                )
                or (page.candidates and source["purpose"] == "directory")
            ):
                report.readable += 1
            report.candidates.extend(page.candidates)
            if root in CITY_CALENDARS:
                calendar_pages.append(page)
            elif root in (INTERNSG, WELLFOUND):
                board_pages.append((url, page))
            for item in page.items if root not in REFRESH else ():
                verdict = consider(item)
                if root in (TEMASEK, PWC_BOARD, PWC_NOTIFY) and item.company in (
                    "Temasek",
                    "PwC",
                ):
                    label = (
                        "match"
                        if verdict
                        else "outside profile"
                        if verdict is None
                        else "other topic"
                    )
                    # Report only public board paths. Do not log query strings.
                    target = urlsplit(item.url)
                    if target.hostname in (
                        "pwc.wd3.myworkdayjobs.com",
                        "jobs.temasek.com.sg",
                    ):
                        report.evidence.append(
                            f"{item.company} {item.req} {label} https://{target.hostname}{target.path}"
                        )
            # A legacy organiser page can still contain a real listing. Its
            # general navigation must not refill the campus calendar queue.
            calendar_page = (
                root == CFG and urlsplit(url).path.rstrip("/") == "/cfg/events"
            )
            if (
                url == root
                or calendar_script(url)
                or is_feed(url)
                or (page.indexed and (root != CFG or calendar_page))
            ):
                additions = []
                for child in page.links:
                    child = canonical(child)
                    if child and child not in known and listing_link(root, child):
                        known.add(child)
                        additions.append(child)
                if root == CFG and is_feed(url):
                    # Always recheck a small number of priority sessions. Reserve
                    # room for unseen releases and one interrupted detail page.
                    fresh = [u for u in page.links if u in additions]
                    repeats = [u for u in page.priority_links if u not in additions]
                    slots = max(0, pages - attempts - 1) if queue else pages - attempts
                    urgent = [u for u in page.priority_links if u in fresh]
                    lead = list(
                        dict.fromkeys(urgent + repeats[: max(0, slots // 2)] + fresh)
                    )[:slots]
                    queue = deque(dict.fromkeys(lead + list(queue) + fresh))
                elif url in (CFG, GIC_EVENTS, QC_STUDENTS):
                    if root == CFG:
                        # A dynamic index must be rechecked on every calendar pass.
                        refresh_assets = [
                            canonical(u) for u in page.links if calendar_script(u)
                        ]
                        queue = deque(dict.fromkeys(refresh_assets + list(queue)))
                    # Recheck priority cards even if already visited this cycle.
                    # Keep a slot for older pending pages.
                    refresh = [
                        canonical(link)
                        for link in page.priority_links
                        if listing_link(root, canonical(link))
                    ]
                    if queue and pages > 2:
                        refresh = refresh[: pages - 2]
                    if pages > 2 or not queue:
                        queue = deque(dict.fromkeys(refresh + list(queue)))
                    # Reprioritise saved links too. Do not repeat already
                    # checked cards while working through the same cycle.
                    waiting = set(queue) | set(additions)
                    ordered = list(
                        dict.fromkeys(
                            canonical(link)
                            for link in page.links
                            if canonical(link) in waiting
                        )
                    )
                    if queue and pages > 2:
                        ordered = ordered[: pages - 2]
                    queue = deque(dict.fromkeys(ordered + list(queue) + additions))
                elif multi_tenant:
                    # Keep current non-Workday roles fresh during a long cooldown.
                    refresh = [
                        canonical(u)
                        for u in page.links
                        if not tenant(u) and listing_link(root, canonical(u))
                    ]
                    queue = deque(
                        sorted(
                            dict.fromkeys(list(queue) + additions + refresh), key=order
                        )
                    )
                elif (
                    root
                    in (TEMASEK, PWC_BOARD, PWC_NOTIFY, TRACKER_SG, PAYMENTS_TRACKER)
                    or root in FINANCE_NOTIFY
                ):
                    # Keep the adapter's location, intake and topic ranking. Never
                    # restart a completed search page ahead of the saved cursor.
                    if root == TEMASEK:
                        queue = deque(sorted(list(queue) + additions, key=order))
                    else:
                        queue.extend(additions)
                elif root == INTERNSG and url != root and page.priority_links:
                    # During a targeted search, let a strong second-page lead
                    # precede the unrelated first-page tail. Keep one slot for
                    # a previously saved queue and never re-read a seen URL.
                    ranked = set(page.priority_links)
                    slots = max(0, pages - attempts - int(bool(source.get("frontier"))))
                    lead = [u for u in additions if u in ranked][:slots]
                    queue.extendleft(reversed(lead))
                    queue.extend(u for u in additions if u not in lead)
                elif url == root and root in REFRESH:
                    # Prefer newly announced roles and events. Always reserve
                    # a detail slot to progress through a saved queue as well.
                    slots = max(0, pages - attempts - int(bool(queue)))
                    if (
                        root == INTERNSG
                        and slots >= 3
                        and len(additions) > slots
                        and internsg_page(additions[-1]) == 2
                        and len(page.priority_links) <= slots - 2
                        and (
                            configured().topics
                            or configured().field_of_study
                            or configured().preferred_employers
                        )
                    ):
                        # Only advance a published, immediately following page.
                        # Sample the first page too: relevant roles can have
                        # generic titles and reveal their topic only on detail.
                        split = max(1, slots // 3, len(page.priority_links))
                        additions.insert(split, additions.pop())
                    queue.extendleft(reversed(additions[:slots]))
                    queue.extend(additions[slots:])
                elif url == root:
                    queue.extendleft(
                        reversed(sorted(additions, key=lambda u: priority(u, day)))
                    )
                else:
                    queue.extend(additions)
        except Deferred as exc:
            # Persist the exact interrupted page, even after a readable index.
            seen.remove(url)
            if multi_tenant and tenant(url):
                # An aggregator spans independent boards. Keep the exact jobs
                # for this tenant and finish other employers before the cutoff.
                deferred.append(url)
                deferred.extend(u for u in queue if tenant(u) == tenant(url))
                queue = deque(u for u in queue if tenant(u) != tenant(url))
                report.retry_at = max(exc.until, report.retry_at or exc.until)
                report.errors.append(tenant(url) + " " + str(exc))
                continue
            queue.appendleft(url)
            report.retry_at = exc.until
            report.errors.append(str(exc))
            break
        except Exception as e:
            # Reports contain public source identifiers, never request headers or credentials.
            error = str(e) if isinstance(e, FetchError) else type(e).__name__
            report.errors.append(
                f"{urlsplit(url).path} {error}"
                if root == GIC_EVENTS or is_feed(url)
                else error
            )
    for item in city_events(calendar_pages):
        consider(item)
    for item in board_postings(board_pages):
        consider(item)
    report.remaining = list(queue) + deferred
    if report.remaining:
        report.visited = sorted(set(visited) | seen)
    return report


def collect(
    store, web, day, selected=(), pages=12, *, deadline=None, persist=False, review=None
):
    sources = store.all(
        "SELECT * FROM sources WHERE cadence <> 'retired' ORDER BY checked_at NULLS FIRST,url"
    )
    sources = [
        s
        for s in sources
        if not s.get("disabled")
        and reviewed(s["url"])
        and s["purpose"] in configured().source_groups
    ]
    todo = [
        s
        for s in sources
        if (not selected or s["url"] in selected)
        and (
            selected
            or s["cadence"] == "daily"
            or s["frontier"]
            or not s["checked_at"]
            or s["checked_at"].astimezone(ZoneInfo(configured().timezone)).date()
            <= day - timedelta(days=7)
        )
    ]
    for source in sources:
        if source.get("retry_at"):
            root = canonical(source["url"])
            web.restore_cooldown(PUBLISHING_PAGES.get(root, root), source["retry_at"])
    for result in parallel_scan(todo, web, day, pages, deadline):
        s = result.source
        good = bool(result.readable or result.quiet)
        state = (
            (
                "partial"
                if result.errors
                else ("quiet" if not result.readable else "active")
            )
            if good
            else ("blocked" if result.errors else "needs adapter")
        )
        for key, url, state_now, evidence in result.checks:
            previous = store.one(
                "SELECT state FROM programme_checks WHERE programme=%s AND source=%s ORDER BY checked_at DESC LIMIT 1",
                (key, url),
            )
            if state_now == "open" and (not previous or previous["state"] == "closed"):
                result.evidence.insert(
                    0, "reopened" if previous else "first observed open"
                )
            store.db.execute(
                """INSERT INTO programme_checks(programme,source,state,evidence_date)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (programme,source,state) DO UPDATE
                   SET evidence_date=excluded.evidence_date,checked_at=clock_timestamp()""",
                (key, url, state_now, evidence),
            )
        if review is not None:
            review.extend(result.eligible)
        for item in result.found:
            store.save(item, day)
        # A careers index can repeat hundreds of links. Preserve the first label
        # and send one statement across the runner-to-database connection.
        labels = {}
        proposals = {}
        for url, name in result.candidates:
            if not isinstance(url, str):
                continue
            if reviewed(url):
                labels.setdefault(canonical(url), name[:300])
            elif (
                len(proposals) < 20
                and public_index(url)
                and not listing_page(s["url"], url)
            ):
                proposals.setdefault(canonical(url), name.replace(chr(0), "")[:200])
        suggest(store, s["url"], proposals)
        if labels:
            store.db.execute(
                """INSERT INTO candidates(url, parent, label)
                   SELECT page_url, %s, label FROM unnest(%s::text[], %s::text[]) AS pages(page_url, label)
                   ON CONFLICT DO NOTHING""",
                (s["url"], list(labels), list(labels.values())),
            )
        detail = f"{result.pages} pages, {len(result.found)} matches, {len(result.remaining)} queued"
        detail += f", {result.records} records"
        if result.checks:
            detail += f", {sum(check[2] == 'closed' for check in result.checks)} closed editions"
        if result.evidence:
            limit = 6
            if canonical(PUBLISHING_PAGES.get(canonical(s["url"]), s["url"])) in (
                TEMASEK,
                PWC_BOARD,
                PWC_NOTIFY,
            ):
                limit = 16
                result.evidence.sort(
                    key=lambda text: (
                        "search offset" not in text and "links" not in text,
                        " match " not in text,
                    )
                )
            detail += "; " + "; ".join(dict.fromkeys(result.evidence[:limit]))
        route = PUBLISHING_PAGES.get(canonical(s["url"]))
        if route:
            detail += f" via {route}"
        if result.errors:
            detail += "; " + ", ".join(sorted(set(result.errors)))
        store.db.execute(
            """UPDATE sources SET checked_at=now(),success_at=CASE WHEN %s THEN now() ELSE success_at END,
          retry_at=%s,status=%s,detail=%s,frontier=%s,visited=%s,hits=hits+%s,cadence=CASE WHEN discovered_from IS NOT NULL AND %s>0
          THEN 'daily' ELSE cadence END WHERE url=%s""",
            (
                good and not result.retry_at,
                result.retry_at,
                state,
                detail,
                Jsonb(result.remaining),
                Jsonb(result.visited),
                len(result.found),
                len(result.found),
                s["url"],
            ),
        )
        if persist:
            # The matches, candidate links and frontier become visible together.
            store.db.commit()
        yield s["publisher"], state, detail


def parallel_scan(todo, web, day, pages, deadline=None):
    """Only the caller writes to Postgres. A late website cannot block delivery."""
    pending = Queue()
    ready = Queue()
    stop = Event()
    for source in todo:
        pending.put(source)

    def worker():
        while not stop.is_set() and (deadline is None or time.monotonic() < deadline):
            try:
                source = pending.get_nowait()
            except Empty:
                return
            try:
                ready.put(scan(source, web, day, pages, stop=stop))
            except Exception as exc:
                ready.put(exc)

    try:
        for _ in range(min(8, len(todo))):
            Thread(target=worker, daemon=True).start()
        for _ in todo:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                break
            try:
                result = ready.get(timeout=remaining)
            except Empty:
                break
            if isinstance(result, Exception):
                raise result
            yield result
    finally:
        # In-flight reads only own local data. Their previous checkpoint is
        # still valid, including the URL of any page they did not finish.
        stop.set()


def validate(candidate, web):
    """Verify a reviewed index without following an employer or organiser home page."""
    metadata = reviewed(candidate["url"])
    if not metadata:
        return None
    url = canonical(candidate["url"])
    name, purpose = metadata
    root, raw, mime = web.read(url)
    if canonical(root) != url:
        return None
    parsed = extract(root, raw, mime, name, purpose, True)
    if not parsed.indexed:
        return None
    if not parsed.items:
        example = next(
            (
                u
                for u in parsed.links
                if listing_page(url, u)
                and has(r"/(?:jobs?|events?|e|opp)/[^/]+", urlsplit(u).path)
            ),
            None,
        )
        if not example:
            return None
        child, body, mime = web.read(example)
        if (
            not listing_page(url, child)
            or not extract(child, body, mime, name, purpose).items
        ):
            return None
    return url, name, purpose


def route_key(url):
    """Separate tenants on shared platforms and student events from job boards."""
    p = urlsplit(canonical(url))
    host = re.sub(r"^(?:www|careers?|jobs?)\.", "", p.hostname or "")
    path = p.path.strip("/").lower()
    tenant = path.split("/")[0]
    if host in (
        "job-boards.greenhouse.io",
        "boards.greenhouse.io",
        "job-boards.eu.greenhouse.io",
    ):
        host = "greenhouse.io/" + tenant
    elif host == "boards-api.greenhouse.io" and path.startswith("v1/boards/"):
        host = "greenhouse.io/" + path.split("/")[2]
    elif host in (
        "lever.co",
        "ashbyhq.com",
        "apply.workable.com",
        "lu.ma",
        "luma.com",
        "smartrecruiters.com",
    ):
        host = ("luma.com" if host == "lu.ma" else host) + "/" + tenant
    elif host.endswith(".myworkdayjobs.com"):
        host += "/" + re.sub(r"^[a-z]{2}-[a-z]{2}/", "", path).split("/")[0]
    channel = (
        "events"
        if has(
            r"events?|insights?|programs?|programmes?|calendars?|discovery|launchpad|/vacancy/2",
            path,
        )
        or host.startswith("luma.com/")
        else "jobs"
    )
    return host, channel


def discovery_candidates(rows, existing, limit):
    """Give each new publisher one turn before considering another channel."""
    if limit <= 0:
        return []
    known = {route_key(url) for url in existing}
    publishers = {host for host, _ in known}
    first, extra = [], []
    for row in rows:
        if not reviewed(row["url"]) or (
            "parent" in row and not reviewed(row["parent"])
        ):
            continue
        host, channel = key = route_key(row["url"])
        if not host or key in known:
            continue
        known.add(key)
        if host in publishers:
            extra.append(row)
        else:
            first.append(row)
            publishers.add(host)
        if len(first) >= limit:
            break
    return (first + extra)[:limit]


def discover(store, web, day):
    week = day - timedelta(days=day.weekday())
    store.db.execute(
        "INSERT INTO discovery_runs(week) VALUES(%s) ON CONFLICT DO NOTHING", (week,)
    )
    budget = (
        10
        - store.one("SELECT attempts FROM discovery_runs WHERE week=%s", (week,))[
            "attempts"
        ]
    )
    if not budget:
        return
    existing = [
        s["url"] for s in store.all("SELECT url FROM sources") if reviewed(s["url"])
    ]
    known = {route_key(url) for url in existing}
    rows = store.all(
        """SELECT c.url,c.parent,c.label FROM candidates c JOIN sources s ON s.url=c.parent
        WHERE s.cadence != 'retired' AND NOT s.disabled AND
          (c.checked_at IS NULL OR (c.result LIKE 'Failed %%' OR c.result='checking')
           AND c.checked_at < now() - interval '7 days')
        ORDER BY (s.purpose IN ('directory','portal') OR c.label ~* 'calendar|job board|portfolio') DESC,
        (c.label ~* 'careers?|events?|opportunities|company website') DESC, c.created_at,c.url"""
    )
    groups = configured().source_groups
    candidates = discovery_candidates(
        [
            r
            for r in rows
            if all(
                reviewed(u) and reviewed(u)[1] in groups
                for u in (r["parent"], r["url"])
            )
        ],
        existing,
        budget,
    )
    for c in candidates:
        store.db.execute(
            "UPDATE discovery_runs SET attempts=attempts+1 WHERE week=%s", (week,)
        )
        store.db.execute(
            "UPDATE candidates SET checked_at=now(), result='checking' WHERE url=%s",
            (c["url"],),
        )
        store.db.commit()
        try:
            result = validate(c, web)
            status = "No recurring listings identified"
            if result and (
                canonical(result[0]) != canonical(c["url"])
                or reviewed(result[0]) != result[1:]
            ):
                status = "Outside general source policy"
            elif result and route_key(result[0]) in known:
                status = "Existing publisher and route"
            elif result:
                url, name, purpose = result
                known.add(route_key(url))
                store.db.execute(
                    """INSERT INTO sources(url,publisher,purpose,cadence,discovered_from)
                  VALUES(%s,%s,%s,'weekly',%s) ON CONFLICT DO NOTHING""",
                    (url, name, purpose, c["parent"]),
                )
                status = "Validated " + url
        except Exception as e:
            status = "Failed " + type(e).__name__
        store.db.execute(
            "UPDATE candidates SET result=%s WHERE url=%s", (status, c["url"])
        )
        store.db.commit()
        yield c["url"], status
