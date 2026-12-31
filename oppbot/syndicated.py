"""Read recent public student directories with employer-hosted destinations."""

from datetime import date, datetime
import json
import re
from urllib.parse import urlsplit

from .model import MONTH, INTERN, SG, Listing, canonical, has, iso
from .page import Page
from .programmes import organiser

RAW = "https://raw.githubusercontent.com/"
QUANT = RAW + "quant-scraper/Quant-Internships-New-Grad-2027/main/README.md"
TECH = RAW + "quant-scraper/Big-Tech-Student-Roles/main/README.md"
NOTIFY = RAW + "notify-careers/"
DIRECTORIES = {QUANT, TECH} | {
    NOTIFY + name + "/main/README.md"
    for name in (
        "summer-2027-business-finance-internships-international",
        "off-season-2027-internships-international",
    )
}

# Identify the firm from its own application route. The tables use continuation
# arrows for repeated names and several firms use very similar role titles.
DESTINATIONS = {
    "www.citadel.com": ("Citadel", r"/careers/details/[^/]+"),
    "www.citadelsecurities.com": ("Citadel Securities", r"/careers/details/[^/]+"),
    "careers.shopee.sg": ("Shopee", r"/job-detail/[A-Za-z0-9-]+"),
    "apply.careers.microsoft.com": ("Microsoft", r"/careers/job/\d+"),
    "hdpc.fa.us2.oraclecloud.com": (
        "Goldman Sachs",
        r"/hcmUI/CandidateExperience/en/sites/CX_3001/job/\d+",
    ),
    "higher.gs.com": ("Goldman Sachs", r"/roles/\d+"),
    "blackstone.wd1.myworkdayjobs.com": (
        "Blackstone",
        r"/(?:en-US/)?Blackstone_Campus_Careers/job/.+",
    ),
    "visa.wd5.myworkdayjobs.com": ("Visa", r"/(?:en-US/)?Visa_Early_Careers/job/.+"),
    "pwc.wd3.myworkdayjobs.com": ("PwC", r"/(?:en-US/)?Global_Campus_Careers/job/.+"),
}


def pwc_req(url):
    dest = urlsplit(canonical(url))
    if dest.hostname != "pwc.wd3.myworkdayjobs.com" or dest.scheme != "https":
        return ""
    match = re.fullmatch(
        r"/(?:en-US/)?Global_Campus_Careers/job/Singapore(?:-[^/]*)?/[^/]+_(\d+WD)(?:-\d+)?",
        dest.path,
        re.I,
    )
    return match[1].upper() if match else ""


def full_year(title):
    return re.sub(
        rf"\b({MONTH})\s*[-–]\s*({MONTH}) (\d{{2}})\b",
        r"\1 - \2 20\3",
        title,
        flags=re.I,
    )


