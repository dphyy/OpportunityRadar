"""Publisher-specific public indexes, detail records and programme status."""

import json
import re
from .page import Page
from .programmes import closing_date, notice, organiser
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from .model import DATE, EVENT, SG, Listing, canonical, has, iso

CITADEL = (
    "https://www.citadel.com/careers/programs-and-events/discover-citadel/singapore/"
)
QUANT_LIST = "https://raw.githubusercontent.com/KonstantinRogozhkin/awesome-quant-competitions/main/README.md"


def quant_list(raw):
    # The directory's first date can represent another region. Only use an
    # edition whose Singapore date and eligibility were confirmed by both
    # the employer and the corresponding university announcement.
    # https://nus.edu.sg/cfg/events/details/4508
    rows = [
        line
        for line in raw.splitlines()
        if line.startswith("| [Discover Citadel & Citadel Securities 2027]")
    ]
    if not any("Applications open" in line for line in rows):
        return Page()
    for line in rows:
        if (
            "[Rules](https://www.citadel.com/careers/programs-and-events/discover-citadel/)"
            not in line
        ):
            continue
        cutoff = re.search(r"Reg: .(20\d\d-\d\d-\d\d)", line)
        if not cutoff or cutoff[1] != "2027-01-29":
            continue
        item = Listing(
            "Discover Citadel & Citadel Securities 2027",
            "Citadel × Citadel Securities",
            CITADEL,
            QUANT_LIST,
            "Singapore residents aged 18 or older, graduation between December 2028 and June 2030.",
            "Singapore",
            "event",
            deadline=cutoff[1],
            note="Late February · age 18+",
        )
        return Page(
            items=[item],
            evidence="secondary: Discover Citadel Singapore 2027, deadline "
            + cutoff[1],
        )
    return Page()


def apple(url, soup):
    if urlsplit(url).path.endswith("/search"):
        links = list(
            dict.fromkeys(
                urljoin(url, a["href"])
                for a in soup.select('a[href*="/details/"], a[rel~="next"][href]')
            )
        )
        return Page(links=links, indexed=bool(links))
    if "/details/" not in urlsplit(url).path:
        return Page()
    for script in soup.select("script"):
        marker = "window.__staticRouterHydrationData = JSON.parse("
        if marker not in script.get_text():
            continue
        # Decode the two JSON layers without evaluating page JavaScript.
        encoded, _ = json.JSONDecoder().raw_decode(
            script.get_text().split(marker, 1)[1].lstrip()
        )
        data = json.loads(encoded).get("loaderData", {}).get("jobDetails") or {}
        job = data.get("jobsData") or {}
        description = " ".join(
            job.get(k) or ""
            for k in (
                "jobSummary",
                "description",
                "minimumQualifications",
                "preferredQualifications",
            )
        )
        place = ", ".join(loc.get("name", "") for loc in job.get("locations", []))
        if not (
            job.get("postingTitle")
            and job.get("reqId")
            and description.strip()
            and place
        ):
            return Page()
        return Page(
            items=[
                Listing(
                    job["postingTitle"],
                    "Apple",
                    url,
                    url,
                    description,
                    place,
                    "internship",
                    req=job["reqId"],
                    official=True,
                )
            ]
        )
    return Page()


def sc_job(url, soup):
    area = soup.select_one("main") or soup.select_one("#content") or soup
    title = area.find("h1")
    body = " ".join(area.stripped_strings)
    number = re.search(r"Requisition Number:\s*(\d+)", body, re.I)
    close = re.search(r"Posting End Date:\s*(\d{2}/\d{2}/\d{4})", body, re.I)
    loc = re.search(r"Job Location:\s*([^,]+),", body, re.I)
    if not (
        title
        and number
        and loc
        and area.select_one('a[href*="/talentcommunity/apply/"]')
    ):
        return Page()
    deadline = (
        datetime.strptime(close[1], "%d/%m/%Y").date().isoformat() if close else ""
    )
    return Page(
        items=[
            Listing(
                title.get_text(" ", strip=True),
                "Standard Chartered",
                url,
                url,
                body,
                loc[1],
                "internship",
                deadline=deadline,
                req=number[1],
                official=True,
            )
        ]
    )


