"""Follow public campus calendar assets as text. Never execute publisher code."""

import re
from datetime import datetime
from bs4 import BeautifulSoup
from urllib.parse import urlsplit, urljoin
from .model import canonical, has, iso, Listing
from .programmes import closing_date, PRIORITY
from .page import Page
from .routes import CFG, IDS, CFG_FEED
import json


def calendar_script(url):
    dest = urlsplit(url)
    return dest.scheme == "https" and (
        dest.netloc in ("www.nus.edu.sg", "nus.edu.sg")
        and dest.path.endswith("/cfg-event.min.js")
        or dest.netloc == "ids.nus.edu.sg"
        and bool(re.search(r"/seminars_[A-Za-z0-9]+\.js$", dest.path))
    )


def published_assets(url, soup):
    return list(
        dict.fromkeys(
            link
            for tag in soup.select("script[src]")
            if calendar_script(link := canonical(urljoin(url, tag["src"])))
            and urlsplit(link).hostname == urlsplit(url).hostname
        )
    )[:1]


# The institute publishes an array of flat objects in a dated JavaScript file.
# Read only literal fields. Never evaluate functions, templates or expressions.
FIELD = re.compile(
    r"""(?:^|[,{])\s*["']?(name|dateTime|location|link|description)["']?\s*:\s*"""
    r"""(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|`([^`]+)`)""",
    re.S,
)


def seminar_date(text):
    stamp = iso(text)
    if stamp:
        return stamp
    local = re.search(r"\b(\d{1,2}/\d{1,2}/20\d\d)\b", text)
    if local:
        try:
            return datetime.strptime(local[1], "%d/%m/%Y").date().isoformat()
        except ValueError:
            pass
    return ""


def seminars(raw, day):
    page = Page()
    count = dated = past = 0
    seen = set()
    for block in re.split(r"""(?=\{\s*["']?name["']?\s*:)""", raw)[1:]:
        count += 1
        fields = {}
        for m in FIELD.finditer(block[:24000]):
            value = next(x for x in m.groups()[1:] if x is not None)
            fields.setdefault(
                m[1],
                value.replace(r"\/", "/")
                .replace(r"\'", "'")
                .replace(r"\"", '"')
                .strip(),
            )
        title = fields.get("name", "")
        when = seminar_date(fields.get("dateTime", ""))
        if not when or not title:
            continue
        dated += 1
        if when < day.isoformat():
            past += 1
            continue
        link = fields.get("link", "")
        if not link or link.startswith(("#", "?")) or "${" in link:
            continue
        target = canonical(urljoin(IDS, link))
        if (
            not target
            or target == IDS
            or not urlsplit(target).path.strip("/")
            or (when, target) in seen
        ):
            continue
        venue = fields.get("location", "")
        if has(r"\bNUS\b|kent ridge|school of computing|university town", venue):
            venue = "Singapore"
        elif has("zoom|online|virtual", venue):
            venue = "Online · Singapore"
        elif not has("Singapore", venue):
            continue
        body = BeautifulSoup(fields.get("description", ""), "html.parser").get_text(
            " ", strip=True
        )
        if has(
            r"withdrawn|cancelled|sold out|registration (is )?closed",
            title + " " + body,
        ):
            continue
        seen.add((when, target))
        page.items.append(
            Listing(
                title,
                "NUS Institute of Data Science",
                target,
                target,
                body,
                venue,
                "event",
                when,
                closing_date(body),
                note="Check registration and eligibility",
            )
        )
    page.quiet = bool(dated and past == dated == count)
    page.evidence = f"IDS seminars: {count} cards, {dated} dated, {past} past, {len(page.items)} with upcoming details"
    return page


def calendar_data(url, raw, day):
    if urlsplit(url).hostname == urlsplit(IDS).hostname:
        return seminars(raw, day)
    return campus_links(raw)


