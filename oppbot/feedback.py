"""Opt-in, private Telegram ratings. No bot token or webhook URL in output."""

import hashlib
import os
import re
from urllib.parse import urlsplit

import requests


def delivery_enabled():
    """Every path that can send a digest requires explicit owner opt-in."""
    if os.getenv("DELIVERY_ENABLED") != "true":
        return False
    from .profile import configured

    return configured().frequency != "off"


def bind_owner(db, chat):
    """Bind fresh installs transactionally. Never reassign private receipts."""
    if chat is None or chat == "":
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,15}", str(chat)) or int(chat) >= 2**53:
        raise ValueError("TELEGRAM_CHAT_ID must identify one positive private chat")
    owner = hashlib.sha256(str(chat).encode("ascii")).hexdigest()
    # A reserved, unaddressed digest hasn't been transmitted. Other old
    # receipts with no owner are ambiguous and require a separate database.
    db.execute(
        """INSERT INTO owner_binding(singleton, owner_hash)
           SELECT true, %s WHERE NOT EXISTS (
               SELECT 1 FROM digests
               WHERE (owner_hash IS NOT NULL OR state <> 'reserved')
                 AND owner_hash IS DISTINCT FROM %s
           ) ON CONFLICT DO NOTHING""",
        (owner, owner),
    )
    if not db.execute(
        "SELECT 1 FROM owner_binding WHERE singleton AND owner_hash=%s",
        (owner,),
    ).fetchone():
        raise PermissionError(
            "Database owner mismatch or unowned Telegram history. "
            "Use the original private owner or a fresh database."
        )
    return owner


def enabled():
    return os.getenv("FEEDBACK_ENABLED") == "true"


def webhook_status():
    try:
        response = requests.post(
            "https://api.telegram.org/bot"
            + os.environ["TELEGRAM_BOT_TOKEN"]
            + "/getWebhookInfo",
            timeout=(3, 5),
            allow_redirects=False,
        ).json()
        if response.get("ok"):
            url = response["result"]["url"]
            if not url:
                return "none"
            parsed = urlsplit(url)
            if (
                parsed.scheme == "https"
                and (parsed.hostname or "").endswith(".supabase.co")
                and parsed.path == "/functions/v1/feedback"
            ):
                return "feedback endpoint registered"
            return "other webhook present"
    except (KeyError, ValueError, requests.RequestException):
        pass
    return "unavailable"


def keyboard(tokens):
    def button(label, action, index=0):
        return {"text": label, "callback_data": action + "." + str(tokens[index])}

    nav = [button(f"Item 1 of {len(tokens)}", "p")]
    if len(tokens) > 1:
        nav.append(button("Next ›", "p", 1))
    return {
        "inline_keyboard": [
            nav,
            [
                button("Interested", "y"),
                button("Not interested", "n"),
                button("Clear", "c"),
            ],
        ]
    }


def app_base():
    """A static HTTPS origin. No credentials, launch data or query parameters."""
    url = os.getenv("MINI_APP_URL", "").strip().rstrip("/")
    try:
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname
            and not (parts.username or parts.password or parts.query or parts.fragment)
            and parts.port in (443, None)
            and not any(c.isspace() for c in url)
        ):
            return url
    except ValueError:
        pass
    return ""


def concise():
    return bool(app_base()) and os.getenv("MINI_APP_SUMMARY") == "true"
