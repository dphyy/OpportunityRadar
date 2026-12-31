"""Student programme announcements and publisher-specific opening signals."""

import re
from urllib.parse import urljoin, urlsplit, parse_qs

from .model import DATE, MONTH, Listing, canonical, has, iso, programme_key
from .page import Page

PROGRAMMES = (
    (
        r"Asia Possibilities|Goldman Sachs.{0,45}(?:Academy|Insight Day)|Engineering Academy.{0,40}Goldman Sachs",
        "Goldman Sachs",
    ),
    (r"Blackstone.{0,45}Future (?:Women )?Leaders", "Blackstone"),
    (r"Visa Fintech Foundations", "Visa"),
    (
        r"Discover GIC|CODETOIMPACT|Find Your Fit (?:in|at) GIC|Women[ -]in[ -]GIC",
        "GIC",
    ),
    (r"Discover (?:Citadel|Singapore)", "Citadel × Citadel Securities"),
    (r"Explore HRT", "Hudson River Trading"),
    (r"IMC Launchpad", "IMC"),
)
PRIORITY = r"Quant Strats|Core & Operations|Barclays|HSBC|FinTech|Mastercard|Banking 101|hedge funds|Trading SIM|Citi on Campus|Goldman Sachs|Asia Possibilities|Citadel|Blackstone|Visa Fintech|Hudson River Trading|Explore HRT|IMC Launchpad|Point72|\bGIC\b|CODETOIMPACT"


def organiser(title):
    return next(
        (
            firm
            for pattern, firm in PROGRAMMES
            if has(pattern, title)
            and (not has("Discover Singapore", title) or has("Citadel", title))
        ),
        "",
    )


def closing_date(body):
    result = re.search(
        r"(?:apply by|register by|rsvp by|(?:applications?|registrations?) close(?:s)?(?: on)?|(?:registration |application )?deadline)\s*:?\s*(?:\w+day,?\s+)?("
        + DATE
        + ")",
        body,
        re.I,
    )
    return iso(result[1]) if result else ""


def session(title, body):
    # A campus calendar can show the previous evening. Prefer the
    # programme's stated Asia session over the calendar's local start.
    when = re.search(
        r"(?:program(?:me)? dates?|event date|\bdate|when)\s*:\s*(?:\w+day,?\s+)?("
        + DATE
        + ")",
        body,
        re.I,
    )
    if when:
        return iso(when[1])
    span = re.search(
        r"(?:program(?:me)? dates?:|virtually on)\s*("
        + MONTH
        + r")\s+(\d{1,2})(?:st|nd|rd|th)?\s*(?:[-–—&]|and)\s*\d{1,2}(?:st|nd|rd|th)?(?:,?\s+(20\d\d))?\b",
        body,
        re.I,
    )
    if span:
        years = re.findall(r"\b20\d\d\b", title)
        year = span[3] or (years[0] if len(years) == 1 else "")
        if year:
            return iso(f"{span[1]} {span[2]}, {year}")
    return ""


def notice(item, day):
    """Classify a named programme, including an event published as a job."""
    firm = organiser(item.title)
    if not firm:
        return None
    body = " ".join(item.description.split())
    item.company = firm
    item.kind = "event"
    item.date = session(item.title, body) or item.date
    item.deadline = closing_date(body) or item.deadline
    key = programme_key(item)
    label = f"{firm} {item.title[:85]} {item.date or item.deadline}"
    if firm == "GIC":
        audience = (
            "undergraduates"
            if has("undergraduate", body)
            else "students"
            if has("students?", body)
            else "audience unspecified"
        )
        label += f" {audience} {item.location or 'location unspecified'}"
    closed = has(
        r"(?:registrations?|applications?) (?:are |is |now |have |has |been )*(?:closed|ended)|no longer (?:accepting|available)|registration is full",
        body,
    )
    if closed or any(
        value and value < day.isoformat() for value in (item.deadline, item.date)
    ):
        return Page(
            quiet=True,
            checks=[(key, item.source, "closed", item.deadline or item.date)]
            if key and (item.deadline or item.date)
            else [],
            evidence=f"{label} closed {item.deadline or item.date}",
        )
    affirmative = has(
        r"(?:registrations?|applications?) (?:are |is |have |has |now |been )*(?:re-?)?open(?:ed)?\b(?! (?:on|from|in)\b)",
        body,
    )
    # Evergreen employer landing pages and archived external buttons are
    # insufficient. A campus event's own dated signup form is actionable.
    host = urlsplit(item.source).hostname
    campus = host in ("nus.edu.sg", "www.nus.edu.sg")
    if has(
        r"(?:registration|applications?) (?:will |to )?open(?:s)? (?:on|in|from)|coming soon|join (?:the )?waitlist",
        body,
    ):
        return Page(evidence=label + " not open for registration")
    if (
        key
        and not item.deadline
        and not affirmative
        and (
            host == "www.goldmansachs.com"
            or (
                campus
                and firm in ("Goldman Sachs", "Blackstone")
                and urlsplit(item.url).hostname not in ("nus.edu.sg", "www.nus.edu.sg")
            )
        )
    ):
        return Page(evidence=label + " unable to confirm registration")
    if (
        not (item.date or item.deadline)
        or not canonical(item.url)
        or has(r"/(?:login|sign-in|newsletter)(?:/|$)", urlsplit(item.url).path)
    ):
        return Page(evidence=label + " awaiting dated registration")
    if has("Singapore", item.title) and (
        not item.location or has("shortlisted|confirmed|shared", item.location)
    ):
        item.location = "Singapore"
    if (
        firm == "Blackstone"
        and has(r"APAC", item.title)
        and has(r"virtual|online", item.title + " " + body)
    ):
        item.location = "Virtual APAC"
    if firm == "GIC" and not has("students?|undergraduates?", body):
        item.note = "Check student eligibility"
    if has(r"bilingual in English", body):
        item.note = "Check language requirements"
    return Page(
        items=[item],
        evidence=label + " open",
        checks=[(key, item.source, "open", item.deadline or item.date)] if key else [],
    )