def campus_links(text):
    """Use the publisher's own numbered detail links, never generate IDs."""
    text = text.replace(r"\/", "/")
    leads = {}
    for m in re.finditer(
        r"""(?:/cfg/events/|["'])details/([0-9a-f]{1,32})(?=["'?#\s])""", text
    ):
        label = text[max(0, m.start() - 150) : m.end() + 150]
        leads[CFG + "/details/" + m[1]] = not has(PRIORITY, label)
    if re.search(
        r"""["'](?:https://www\.nus\.edu\.sg)?/cfg/calendar/events/?["']""", text
    ):
        return Page(
            links=[CFG_FEED],
            priority_links=[CFG_FEED],
            evidence="Public CFG calendar feed",
        )
    return Page(
        links=sorted(leads, key=leads.get),
        priority_links=[u for u, other in leads.items() if not other],
        evidence=f"CFG published details: {len(leads)}",
    )


def is_feed(url):
    return url.split("?", 1)[0].rstrip("/") == CFG_FEED


def calendar_uses_post(html):
    """Only the public calendar's own explicit, read-only listing request."""
    for request in re.finditer(r"\.ajax\s*\(\s*\{([^{}]{1,1200})", html, re.I):
        options = request[1]
        if re.search(
            r"""["']?url["']?\s*:\s*["'](?:https://www\.nus\.edu\.sg)?/cfg/calendar/events/?["']""",
            options,
            re.I,
        ) and re.search(
            r"""["']?(?:type|method)["']?\s*:\s*["']POST["']""", options, re.I
        ):
            return True
    return bool(
        re.search(
            r"""\.post\(\s*["'](?:https://www\.nus\.edu\.sg)?/cfg/calendar/events/?["']""",
            html,
        )
    )


def cfg_feed(raw, day):
    """Calendar rows are leads. Detail pages determine eligibility and status."""
    try:
        data = json.loads(raw)
        for _ in range(3):
            if isinstance(data, str):
                data = json.loads(data)
            elif isinstance(data, dict):
                data = next(
                    (
                        v
                        for k, v in data.items()
                        if k.lower()
                        in ("d", "data", "events", "results", "items", "value")
                    ),
                    None,
                )
            else:
                break
    except ValueError:
        return Page(evidence=f"CFG response is not calendar JSON ({len(raw)} chars)")
    if not isinstance(data, list):
        return Page(evidence="CFG unrecognised calendar structure")
    details = {}
    dated = past = 0
    for row in data:
        if not isinstance(row, dict):
            continue
        fields = {
            re.sub("[^a-z]", "", k.lower()): str(v).strip()
            for k, v in row.items()
            if isinstance(v, (int, str))
        }

        def get(*names):
            return next((fields[n] for n in names if fields.get(n)), "")

        title = get("title", "eventtitle", "name", "eventname")
        if not title:
            continue
        start = seminar_date(
            get("start", "startdate", "eventstartdate", "eventdate", "date", "datetime")
        )
        if start:
            dated += 1
            if start < day.isoformat():
                past += 1
                continue
        path = urlsplit(get("url", "eventurl", "link", "detailurl")).path
        match = re.fullmatch(r"(?:/cfg/events/)?details/([a-f0-9]{1,32})/?", path, re.I)
        identifier = match[1] if match else get("eventid", "id", "eventcode")
        if not re.fullmatch(r"(?:[0-9]{1,10}|[a-fA-F0-9]{32})", identifier):
            continue
        link = CFG + "/details/" + identifier
        score = (
            not has(PRIORITY, title),
            not has(
                r"insight|discovery|hackathon|competition|network|quant|finance|career|tech",
                title,
            ),
            start or "9999",
        )
        details[link] = min(score, details.get(link, score))
    ordered = sorted(details, key=details.get)
    evidence = f"CFG feed: {len(data)} rows, {dated} dated, {past} past, {len(details)} detail links"
    if data and not details and isinstance(data[0], dict):
        evidence += (
            " fields "
            + ", ".join(k for k in data[0] if re.fullmatch("[_a-zA-Z]{1,28}", k))[:170]
        )
    return Page(
        links=ordered,
        priority_links=[u for u in ordered if not details[u][0]],
        evidence=evidence,
    )
