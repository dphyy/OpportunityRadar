"""Extract detail pages, board records and persistent source candidates."""

import html
import json
import re
from .page import Page
from .singapore_indexes import (
    CITY_CALENDARS,
    WELLFOUND,
    board_links,
    calendar_links,
    city_detail as city_event_url,
    event_day,
    event_text,
    internsg_detail,
    internsg_page,
    local_event,
)
from .insights import (
    underclassmen,
    hsbc,
    association,
    cfa,
    leaders_expiry,
    payments_index,
    payment_role,
)
from .campus_calendar import (
    published_assets,
    calendar_data,
    calendar_script,
    cfg_feed,
    is_feed,
)
from .routes import CFA, IDS, LEADERS_ARCHIVE, PAYMENTS_TRACKER, listing_link
from .routes import EARLY, HRT_JOB, HSBC, BOFA
from .campus_jobs import (
    job_priority,
    temasek_job,
    temasek_search,
    notify_index,
    pwc_job,
)
from .routes import (
    TRACKER_SG,
    PWC_NOTIFY,
    FINANCE_NOTIFY,
    GOV_JOBS,
    UBS_EVENTS,
    QC_FEED,
)
from .finance import (
    tracker_index,
    finance_index,
    finance_detail,
    government,
    offcycle,
    offcycle_detail,
    ubs_events,
)
from .publishers import (
    QUANT_LIST,
    apple,
    bank_calendar,
    hacker_events,
    sc_job,
    employer_event,
    explore_hrt,
    festival,
    quant_list,
)
from urllib.parse import urljoin, urlsplit, parse_qs

from bs4 import BeautifulSoup
from defusedxml import ElementTree
from .programmes import (
    campus_rows,
    PRIORITY,
    award_page,
    govtech,
    notice,
    organiser,
    closing_date,
    session,
)
from .profile import local_day
from .syndicated import DIRECTORIES, directory, kaggle
from .source_policy import reviewed
from .routes import ML_CONTESTS, PWC_BOARD, HACKROLL, JPM_EVENTS, STRIPE_BOARD
from .model import (
    SG,
    REMOTE,
    DATE,
    EVENT,
    INTERN,
    internship_posting,
    MONTH,
    Listing,
    canonical,
    has,
    iso,
)

BOARD = r"career|job.board|/jobs(?:[/?#]|$)|/events?(?:[/?#]|$)|/programs?(?:[/?#]|$)|calendars?|portfolio|/companies(?:/|$)|opportunities|early.career|students.graduates"
DETAIL = r"/jobs?/[^/?]+|/events?/(?:details/)?[^/?]+|/internships?/[^/?]+|discover.citadel|/programs.and.events/[^/]+|/hackathon/[^/]+"
AGG = {"calendar", "portal", "directory", "campus"}


def plain(value):
    return " ".join(
        BeautifulSoup(html.unescape(str(value or "")), "html.parser").stripped_strings
    )


def objects(data):
    if isinstance(data, list):
        for child in data:
            yield from objects(child)
    elif isinstance(data, dict):
        yield data
        for child in data.values():
            if isinstance(child, (dict, list)):
                yield from objects(child)


def label(value):
    if isinstance(value, list):
        return ", ".join(dict.fromkeys(filter(None, map(label, value))))
    if isinstance(value, dict):
        return str(value.get("name") or value.get("value") or "")
    return str(value or "")


def experience_text(value):
    """Preserve a structured minimum as well as free-text requirements."""
    if isinstance(value, list):
        return " ".join(filter(None, map(experience_text, value)))
    if isinstance(value, dict):
        months = str(value.get("monthsOfExperience", "")).strip()
        if re.fullmatch(r"[0-9]{1,3}", months) and int(months):
            unit = "month" if int(months) == 1 else "months"
            return f"Requires a minimum of {int(months)} {unit} of work experience."
    return plain(label(value))


def location(obj):
    values = []
    for key in ("jobLocation", "location", "applicantLocationRequirements"):
        locs = obj.get(key, [])
        for loc in locs if isinstance(locs, list) else [locs]:
            values.append(label(loc))
            if isinstance(loc, dict):
                addr = loc.get("address", {})
                if isinstance(addr, dict):
                    country = addr.get("addressCountry")
                    if isinstance(country, dict) and not label(country):
                        values.append(label(country.get("identifier")))
                    if not any(
                        addr.get(k)
                        for k in ("addressCountry", "addressLocality", "addressRegion")
                    ):
                        values.append(label(addr.get("streetAddress")))
                    values.extend(
                        label(addr.get(k))
                        for k in ("addressLocality", "addressRegion", "addressCountry")
                    )
                else:
                    values.append(label(addr))
    values.append(str(obj.get("jobLocationType", "")).replace("TELECOMMUTE", "remote"))
    if "Online" in str(obj.get("eventAttendanceMode", "")):
        values.append("virtual")
    return " ".join(filter(None, values))


def event_description(soup):
    """Read only the current event's description, never the calendar's page copy."""
    for selector in (
        '[data-testid="event-description"]',
        "#event-description",
        "main .event-description",
        'main [itemprop="description"]',
        "#event-details",
        'meta[property="og:description"]',
        'meta[name="description"]',
    ):
        tag = soup.select_one(selector)
        if tag:
            text = tag.get("content") or tag.get_text(" ", strip=True)
            if text.strip():
                return " ".join(text.split())[:12000]
    return ""


def event_value(value):
    """Text and language-tagged strings in a public Event record."""
    if isinstance(value, list):
        return " ".join(event_value(part) for part in value)
    if isinstance(value, dict):
        value = value.get("@value") or value.get("text") or label(value)
    return plain(value)


def board_kind(title, employment):
    """A company board normally mixes internships with regular openings."""
    return "internship" if internship_posting(title, employment or "") else "job"


def posting_kind(obj):
    placement = internship_posting(
        label(obj.get("title") or obj.get("name")),
        label(obj.get("employmentType")),
        plain(label(obj.get("description"))),
    )
    return "internship" if placement else "job"


