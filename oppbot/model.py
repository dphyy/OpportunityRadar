"""Listing fields, matching and edition-aware identity."""

import re
from dataclasses import asdict, dataclass
from datetime import date
from .eligibility import (
    MONTH,
    MONTHS,
    SPAN as MONTH_RANGE,
    contains,
    education,
    experience_fits,
    geography,
    full_time_job,
    schedule,
    relevant,
)
from .profile import configured, local_day
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from dateutil import parser
from .routes import JPM_EVENTS

EVENT = r"\b(insights?|discovery|discover|launchpad|futurefocus|possibilities series|future leaders program(?:me)?|explore hrt|accelerator|networking|coffee chat|office visit|open house|meetup|demo night|hackathon|hack&roll|datathon|competition|challenge|game night|career(?:s)?(?: and internships?)? fair|internship fair|employer talk|workshop|seminar|conference|webinar|trading game|spring week|early identification|friday hacks|career day|recruitment event|recruiting event)\b"
INTERN = r"\b(intern(?:s|ship|ships)?|industrial attachment|apprentice(?:ship)?|work.study)\b"
SG = r"\bsingapore\b|\bsgp?\b"
REMOTE = r"\b(remote|virtual|online|worldwide|global participation)\b"
DATE = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+20\d{2}|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d{2})"


def has(pattern, value):
    return bool(re.search(pattern, value, re.I))


def norm(value):
    return " ".join(re.findall(r"\w+", value.casefold()))


def canonical(url):
    p = urlsplit(url.strip())
    if p.scheme not in ("https", "http") or not p.hostname or p.username or p.password:
        return ""
    query = [
        (k, v)
        for k, v in parse_qsl(p.query)
        if not k.lower().startswith(("utm_", "mc_"))
        and k.lower() not in ("gh_src", "trk", "trackingid", "fbclid", "gclid")
    ]
    return urlunsplit(
        (
            p.scheme.lower(),
            p.netloc.lower(),
            p.path.rstrip("/") or "/",
            urlencode(sorted(query)),
            "",
        )
    )


def iso(value):
    match = re.search(DATE, value or "", re.I)
    if match:
        try:
            return parser.parse(match[0]).date().isoformat()
        except (ValueError, OverflowError):
            return ""
    return ""


@dataclass
class Listing:
    title: str
    company: str
    url: str
    source: str
    description: str = ""
    location: str = ""
    kind: str = ""
    date: str = ""
    deadline: str = ""
    req: str = ""
    employment: str = ""
    intake: str = ""
    note: str = ""
    official: bool = False
    category: str = ""

    def record(self):
        return asdict(self)


def match(item, purpose, today=None):
    return item if evaluate(item, purpose, today) else None


def matching_text(item):
    # Employers use narrow no-break spaces in dates and non-breaking
    # hyphens in full-time requirements. Preserve the original listing.
    return " ".join(
        " ".join((item.title, item.description, item.employment)).split()
    ).replace("\u2011", "-")


# People who run placements are employees. Keep "Product Manager Intern"
# distinct from "Internship Programme Manager" on mixed job boards.
INTERNSHIP_STAFF = re.compile(
    r"\bintern(?:ship)?s?\s+(?:(?:program(?:me)?s?|placement|recruitment|training)\s+)?"
    r"(?:co[ -]?ordinator|manager|officer|supervisor|recruiter|administrator|advisor|adviser|lead|director)\b",
    re.I,
)


def internship_posting(title, employment="", description=""):
    """Identify a placement even when the internship has full-time hours."""
    role = INTERNSHIP_STAFF.sub("", title)
    if has(INTERN + r"|\bsummer analyst\b", role + " " + employment.replace("_", " ")):
        return True
    if role != title:
        return False
    return has(
        r"\b(?:this (?:(?:role|position|opportunity) )?is (?:an? )?"
        r"(?:(?:full[ -]time|part[ -]time|paid|unpaid|temporary|summer|off[ -]cycle|"
        r"(?:\d{1,2}|three|six|twelve)[ -](?:months?|weeks?)) ){0,3}internship\b"
        r"|about the internship\s*:"
        r"|this internship (?:offers|provides|starts|runs|lasts|is(?! not part of)|will|requires)\b"
        r"|(?:we are|we['’]re) (?:seeking|hiring|recruiting|looking for) (?:an? |our )?(?:[\w-]+ ){0,3}intern\b"
        r"|as (?:an?|our) (?:[\w-]+ ){0,3}intern,? you (?:will|can)"
        r"|internship (?:period|duration|dates)\s*:)",
        INTERNSHIP_STAFF.sub("", description),
    )


