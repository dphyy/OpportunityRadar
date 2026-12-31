"""Hard constraints return False on conflicts. Missing evidence produces notes."""

import re
from datetime import date, timedelta
from dataclasses import replace
from urllib.parse import urlsplit
from .profile import boundary


def contains(text, terms):
    return any(
        re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", text, re.I) for t in terms
    )


EVENT_TERMS = (
    ("ai", "artificial intelligence"),
    ("ml", "machine learning"),
    ("nlp", "natural language processing"),
    ("ux", "user experience"),
    ("ui", "user interface"),
    ("fintech", "financial technology"),
    ("cybersecurity", "cyber security"),
)


def event_subjects(profile):
    """Let a career interest such as 'UX internships' also find a UX talk."""
    for phrase in profile.topics:
        for part in re.split(r"\s+(?:or|and)\s+|[/,&;]", phrase.casefold()):
            subject = re.sub(
                r"^(?:i(?:'m| am)? )?(?:interested in|looking for|seeking) (?:an? )?",
                "",
                part.strip(),
            )
            subject = re.sub(
                r"\s+(?:(?:full|part)[ -]time )?(?:interns?|internships?|jobs?|roles?|positions?|opportunities)$",
                "",
                subject,
            )
            for group in EVENT_TERMS:
                if subject in group:
                    yield from group
                    break
            else:
                if len(subject) >= 3 and subject not in {
                    "intern",
                    "internship",
                    "internships",
                    "job",
                    "jobs",
                    "work",
                    "role",
                    "roles",
                    "events",
                    "opportunities",
                    "full time",
                    "full-time",
                }:
                    yield subject


