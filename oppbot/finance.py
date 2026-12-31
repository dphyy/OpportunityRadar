"""Regional recruiting calendars and employer-linked secondary listings."""

from datetime import date, datetime, timedelta, timezone
import json
import re
from urllib.parse import urljoin, urlsplit

from .model import Listing, canonical, has, iso, INTERN, SG
from .page import Page
from .programmes import closing_date, organiser, notice
from .syndicated import DESTINATIONS

# Require the named employer AND its own tenant. Never trust a mirror's
# outbound URL just because the anchor says Apply.
TARGETS = {
    **DESTINATIONS,
    "manulife.wd3.myworkdayjobs.com": ("Manulife", r"/MFCJH_Jobs/job/Singapore/[^/]+"),
    "ing.wd3.myworkdayjobs.com": ("ING", r"/ICSGBLCOR/job/Singapore/[^/]+"),
    "cmcmarkets.wd3.myworkdayjobs.com": (
        "CMC Markets UK Plc",
        r"/CMC_Markets_Careers/job/Singapore/[^/]+",
    ),
    "www.careers.zurich.com": ("Zurich Insurance", r"/job/Singapore-[^/]+/\d+"),
}
FIRMS = {firm for firm, _ in TARGETS.values()} - {"PwC", "Shopee", "Microsoft"}
STUDENT = INTERN + r"|\bsummer analyst\b"


def finance_index(url, soup):
    links = {}
    rows = soup.select('a[href^="/postings/"]')
    for a in rows:
        details = a.find("p")
        title = a.find("h3")
        if not details or not title:
            continue
        firm, _, place = details.get_text(" ", strip=True).partition(" · ")
        name = title.get_text(" ", strip=True)
        event = organiser(name)
        if firm not in FIRMS or has("closed|expired", name):
            continue
        if not (event or (has(SG, place) and has(STUDENT, name))):
            continue
        if re.fullmatch(r"/postings/[a-f0-9-]+", a["href"]):
            links[urljoin(url, a["href"])] = not event
    # A company index may list only overseas roles. Distinguish this from
    # a broken layout, and never infer that the entire employer is quiet.
    complete = bool(rows) and all(
        a.find("p") and a.find("h3") and " · " in a.find("p").get_text(" ", strip=True)
        for a in rows
    )
    return Page(
        quiet=complete and not links,
        links=sorted(links, key=links.get),
        evidence=f"Notify finance: {len(links)} priority details from {len(rows)} cards",
    )


def finance_detail(url, soup, records, day):
    tracker = urlsplit(url).hostname == "www.dreamworkhq.com"
    for item, posted in records:
        if item.company not in FIRMS and not (tracker and item.company in TRACKER):
            continue
        for a in soup.select("a[href]"):
            target = canonical(a["href"])
            dest = urlsplit(target)
            firm, pattern = TARGETS.get(dest.netloc, ("", ""))
            if (
                tracker
                and item.company in TRACKER
                and re.fullmatch("https://" + TRACKER[item.company], target, re.I)
            ):
                firm, pattern = item.company, re.escape(dest.path)
            if (
                not has(
                    r"^view original posting" if tracker else r"^apply\b",
                    a.get_text(" ", strip=True),
                )
                or firm != item.company
                or dest.scheme != "https"
                or dest.query
                or not re.fullmatch(pattern, dest.path, re.I)
            ):
                continue
            item.source, item.url, item.official = url, target, False
            item.note = "Secondary listing · check availability"
            item.deadline = closing_date(item.description) or item.deadline
            label = f"{firm} {item.title[:74].replace('|', '/')}"
            if (item.deadline and item.deadline < day.isoformat()) or has(
                r"job has expired|position has been filled|no longer (?:available|accepting)|applications? (?:are |have )?closed",
                soup.get_text(" ", strip=True) + " " + item.description,
            ):
                return Page(quiet=True, evidence=label + " closed")
            if not posted or not 0 <= (day - date.fromisoformat(posted)).days <= 14:
                return Page(evidence=label + " stale or undated; unverified")
            if organiser(item.title) and organiser(item.title) != firm:
                return Page(evidence=label + " inconsistent programme publisher")
            if organiser(item.title) == firm:
                if item.deadline and has(
                    SG + "|APAC|Asia Pacific",
                    item.title + " " + item.location + " " + item.description,
                ):
                    return notice(item, day)
                return Page(evidence=label + " unverified registration")
            if not has(STUDENT, item.title) or not has(SG, item.location):
                continue
            if dest.hostname.endswith(".myworkdayjobs.com") and not has(SG, dest.path):
                continue
            item.employment = "Internship"
            item.req = dest.path.split("/")[-1].split("_")[-1]
            return Page(items=[item], evidence=f"{label} posted {posted}")
    return Page(evidence="Missing verified employer destination")