def campus_rows(url, soup, day):
    """Do not infer eligibility from a university advertising to its own students."""
    out = Page()
    for row in soup.select("tr"):
        cells = row.select("td")
        if len(cells) != 4:
            continue
        when, title, audience, info = [c.get_text(" ", strip=True) for c in cells]
        if not organiser(title) or not has(
            r"\bNUS\b|all (?:Singapore|local) universit", audience
        ):
            continue
        link = cells[-1].select_one("a[href]")
        if not link or not has(r"register|apply|sign up", info):
            continue
        if not has(r"Singapore|Virtual|Online|APAC", title + " " + info):
            continue
        action = canonical(urljoin(url, link["href"]))
        if not action or action == canonical(url):
            continue
        place = (
            "Virtual APAC"
            if has("virtual|online", title + " " + info)
            else "Singapore"
            if has("Singapore", title + " " + info)
            else ""
        )
        if not place:
            continue
        detail = notice(
            Listing(
                title,
                "",
                action,
                action,
                " ".join((audience, info)),
                place,
                "event",
                iso(when),
            ),
            day,
        )
        out.items.extend(detail.items)
        out.checks.extend(detail.checks)
    return out


def award_page(url, soup, day=None):
    area = soup.select_one("main") or soup
    period = re.search(
        r"Application period for ARIA .{1,60}? is between ("
        + DATE
        + r")\s*[-–—]\s*("
        + DATE
        + ")",
        " ".join(area.stripped_strings),
        re.I,
    )
    if (
        day
        and period
        and iso(period[1])
        and iso(period[2])
        and not iso(period[1]) <= day.isoformat() <= iso(period[2])
    ):
        return Page(
            quiet=True,
            evidence=f"ARIA outside application period {iso(period[1])} to {iso(period[2])}",
        )
    for a in area.select("a[href]"):
        if not has("ARIA Application Form", a.get_text(" ", strip=True)):
            continue
        target = urljoin(url, a["href"])
        if urlsplit(target).hostname == "apc01.safelinks.protection.outlook.com":
            target = parse_qs(urlsplit(target).query).get("url", [""])[0]
        dest = urlsplit(target)
        if dest.hostname == "careers.a-star.edu.sg" and dest.path.startswith("/job/"):
            return Page(links=[target], evidence="ARIA form linked, checking vacancy")
    return Page()


def govtech(url, soup):
    area = soup.select_one("main") or soup
    body = " ".join(area.stripped_strings)
    close = re.search(
        r"internship applications (?:are )?(?:now )?open until (" + DATE + ")",
        body,
        re.I,
    )
    action = next(
        (
            a["href"]
            for a in area.select('a[href^="https://go.gov.sg/"]')
            if has("submit your application", a.get_text(" ", strip=True))
        ),
        "",
    )
    if close and iso(close[1]) and action:
        return Page(
            items=[
                Listing(
                    "GovTech Internships",
                    "GovTech",
                    action,
                    url,
                    body,
                    "Singapore",
                    "internship",
                    deadline=iso(close[1]),
                    official=True,
                )
            ]
        )
    if has("internship applications (?:are |have )?(?:now )?closed", body):
        return Page(quiet=True, evidence="GovTech applications closed")
    return Page()