def signup(area, url):
    for a in area.select("a[href]"):
        dest = canonical(urljoin(url, a["href"]))
        if (
            dest
            and dest != canonical(url)
            and a.get("aria-disabled") != "true"
            and has(
                r"^(apply|register|sign up|start application|get (?:your )?delegate pass)\b",
                a.get_text(" ", strip=True),
            )
        ):
            return dest
    return ""


def employer_event(url, soup, publisher, day):
    host = urlsplit(url).hostname
    area = soup.select_one("main") or soup.select_one("#content") or soup.body or soup
    for el in area.select("nav, footer, [role=contentinfo], script, style"):
        el.decompose()
    title = area.find("h1")
    body = " ".join(" ".join(area.stripped_strings).split())
    action = signup(area, url)
    if host == "www.imc.com":
        if not has(r"\bLaunchpad\b", body):
            return Page()
        close = re.search(r"Applications close:\s*([A-Za-z]+ 20\d\d)", body, re.I)
        if close and has(r"no jobs found|there are currently no jobs available", body):
            return Page(
                quiet=True,
                evidence="IMC Launchpad APAC: no openings, closing month " + close[1],
            )
        # Follow the two stream-specific job records. The overview can retain
        # stale Apply links from an old edition after the application closes.
        jobs = [
            urljoin(url, a["href"])
            for a in area.select('a[href*="/careers/jobs/"]')
            if has(r"^apply", a.get_text(strip=True))
        ]
        return Page(links=list(dict.fromkeys(jobs)), indexed=bool(jobs))
    if not title:
        return Page(evidence="Missing event heading")
    name = title.get_text(" ", strip=True)
    campus = host in ("nus.edu.sg", "www.nus.edu.sg")
    if (
        campus
        and has(
            r"^(?:APAC Quant Strats|The Core & Operations) Virtual Insight Day", name
        )
        and has("Goldman Sachs", body)
    ):
        name = "Goldman Sachs " + name
    if campus and not organiser(name):
        publisher = next(
            (
                brand
                for brand in (
                    "Point72",
                    "HSBC",
                    "Barclays",
                    "Citi",
                    "IMC",
                    "Capital Group",
                )
                if has(r"\b" + brand + r"\b", name)
            ),
            "NUS CFG",
        )
    if host == "www.goldmansachs.com" and not has("Goldman Sachs", name):
        name = "Goldman Sachs " + name
    if host == "gic.careers" or has(r"\bGIC\b|CODETOIMPACT", name):
        if not organiser(name) and not (
            has(r"student|undergraduate|university", body)
            and has(r"career|recruit|internship|networking|hackathon", name)
        ):
            return Page(evidence="No GIC student recruiting signal")
        publisher = "GIC"
    campus_talk = campus and has(
        r"banking 101|trading 101|trading sim|citi on campus|point72.+(?:market intelligence|academy)|inside fintech hiring|fintech youth day|breaking into quant",
        name,
    )
    if (
        not campus_talk
        and not organiser(name)
        and not has(
            EVENT
            + r"|immersion|find your fit|career talk|recruitment talk|information session|campus talk|industry talk",
            name,
        )
    ):
        return Page()
    if not organiser(name) and has(
        r"(?:registrations?|applications?) (?:are |is |now |have )*(?:closed|ended)",
        body,
    ):
        return Page(quiet=True, evidence=name[:95] + " closed")
    if host in ("gic.careers", "www.goldmansachs.com"):
        date = iso(body[:220]) if host == "gic.careers" else ""
        place = "Singapore" if has(SG, body[:500]) else ""
        # Online assessments and briefing materials are not the event venue.
        virtual = has(r"virtual|online", name) or has(
            r"(?:location|venue|held|conducted|takes place|[ap]m)\s*:?\s*(?:virtual|online)\b|(?:virtual|online) (?:session|event|programme)",
            body,
        )
        if virtual and has("APAC|Asia Possibilities|Singapore|Asia Pacific", body):
            place = "Virtual APAC"
    else:
        date_match = re.search(r"\bDate:\s*(?:\w+day,?\s+)?(" + DATE + ")", body, re.I)
        date = iso(date_match[1]) if date_match else ""
        place_match = re.search(
            r"(?:event )?(?:location|venue):\s*(.{1,90}?)(?=\s+(?:Industry|Eligibility|Time|Date|Faculties):|$)",
            body,
            re.I,
        )
        place = place_match[1] if place_match else ""
        if has("NUS|kent ridge|careerspace|Yusof Ishak House", place) or has(
            "National University of Singapore", name
        ):
            place = "Singapore"
        if has("online|virtual", place) and has(
            r"\b(?:Asia Possibilities|APAC|Singapore|NUS students)\b", name + " " + body
        ):
            place = "Virtual APAC"
        for pattern, firm in (
            (r"Goldman Sachs|Asia Possibilities", "Goldman Sachs"),
            (r"Explore HRT|Hudson River Trading", "Hudson River Trading"),
            (r"Citadel", "Citadel × Citadel Securities"),
            (r"IMC Launchpad", "IMC"),
        ):
            if has(pattern, name):
                publisher = firm
                break
    if organiser(name):
        direct = next(
            (
                canonical(urljoin(url, a["href"]))
                for a in area.select("a[href]")
                if has(
                    r"^(?:direct )?(?:application|registration) link",
                    a.get_text(" ", strip=True),
                )
                and a.get("aria-disabled") != "true"
            ),
            "",
        )
        action = direct or action
        if not action:
            # Some archived NUS pages use the actual link as anchor text.
            action = next(
                (
                    canonical(a["href"])
                    for a in area.select("a[href]")
                    if a.get_text(strip=True).startswith("https://")
                    and has(
                        r"registration link|application link",
                        a.parent.get_text(" ", strip=True),
                    )
                ),
                "",
            )
        if (
            has(r"only shared with shortlisted", place)
            and has(r"visa fintech foundations", name)
            and has("Singapore", body)
        ):
            place = "Singapore"
        return notice(
            Listing(
                name,
                publisher,
                action,
                url,
                body,
                place,
                "event",
                date,
                official=host in ("gic.careers", "www.goldmansachs.com"),
            ),
            day,
        )
    deadline = closing_date(body)
    if campus and any(d and d < day.isoformat() for d in (date, deadline)):
        return Page(quiet=True, evidence=f"{name[:75]} closed {deadline or date}")
    if not action or not (date or deadline):
        return Page()
    return Page(
        items=[
            Listing(
                name,
                publisher,
                action,
                url,
                body,
                place,
                "event",
                date,
                deadline,
                note="Excludes NUS Business School"
                if has(r"excl(?:\.|uding) NUS Business School", body)
                else "",
                official=host == "gic.careers",
            )
        ]
    )