def board_endpoint(url):
    p = urlsplit(url)
    path = p.path.strip("/").split("/")
    if len(path) == 1 and p.hostname in (
        "job-boards.greenhouse.io",
        "boards.greenhouse.io",
        "job-boards.anz.greenhouse.io",
    ):
        return (
            "https://boards-api.greenhouse.io/v1/boards/"
            + path[0]
            + "/jobs?content=true"
        )
    if (
        len(path) == 1
        and p.hostname == "apply.workable.com"
        and re.fullmatch(r"[a-zA-Z0-9-]+", path[0])
        and path[0] != "j"
    ):
        return (
            "https://apply.workable.com/api/v1/widget/accounts/"
            + path[0]
            + "?details=true"
        )
    if len(path) == 1 and p.hostname == "jobs.lever.co":
        return (
            "https://api.lever.co/v0/postings/"
            + path[0]
            + "?mode=json&limit=100&skip=0"
        )
    return url


def tal_page(url, soup, publisher):
    out = Page()
    if "/jobboard/vacancy/" in urlsplit(url).path:
        rows = soup.select("tr[data-oppid] a.subject[href]")
        if urlsplit(url).hostname == BOFA and rows:
            rows = [
                a
                for a in rows
                if has(
                    r"singapore|asia.pacific|apac|virtual|global insight",
                    a.find_parent("tr").get_text(" ", strip=True),
                )
            ]
            if not rows and not soup.select_one('a[rel~="next"][href]'):
                return Page(
                    quiet=True, evidence="No regional or virtual campus events on board"
                )
        # Regional editions and insight events get the first pages of the scan.
        rows.sort(
            key=lambda a: (
                not has(r"singapore|apac|asia.pacific", a.get_text(" ", strip=True)),
                not has(EVENT, a.get_text(" ", strip=True)),
            )
        )
        out.links = list(dict.fromkeys(urljoin(url, a["href"]) for a in rows))
        for a in soup.select('a[rel~="next"][href]'):
            out.links.append(urljoin(url, a["href"]))
        out.indexed = bool(rows)
        out.quiet = not rows and has(
            r"no active (?:events|vacancies|opportunities)",
            soup.get_text(" ", strip=True),
        )
        return out
    title = soup.select_one("h1.section")
    action = soup.select_one(
        'input[type="submit"][value="Register" i], input[type="submit"][value="Apply" i]'
    )
    if not title or not action or action.has_attr("disabled"):
        return out
    fields = {}
    for group in soup.select(".form-group"):
        key, value = (
            group.select_one(".eform_field_label"),
            group.select_one(".form_value"),
        )
        if key and value:
            fields[key.get_text(" ", strip=True).lower()] = value.get_text(
                " ", strip=True
            )
    name = title.get_text(" ", strip=True)
    if has(r"interest list|recruiting news|talent community", name):
        return out
    event = action["value"].lower() == "register" or has(EVENT, name)
    if not fields or has(r"pre.university|school leaver", fields.get("audience", "")):
        return out
    description = " ".join(fields.values())
    venue = " ".join(
        filter(
            None,
            [
                fields.get(k)
                for k in (
                    "event - location",
                    "city",
                    "location",
                    "region",
                    "event format",
                )
            ],
        )
    )
    if not venue and not event:
        # TAL biographies list the firm's global offices. Prefer the location
        # in the job heading when the board omits the structured city.
        suffix = re.search(r"(?: - | \()([A-Za-z ,]+)\)?$", name)
        venue = suffix[1] if suffix else name
    timing = fields.get("event location / virtual details", "")
    date_text = re.search(r"\bdate\s*:\s*(" + DATE + ")", timing, re.I)
    event_date = (
        iso(fields.get("event date") or fields.get("start date", "")) if event else ""
    )
    deadline = re.search(
        r"(?:deadline|window closes|apply by|registration closes)\s*(?:on)?\s*[:\-]?\s*(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\s+)?("
        + DATE
        + ")",
        description,
        re.I,
    )
    out.items.append(
        Listing(
            name,
            publisher,
            url,
            url,
            description + " " + action["value"] + " now",
            venue,
            "event" if event else "internship",
            iso(date_text[1]) if date_text else event_date,
            iso(deadline[1]) if deadline else "",
            official=True,
        )
    )
    return out


def quant_calendar(url, soup):
    out = Page()
    if urlsplit(url).path.rstrip("/") == "/challenges/students":
        cards = soup.select('main a[href*="-qc-"]')
        # Closed editions and unknown availability do not consume the daily page budget.
        cards.sort(
            key=lambda a: (
                not has(
                    r"singapore|discover citadel|insight|APAC",
                    a.get_text(" ", strip=True),
                )
            )
        )
        out.links = list(
            dict.fromkeys(
                urljoin(url, a["href"])
                for a in cards
                if has(r"accepting entries", a.get_text(" ", strip=True))
            )
        )
        out.priority_links = [
            urljoin(url, a["href"])
            for a in cards
            if has(r"singapore|discover citadel|APAC", a.get_text(" ", strip=True))
            and urljoin(url, a["href"]) in out.links
        ]
        out.evidence = f"Quant Challenges: {len(cards)} student cards, {len(out.links)} accepting entries"
        return out
    fields = {
        dt.get_text(strip=True): dd.get_text(" ", strip=True)
        for dt in soup.select("main dt")
        if (dd := dt.find_next_sibling("dd"))
    }
    name = soup.select_one("main h1")
    official = next(
        (
            a["href"]
            for a in soup.select("main a[href]")
            if "official source" in a.get_text(" ", strip=True).lower()
        ),
        "",
    )
    if (
        not name
        or not canonical(official)
        or fields.get("Entry availability", "").lower() != "accepting entries"
    ):
        return out
    eligibility = soup.select_one(".eligibility-card")
    description = " ".join(
        (
            eligibility.get_text(" ", strip=True) if eligibility else "",
            fields.get("Reward", ""),
            fields.get("Track & format", ""),
        )
    )
    deadlines = fields.get("Registration deadline", "").split("·")
    # Multi-region deadlines may differ by months. Never borrow another cohort's date.
    cutoff = (
        deadlines[0]
        if len(deadlines) == 1
        else next((d for d in deadlines if has(r"\bSG\b|Singapore|APAC", d)), "")
    )
    deadline = iso(cutoff)
    if not deadline:
        return out
    if canonical(
        official
    ) == "https://www.citadel.com/careers/programs-and-events/discover-citadel" and has(
        r"Singapore", description
    ):
        official = official.rstrip("/") + "/singapore/"
    out.items.append(
        Listing(
            name.get_text(" ", strip=True),
            fields.get("Organizer", ""),
            official,
            url,
            description,
            fields.get("Participation", "") + " " + description,
            "event",
            deadline=deadline,
        )
    )
    return out


