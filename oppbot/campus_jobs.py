"""Public Temasek vacancies and Singapore PwC campus listings."""

from datetime import date
import html
import re
from urllib.parse import urlsplit, urljoin, parse_qs, unquote
from .model import Listing, canonical, SG, INTERN, DATE, has, iso
from .page import Page
from .programmes import closing_date
from .syndicated import full_year, pwc_req

PRIORITY = r"data|analytics|intelligence|automation|fintech|quant|machine.learning|market.risk|financial.crime|\bai\b"


def job_priority(value):
    text = unquote(value).replace("-", " ")
    return (
        not has(r"mid year|summer|part time|may (?:to )?jul", text),
        not has(PRIORITY, text),
    )


def temasek_search(url, soup):
    jobs = {}
    for row in soup.select("tr.data-row, .job-tile, .jobtile, [data-job-id]"):
        link = row.select_one('a.jobTitle-link[href], a[href*="/job/"]')
        if not link:
            continue
        title = link.get_text(" ", strip=True)
        loc = row.select_one(
            ".jobLocation,.colLocation,[data-careersite-propertyid=location]"
        )
        place = loc.get_text(" ", strip=True) if loc else ""
        if not has(INTERN, title) or (place and not has(SG, place)):
            continue
        dest = canonical(urljoin(url, link["href"]))
        if urlsplit(dest).hostname == "jobs.temasek.com.sg" and re.fullmatch(
            r"/job/[^/]+/\d+", urlsplit(dest).path
        ):
            jobs[dest] = (not bool(place), *job_priority(title))
    offset = parse_qs(urlsplit(url).query).get("startrow", ["0"])[0]
    offsets = []
    for a in soup.select('.pagination a[href],a[rel~="next"][href]'):
        link = urlsplit(urljoin(url, a["href"]))
        start = parse_qs(link.query).get("startrow", [""])[0]
        if (
            link.hostname == "jobs.temasek.com.sg"
            and start.isdecimal()
            and int(start) > int(offset)
        ):
            offsets.append(int(start))
    links = sorted(jobs, key=jobs.get)
    if offsets:
        links.append(
            f"https://jobs.temasek.com.sg/search?q=intern&startrow={min(offsets)}"
        )
    if not links and has(
        r"no (?:current |matching )?(?:openings|jobs|results)(?: found| available| match)|there are currently no open positions|\b0 jobs found\b",
        soup.get_text(" ", strip=True),
    ):
        return Page(quiet=True, evidence="Temasek search explicitly empty")
    return Page(
        links=links,
        indexed=bool(links),
        evidence=f"Temasek search offset {offset}, {len(jobs)} local internship links, {len(set(offsets))} later pages",
    )


def temasek_job(url, soup, day):
    def field(key):
        node = soup.select_one(f'[data-careersite-propertyid="{key}"]')
        return " ".join(node.stripped_strings) if node else ""

    path = urlsplit(url).path.rstrip("/")
    job = path.split("/")[-1]
    if has(
        r"this position has been filled|this job is no longer available|applications? (?:are |have )?closed",
        soup.get_text(" ", strip=True),
    ):
        return Page(quiet=True, evidence=f"Temasek {job} closed")
    name = field("title") or (soup.h1.get_text(" ", strip=True) if soup.h1 else "")
    body, location = field("description"), field("location")
    if not has(INTERN, name + " " + field("customfield5")) or not has(SG, location):
        return Page(evidence=f"Temasek {job} outside Singapore internship scope")
    if (
        not job.isdecimal()
        or not body
        or not any(
            urlsplit(urljoin(url, a["href"])).hostname == "jobs.temasek.com.sg"
            and urlsplit(urljoin(url, a["href"])).path.rstrip("/")
            == "/talentcommunity/apply/" + job
            and a.get("aria-disabled") != "true"
            for a in soup.select("a[href]")
        )
    ):
        return Page(
            evidence=f"Temasek {job} missing description or application control"
        )
    deadline = closing_date(body)
    if deadline and deadline < day.isoformat():
        return Page(quiet=True, evidence=f"Temasek {job} expired {deadline}")
    # The stable vacancy carries Apply now. The sign-in hop is session-specific.
    link = soup.select_one('link[rel~="canonical"][href]')
    dest = urljoin(url, link["href"]) if link else url
    if canonical(dest) != canonical(url):
        dest = url
    return Page(
        items=[
            Listing(
                name,
                "Temasek",
                dest,
                url,
                body,
                "Singapore",
                "internship",
                deadline=deadline,
                req=job,
                employment="Internship",
                official=True,
            )
        ]
    )


def notify_index(url, soup):
    links = {}
    for a in soup.select('a[href*="/postings/"]'):
        text = a.get_text(" ", strip=True)
        dest = canonical(urljoin(url, a["href"]))
        if (
            has(SG, text)
            and has(INTERN, text)
            and not has("expired|closed", text)
            and re.fullmatch(r"https://notify\.careers/postings/[a-f0-9-]+", dest)
        ):
            links[dest] = job_priority(text)
    return Page(
        links=sorted(links, key=links.get),
        evidence=f"Notify PwC index, {len(links)} Singapore links",
    )


def pwc_job(url, soup, records, day, secondary=False):
    if has(
        "no longer available|job has expired|position has been filled|posting has expired",
        soup.get_text(" ", strip=True),
    ):
        return Page(quiet=True, evidence="PwC closed")
    for item, posted in records:
        name = full_year(html.unescape(item.title))
        if (
            not has(INTERN, name)
            or not has(SG, item.location)
            or has(r"graduate programme|graduate program\b|internship alumni", name)
        ):
            continue
        link = url
        if secondary:
            if not has(r"\bpwc\b|pricewaterhousecoopers", item.company):
                continue
            if not posted or not 0 <= (day - date.fromisoformat(posted)).days <= 10:
                return Page(evidence="PwC mirror stale or undated")
            link = next(
                (
                    a["href"]
                    for a in soup.select("a[href]")
                    if pwc_req(a["href"])
                    and has(r"^apply\b", a.get_text(" ", strip=True))
                ),
                "",
            )
        req = pwc_req(link)
        if not req:
            continue
        # Workday can reuse a slug containing obsolete months. Only the
        # displayed posting title and description establish this intake.
        deadline = re.search(
            r"Job Posting End Date\s*:?\s*(" + DATE + ")", item.description, re.I
        )
        item.deadline = item.deadline or (
            iso(deadline[1]) if deadline else closing_date(item.description)
        )
        if (
            item.deadline
            and item.deadline < day.isoformat()
            or has(
                r"(?:applications?|position) (?:have |are |is )?(?:closed|filled)",
                item.description,
            )
        ):
            return Page(quiet=True, evidence=f"PwC {req} closed")
        # Workday appends a generic optional-skills catalogue even to
        # unrelated roles. Keep the duties, requirements and work conditions.
        item.description = re.sub(
            r"\bOptional Skills\b.*?(?=Desired Languages|Travel Requirements|Job Posting End Date|$)",
            " ",
            item.description,
            flags=re.I | re.S,
        )
        item.title, item.company, item.req = name, "PwC", req
        item.url, item.source, item.location = link, url, "Singapore"
        item.official = not secondary
        if secondary:
            item.note = "Secondary listing · check availability"
        return Page(items=[item])
    return Page(evidence="PwC vacancy missing current Singapore internship evidence")