def festival(url, soup):
    area = soup.select_one("main") or soup
    if urlsplit(url).path == "/":
        links = [
            urljoin(url, a["href"])
            for a in area.select("a[href]")
            if has(r"get your pass now", a.get_text(" ", strip=True))
        ]
        return Page(links=list(dict.fromkeys(links)))
    body = " ".join(area.stripped_strings)
    info = re.search(
        r"Singapore FinTech Festival (20\d{2}).{0,35}?(\d{1,2})\s*[–-]\s*\d{1,2}\s+([A-Za-z]+) (20\d{2})",
        body,
        re.I,
    )
    link = signup(area, url)
    if (
        not info
        or info[1] != info[4]
        or urlsplit(link).hostname != "registration.gftn.co"
    ):
        return Page()
    date = iso(" ".join((info[2], info[3], info[4])))
    if not date:
        return Page()
    price = re.search(r"Delegate Pass at (SGD [\d,]+)", body)
    return Page(
        items=[
            Listing(
                "Singapore FinTech Festival " + info[1],
                "Singapore FinTech Festival",
                link,
                url,
                "Fintech conference",
                "Singapore",
                "event",
                date,
                note=price[1] + " delegate pass" if price else "Paid delegate pass",
                official=True,
            )
        ]
    )


def explore_hrt(item, published):
    """Use the Singapore session, anchored to publication rather than crawl time."""
    session = re.search(
        r"\bSingapore\s*:\s*([A-Za-z]+)\s+(\d{1,2})\s*[-–—]\s*(?:([A-Za-z]+)\s+)?(\d{1,2})(?:,?\s+(20\d{2}))?",
        item.description,
        re.I,
    )
    if not session or not (session[5] or published):
        return None
    year = int(session[5] or published[:4])
    start = f"{session[1]} {session[2]}"
    first = iso(f"{start}, {year}")
    if not first:
        return None
    if not session[5] and first < published:
        first = iso(f"{start}, {year + 1}")
    if not first:
        return None
    item.date = first
    item.kind = "event"
    item.title = "Explore HRT Singapore"
    item.location = "Singapore"
    item.note = "Through " + (session[3] or session[1]) + " " + session[4]
    if not session[5]:
        item.note += " · Year inferred from posting"
    if has(r"first 1-2 years", item.description):
        item.note += " · University years 1–2"
        if has("full.time students", item.description):
            item.note += " (full-time)"
        if has("Maths, CS, Stats, Physics", item.description):
            item.note += " · Maths, CS, Stats, Physics or related"
    return item


