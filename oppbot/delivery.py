from dataclasses import dataclass
from datetime import date, timedelta
from html import escape, unescape
from io import BytesIO
import json
import re
import unicodedata
from urllib.parse import urlsplit

import requests
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, KeepTogether

from .eligibility import full_time_job
from .feedback import keyboard, app_base, bind_owner, delivery_enabled
from .source_catalog import public_index

# Leave room for section headings in Telegram's message entity limit.
MAX_LINKS = 90
HEAD = {
    "internship": "🚨 Internship Alert",
    "job": "💼 Job Alert",
    "scholarship": "🎓 Scholarship Alert",
    "event": "🎟️ Event Alert",
    "hackathon": "💻 Hackathon Alert",
}

# Only app-produced labels belong in a Telegram card. Never forward arbitrary
# free text from a publisher, an application tracker or a saved user profile.
NOTES = {
    "Review sample",
    "Random sample",
    "Suggested match",
    "Event date unconfirmed",
    "Confirm location",
    "Confirm institution",
    "Confirm graduation",
    "Confirm degree",
    "Confirm authorisation",
    "Confirm part-time option",
    "Confirm internship dates",
    "Confirm start date",
    "Check graduation eligibility",
    "Weekly hours unspecified",
    "No visa sponsorship",
    "Check fees and eligibility",
    "Check student eligibility",
    "Check eligibility and availability",
    "Check language requirements",
    "Check registration and eligibility",
    "Excludes NUS Business School",
    "Paid delegate pass",
    "Late February",
    "age 18+",
    "Year inferred from posting",
    "University years 1–2",
    "University years 1–2 (full-time)",
    "Maths, CS, Stats, Physics or related",
    "Secondary listing",
    "check availability",
    "verify eligibility",
    "check Singapore eligibility",
    "confirm venue",
}


def heading(category, items):
    text = HEAD[category]
    if category == "job" and all(full_time_job(item) for item in items):
        text = "💼 Full-time Job Alert"
    return f"<b>{text}</b>"