def ubs_events(url, soup, day):
    out = Page()
    region = ""
    pending = False
    for el in soup.select("main h2,main h3,main p,main tr"):
        text = el.get_text(" ", strip=True)
        if el.name in ("h2", "h3"):
            region = text
            continue
        if region not in ("APAC", "Asia Pacific", "Global"):
            continue
        if (
            el.name == "p"
            and region != "Global"
            and has("new events to be announced soon", text)
        ):
            pending = True
        cells = el.select("td")
        if len(cells) != 5:
            continue
        name, when, hour, body, _ = [c.get_text(" ", strip=True) for c in cells]
        link = cells[-1].select_one("a[href]")
        stamp = iso(when)
        if not stamp or not link or has("closed|waitlist|fully booked", text):
            continue
        if link["href"].startswith(("#", "?")) or not has(
            r"register|rsvp|apply|sign up|join", link.get_text(" ", strip=True)
        ):
            continue
        action = canonical(urljoin(url, link["href"]))
        host = urlsplit(action).hostname or ""
        if not (
            action.startswith("https://")
            and host.endswith((".ubs.com", ".beamery.eu", ".zoom.us"))
            and urlsplit(action).path not in ("", "/")
            and action != canonical(url)
        ):
            continue
        if stamp < day.isoformat() or (
            closing_date(body) and closing_date(body) < day.isoformat()
        ):
            continue
        place = (
            "Singapore"
            if has(SG, text)
            else "Virtual " + region
            if has("virtual|online|webinar", text)
            else ""
        )
        if place:
            out.items.append(
                Listing(
                    name,
                    "UBS",
                    action,
                    action,
                    hour + " " + body,
                    place,
                    "event",
                    stamp,
                    closing_date(body),
                    official=True,
                )
            )
    if pending and not out.items:
        out.quiet = True
        out.evidence = "UBS APAC: new events to be announced"
    return out


def government(soup, day):
    """Public Careers@Gov index. Do not execute page scripts or follow arbitrary URLs."""
    prefix = "self.__next_f.push("
    seen = set()
    out = Page()
    mas = 0
    singapore = timezone(timedelta(hours=8))
    for script in soup.select("script"):
        raw = script.get_text(strip=True)
        if not raw.startswith(prefix) or "employmentType" not in raw:
            continue
        payload = json.JSONDecoder().raw_decode(raw[len(prefix) :])[0][1]
        _, sep, rest = payload.partition('"jobs":')
        if not sep:
            continue
        rows = json.JSONDecoder().raw_decode(rest.lstrip())[0]
        for row in rows:
            key = row.get("id", "")
            if (
                not re.fullmatch(r"\d+/[a-f0-9-]{36}", key)
                or row.get("jobSource") != "hrp"
                or key in seen
            ):
                continue
            seen.add(key)
            if row.get("isAvailable") is not True:
                continue
            firm = row["agency"]
            if firm == "Monetary Authority of Singapore":
                mas += 1
            if row.get("employmentType") != "Internship" or not has(
                INTERN, row["name"]
            ):
                continue
            stamp = row.get("closingTimestamp")
            if not isinstance(stamp, int) or stamp <= 0:
                continue
            end = datetime.fromtimestamp(stamp / 1000, singapore).date()
            if end < day:
                continue
            link = "https://jobs.careers.gov.sg/jobs/hrp/" + key
            # Some agencies use sentinel timestamps without a published deadline.
            deadline = iso(row.get("closeAt") or "")
            if not deadline:
                recent = row.get("activityTimestamp")
                if not isinstance(recent, int):
                    continue
                age = (
                    day - datetime.fromtimestamp(recent / 1000, singapore).date()
                ).days
                if not 0 <= age <= 14:
                    continue
            out.items.append(
                Listing(
                    row["name"],
                    firm,
                    link,
                    link,
                    location="Singapore",
                    kind="internship",
                    deadline=deadline,
                    req=key,
                    official=True,
                    note="Check eligibility and availability on Careers@Gov",
                )
            )
    out.evidence = (
        f"Careers@Gov: {len(seen)} listings checked, {mas} at MAS across all job types"
    )
    return out