def seasonal_page(url, soup, publisher):
    """Host-specific edition and registration signals for single-event sites."""
    host = urlsplit(url).hostname
    area = soup.select_one("main")
    if area is None or not soup.title:
        return Page()
    page_text = area.get_text(" ", strip=True)
    title = soup.title.get_text(" ", strip=True)
    if host == "prosperity.imc.com":
        edition = re.search(r"IMC Prosperity\s+\d+", title, re.I)
        if not edition:
            return Page()
        name = edition[0] + " trading challenge"
        unavailable = re.search(
            re.escape(edition[0].removeprefix("IMC "))
            + r"\s+(?:has )?(?:finished|ended)",
            page_text,
            re.I,
        )
        place = (
            "Virtual worldwide"
            if has(r"around the world|worldwide", page_text)
            and has(r"virtual|online", page_text)
            else ""
        )
    elif host == "hackomania.geekshacking.com":
        if not has(r"hackomania\s+20\d{2}", title):
            return Page()
        name = title + " hackathon"
        unavailable = has(r"registration (?:isn.t|is not) open yet", page_text)
        place = "Singapore"
    else:
        heading = area.find("h1")
        if not heading or not has(r"SWITCH", heading.get_text(" ", strip=True)):
            return Page()
        name = heading.get_text(" ", strip=True)
        place = "Singapore"
        unavailable = has(r"stay tuned for the next edition", page_text)
    action = next(
        (
            a
            for a in area.select("a[href]")
            if not a["href"].startswith(("#", "javascript:", "mailto:"))
            and a.get("aria-disabled") != "true"
            and has(
                r"^(?:register (?:now|here)|sign up now|buy tickets|get (?:your )?(?:tickets|pass)|start registration)\b",
                a.get_text(" ", strip=True),
            )
        ),
        None,
    )
    if unavailable:
        return Page(quiet=True)
    if action is None:
        return Page()
    cutoff = re.search(
        r"(?:deadline|registration closes|register by)\s*[:\-]?\s*(" + DATE + ")",
        page_text,
        re.I,
    )
    start = re.search(
        r"(?:event date|main event|starts?)\s*[:\-]?\s*(" + DATE + ")", page_text, re.I
    )
    entry = Listing(
        name,
        publisher,
        urljoin(url, action["href"]),
        url,
        page_text,
        place,
        "event",
        iso(start[1]) if start else "",
        iso(cutoff[1]) if cutoff else "",
        official=True,
    )
    return Page(items=[entry])