def label(value, limit):
    """Flatten untrusted text before escaping. Telegram can auto-link plain text."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value)
    text = "".join(c if c.isprintable() else " " for c in text)
    # Keep course names and dates like AI/ML, 26/27 and May/June. Drop links,
    # addresses, commands, mentions and numbers resembling phone numbers.
    text = " ".join(
        word
        for word in text.split()
        if not re.search(r"[@\\]|#\w|\w[.。:]\w|(?<!\w)/|//", word)
    )
    text = re.sub(
        r"(\b20\d\d-(?:\d\d-\d\d|20\d\d)\b)|\+?(?:\d[ ()-]*){7,}",
        lambda m: m[1] or " ",
        text,
    )
    # Preserve a subtitle separator or a trailing period in a company name.
    # Only allow either after a word and at a word's end.
    text = re.sub(r"(?<!\w)[.:]|[.:](?=\S)", " ", text)
    text = " ".join(re.sub(r"[^\w &#*+,()'’–—/<>·.:-]", " ", text).split())
    raw = text.encode("utf-16-le")
    if len(raw) > limit * 2:
        return raw[: (limit - 1) * 2].decode("utf-16-le", "ignore").rstrip() + "…"
    return text


def _target(url):
    # Normal deployments support custom publisher domains and job query
    # parameters. The pilot additionally requires an exact known detail route.
    if (
        not isinstance(url, str)
        or len(url) > 2048
        or not url.startswith("https://")
        or not url.isprintable()
        or re.search(r'[\s\\<>"]', url)
    ):
        return ""
    try:
        if public_index("https://" + urlsplit(url).netloc):
            return escape(url, quote=True)
    except ValueError:
        pass
    return ""


def safe_notes(item):
    """Keep only recognised eligibility and selection labels on the private pipe."""
    category = item.category or item.kind
    labels = []
    for token in (item.note or "").split(" · "):
        if token in ("Confirm schedule", "Confirm dates"):
            token = {
                "internship": "Confirm internship dates",
                "job": "Confirm start date",
            }.get(category, "Confirm dates")
        elif token == "Check eligibility and availability on Careers@Gov":
            token = "Check eligibility and availability"
        elif token not in NOTES:
            continue
        if token not in labels:
            labels.append(token)
    return " · ".join(labels)


def _date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        return ""


def lines(i):
    category = i.category or i.kind
    event = category in ("event", "hackathon")
    title = label(i.title, 155) or "Untitled opportunity"
    day = _date(i.date)
    intake = label(i.intake, 64)
    when = (day or intake) if event else (intake or day)
    if when and when.casefold() not in title.casefold():
        title += " · " + when
    result = [title, label(i.company, 90) or "Organisation unconfirmed"]
    if deadline := _date(i.deadline):
        result.append(("Register by " if event else "Apply by ") + deadline)
    if note := safe_notes(i):
        result.append(note)
    return result


def card(i, number):
    title, org, *notes = lines(i)
    target = _target(i.url)
    action = (
        "Register / details"
        if (i.category or i.kind) in ("event", "hackathon")
        else "Apply"
    )
    return "\n\n".join(
        [
            f"💼 #{number} " + escape(title),
            "🏢 " + escape(org),
            *map(escape, notes),
            f'<a href="{target}">{action}</a>' if target else "Link unavailable",
        ]
    )


def _sections(kind, items, numbered):
    # A rating button refers to the original snapshot position, even when
    # jobs and internships were interleaved. Keep that number in text and PDF.
    groups = {key: [] for key in HEAD}
    for index, item in enumerate(items, 1):
        group = groups[item.category or item.kind or kind]
        group.append((index if numbered else len(group) + 1, item))
    for category, rows in groups.items():
        if rows:
            yield heading(category, (item for _, item in rows)), rows


def make_pdf(kind, items, day, numbered=False):
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=19 * mm,
        rightMargin=19 * mm,
        topMargin=20 * mm,
        bottomMargin=19 * mm,
        title=kind.title() + " opportunities",
    )
    styles = getSampleStyleSheet()
    entry = ParagraphStyle(
        "Entry",
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=15,
        textColor=HexColor("#17324D"),
    )
    meta = ParagraphStyle("Meta", fontName="Helvetica", fontSize=10, leading=14)
    story = [
        Paragraph(f"{day}  |  {len(items)} opportunities", meta),
        Spacer(1, 7 * mm),
    ]
    for header, rows in _sections(kind, items, numbered):
        # Helvetica does not include the Telegram emoji.
        title = header.split(" ", 1)[1].removesuffix("</b>")
        story.append(Paragraph(title, styles["Title"]))
        for index, item in rows:
            title, *details = lines(item)
            target = _target(item.url)
            story.append(
                KeepTogether(
                    [
                        Paragraph(escape(f"#{index} {title}"), entry),
                        *[Paragraph(escape(v), meta) for v in details],
                        Paragraph(
                            f'<a color="#006E78" href="{target}">Open listing</a>'
                            if target
                            else "Link unavailable",
                            meta,
                        ),
                        Spacer(1, 4 * mm),
                    ]
                )
            )

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(HexColor("#506577"))
        canvas.drawString(19 * mm, 10 * mm, "OpportunityRadar")
        canvas.drawRightString(A4[0] - 19 * mm, 10 * mm, str(doc.page))

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


@dataclass
class Payload:
    text: str
    pdf: bytes | None = None


def length(text):
    """Telegram measures visible UTF-16 units after parsing trusted markup."""
    return len(unescape(re.sub("<[^>]*>", "", text)).encode("utf-16-le")) // 2


def render(kind, items, day, numbered=False, summary=False, reminders=0):
    blocks = []
    for header, rows in _sections(kind, items, numbered):
        for offset, (number, item) in enumerate(rows):
            # Keep each heading with its first card when cropping PDF captions.
            prefix = header + "\n\n" if offset == 0 else ""
            blocks.append(prefix + card(item, number))
    message = "\n\n".join(blocks)
    if not summary and len(blocks) <= MAX_LINKS and length(message) <= 4096:
        return Payload(message)
    if summary:
        soon = sum(
            bool(
                i.deadline
                and day.isoformat()
                <= i.deadline
                <= (day + timedelta(days=3)).isoformat()
            )
            for i in items
        )
        caption = f"{len(items)} new · {soon} closing within 3 days"
        if reminders:
            caption += f"\n{reminders} saved with upcoming deadlines"
        caption += "\nFull list attached"
        blocks = blocks[:3]
    else:
        caption = f"{len(items)} opportunities · Full list attached"
    for value in blocks:
        if length(caption + "\n\n" + value) > 1024:
            break
        caption += "\n\n" + value
    return Payload(caption, make_pdf(kind, items, day, numbered))


def deliver(store, bid, kind, day, payload, token, chat):
    if not delivery_enabled():
        return "disabled"
    owner = bind_owner(store.db, chat)
    if not owner or not token:
        raise ValueError("Both Telegram credentials are required")
    tokens = store.tokens(bid)
    markup = keyboard(tokens) if tokens else {"inline_keyboard": []}
    url = None
    if app_base():
        row = store.one("SELECT batch_key FROM digests WHERE id=%s", (bid,))
        url = f"{app_base()}/?batch={row['batch_key']}"
        markup["inline_keyboard"].insert(
            0,
            [
                {
                    "text": "View all matches",
                    "web_app": {"url": url},
                }
            ],
        )
    # Commit the transition before sending. A second or interrupted
    # attempt must never post a previously transmitted snapshot.
    claimed = store.db.execute(
        """UPDATE digests SET owner_hash=%s,app_url=%s,rating_buttons=%s,state='sending'
           WHERE id=%s AND kind=%s AND day=%s AND state='reserved'
             AND (owner_hash IS NULL OR owner_hash=%s) RETURNING id""",
        (owner, url, bool(tokens), bid, kind, day, owner),
    ).fetchone()
    if not claimed:
        raise RuntimeError("No matching reserved digest for this owner")
    store.db.commit()
    state, mid, detail = "review", None, "Unconfirmed Telegram response"
    try:
        if payload.pdf:
            method = "sendDocument"
            args = dict(
                data={"chat_id": chat, "caption": payload.text, "parse_mode": "HTML"},
                files={
                    "document": (f"{kind}-{day}.pdf", payload.pdf, "application/pdf")
                },
            )
        else:
            method = "sendMessage"
            args = dict(
                json={
                    "chat_id": chat,
                    "text": payload.text,
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                }
            )
        if markup["inline_keyboard"]:
            if payload.pdf:
                args["data"]["reply_markup"] = json.dumps(markup)
            else:
                args["json"]["reply_markup"] = markup
        res = requests.post(
            f"https://api.telegram.org/bot{token}/{method}",
            timeout=(5, 35),
            allow_redirects=False,
            **args,
        )
        ans = res.json()
        if not isinstance(ans, dict):
            ans = {}
        result = ans.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if (
            res.status_code == 200
            and ans.get("ok") is True
            and type(message_id) is int
            and 0 < message_id < 2**63
        ):
            state, mid, detail = "sent", message_id, ""
        elif ans.get("ok") is False and 400 <= res.status_code < 500:
            state, detail = (
                "reserved",
                "Telegram rejected request (HTTP " + str(res.status_code) + ")",
            )
    except (ValueError, requests.RequestException):
        pass
    store.db.execute(
        "UPDATE digests SET state=%s,message_id=%s,detail=%s WHERE id=%s",
        (state, mid, detail, bid),
    )
    store.db.commit()
    return state