def offcycle(soup):
    # Use the index only to locate actual employer postings. Its JSON-LD
    # includes stale roles, repeated cross-posts and unrelated navigation.
    out = Page()
    for a in soup.select("li.role a.rt[href]"):
        link = canonical(a["href"])
        target = urlsplit(link)
        title = a.get_text(" ", strip=True)
        if not has(STUDENT + "|" + r"off.cycle|future leaders|insight day", title):
            continue
        if (
            target.hostname
            in ("boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co")
            and link
        ):
            board = target.path.strip("/").split("/")[0]
            if re.fullmatch(r"[a-zA-Z0-9_-]+", board):
                out.candidates.append(
                    (
                        "https://" + target.hostname + "/" + board,
                        a.get("data-firm", board),
                    )
                )
        if offcycle_detail(link) and link not in out.links:
            out.links.append(link)
    out.evidence = f"OffCycle: {len(out.links)} Singapore employer links, {len(out.candidates)} board references"
    return out


def offcycle_detail(link):
    p = urlsplit(link)
    if p.netloc == "jobs.lever.co":
        return (
            p.scheme == "https"
            and not p.query
            and bool(re.fullmatch(r"/[\w-]+/[a-f0-9-]{36}", p.path))
        )
    return (
        p.scheme == "https"
        and not p.query
        and p.netloc
        in {
            "citicclsa.wd3.myworkdayjobs.com",
            "td.wd3.myworkdayjobs.com",
            "db.wd3.myworkdayjobs.com",
            "ocbc.wd102.myworkdayjobs.com",
            "blackstone.wd1.myworkdayjobs.com",
            "visa.wd5.myworkdayjobs.com",
        }
        and bool(re.fullmatch(r"/[^/]+/job/[^/]*Singapore[^/]*/[^/]+", p.path, re.I))
    )


# The directory sometimes names the recruiting site instead of the employer.
# Require both a matching publisher and an application path on its own tenant.
TRACKER = {
    "American Express": r"egug\.fa\.us2\.oraclecloud\.com/hcmUI/CandidateExperience/en/sites/CX_1/job/\d+",
    "Deutsche Bank": r"db\.wd3\.myworkdayjobs\.com/DBWebsite/job/Singapore[^/]*/[^/]+",
    "SCOR": r"fa-errt-saasfaprod1\.fa\.ocs\.oraclecloud\.com/hcmUI/CandidateExperience/en/sites/CX_2001/job/\d+",
    "Beyondsoft": r"beyondsoft\.recruiterpal\.com/career/jobs/\w+",
    "Razer": r"razer\.wd3\.myworkdayjobs\.com/Careers/job/Singapore/[^/]+",
    "Micron": r"micron\.wd1\.myworkdayjobs\.com/External/job/[^/]*Singapore[^/]*/[^/]+",
    "Fuku": r"apply\.workable\.com/fuku/j/\w+",
    "Plaud": r"jobs\.ashbyhq\.com/Plaud/[a-f0-9-]{36}",
}


def tracker_index(raw, day):
    stamp = re.search(r"Updated \*\*(20\d\d-\d\d-\d\d)\*\*", raw[:600])
    if (
        not stamp
        or not iso(stamp[1])
        or not -1 <= (day - date.fromisoformat(stamp[1])).days <= 3
    ):
        return Page(evidence="Singapore directory stale or undated")
    rows = {}
    for line in raw.splitlines():
        if not line.startswith("| **["):
            continue
        cells = line.strip("| ").split(" | ")
        if (
            len(cells) != 5
            or not has(SG, cells[2])
            or not re.fullmatch(r"\d{1,2}d", cells[4])
        ):
            continue
        firm = cells[0][3:].partition("]")[0]
        role = re.fullmatch(
            r"\[(.+)\]\((https://www\.dreamworkhq\.com/job/[a-f0-9-]{36})(?:\?[^)]*)?\)",
            cells[1],
        )
        age = int(cells[4][:-1])
        if not role or age > 14 or (firm not in TRACKER and firm not in FIRMS):
            continue
        if has(STUDENT, role[1]) or organiser(role[1]):
            rows[role[2]] = (
                not bool(organiser(role[1])),
                firm not in FIRMS | {"American Express", "Deutsche Bank"},
                not has(
                    "data|forecast|research|\\bai\\b|quant|risk|fintech|fraud|payment",
                    role[1],
                ),
                age,
            )
    return Page(
        links=sorted(rows, key=rows.get),
        evidence=f"Singapore directory updated {stamp[1]}, {len(rows)} employer details",
    )