def extract(
    url, raw, mime, publisher, purpose, is_root=False, *, day=None, city_child=False
):
    day = day or local_day()
    if is_feed(url):
        return cfg_feed(raw, day)
    if calendar_script(url):
        return calendar_data(url, raw, day)
    if url == PAYMENTS_TRACKER:
        return payments_index(raw, day)
    if url == EARLY:
        return underclassmen(raw)
    if url == TRACKER_SG:
        return tracker_index(raw, day)
    if url in DIRECTORIES:
        return directory(url, raw, day)
    out = Page()
    host = urlsplit(url).hostname
    official = purpose not in AGG
    path = urlsplit(url).path.rstrip("/")
    if url == JPM_EVENTS:
        return bank_calendar(raw, publisher, url, plain)
    if url == STRIPE_BOARD:
        # Full board with descriptions exceeds the response budget.
        rows = json.loads(raw)["jobs"]
        if not isinstance(rows, list):
            raise ValueError("Missing board")
        for row in rows:
            loc = label(row.get("location"))
            if (
                (not loc or has(SG + "|" + REMOTE + "|APAC", loc))
                and has(INTERN + "|" + EVENT, row["title"])
                and str(row["id"]).isdigit()
            ):
                slug = re.sub("[^a-z0-9]+", "-", row["title"].lower()).strip("-")
                if slug:
                    out.links.append(
                        f"https://stripe.com/careers/listing/{slug}/{row['id']}"
                    )
        out.indexed = bool(rows)
        out.quiet = not rows
        return out
    if url == QUANT_LIST:
        return quant_list(raw)
    if host == "apply.workable.com" and urlsplit(url).path.startswith(
        "/api/v1/widget/accounts/"
    ):
        data = json.loads(raw)
        rows = data["jobs"]
        if not isinstance(rows, list):
            raise ValueError("Expected Workable jobs array")
        out.indexed = True
        for row in rows:
            cities = ", ".join(
                " ".join(filter(None, (loc.get("city"), loc.get("country"))))
                for loc in row.get("locations", [])
            )
            link = row.get("url", "")
            if canonical(link):
                out.items.append(
                    Listing(
                        row["title"],
                        publisher,
                        link,
                        link,
                        plain(row.get("description")),
                        cities or row.get("country", ""),
                        board_kind(row["title"], row.get("employment_type")),
                        req=row.get("shortcode", ""),
                        employment=row.get("employment_type") or "",
                        official=True,
                    )
                )
        return out
    if host in ("boards-api.greenhouse.io", "api.lever.co"):
        data = json.loads(raw)
        if url.startswith(HRT_JOB):
            # The community tracker is a discovery lead only. Validate both the
            # official record identity and the Singapore session on Greenhouse.
            if str(data.get("id")) != url[len(HRT_JOB) :] or not has(
                r"^Explore HRT\b", data.get("title", "")
            ):
                return Page(evidence="HRT detail did not confirm programme")
            publisher = "Hudson River Trading"
            path = "/v1/boards/wehrtyou/jobs"
            rows = [data]
        else:
            rows = data["jobs"] if isinstance(data, dict) else data
        out.indexed = not url.startswith(HRT_JOB)
        out.quiet = isinstance(rows, list) and not rows
        for row in rows:
            link = row.get("absolute_url") or row.get("hostedUrl")
            if not link:
                continue
            cat = row.get("categories", {})
            item = Listing(
                row.get("title") or row.get("text", ""),
                publisher,
                link,
                link,
                plain(row.get("content") or row.get("descriptionPlain", "")),
                " ".join([label(row.get("location")), cat.get("location", "")]),
                board_kind(
                    row.get("title") or row.get("text", ""), cat.get("commitment")
                ),
                deadline=iso(row.get("application_deadline") or ""),
                req=str(row.get("requisition_id") or row.get("id", "")),
                employment=cat.get("commitment", ""),
                official=True,
            )
            if (
                host == "boards-api.greenhouse.io"
                and path
                in (
                    "/v1/boards/towerresearchcapital/jobs",
                    "/v1/boards/squarepointcapital/jobs",
                )
                and str(row.get("id", "")).isdecimal()
            ):
                # Some corporate redirects discard gh_jid. Keep the original
                # as an alias, and link to the employer's exact public form.
                board = path.split("/")[3]
                item.url = f"https://job-boards.greenhouse.io/embed/job_app?for={board}&token={row['id']}"
            if path == "/v1/boards/point72/jobs" and has(
                r"academy coffee chats?|future of finance accelerator|academy insight day",
                item.title,
            ):
                # A class year is neither an application deadline nor an event date.
                item.kind = "event"
                item.date = session(item.title, item.description)
                item.deadline = closing_date(item.description) or item.deadline
                if not (item.deadline or item.date):
                    out.evidence = "Point72 student programme without a dated opening"
                    continue
            if path == "/v1/boards/wehrtyou/jobs" and has(
                r"^Explore HRT\b", item.title
            ):
                item = explore_hrt(item, iso(row.get("first_published")))
                if item is None:
                    continue
            out.items.append(item)
        if host == "api.lever.co" and len(rows) == 100:
            skip = int(parse_qs(urlsplit(url).query).get("skip", ["0"])[0])
            out.links.append(re.sub(r"skip=\d+", "skip=" + str(skip + 100), url))
        return out
    if "xml" in mime or raw.lstrip().startswith(
        ("<?xml", "<rss", "<feed", "<urlset", "<sitemapindex")
    ):
        root = ElementTree.fromstring(raw)
        if url == QC_FEED:
            for entry in root.findall("{*}entry"):
                link = canonical(entry.findtext("{*}id") or "")
                body = entry.findtext("{*}summary") or ""
                if (
                    link.startswith("https://quantchallenges.com/challenges/")
                    and "-qc-" in link
                    and has(
                        r"singapore|\bsg\b|apac|worldwide|global participation|discover.citadel",
                        link + " " + body,
                    )
                ):
                    out.links.append(link)
            out.evidence = (
                f"Quant Challenges feed: {len(out.links)} regional detail links"
            )
            return out
        if host in ("gic.careers", "jobs.standardchartered.com", "careers.kpmg.com.sg"):
            # Ignore image:loc, alternate-language references and sitemap navigation.
            for entry in root.findall("{*}url"):
                link = entry.findtext("{*}loc") or ""
                if urlsplit(link).hostname != host:
                    continue
                slug = urlsplit(link).path
                if host == "gic.careers" and re.match(r"/events/[^/]+", slug):
                    out.links.append(link)
                elif (
                    host == "careers.kpmg.com.sg"
                    and slug.startswith("/job/")
                    and has(INTERN + "|" + EVENT, slug)
                ):
                    out.links.append(link)
                elif (
                    host == "jobs.standardchartered.com"
                    and "/job/" in slug
                    and has(r"Singapore|[-/]SG[-/]|APAC", slug)
                    and has(INTERN + "|" + EVENT, slug)
                ):
                    out.links.append(link)
            out.links.reverse()
            if host == "gic.careers":
                # Older dated editions stay in the archive. Keep undated routes
                # (the publisher can reuse them) and this year's student events.
                out.links = [
                    link
                    for link in out.links
                    if not any(
                        int(y) < day.year
                        for y in re.findall(r"20\d\d", urlsplit(link).path)
                    )
                ]
                out.links.sort(
                    key=lambda link: not has("codetoimpact|discover-gic", link)
                )
                out.priority_links = [
                    link for link in out.links if has("codetoimpact|discover-gic", link)
                ]
                if not out.links:
                    out.evidence = "No current GIC event links in sitemap"
                return out
            out.indexed = bool(out.links)
            return out
        if url == PWC_BOARD:
            for entry in root.findall("{*}url"):
                link = entry.findtext("{*}loc") or ""
                dest = urlsplit(link)
                if (
                    dest.hostname == host
                    and dest.path.startswith("/Global_Campus_Careers/job/Singapore")
                    and has(INTERN + "|" + EVENT, dest.path)
                ):
                    out.links.append(link)
            out.links.sort(key=job_priority)
            out.evidence = (
                f"PwC campus sitemap, {len(out.links)} Singapore detail links"
            )
            out.indexed = bool(out.links)
            return out
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag in ("link", "loc"):
                link = node.get("href") or node.text or ""
                if link.strip():
                    out.links.append(urljoin(url, link.strip()))
        if (
            host
            and host.endswith(".myworkdayjobs.com")
            and urlsplit(url).path.endswith("/siteMap.xml")
        ):
            out.links = [
                link
                for link in out.links
                if "/job/" in link
                and has(
                    r"singapore|APAC|asia.pacific|virtual|online|global|remote|insight|discover|future.leaders|fintech.foundations",
                    urlsplit(link).path,
                )
            ]
        out.indexed = True
        return out
    soup = BeautifulSoup(raw, "html.parser")
    if url != PAYMENTS_TRACKER and listing_link(PAYMENTS_TRACKER, canonical(url)):
        return payment_role(url, soup, day)
    if canonical(url) == CFA:
        return cfa(url, soup, day)
    if canonical(url) == HSBC or host == "apply.careers.hsbc.com":
        return hsbc(url, soup, day)
    if host == "singaporefintech.org" and (
        path == "/event" or path.startswith("/event/")
    ):
        return association(url, soup, day)
    if host == "www.mas.gov.sg" and has(
        "service is currently unavailable", soup.get_text(" ", strip=True)
    ):
        return Page(evidence="MAS service unavailable; check Careers@Gov separately")
    if (
        host == "point72.com"
        and path == "/students-early-career"
        and soup.select_one('a[href*="careers.point72.com/"]')
    ):
        out.evidence = "Academy overview; recruiting board checked separately"
    if host == "www.dsta.gov.sg" and "Page not found" in raw and not soup.find("h1"):
        return Page(evidence="BrainHack page unavailable")
    if host == "www.ntu.edu.sg" and path.endswith(
        "/nbs-academy-for-career-excellence/events"
    ):
        out = campus_rows(url, soup, day)
    if canonical(url) == ML_CONTESTS:
        return kaggle(soup, day)
    if host == "www.tech.gov.sg" and path.endswith(
        "/students-and-graduates/internships"
    ):
        return govtech(url, soup)
    if host == "www.a-star.edu.sg" and path.lower().endswith(
        "research-internship-award-(aria)"
    ):
        return award_page(url, soup, day)
    if (
        host == "careers.a-star.edu.sg"
        and "Research-Internship-Award" in path
        and has(
            r"can['’]t (?:display|view) (?:this|the) job",
            soup.get_text(" ", strip=True),
        )
    ):
        return Page(quiet=True, evidence="ARIA vacancy unavailable")
    if host == "www.nushackers.org" and (
        not path or re.match(r"/20[0-9]{2}/[0-9]+/(friday-hacks|hackerschool)-", path)
    ):
        return hacker_events(url, soup, publisher)
    if canonical(url) == HACKROLL:
        body = " ".join(soup.stripped_strings)
        if has("join the waitlist", body) and has("when we open", body):
            return Page(quiet=True, evidence="Hack&Roll waitlist only")
    if host == "jobs.apple.com":
        return apple(url, soup)
    if host == "jobs.standardchartered.com" and "/job/" in urlsplit(url).path:
        return sc_job(url, soup)
    if host == "www.fintechfestival.sg" and (not path or "early-bird" in path):
        return festival(url, soup)
    if (
        host in ("www.nus.edu.sg", "nus.edu.sg")
        and "_Incapsula_Resource" in raw
        and not soup.find("h1")
    ):
        from .web import FetchError

        raise FetchError("Campus access challenge")
    if canonical(url) == IDS and not soup.find("time"):
        return Page(links=published_assets(url, soup), evidence="IDS seminar calendar")
    if host in ("www.nus.edu.sg", "nus.edu.sg") and path == "/cfg/events":
        cards = soup.select(
            'a[href*="/cfg/events/details/"],a[href^="details/"],a[href^="events/details/"]'
        )

        def rank(card):
            text = (
                card.get_text(" ", strip=True)
                + " "
                + card.get("title", "")
                + " "
                + card.get("aria-label", "")
            )
            return (not has(PRIORITY, text), not has(EVENT, text))

        for card in cards:
            if card["href"].startswith("details/"):
                card["href"] = "/cfg/events/" + card["href"]
            elif card["href"].startswith("events/details/"):
                card["href"] = "/cfg/" + card["href"]
        cards.sort(key=rank)
        if not cards:
            inline = calendar_data(url, raw, day)
            if inline.links:
                return inline
            return Page(
                links=published_assets(url, soup),
                evidence="0 campus event cards. " + inline.evidence,
            )
        links = list(
            dict.fromkeys(
                urljoin(url, a["href"])
                for a in cards + soup.select('a[rel~="next"][href]')
            )
        )
        return Page(
            links=links,
            indexed=bool(cards),
            evidence=f"{len(cards)} campus event cards",
            priority_links=[urljoin(url, a["href"]) for a in cards if not rank(a)[0]],
        )
    if (
        host in ("www.nus.edu.sg", "nus.edu.sg")
        and "/cfg/events/details/" in path
        or host == "gic.careers"
        and path.startswith("/events/")
        or host == "www.imc.com"
        and path.endswith("/programs/launchpad")
    ):
        result = employer_event(url, soup, publisher, day)
        if (
            host in ("nus.edu.sg", "www.nus.edu.sg")
            and "unable to confirm registration" in result.evidence
            and "Blackstone" in result.evidence
        ):
            if any(
                urlsplit(a["href"]).hostname == "blackstone.wd1.myworkdayjobs.com"
                and has(
                    r"/Blackstone_Campus_Careers/job/.*2027-Blackstone-APAC-Future-Leaders[^/]*_45896$",
                    urlsplit(a["href"]).path,
                )
                for a in soup.select("a[href]")
            ):
                result.links.append(LEADERS_ARCHIVE)
        return result
    if host == "www.imc.com" and path.endswith("/students-graduates/programs"):
        return Page(
            links=[
                urljoin(url, a["href"])
                for a in soup.select('a[href*="/students-graduates/programs/"]')
            ]
        )
    if host == "www.goldmansachs.com" and path.startswith("/careers/students"):
        if has("asia-possibilities|engineering-academy", path):
            return employer_event(url, soup, publisher, day)
        # Only public programme pages, never follow the registration control.
        out.links = [
            urljoin(url, a["href"])
            for a in soup.select("a[href]")
            if has("asia-possibilities|engineering-academy", a["href"])
        ]
        out.evidence = "Student index, no registration verified"
        return out
    if host in (
        "prosperity.imc.com",
        "hackomania.geekshacking.com",
        "www.switchsg.org",
    ) and urlsplit(url).path in ("", "/"):
        return seasonal_page(url, soup, publisher)
    if host in ("morganstanley.tal.net", "fidelityinternational.tal.net", BOFA):
        return tal_page(url, soup, publisher)
    if (
        host == "quantchallenges.com"
        and path == "/challenges/students"
        and not soup.select_one('main a[href*="-qc-"]')
    ):
        return Page(
            evidence="No competition cards; check the regional Atom feed separately"
        )
    if host == "quantchallenges.com":
        return quant_calendar(url, soup)
    if host == "jobs.temasek.com.sg":
        if path == "/search":
            return temasek_search(url, soup)
        if path.startswith("/job/"):
            return temasek_job(url, soup, day)
    if canonical(url) == UBS_EVENTS:
        return ubs_events(url, soup, day)
    if canonical(url) == GOV_JOBS:
        return government(soup, day)
    if host in ("offcycle.net", "www.offcycle.net") and path.startswith(
        "/internships/"
    ):
        return offcycle(soup)
    if canonical(url) in FINANCE_NOTIFY:
        return finance_index(url, soup)
    if canonical(url) == PWC_NOTIFY:
        return notify_index(url, soup)
    if host == "careers.sgx.com" and path.startswith("/go/"):
        for a in soup.select('a[href*="/job/"],.pagination a[href]'):
            out.links.append(urljoin(url, a["href"]))
        out.links = list(dict.fromkeys(out.links))
        out.indexed = bool(out.links)
        return out
    if (
        host == "www.a-star.edu.sg"
        and urlsplit(url).path.rstrip("/") == "/cfar/talent/internship"
    ):
        body = " ".join(
            (soup.select_one("main") or soup).get_text(" ", strip=True).split()
        )
        opening = re.search(
            r"applications? for CIARE (20\d{2}) (?:are |is |have )?(?:now )?open\b",
            body,
            re.I,
        )
        if opening:
            action = next(
                (
                    a
                    for a in soup.select("a[href]")
                    if has(
                        r"apply (?:now|for CIARE)|CIARE application",
                        a.get_text(" ", strip=True),
                    )
                ),
                None,
            )
            if action:
                out.items.append(
                    Listing(
                        "CFAR Internship Award for Research Excellence (CIARE) "
                        + opening[1],
                        publisher,
                        urljoin(url, action["href"]),
                        url,
                        "AI research. Summer " + opening[1],
                        "Singapore",
                        "internship",
                        official=True,
                    )
                )
        elif has(r"applications for CIARE 20\d{2} have (?:now )?closed", body):
            out.quiet = True
            out.evidence = "CIARE applications closed"
        return out
    if host == "careers.antler.co" and soup.select_one("#__NEXT_DATA__"):
        state = json.loads(soup.select_one("#__NEXT_DATA__").get_text())
        for obj in objects(state.get("props", {})):
            org = obj.get("organization")
            if (
                not isinstance(org, dict)
                or not obj.get("title")
                or not isinstance(obj.get("url"), str)
            ):
                continue
            link = canonical(urljoin(url, obj["url"]))
            employer = org.get("name", "")
            if employer and link:
                out.items.append(
                    Listing(
                        obj["title"],
                        employer,
                        link,
                        link,
                        label(obj.get("skills")),
                        label(obj.get("locations")),
                        "internship",
                        req=str(obj.get("id", "")),
                    )
                )
                if has(INTERN, obj["title"]):
                    out.links.append(link)
                for key in ("websiteUrl", "website", "careersUrl"):
                    if isinstance(org.get(key), str) and canonical(org[key]):
                        out.candidates.append((org[key], employer + " careers"))
    city_calendar = canonical(url) in CITY_CALENDARS
    city_detail = city_child and city_event_url(url)
    number = internsg_page(url)
    job_index = number or canonical(url) == WELLFOUND
    hints = []
    posting = internsg_detail(canonical(url))
    if posting and any(
        has(
            r"(?:this |the )?(?:job|listing|posting|position|internship) (?:is |has |has been )?(?:expired|closed|filled|no longer available)",
            alert.get_text(" ", strip=True),
        )
        for alert in soup.select('.alert, [role="alert"], .job-expired')
    ):
        return Page(quiet=True, evidence="INTERNSG posting closed")
    dated = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except (ValueError, TypeError):
            continue
        for obj in objects(data):
            types = obj.get("@type", [])
            types = types if isinstance(types, list) else [types]
            if (city_calendar or job_index) and "ListItem" in types:
                # These are public links, not enough evidence to emit listings.
                child = obj.get("item")
                if not isinstance(child, dict):
                    child = {"url": child}
                target = child.get("url") or child.get("@id") or obj.get("url")
                if isinstance(target, str) and target:
                    hints.append(
                        (canonical(urljoin(url, target)), label(child) or label(obj))
                    )
            job = "JobPosting" in types
            if not job and not any(str(t).endswith("Event") for t in types):
                continue
            target = obj.get("url")
            if (city_calendar or city_detail) and not target:
                target = obj.get("@id")
            link = urljoin(url, target if isinstance(target, str) and target else url)
            if city_detail and (job or canonical(link) != canonical(url)):
                # Similar event widgets are not descriptions of this session.
                continue
            if posting and (not job or canonical(link) != canonical(url)):
                # Related vacancies on a detail page belong to a different listing.
                continue
            if has(r"Event(?:Postponed|Cancelled)", str(obj.get("eventStatus", ""))):
                if city_calendar or city_detail:
                    out.cancelled_events.add((canonical(link), event_day(obj)))
                continue
            for owner_field in ("hiringOrganization", "organizer"):
                orgs = obj.get(owner_field, [])
                for org in orgs if isinstance(orgs, list) else [orgs]:
                    if isinstance(org, dict) and org.get("@type") != "Person":
                        dest = org.get("sameAs") or org.get("url")
                        if isinstance(dest, str) and canonical(dest):
                            out.candidates.append(
                                (
                                    dest,
                                    label(org) + " calendar"
                                    if owner_field == "organizer"
                                    else label(org) + " careers",
                                )
                            )
            company = (
                label(obj.get("hiringOrganization") or obj.get("organizer"))
                or publisher
            )
            detail = link if link != url else url
            offers = obj.get("offers", [])
            for offer in offers if isinstance(offers, list) else [offers]:
                if (
                    isinstance(offer, dict)
                    and isinstance(offer.get("url"), str)
                    and offer["url"]
                ):
                    link = urljoin(url, offer["url"])
                    break
            if city_calendar and canonical(detail) == canonical(url):
                # An index must never become the shared alias of every event.
                detail = link
                if canonical(link) == canonical(url):
                    continue
            out.items.append(
                Listing(
                    label(obj.get("title") or obj.get("name")),
                    company,
                    link,
                    detail,
                    " ".join(
                        filter(
                            None,
                            (
                                experience_text(obj.get(k))
                                if k == "experienceRequirements"
                                else plain(label(obj.get(k)))
                                for k in (
                                    "description",
                                    "responsibilities",
                                    "qualifications",
                                    "skills",
                                    "experienceRequirements",
                                    "educationRequirements",
                                    "industry",
                                )
                            ),
                        )
                    ),
                    location(obj),
                    posting_kind(obj) if job else "event",
                    iso(label(obj.get("startDate") or obj.get("jobStartDate"))),
                    iso(label(obj.get("validThrough"))),
                    label(obj.get("identifier")),
                    label(obj.get("employmentType")),
                    official=official,
                )
            )
            if not job and (city_calendar or city_detail):
                item = out.items[-1]
                item.date = event_day(obj) or item.date
                description = event_value(obj.get("description"))
                if city_calendar:
                    local_event(item, obj)
                    if not description or description.endswith(("...", "…")):
                        out.priority_links.append(canonical(item.source))
                item.description = event_text(
                    item.description,
                    description,
                    *(
                        event_value(obj.get(field))
                        for field in ("abstract", "about", "teaches", "keywords")
                    ),
                )
            if job and (
                host
                in (
                    "pwc.wd3.myworkdayjobs.com",
                    "notify.careers",
                    "www.dreamworkhq.com",
                )
            ):
                dated.append((out.items[-1], iso(label(obj.get("datePosted")))))
    if city_detail:
        if len(out.items) == 1:
            item = out.items[0]
            item.description = event_text(event_description(soup), item.description)
        elif not out.items and not out.cancelled_events:
            # Some public pages omit the Event object. Never make a new event
            # from metadata or apply a login/redirect page's description.
            dest = soup.select_one(
                'link[rel="canonical"][href],meta[property="og:url"][content]'
            )
            if dest:
                href = dest.get("href") or dest.get("content")
                if href and canonical(urljoin(url, href)) == canonical(url):
                    summary = event_description(soup)
                    if summary:
                        out.event_summary = (canonical(url), summary)
        out.quiet = bool(out.cancelled_events and not out.items)
        return out
    if posting and out.items:
        out.items = [
            item
            for item in out.items
            if not item.deadline or item.deadline >= day.isoformat()
        ]
        out.quiet = not out.items
        return out
    if canonical(url) == LEADERS_ARCHIVE:
        return leaders_expiry(soup, dated, day)
    if host == "www.dreamworkhq.com" and path.startswith("/job/"):
        return finance_detail(url, soup, dated, day)
    if (
        host == "pwc.wd3.myworkdayjobs.com"
        and "/job/" in path
        or host == "notify.careers"
        and path.startswith("/postings/")
    ):
        if host == "notify.careers" and not any(
            has(r"\bpwc\b|pricewaterhousecoopers", item.company) for item, _ in dated
        ):
            return finance_detail(url, soup, dated, day)
        return pwc_job(url, soup, dated, day, host == "notify.careers")
    if (
        host in ("visa.wd5.myworkdayjobs.com", "blackstone.wd1.myworkdayjobs.com")
        and "/job/" in path
    ):
        for item in out.items:
            if organiser(item.title):
                return notice(item, day)
    if (
        publisher == "OffCycle"
        and host == "jobs.lever.co"
        and not soup.select_one('a[href$="/apply"]')
    ):
        return Page(evidence="Lever application unavailable")
    if publisher == "OffCycle" and offcycle_detail(url):
        return Page(
            items=[
                item
                for item in out.items
                if item.kind == "internship"
                and has(SG, item.location)
                and canonical(item.url) == canonical(url)
            ]
        )
    if host == "stripe.com" and path.startswith("/careers/listing/"):
        # A board can lag a closing. Never take replacement jobs from the
        # closed page, or the generic "See Opening ID" as a requisition.
        if soup.title and has("no longer open", soup.title.get_text()):
            return Page(quiet=True, evidence="Stripe role closed")
        opening = path.split("/")[-1]
        apply_path = path.replace("/listing/", "/apply/", 1)
        if not opening.isdigit() or not any(
            urlsplit(urljoin(url, a["href"])).hostname == host
            and urlsplit(urljoin(url, a["href"])).path.rstrip("/") == apply_path
            for a in soup.select("a[href]")
        ):
            raise ValueError("Missing Stripe application")
        postings = [
            item
            for item in out.items
            if item.kind == "internship" and canonical(item.url) == canonical(url)
        ]
        if len(postings) != 1:
            raise ValueError("Missing Stripe posting")
        job = postings[0]
        job.req = opening
        job.source = f"https://stripe.com/jobs/search?gh_jid={opening}"
        return Page(items=[job])
    area = soup.select_one("main") or soup.select_one("article") or soup.body or soup
    title_node = area.find("h1") or soup.find("h1") or soup.title
    title = " ".join(title_node.stripped_strings) if title_node else ""
    anchors = hints
    for a in soup.find_all("a", href=True):
        link = canonical(urljoin(url, a["href"]))
        if not link or link == canonical(url):
            continue
        name = " ".join(a.stripped_strings) or a.get("aria-label", "")
        if not name:
            name = a.get("title", "")
        if not city_calendar or (
            city_event_url(link)
            and (
                has(EVENT, name)
                or has(DETAIL, urlsplit(link).path)
                or a.has_attr("data-event-id")
                or "event" in str(a.get("data-testid", "")).casefold()
                or a.find("time")
            )
        ):
            anchors.append((link, name))
        path = urlsplit(link).path
        board = board_endpoint(link) != link
        if (
            reviewed(link)
            or board
            or has(BOARD, path)
            or has(
                r"career|organis.er calendar|company website|company profile|view calendar|visit website|portfolio companies",
                name,
            )
        ):
            out.candidates.append((link, name))
        elif purpose == "directory" and urlsplit(link).hostname != host:
            out.candidates.append((link, name))
        nextpage = "next" in a.get("rel", []) or has(
            r"^(next(?: page)?|older posts|›|»)$", name
        )
        if nextpage or has(INTERN + "|" + EVENT, name) or has(DETAIL, path) or board:
            out.links.append(link)
        elif is_root and has(BOARD, path) and urlsplit(link).hostname == host:
            out.links.append(link)
    for feed in soup.select('link[type*="rss"],link[type*="atom"],link[rel~="next"]'):
        if feed.get("href"):
            out.links.insert(0, urljoin(url, feed["href"]))
    out.links = list(dict.fromkeys(out.links))
    out.candidates = list(dict.fromkeys(out.candidates))
    if job_index:
        return board_links(out, anchors, number, day)
    if city_calendar:
        return calendar_links(out, anchors, day)
    if out.items:
        if host == "www.ntu.edu.sg" and path.endswith(
            "/nbs-academy-for-career-excellence/events"
        ):
            return out
        # A structured index with distinct child URLs still needs its detail pages.
        out.indexed = any(canonical(i.source) != canonical(url) for i in out.items)
        if out.indexed:
            out.links[:0] = [
                i.source
                for i in out.items
                if i.kind in ("event", "job") or has(INTERN, i.title)
            ]
        return out
    for tag in area.select("nav,footer,header,script,style,aside"):
        tag.decompose()
    body = " ".join(area.stripped_strings)
    content_links = [
        (canonical(urljoin(url, a["href"])), a.get_text(" ", strip=True))
        for a in area.select("a[href]")
    ]
    apply = next(
        (
            u
            for u, n in content_links
            if u
            and not has(
                r"://(?:auth|login)\.|/step-\d|/sign-?in(?:[/?]|$)|/admissions/|/search-programmes/|/Search/home/",
                u,
            )
            and has(
                r"^(apply|start application|register|sign up|rsvp|registration link|application link)\b",
                n,
            )
        ),
        None,
    )
    if has(
        r"welcome to|^internship (?:opportunities$|programs? at|programmes? at)|\b(?:blog|latest insights|thought leadership|recap)\b",
        title,
    ):
        out.indexed = bool(out.links)
        return out
    if (
        not title
        or (
            not apply
            and not has(
                r"start application|applications? (?:are )?open|register now", body
            )
        )
        or not (
            has(INTERN + "|" + EVENT + r"|\bscholarships?\b", title)
            or re.search(r"/jobs?/[^/]+", urlsplit(url).path)
        )
    ):
        out.indexed = bool(out.links)
        return out
    if has(
        r"^(jobs|internships|events|programs|programmes|internships and jobs|upcoming events)(?:\s*[|\-].*)?$",
        title,
    ):
        out.indexed = bool(out.links)
        return out
    if apply and "/talentcommunity/apply/" in apply and "/job/" in urlsplit(url).path:
        # The actual job page is stable and includes the application control.
        apply = url
    if not apply and any(
        has(r"/admissions/|/search-programmes/|/Search/home/", u)
        for u, n in content_links
        if has(r"^(?:apply|register)\b", n)
    ):
        out.indexed = bool(out.links)
        return out
    # Country menus and university names occur on listings in other countries.
    # Read a labelled venue from the page before considering generic body text.
    location_node = re.search(
        r"(?:\b(?:venue|location)\s*:|📍)\s*([^|•]{2,140}?)(?=\s+(?:Program(?:me)?|Date|Time|About|Apply|Register|👉|📅)\b|$)",
        body,
        re.I,
    )
    place = location_node[1].strip() if location_node else ""
    if has(r"school-leavers-(?:uk|us)|/school-leavers/", urlsplit(url).path):
        return out
    deadline = re.search(
        r"(?:apply by|deadline|register by|registration closes|applications close|closing date)\s*[:\-]?\s*(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+)?("
        + DATE
        + r")",
        body,
        re.I,
    )
    start = re.search(
        r"(?:\b(?:event date|starts?|date)\s*[:\-]|📅)\s*"
        r"(?:(\d{1,2})\s*[-–—]\s*)?(" + DATE + r")",
        body,
        re.I,
    )
    event_date = ""
    if start:
        value = start[2]
        if start[1] and re.match(r"^\d{1,2}\s+(?:" + MONTH + r")", value, re.I):
            value = re.sub(r"^\d{1,2}", start[1], value)
        event_date = iso(value)
    org = re.search(
        r"(?:organised by|organized by|hosted by|employer|company)\s*:\s*([^|•\n]{2,65}?)(?=\s+(?:Date|Location|About|Apply|Register|Time|Venue)\b|$)",
        body,
        re.I,
    )
    company = org[1].strip() if org else publisher
    out.items.append(
        Listing(
            title,
            company,
            apply or url,
            url,
            body,
            deadline=iso(deadline[1]) if deadline else "",
            date=event_date,
            kind=""
            if has(INTERN + "|" + EVENT + r"|\bscholarships?\b", title)
            else "job",
            location=place,
            official=official,
        )
    )
    return out