def relevant(p, item, text):
    if contains(item.company, p.preferred_employers):
        return True
    if contains(item.title, p.job_titles):
        return True
    if item.kind == "event":
        text = re.sub(
            r"\b(?:make (?:your |a )?|attendance )payments?\b", "", text, flags=re.I
        )
        if contains(text, event_subjects(p)):
            return True
    terms = p.industries + p.skills + p.keywords + p.interests
    if not p.topics:
        return not p.field_of_study or contains(text, [p.field_of_study])
    if contains(text, terms):
        return True
    # Long descriptions allow partial word overlap without an embedding model.
    for phrase in p.descriptions + p.interests:
        words = set(re.findall(r"\w{4,}", phrase.casefold())) - {
            "with",
            "about",
            "from",
            "that",
            "looking",
            "interested",
            "roles",
            "internship",
            "work",
            "using",
            "jobs",
            "seeking",
            "opportunities",
        }
        if (
            contains(text, [phrase])
            or len(words) >= 2
            and sum(contains(text, [word]) for word in words)
            >= max(2, (len(words) + 2) // 3)
        ):
            return True
    return False


def unknown(p, key, notes):
    notes.append("Confirm " + key)
    return key not in p.require_known


DEGREES = {
    "bachelor": r"undergrad(?:uate)?s?|bachelor(?:['’]?s)?",
    "master": r"master(?:['’]?s)?|msc|mba",
    "doctorate": r"ph\.?d|doctoral|doctorate",
    "diploma": r"diploma|polytechnic",
    "graduate": r"postgraduate|graduate(?=$| students?| degree| only)",
}


def degrees(text):
    return {
        k
        for k, pat in DEGREES.items()
        if re.search(r"\b(?:" + pat + r")\b", text, re.I)
    }


def education(p, item, text, today, notes):
    school = re.search(
        r"(?i:\b(?:only (?:open to|for)|exclusively for) ([\w.-]+) students)|(?<!\w)([A-Z]{2,12}) students only\b",
        text,
    )
    named = re.search(
        r"(?i:only open to|exclusively for|only for) ([\w.-]+(?: [\w.-]+){1,6}) students\b",
        text,
    )
    if school or named:
        required = named[1] if named else school[1] or school[2]
        if not degrees(required) and required.lower() not in (
            "final year",
            "first year",
            "penultimate year",
            "final-year",
            "first-year",
            "penultimate",
        ):
            if not p.university:
                notes.append("Confirm institution")
            elif not contains(p.university, [required]):
                return False
    levels = degrees(item.title) if re.search(r"intern", item.title, re.I) else set()
    for clause in re.split(r"[.;\n]", text):
        if re.search(
            r"\bonly\b|must (?:be|hold|have)|required|exclusively|(?:doctoral|phd) intern",
            clause,
            re.I,
        ):
            levels.update(degrees(clause))
    if levels:
        mine = degrees(p.degree_level)
        if mine & {"doctorate", "master"}:
            mine.add("graduate")
        if mine and not mine & levels:
            return False
        if not mine and not unknown(p, "degree", notes):
            return False
    elif "degree" in p.require_known:
        return False
    grad = re.search(
        r"\b(?:graduat(?:ion(?: date| year)?|ing|e)|class of)\s*[: ]*(?:in |of |between |from )?(before |after |by |on or after |on or before )?(?:[a-z]{3,9} )?(20\d{2})(?:\s*(?:and|to|[-–—/])\s*(?:[a-z]{3,9} )?(20\d{2}))?(\s+or (?:later|earlier|after|before))?",
        text,
        re.I,
    )
    year = p.graduation_year
    stage = re.search(r"\b(penultimate|final|first)[ -]year\b", text, re.I)
    if grad and year:
        low = int(grad[2])
        high = int(grad[3] or grad[2])
        qualifier = (grad[1] or grad[4] or "").strip().lower()
        if qualifier == "before":
            low, high = 0, low - 1
        elif qualifier == "after":
            low, high = low + 1, 9999
        elif qualifier in ("or later", "or after", "on or after"):
            high = 9999
        elif qualifier:
            low = 0
        if not low <= year <= high:
            return False
    elif (grad or stage) and not year:
        if not unknown(p, "graduation", notes):
            return False
    elif not grad and not stage and "graduation" in p.require_known:
        return False
    if (
        stage
        and year
        and not grad
        and not re.search(
            r"penultimate (?:or|and) final|final (?:or|and) penultimate", text, re.I
        )
    ):
        intake = re.search(
            r"\b(?:summer|spring|autumn|fall|winter|" + MONTH + r")\s+(20\d\d)",
            item.title,
            re.I,
        )
        ref = (
            int(item.date[:4])
            if item.date
            else int(intake[1])
            if intake
            else today.year
        )
        delta = year - ref
        if stage[1].lower() == "final" and delta not in (0, 1):
            return False
        if stage[1].lower() == "penultimate" and delta not in (1, 2):
            return False
        notes.append("Check graduation eligibility")
    if (
        year
        and (
            start := re.search(
                r"start full[ -]time (?:in |from )?(?:[a-z]+ )?(20\d\d)", text, re.I
            )
        )
        and int(start[1]) < year
    ):
        return False
    return True


# Early career includes internships and roles requiring at most two years.
# Read the lower end of a range. A preference is not a minimum requirement.
SENIOR_TITLE = re.compile(
    r"\b(?:senior|sr|principal|director|head of|vice president|vp|svp|chief|"
    r"experienced|mid[ -]?(?:level|senior)|staff (?:software |data )?(?:engineer|scientist)|"
    r"portfolio manager|country representative|manager|lead)\b",
    re.I,
)
EXPERIENCE_DURATION = re.compile(
    r"\b(?P<low>\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten)"
    r"(?:\s*(?:-|–|—|to)\s*\d{1,2})?\s*\+?\s*(?P<unit>years?|yrs?|months?)\b",
    re.I,
)
EXPERIENCE_AFTER = re.compile(
    r"^(?:[’']s?)?(?:[ -]+[\w+#/-]+){0,6}[ -]+experience\b|"
    r"^\s+(?:in|as)\s+(?:a |an )?(?:similar|related|relevant|comparable)\s+(?:role|position|field)\b"
)
EXPERIENCE_BEFORE = re.compile(
    r"\bexperience(?: required| needed| of)?\s*[:\-]?\s*(?:at least |minimum (?:of )?)?$"
)
OPTIONAL_EXPERIENCE = re.compile(
    r"\b(?:preferred|preferably|desirable|optional|a plus|nice to have|not (?:strictly )?required|an advantage)\b"
)


def experience_fits(profile, item):
    if profile.experience == "any" or item.category not in ("job", "internship"):
        return True
    if item.category == "job" and SENIOR_TITLE.search(item.title):
        if not re.search(
            r"\b(?:trainee|apprentice|entry[ -]level|fresh graduate|junior|graduate programme)\b",
            item.title,
            re.I,
        ):
            return False
    # A preferred skill in the next clause must not erase a mandatory minimum.
    for clause in re.split(r"[.,;\n•]", item.description.casefold()):
        for m in EXPERIENCE_DURATION.finditer(clause):
            low = m["low"]
            months = m["unit"].startswith("month")
            if low.isdecimal():
                if int(low) <= (24 if months else 2):
                    continue
            elif months or low in ("one", "two"):
                continue
            before, after = clause[: m.start()], clause[m.end() :]
            if not (EXPERIENCE_AFTER.search(after) or EXPERIENCE_BEFORE.search(before)):
                continue
            if re.search(
                r"(?:up to|less than|at most|no more than|under|maximum(?: of)?)\s*$",
                before,
            ):
                continue
            if re.search(
                r"\b(?:(?:our |the )?(?:company|team|firm|organisation|mentor|mentors|experts)|we) "
                r"(?:with|has|have|brings?|offers?|holds?|shares?) (?:over |more than |combined )?$",
                before,
            ):
                continue
            if OPTIONAL_EXPERIENCE.search(clause) and not re.search(
                r"\b(?:minimum|must|at least|mandatory|requires?|(?<!not )required)\b",
                clause,
            ):
                continue
            return False
    return True


SG_PLACES = ("Singapore", "SG", "SGP")
REMOTE_SCOPE = re.compile(
    r"\b(?:worldwide|global participation|anywhere|all countries|APAC|Asia Pacific)\b",
    re.I,
)


def geography(p, item, text, notes):
    """Singapore is a hard scope even for custom sources and old broad profiles."""
    loc = item.location.strip()
    if not loc and (
        m := re.search(r"(?:location|venue)\s*:\s*([^.;\n]+)", item.description, re.I)
    ):
        loc = item.location = m[1].strip()
    combined = loc + " " + text
    remote = bool(
        re.search(
            r"\b(?:remote|virtual|online|worldwide)\b", loc + " " + item.title, re.I
        )
        or re.search(r"\b(?:fully remote|remote only|work from home)\b", text, re.I)
    )
    hybrid = bool(re.search(r"\bhybrid\b", combined, re.I))
    if hybrid and not p.hybrid or remote and p.remote == "exclude":
        return False
    if p.remote == "only" and not remote:
        return False
    # A city in an employer biography is not the position's location.
    if re.search(
        r"\b(?:except|excluding|excludes|not (?:available|open) (?:in|to)|outside (?:of )?) "
        r"(?:residents of |applicants (?:from|in) )?singapore\b|"
        r"\bsingapore(?: residents| applicants)? (?:are |is )?(?:not eligible|excluded)\b",
        combined,
        re.I,
    ):
        return False
    if remote:
        residency = re.search(
            r"\b(?:must (?:reside|live|be based) in|restricted to|open only to residents of)\s+([^.;,\n]+)",
            text,
            re.I,
        )
        if residency and not contains(residency[1], SG_PLACES):
            return False
        region = re.sub(
            r"\b(remote|virtual|online|only|hybrid)\b", "", loc, flags=re.I
        ).strip(" ·(),-/")
        if region:
            if not contains(region, SG_PLACES) and not REMOTE_SCOPE.search(region):
                return False
        elif not (
            contains(item.title, SG_PLACES)
            or REMOTE_SCOPE.search(item.title)
            or re.search(
                r"\b(?:open to|based in|work from|reside in|remote (?:in|from)|available (?:in|to)|online for|eligible (?:in|from)) "
                r"(?:applicants (?:from|in) )?(?:singapore|sg|apac|asia pacific|anywhere)\b|"
                r"\bsingapore (?:residents|applicants|students|citizens) (?:are )?(?:eligible|welcome|only|can apply)\b|"
                r"\b(?:worldwide (?:remote|participation)|remote worldwide|global participation|open worldwide)\b",
                text,
                re.I,
            )
        ):
            return False
    elif loc:
        if not contains(loc, SG_PLACES):
            return False
        if p.cities and not contains(loc, p.cities):
            if loc.casefold() not in ("singapore", "sg", "sgp") or not unknown(
                p, "location", notes
            ):
                return False
    elif not contains(item.title, SG_PLACES):
        # A local index can omit a precise venue. Flag this for confirmation.
        if urlsplit(item.source).hostname not in (
            "www.internsg.com",
            "internsg.com",
            "www.nus.edu.sg",
            "nus.edu.sg",
        ) or not unknown(p, "location", notes):
            return False
    auth = re.search(
        r"(?:authori[sz](?:ed|ation)|right|eligible) to work in ([\w -]+)|(?:no (?:visa )?sponsorship|work (?:authori[sz]ation|permit) required)",
        text,
        re.I,
    )
    if auth:
        if p.work_authorisation is None:
            if not unknown(p, "authorisation", notes):
                return False
        elif not p.work_authorisation:
            return False
        elif auth[1] or loc and not remote:
            if not contains(auth[1] or loc, p.work_authorisation):
                return False
        elif not unknown(p, "authorisation", notes):
            return False
    elif "authorisation" in p.require_known:
        return False
    return True


MONTH = r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
SPAN = rf"\b({MONTH})\s*(20\d{{2}})?\s*(?:[-–—/]|to|through)\s*({MONTH})\s*,?\s*(20\d{{2}})\b"
ISO = r"\d{4}-\d{2}(?:-\d{2})?"


FULL_TIME = r"\bfull[ _‐‑–-]?time\b"
PART_TIME = r"\bpart[ _‐‑–-]?time\b"


def full_time_job(item):
    """Require evidence about the actual vacancy, not a later conversion."""
    labels = item.title + " " + item.employment
    if re.search(r"\b(?:not|no) " + FULL_TIME, labels, re.I):
        return False
    # An explicit part-time title or employment field wins over conflicting
    # metadata. A field offering both arrangements still permits full-time.
    full = FULL_TIME + r"(?!\s+(?:students?|studies|courses?|conversion)\b)"
    for field in (item.title, item.employment):
        if re.search(PART_TIME, field, re.I) and not re.search(full, field, re.I):
            return False
    if re.search(
        PART_TIME + r"(?:\s+(?:role|job|position|work|hours))?\s+only\b",
        labels + " " + item.description,
        re.I,
    ):
        return False
    if re.search(full, labels, re.I):
        return True
    return bool(
        re.search(
            r"(?:\b(?:employment(?: type)?|work(?:ing)? hours|job type|position type|schedule|commitment)\s*[:–-]\s*"
            r"|\bthis (?:is|role is|position is|job is) (?:a )?"
            r"|(?:^|[.\n;•])\s*)"
            + FULL_TIME
            + r"(?:\s+(?:role|position|employment|job|hours|schedule|work)\b"
            r"(?!\s+(?:may|might|could|after|upon|following|possible|conversion)\b)"
            r"|\s*(?:$|[.,;•\n|]))",
            item.description,
            re.I,
        )
    )


def schedule(p, item, text, today, notes):
    part = bool(
        re.search(PART_TIME, text, re.I)
        and not re.search(
            r"(?:no|cannot accommodate) part.time|part.time (?:is )?not (?:available|accepted)",
            text,
            re.I,
        )
    )
    full = bool(re.search(FULL_TIME, text, re.I))
    if item.category == "job" and p.full_time_jobs_only:
        if not full_time_job(item):
            return False
        # Part-time hours and windows belong to the internship choice.
        p = replace(p, part_time="exclude", part_time_windows=())
        part, full = False, True
    if (
        part
        and not full
        and p.part_time == "exclude"
        or full
        and not part
        and p.part_time == "only"
    ):
        return False
    if p.part_time == "only" and re.search(
        r"no part.time|part.time (?:is )?not (?:available|accepted)", text, re.I
    ):
        return False
    if p.part_time == "only" and not part:
        notes.append("Confirm part-time option")
    flexible = part and p.part_time != "exclude" and not p.part_time_windows
    ranges = []
    for m in re.finditer(rf"({ISO})\s*(?:to|through|–|—| - )\s*({ISO})", text, re.I):
        try:
            ranges.append((boundary(m[1]), boundary(m[2], True), m[0]))
        except ValueError:
            notes.append("Confirm dates")
    alternatives = {}

    def later(m):
        alternatives[m[1]] = m[0]
        return m[1]

    text = re.sub(
        rf"\b(?:{MONTH})\s*/\s*((?:{MONTH})\s+20\d{{2}}\s+(?:to|through)\s+(?:{MONTH})\s+20\d{{2}})",
        later,
        text,
        flags=re.I,
    )
    for m in re.finditer(SPAN, text, re.I):
        a, b = (MONTHS.index(v[:3].lower()) + 1 for v in (m[1], m[3]))
        year = int(m[4])
        ranges.append(
            (
                date(int(m[2] or year - (a > b)), a, 1),
                boundary(f"{year}-{b:02}", True),
                alternatives.get(m[0], m[0]),
            )
        )
    if (
        item.date
        and not ranges
        and re.fullmatch(ISO, item.date)
        and len(item.date) == 10
    ):
        try:
            start = date.fromisoformat(item.date)
        except ValueError:
            return unknown(p, "schedule", notes)
        duration = re.search(r"\b(\d{1,3}) weeks", item.intake)
        end = start + timedelta(weeks=int(duration[1]), days=-1) if duration else start
        ranges.append((start, end, item.intake or item.date))
    if p.part_time_windows and part and p.part_time != "exclude":
        p = replace(p, windows=p.part_time_windows)
    if ranges:
        valid = [
            label
            for start, end, label in ranges
            if start <= end
            and end >= today
            and (flexible or p.fits(start.isoformat(), end.isoformat()))
        ]
        if not valid:
            return False
        item.intake = valid[0]
    else:
        term = re.search(
            r"\b(summer|spring|autumn|fall|winter|h1|h2)\s*[- ]?(20\d\d)\b",
            re.sub(
                r"\b(20\d\d) (summer|spring|fall|winter|autumn)\b",
                r"\2 \1",
                text,
                flags=re.I,
            ),
            re.I,
        )
        if term:
            item.intake = term[0]
            same = [w for w in p.windows if w.type == term[1].lower()]
            if int(term[2]) < today.year or (
                not flexible
                and p.windows
                and not any(
                    w.start[:4] <= term[2] <= w.end[:4] for w in same or p.windows
                )
            ):
                return False
        if not unknown(p, "schedule", notes):
            return False
    if part and p.part_time != "exclude":
        item.intake = "Part-time" + (" · " + item.intake if item.intake else "")
        if not re.search(r"\d+\s*(?:hours?|days?)\s*(?:/|per|a)\s*week", text, re.I):
            notes.append("Weekly hours unspecified")
    length = re.search(
        r"(\d+)[ -]months?(?:long)? \(?full[ -]time|full[ -]time(?: internship)? for (?:at least )?(\d+) months?",
        text,
        re.I,
    )
    if length and not flexible and p.windows:
        months = int(length[1] or length[2])
        if all(
            (int(w.end[:4]) - int(w.start[:4])) * 12
            + int(w.end[5:7])
            - int(w.start[5:7])
            + 1
            < months
            for w in p.windows
        ):
            return False
    return True