def evaluate(item, purpose, today=None):
    """None rejects eligibility. A boolean retains eligible items and their rule verdict."""
    profile = configured()
    today = today or local_day()
    title, body = item.title, item.description
    text = matching_text(item)
    if not canonical(item.url) or not title or not item.company:
        return None
    # Pending digests cast nonempty date strings to PostgreSQL dates. Reject
    # malformed publisher data here before one row can block the entire batch.
    for value in (item.date, item.deadline):
        if value:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    return None
            except (TypeError, ValueError):
                return None
    # A university index can appear both as an Apply link and as its own
    # detail record. Check the final destination regardless of the parser.
    if has(
        r"/cdn-cgi/l/email-protection|/internship/[^/]+/resources/?$|/internship/resources/?$",
        urlsplit(item.url).path,
    ):
        return None
    if has(
        r"(?:applications?|registration|position|listing)s?\s+(?:are |is |now |have |has |been )*(?:closed|filled|expired)|no longer (?:accepting|available)|registration ended",
        text,
    ):
        return None
    if item.deadline and item.deadline < today.isoformat():
        return None
    # Keep the two existing delivery channels and their receipt identities.
    if not item.category:
        if item.kind in ("hackathon", "scholarship"):
            item.category = item.kind
        elif has(r"\bhackathon\b", title):
            item.category = "hackathon"
        elif has(r"\bscholarships?\b", title):
            item.category = "scholarship"
        elif item.kind == "event":
            item.category = "event"
        elif internship_posting(title, item.employment, body):
            item.category = "internship"
        elif item.kind == "job" or INTERNSHIP_STAFF.search(title):
            item.category = "job"
        elif has(EVENT, title):
            item.category = "event"
        elif (
            item.kind == "internship"
            and not full_time_job(item)
            and not has(
                r"graduate programme|experience/internship|through internships|apply.{0,25}internship.{0,32}instead|prior internship|previous internship",
                text,
            )
        ):
            item.category = "internship"
        elif item.employment or item.kind == "internship" or full_time_job(item):
            item.category = "job"
        else:
            return None
    if item.category not in profile.categories or not experience_fits(profile, item):
        return None
    item.kind = "event" if item.category in ("event", "hackathon") else "internship"
    if contains(item.company, profile.excluded_employers) or contains(
        text, profile.excluded_keywords
    ):
        return None
    notes = [item.note] if item.note else []
    if not geography(profile, item, text, notes) or not education(
        profile, item, text, today, notes
    ):
        return None
    if item.kind == "event":
        if item.date and item.date < today.isoformat():
            return None
        if not item.date and not item.deadline:
            # Archived calendars often keep "Register now" buttons indefinitely.
            # Require a dated edition or a current event month alongside the call to action.
            edition_years = [int(y) for y in re.findall(r"\b20\d{2}\b", title)]
            month = re.search(
                r"(?:event date|date|takes place|held in)\s*[:：]?\s*(?:end of |early |late |mid[- ]?)?("
                + MONTH
                + r")\s+(20\d{2})",
                body,
                re.I,
            )
            dated = any(year >= today.year for year in edition_years)
            if month:
                dated = (int(month[2]), MONTHS.index(month[1][:3].lower()) + 1) >= (
                    today.year,
                    today.month,
                )
            if (
                edition_years
                or month
                or has(r"past speakers|previous editions?|archive|recap", text)
            ) and not dated:
                return None
            if dated and not has(
                r"(?:(?:apply|register|sign up|book)\s+(?:here|now|today)|start application|accepting applications|registration (?:is )?open)",
                text,
            ):
                return None
        if not item.date:
            notes.append("Event date unconfirmed")
        if not item.date and "schedule" in profile.require_known:
            return None
    elif not schedule(profile, item, text, today, notes):
        return None
    if item.category in ("job", "scholarship"):
        notes.append(item.category.title())
    item.note = " · ".join(
        dict.fromkeys(part for note in notes for part in note.split(" · "))
    )
    return relevant(profile, item, text)


