"""Public early-career announcements. Verify a dated session before alerting."""

import re
from datetime import date
from urllib.parse import urljoin, urlsplit

from .model import DATE, EVENT, INTERN, SG, Listing, canonical, has, iso
from .page import Page
from .programmes import closing_date, session
from .publishers import signup
from .routes import HRT_JOB, HSBC, SFA, listing_link


def underclassmen(raw):
    links = {}
    for row in raw.splitlines():
        if (
            not row.startswith("|")
            or "[OPEN]" not in row
            or not has(r"Explore HRT\b", row)
            or not has(SG, row)
        ):
            continue
        job = re.search(
            r'https://www\.hudsonrivertrading\.com/careers/job/\?gh_jid=(\d+)["\')]?',
            row,
        )
        if job:
            links[HRT_JOB + job[1]] = None
    return Page(
        links=list(links),
        evidence=f"Secondary tracker: {len(links)} Explore HRT leads for official verification",
    )


def hsbc(url, soup, day):
    if canonical(url) == HSBC:
        rows = soup.select("li.program-item article")
        links = {}
        for row in rows:
            for a in row.select("a[href]"):
                link = canonical(urljoin(url, a["href"]))
                if listing_link(HSBC, link) and link != HSBC:
                    links[link] = None
        return Page(
            links=list(links),
            quiet=bool(rows and not links),
            evidence=f"HSBC programme finder: {len(rows)} cards, {len(links)} Singapore details",
        )
    block = soup.select_one(".job")
    if not listing_link(HSBC, url) or not block or not block.find("h1"):
        return Page(evidence="Missing HSBC job detail")
    title = block.find("h1").get_text(" ", strip=True)
    body = " ".join(" ".join(block.stripped_strings).split())
    req = urlsplit(url).path.rstrip("/").split("/")[-1]

    def field(label):
        match = re.search(
            label + r":\s*(?:[A-Za-z]{3,9},? )?(" + DATE + ")", body, re.I
        )
        return iso(match[1]) if match else ""

    start, opened, deadline = map(
        field, ("Start Date and Duration", "Opening Date", "Closing Date")
    )
    if (
        deadline
        and deadline < day.isoformat()
        or opened
        and opened > day.isoformat()
        or start
        and start < day.isoformat()
    ):
        return Page(quiet=True, evidence=f"HSBC {req} outside application window")
    if (
        not has(r"Location: Singapore\b", body)
        or not deadline
        or not soup.select_one(f'a[href*="/talentcommunity/apply/{req}/"]')
    ):
        return Page(evidence="HSBC vacancy without confirmed local application")
    role = has(INTERN, title)
    if not role and not has(EVENT, title):
        return Page(quiet=True, evidence="Other HSBC student programme")
    item = Listing(
        title,
        "HSBC",
        canonical(url),
        url,
        body,
        "Singapore",
        "internship" if role else "event",
        start,
        deadline,
        req=req,
        official=True,
    )
    if role and start:
        weeks = re.search(
            r"Start Date and Duration:[^;]{1,40};\s*(\d{1,2}) weeks", body, re.I
        )
        if weeks and int(weeks[1]):
            item.intake = f"{start} · {weeks[1]} weeks"
    if has("without requiring HSBC visa sponsorship", body):
        item.note = "No visa sponsorship"
    return Page(items=[item], evidence=f"HSBC {req} starts {start}, closes {deadline}")


def association(url, soup, day):
    if canonical(url) == SFA:
        links = {}
        dates = []
        for card in soup.select(".event-card .content"):
            a = card.select_one("a[href]")
            when = card.select_one(".info .txt")
            start = iso(when.get_text(strip=True)) if when else ""
            if not a or not start:
                continue
            link = canonical(urljoin(url, a["href"]))
            if link != SFA and listing_link(SFA, link):
                dates.append(start)
                if start >= day.isoformat():
                    links[link] = start
        return Page(
            links=sorted(links, key=links.get),
            quiet=bool(dates and not links),
            evidence=f"SFA: {len(dates)} dated cards, {len(links)} upcoming",
        )
    area = soup.select_one("section.desc")
    if not area or not soup.title:
        return Page()
    title = soup.title.get_text(" ", strip=True).split(
        " – Singapore FinTech Association"
    )[0]
    body = " ".join(area.stripped_strings)
    start = session(title, body) or iso(body)
    deadline = closing_date(body)
    if any(d and d < day.isoformat() for d in (start, deadline)) or has(
        "sold out|registration (?:is )?closed|members only|invite.only", body
    ):
        return Page(quiet=True, evidence="SFA past or restricted session")
    action = signup(area, url)
    if not action or not start or (deadline == start and not session(title, body)):
        return Page(evidence="SFA event needs confirmed date and registration")
    if not has(
        r"network|workshop|career|mentor|student|youth|hackathon|insight|panel|after hours",
        title + " " + body,
    ):
        return Page(quiet=True, evidence="Other industry meeting")
    venue = (
        "Singapore"
        if has(SG, body)
        else "Virtual"
        if has(r"zoom|online|virtual", body)
        else ""
    )
    return Page(
        items=[
            Listing(
                title,
                "Singapore FinTech Association",
                action,
                url,
                body,
                venue,
                "event",
                start,
                deadline,
                official=True,
            )
        ]
    )