def bank_calendar(raw, publisher, source, plain):
    """The public careers calendar supplies day-first dates and signup URLs."""
    rows = json.loads(raw)["events"]
    if not isinstance(rows, list):
        raise ValueError("Missing events array")
    out = Page()
    visible = [row for row in rows if row.get("showEvent") == "Yes"]
    if not visible:
        return Page(quiet=True, evidence="No published events")
    for row in visible:
        link = canonical(row.get("signup_link") or row.get("online_academy_url") or "")
        title = row.get("event_name")
        if not link or not title or not row.get("date_start"):
            continue
        try:
            date = datetime.strptime(row["date_start"], "%d/%m/%Y").date().isoformat()
            cutoff = (
                datetime.strptime(row["signup_deadline"], "%d/%m/%Y").date().isoformat()
                if row.get("signup_deadline")
                else ""
            )
        except ValueError:
            continue
        location = " ".join(
            filter(
                None,
                (
                    row.get("city"),
                    row.get("country"),
                    row.get("location_name"),
                    row.get("participating_region"),
                ),
            )
        )
        out.items.append(
            Listing(
                title,
                publisher,
                link,
                source,
                plain(row.get("external_description")),
                location,
                "event",
                date,
                cutoff,
                official=True,
            )
        )
    return out


def hacker_events(url, soup, publisher):
    """Use the dated announcement and retain campus-specific signup options."""
    path = urlsplit(url).path
    if not path.strip("/"):
        links = {
            urljoin(url, a["href"])
            for a in soup.select("a[href]")
            if re.search(r"/20\d\d/\d+/(friday-hacks|hackerschool)-", a["href"])
        }
        return Page(links=sorted(links, reverse=True), indexed=bool(links))
    article = soup.select_one("article")
    if not article or not article.select_one("h1"):
        return Page()
    body = " ".join(article.stripped_strings)
    when = re.search(
        r"Date(?:/Time)?\s*:\s*(?:[A-Za-z]+,?\s+)?([A-Za-z]+\s+\d{1,2})(?:,?\s+(20\d\d))?\b",
        body,
        re.I,
    )
    if not when:
        return Page()
    day = iso(when[1] + ", " + (when[2] or path.split("/")[1]))
    if not day:
        return Page()
    campus = next(
        (a for a in article.select("a[href]") if has("nusync", a.get_text())), None
    )
    link = canonical(urljoin(url, campus["href"])) if campus else url
    return Page(
        items=[
            Listing(
                article.h1.get_text(" ", strip=True),
                publisher,
                link or url,
                url,
                body,
                "Singapore",
                "event",
                day,
            )
        ]
    )