def edition(item):
    if item.kind == "event":
        return item.date or next(iter(re.findall(r"\b20\d{2}\b", item.title)), "")
    value = item.intake.lower()
    for index, month in enumerate(MONTH.split("|")):
        value = re.sub(r"\b(?:" + month + r")\b", MONTHS[index], value)
    return norm(value)


def programme_key(item):
    """Bridge employer and campus names without treating an index as an event."""
    if item.kind != "event":
        return ""
    for firm, pattern, label in (
        ("Goldman Sachs", "Asia Possibilities", "possibilities"),
        ("Goldman Sachs", "Engineering Academy", "engineering"),
        ("Goldman Sachs", "Quant Strats.*Insight Day", "strats"),
        ("Goldman Sachs", "Core & Operations.*Insight Day", "operations"),
        ("GIC", "discover gic", "discover"),
        ("GIC", "codetoimpact", "codetoimpact"),
        ("Blackstone", "APAC Future (?:Women )?Leaders", "leaders"),
        ("Visa", "Fintech Foundations", "foundations"),
    ):
        if item.company == firm and has(pattern, item.title):
            cycle = edition(item) or item.deadline[:4]
            if not cycle:
                return ""
            if label == "leaders" and has("women", item.title):
                label += "-women"
            if label == "possibilities":
                slot = re.search(r"session\s*#?(\d+)", item.title, re.I)
                if slot:
                    label += "-" + slot[1]
                elif not item.date:
                    label += "-" + norm(item.title)
            return "|".join(("event", "programme", firm, label, cycle))
    return ""


def keys(item):
    org, cycle = norm(item.company), edition(item)
    base = item.kind + "|"
    programme = programme_key(item)
    result = [programme] if programme else []
    if (
        item.kind == "event"
        and has(r"discover (?:citadel|singapore)", item.title)
        and has("citadel", item.title + " " + item.company)
        and has(SG, item.title + " " + item.location)
    ):
        year = re.search(r"20\d{2}", item.title + " " + item.date + " " + item.deadline)
        if year:
            # Also resolves the URL alias created by earlier Quant Challenges imports.
            result.append(
                "event|url|https://www.citadel.com/careers/programs-and-events/discover-citadel/singapore|"
                + year[0]
            )
    if item.company == "PwC" and item.req and item.kind == "internship" and cycle:
        # The same Workday requisition appears as "May to July" or "May - Jul".
        result.append(base + "pwc|" + item.req + "|" + cycle.replace(" to ", " "))
    if item.req:
        result.append(base + "req|" + org + "|" + item.req + "|" + cycle)
    # Greenhouse advertises one posting across two hostnames. Its board
    # and numeric ID distinguish separate openings with identical titles.
    posting = False
    for url in dict.fromkeys([item.url, item.source]):
        link = canonical(url)
        board = re.fullmatch(
            r"https://(?:job-)?boards\.greenhouse\.io/([\w-]+)/jobs/([0-9]+)/?(?:\?.*)?",
            link,
        )
        if board and item.kind == "internship":
            posting = True
            result.append("|".join([base + "greenhouse", board[1], board[2], cycle]))
        if link and url != JPM_EVENTS:
            result.append(base + "url|" + link + "|" + cycle)
    if org and cycle and item.location and not posting:
        title = norm(re.sub(MONTH_RANGE, "", item.title, flags=re.I))
        place = "singapore" if has(SG, item.location) else norm(item.location)
        result.append("|".join([base + "title", org, title, place, cycle]))
    return result