def leaders_expiry(soup, records, day):
    """Never treat a mirror as evidence for reopening an archived requisition."""
    for item, _ in records:
        deadline = closing_date(item.description)
        if (
            item.company != "Blackstone"
            or not has(r"2027 Blackstone APAC Future Leaders", item.title)
            or not deadline
            or deadline >= day.isoformat()
        ):
            continue
        for a in soup.select("a[href]"):
            link = urlsplit(a["href"])
            if link.hostname == "blackstone.wd1.myworkdayjobs.com" and has(
                r"/blackstone_campus_careers/job/.*_45896$", link.path
            ):
                return Page(
                    quiet=True,
                    evidence=f"Notify confirms Workday 45896 closed {deadline}",
                )
    return Page(evidence="No matching archived deadline")


def cfa(url, soup, day):
    out = Page()
    dated = expired = 0
    for card in soup.select("a[href]"):
        title, when = card.select_one(".title"), card.select_one(".date")
        if not title or not when or not card.select_one(".cat"):
            continue
        start = iso(when.get_text(" ", strip=True))
        if not start:
            continue
        dated += 1
        name = title.get_text(" ", strip=True)
        body = " ".join(card.stripped_strings)
        if start < day.isoformat() or has(
            r"cancelled|sold out|members.only|registration closed", body
        ):
            expired += 1
            continue
        action = canonical(urljoin(url, card["href"]))
        dest = urlsplit(action)
        if (
            dest.scheme != "https"
            or not dest.path.strip("/")
            or dest.hostname
            not in (
                "cvent.me",
                "web.cvent.com",
                "forms.cloud.microsoft",
                "www.eventbrite.sg",
                "luma.com",
            )
        ):
            continue
        if has(r"executive programme|closing celebration", body) or not has(
            r"insight|student|university|networking|career|mentorship|fintech|quant|data science|investment research",
            name,
        ):
            continue
        location = card.select_one(".location")
        if not location:
            continue
        venue = location.get_text(" ", strip=True)
        if not has(SG + r"|Zoom|online|virtual", venue):
            continue
        out.items.append(
            Listing(
                name,
                "CFA Society Singapore",
                action,
                action,
                body,
                venue,
                "event",
                start,
                closing_date(body),
                note="Check fees and eligibility",
                official=True,
            )
        )
    out.quiet = bool(dated and not out.items)
    out.evidence = f"CFA calendar: {dated} dated cards, {expired} past or unavailable"
    return out


def payments_index(raw, day):
    """Use the maintained directory for discovery, never as application proof."""
    stamp = re.search(r"Last updated: (20\d\d-\d\d-\d\d)", raw[:1400])

    if (
        not stamp
        or not iso(stamp[1])
        or not 0 <= (day - date.fromisoformat(stamp[1])).days <= 10
    ):
        return Page(evidence="Tech tracker stale or undated")
    leads = {}
    for line in raw.splitlines():
        parts = line.strip("| ").split(" | ")
        if (
            len(parts) != 5
            or not has(SG, parts[2])
            or not has(INTERN, parts[1])
            or has(r"closed|filled|PhD", parts[1])
        ):
            continue
        link = re.fullmatch(
            r"\[Apply\]\((https://(?:joinbytedance|lifeattiktok)\.com/search/\d+)\)",
            parts[3],
        )
        if link and has(
            r"payment|fintech|fraud|data|\bAI\b|machine learning", parts[1]
        ):
            leads[link[1]] = not has(r"payment|fintech|fraud", parts[1])
    return Page(
        links=sorted(leads, key=leads.get),
        evidence=f"Regional tech directory: {len(leads)} employer details to verify",
    )


def payment_role(url, soup, day):
    ident = urlsplit(url).path.split("/")[-1]
    tiktok = urlsplit(url).hostname == "lifeattiktok.com"
    firm = "TikTok" if tiktok else "ByteDance"
    heading = soup.find("h1" if tiktok else "h2")
    title = heading.get_text(" ", strip=True) if heading else ""
    text = " ".join(" ".join(soup.stripped_strings).split())
    _, _, rest = text.rpartition(title) if title else ("", "", "")
    metadata, _, description = rest.partition("Responsibilities")
    if tiktok:
        active = has(r"Singapore Intern Apply Now", metadata) and soup.select_one(
            f'a[href$="/resume/{ident}/apply"]'
        )
    else:
        active = has(
            r"Location\s*:\s*Singapore\s+Team.*Employment Type\s*:\s*Intern", metadata
        ) and any(
            b.get_text(" ", strip=True).lower() == "apply to this job"
            and not b.has_attr("disabled")
            for b in soup.select("button")
        )
    if has(
        r"no longer (?:available|accepting)|position (?:has been |is )?(?:filled|closed)|for graduating students who are looking for full.time conversion",
        rest,
    ):
        return Page(quiet=True, evidence=firm + " closed or graduating students")
    if not active or not description or not has(INTERN, title):
        return Page(evidence=firm + " registration or location not confirmed")
    deadline = closing_date(description)
    if deadline and deadline < day.isoformat():
        return Page(quiet=True, evidence=firm + " deadline passed")
    return Page(
        items=[
            Listing(
                title,
                firm,
                url,
                url,
                description,
                "Singapore",
                "internship",
                deadline=deadline,
                req=ident,
                official=True,
            )
        ]
    )