def directory(url, raw, day):
    # Reject stale snapshots even if their README still says "open".
    stamp = re.search(r"\bupdated:?\s+(20\d\d-\d\d-\d\d)", raw[:1400], re.I)
    if not stamp or not iso(stamp[1]):
        return Page(evidence="Missing directory update date")
    age = (day - date.fromisoformat(stamp[1])).days
    notify = url.startswith(NOTIFY)
    if age < -1 or age > (10 if notify else 3):
        return Page(evidence="Stale directory dated " + stamp[1])
    out = Page()
    employers = set()
    programmes = set()
    seen = set()
    section = ""
    for line in raw.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
        if not line.startswith("| "):
            continue
        cells = [
            c.strip().replace(r"\|", "|")
            for c in re.split(r"(?<!\\)\|", line.strip("| "))
        ]
        if len(cells) < 5:
            continue
        link = re.fullmatch(
            r"\[([^]]+)\]\((https://[^\s]+)\)", cells[3 if notify else 1]
        )
        if not link:
            continue
        title = cells[1] if notify else link[1]
        dest = canonical(link[2])
        parts = urlsplit(dest)
        if not notify and section != "internships":
            if (
                section == "programmes & insight weeks"
                and organiser(title)
                and parts.netloc in DESTINATIONS
            ):
                # Global rows (e.g. "Multiple locations") lack local dates and cannot
                # establish an open Singapore edition. Record for review only.
                programmes.add(title[:80])
            continue
        if not has(SG, cells[2]):
            continue
        firm, pattern = DESTINATIONS.get(parts.netloc, ("", ""))
        if not firm or not re.fullmatch(pattern, parts.path, re.I) or dest in seen:
            continue
        if not has(INTERN + r"|\bsummer analyst\b", title) or has(
            r"closed|expired|withdrawn|filled", line
        ):
            continue
        if firm in ("Blackstone", "Visa") and (
            age != 0
            or not has(
                rf"\b{day.strftime('%b')}[a-z]*\s+0?{day.day}\b|{day.isoformat()}",
                cells[-1],
            )
        ):
            # A refreshed README is not proof that an old Workday role reopened.
            # Keep it visible in the report only.
            programmes.add(title[:80])
            continue
        if firm == "PwC":
            if not re.match(
                r"/(?:en-US/)?Global_Campus_Careers/job/Singapore(?:-|/)", parts.path
            ):
                continue
            # A fresh index timestamp cannot renew a months-old row.
            try:
                posted = datetime.strptime(
                    cells[-1] + " " + str(day.year), "%b %d %Y"
                ).date()
                if posted > day:
                    posted = posted.replace(year=posted.year - 1)
            except ValueError:
                continue
            if (day - posted).days > 14:
                continue
            # The local campus board shortens years in month ranges.
            title = full_year(title)
        seen.add(dest)
        employers.add(firm)
        # A shared index is never a per-role alias. Keep the destination's
        # original slash and query and report provenance on the source row.
        out.items.append(
            Listing(
                title,
                firm,
                link[2],
                link[2],
                location=cells[2],
                req=pwc_req(dest) if firm == "PwC" else "",
                kind="internship",
                employment="Internship",
                note="Secondary listing · verify eligibility",
            )
        )
    if employers:
        out.evidence = f"Secondary listings updated {stamp[1]}: " + ", ".join(
            sorted(employers)
        )
    if programmes:
        out.evidence += " · unverified listings for review: " + ", ".join(
            sorted(programmes)[:5]
        )
    return out


def kaggle(soup, day):
    """Use the publisher's registration cutoff, never the later submission cutoff."""
    node = soup.select_one("[data-competitions]")
    if not node:
        return Page()
    rows = json.loads(node["data-competitions"])
    if not isinstance(rows, list):
        raise ValueError("Expected competitions")
    out = Page()
    seen = set()
    for row in rows:
        if row.get("platform") != "Kaggle":
            continue
        parts = urlsplit(row.get("url") or "")
        if parts.hostname != "www.kaggle.com" or not re.fullmatch(
            r"/competitions/[a-zA-Z0-9-]+/?", parts.path
        ):
            continue
        url = "https://www.kaggle.com" + parts.path.rstrip("/")
        cutoff = iso(row.get("registration-deadline"))
        if url in seen or not row.get("name") or not cutoff or cutoff < day.isoformat():
            continue
        seen.add(url)
        tags = " ".join(row.get("tags") or [])
        details = row.get("note") or ""
        if not has(
            r"finance|trading|forecasting|agents|classification|nlp|llm|regression|time.series|vision|machine learning|data science|deep learning",
            tags,
        ):
            continue
        if has(
            r"residents|restricted|only open|only for|invite.only|closed|cancelled|in.person",
            details,
        ):
            continue
        out.items.append(
            Listing(
                row["name"],
                "Kaggle",
                url,
                url,
                "Machine learning competition. " + tags + " " + details,
                "Online",
                "event",
                deadline=cutoff,
                note="Secondary listing · check Singapore eligibility",
            )
        )
    if out.items:
        out.evidence = "ML Contests secondary calendar, registration deadlines only"
    return out
