"""Verify a dedicated pilot bot and its owner without sending or acknowledging updates.

Use a fresh, private challenge from secrets.token_urlsafe(24) as PILOT_CHAT_CODE.
The owner opens the official t.me deep link privately and presses Start. No code,
link, token, or chat identifier is printed. Call verify_owner() inside the same
process that needs the chat identifier. The CLI is only a readiness check.
"""

import hashlib
import hmac
import json
import os
import re
import ssl
import sys
import time
from http.client import HTTPException, HTTPSConnection


class PilotError(Exception):
    """A diagnostic safe for ordinary CI output."""


_MAX_BODY = 4 * 1024 * 1024
_MAX_AGE = 24 * 60 * 60
_UPDATE_LIMIT = 100
_TELEGRAM = "api.telegram.org"
_INDIRECT = {
    "forward_origin",
    "forward_from",
    "forward_from_chat",
    "forward_date",
    "forward_sender_name",
    "is_automatic_forward",
    "sender_chat",
    "via_bot",
    "sender_business_bot",
    "business_connection_id",
}


def _request(token, method, wait):
    # A fixed host, default TLS verification, no redirects and no URL logging.
    # Never set allowed_updates or offset. No subscription changes or acknowledgements.
    connection = HTTPSConnection(_TELEGRAM, timeout=42 if wait else 12)
    try:
        connection.set_debuglevel(0)
        path = f"/bot{token}/{method}"
        if method == "getUpdates":
            connection.request(
                "POST",
                path,
                body=json.dumps({"timeout": 30 if wait else 0}),
                headers={
                    "Content-Type": "application/json",
                    "Cache-Control": "no-store",
                },
            )
        else:
            connection.request("GET", path)
        response = connection.getresponse()
        body = response.read(_MAX_BODY + 1) if response.status in (200, 429) else b""
        return response.status, body
    finally:
        connection.close()


def _envelope(body):
    try:
        if len(body) <= _MAX_BODY:
            value = json.loads(body)
            if isinstance(value, dict):
                return value
    except (TypeError, ValueError, RecursionError):
        pass
    return {}


def _read(token, method, *, wait=False):
    if method not in ("getMe", "getWebhookInfo", "getUpdates"):
        raise PilotError("Only read-only bot checks are supported.")
    # Only retry the two identity checks. Polling has a separate deadline.
    # Never carry an underlying exception (which may contain the token) out.
    delays = (1, 3, 0) if method != "getUpdates" else (0,)
    for delay in delays:
        try:
            status, body = _request(token, method, wait)
        except ssl.SSLCertVerificationError:
            failure = PilotError("Telegram certificate verification failed.")
            break
        except (OSError, HTTPException):
            failure = PilotError(f"Telegram {method} connection failed. Try a new run.")
        except Exception:  # noqa: BLE001 - redact all other transport errors
            failure = PilotError(f"Telegram {method} request failed.")
            break
        else:
            if status == 200:
                envelope = _envelope(body)
                if envelope.get("ok") is True and "result" in envelope:
                    return envelope["result"]
                raise PilotError(f"Telegram {method} response was invalid.")
            if method == "getUpdates" and status == 409:
                raise PilotError(
                    "Telegram reported a conflicting poller or webhook. Stop the pilot checks."
                )
            if status in (401, 404):
                raise PilotError(
                    "Telegram rejected the bot request. Check the pilot bot token."
                )
            if status == 429:
                failure = PilotError(
                    "Telegram rate limit reached. Try a new run later."
                )
                params = _envelope(body).get("parameters")
                retry = params.get("retry_after") if isinstance(params, dict) else None
                if not delay or type(retry) is not int or not 1 <= retry <= 20:
                    break
                delay = retry
            elif status == 408 or 500 <= status < 600:
                failure = PilotError(
                    f"Telegram {method} temporarily unavailable. Try a new run."
                )
            else:
                raise PilotError(f"Telegram {method} request was rejected.")
        if delay:
            print(
                f"Retrying Telegram {method} in {delay}s.", file=sys.stderr, flush=True
            )
            time.sleep(delay)
    raise failure


def _valid_id(value):
    return type(value) is int and 0 < value < 2**53


def complete_queue(updates):
    """A full Telegram page could hide a later cancellation or conflicting owner."""
    if not isinstance(updates, list) or len(updates) >= _UPDATE_LIMIT:
        raise PilotError("Unable to verify a complete pilot update queue.")
    return updates


def _private_sender(message, sender):
    """A direct message or button press by the human who owns the private chat."""
    if not isinstance(message, dict) or _INDIRECT.intersection(message):
        return None
    chat = message.get("chat")
    if (
        not isinstance(chat, dict)
        or chat.get("type") != "private"
        or not _valid_id(chat.get("id"))
        or not isinstance(sender, dict)
        or sender.get("is_bot") is not False
        or not _valid_id(sender.get("id"))
        or sender["id"] != chat["id"]
    ):
        return None
    return chat["id"]


def _private_owner(message, sender, owner):
    # A callback may be on an edited bot keyboard. Only the original typed
    # commands below and in the questionnaire must exclude edit_date.
    chat = _private_sender(message, sender)
    if chat is None or not _valid_id(message.get("message_id")):
        return None
    digest = hashlib.sha256(str(chat).encode("ascii")).hexdigest()
    return chat if hmac.compare_digest(digest, owner) else None


def owner_command(update, owner, username, now):
    """Read a bound owner's original command, leaving expiry to each workflow."""
    message = update.get("message")
    if not isinstance(message, dict) or "edit_date" in message:
        return None
    chat = _private_owner(message, message.get("from"), owner)
    stamp = message.get("date")
    text = message.get("text")
    if not chat or type(stamp) is not int or stamp > now or not isinstance(text, str):
        return None
    command = text.strip().lower().removesuffix("@" + username.lower())
    return chat, command, now - stamp


def _claim(update, expected, now):
    message = update.get("message") if isinstance(update, dict) else None
    if not isinstance(message, dict) or "edit_date" in message:
        return None
    stamp = message.get("date")
    text = message.get("text")
    if (
        type(stamp) is not int
        or not 0 <= now - stamp <= _MAX_AGE
        or not isinstance(text, str)
        or not text.isascii()
        or not hmac.compare_digest(" ".join(text.split()), expected)
    ):
        return None
    return _private_sender(message, message.get("from"))


def _diagnosis(updates, expected):
    """Only static categories. Never log Telegram text, times or identities."""
    if not updates:
        return "Telegram returned an empty update queue."
    hints = set()
    for update in updates:
        message = update.get("message") if isinstance(update, dict) else None
        if not isinstance(message, dict):
            continue
        text = message.get("text")
        if not isinstance(text, str):
            continue
        clean = " ".join(text.split())
        if clean.isascii() and hmac.compare_digest(clean, expected):
            stamp = message.get("date")
            if type(stamp) is int and _claim(update, expected, stamp) is not None:
                return "Telegram challenge matched but its timestamp failed the freshness check."
            hints.add("sender")
        elif clean.isascii() and hmac.compare_digest(
            clean, expected.removeprefix("/start ")
        ):
            hints.add("bare")
        elif clean.startswith("/start "):
            hints.add("mismatch")
        elif clean == "/start":
            hints.add("empty")
    if "sender" in hints:
        return "Telegram challenge was not an original direct private message from the owner."
    if "bare" in hints:
        return "Telegram received the code alone. Include /start and the code together."
    if "mismatch" in hints:
        return "Telegram received a start command but its code differs from the saved secret."
    if "empty" in hints:
        return "Telegram received a start command without the code."
    return "Telegram updates contained no original start command with a code."


def verify_bot(*, callbacks=False):
    """Check the dedicated identity and webhook without polling or changing it."""
    token = os.environ.get("PILOT_TELEGRAM_BOT_TOKEN", "")
    username = os.environ.get("PILOT_BOT_USERNAME", "")
    bot = verify_identity(token, username)
    webhook = _read(token, "getWebhookInfo")
    if not isinstance(webhook, dict) or webhook.get("url") != "":
        raise PilotError("A dedicated pilot bot with no webhook is required.")

    allowed = webhook.get("allowed_updates", [])
    if not isinstance(allowed, list) or not all(isinstance(x, str) for x in allowed):
        raise PilotError("Telegram update settings could not be verified.")
    if allowed and "message" not in allowed:
        raise PilotError("Telegram is configured to exclude messages. Use a fresh bot.")
    if callbacks and allowed and "callback_query" not in allowed:
        raise PilotError("Telegram is configured to exclude inline button callbacks.")
    return token, bot["id"], bot["username"]


def verify_identity(token, username):
    """Verify the operator's intended bot before reading updates or changing a webhook."""
    username = username.removeprefix("@")
    prefix = re.fullmatch(r"([1-9][0-9]{0,15}):[A-Za-z0-9_-]{30,64}", token)
    if not prefix or not _valid_id(int(prefix[1])):
        raise PilotError("A valid dedicated pilot bot token is required.")
    if not re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_]{1,28}bot", username, re.IGNORECASE | re.ASCII
    ):
        raise PilotError("The expected bot username must end in bot.")
    bot = _read(token, "getMe")
    if (
        not isinstance(bot, dict)
        or bot.get("is_bot") is not True
        or not _valid_id(bot.get("id"))
        or bot["id"] != int(prefix[1])
        or not isinstance(bot.get("username"), str)
        or bot["username"].lower() != username.lower()
    ):
        raise PilotError("Pilot bot identity does not match the expected bot.")
    return bot


def verify_owner():
    """Return the verified owner chat ID as a string, or raise PilotError."""
    marker = os.environ.get("PILOT_CHAT_CODE", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{22,64}", marker):
        raise PilotError("Use a fresh 22–64 character base64url challenge.")
    token, _, _ = verify_bot()
    return _owner_from_queue(token, marker, listen=os.getenv("PILOT_LISTEN") == "true")


def _owner_from_queue(token, marker, *, listen):
    expected = "/start " + marker
    deadline = time.monotonic() + 120
    # Empty polls can wait on Telegram. If old updates are present, pause
    # between checks rather than consuming messages to advance the queue.
    for attempt in range(13):
        updates = _read(
            token, "getUpdates", wait=listen and deadline - time.monotonic() >= 30
        )
        now = int(time.time())
        owners = {
            owner
            for row in complete_queue(updates)
            if (owner := _claim(row, expected, now)) is not None
        }
        remaining = deadline - time.monotonic()
        if owners or not listen or remaining <= 0 or attempt == 12:
            break
        time.sleep(min(remaining, 10 if updates or remaining < 30 else 1))
    if not owners:
        raise PilotError(_diagnosis(updates, expected))
    if len(owners) != 1:
        raise PilotError(
            "Telegram returned conflicting owner claims. Rotate the challenge."
        )
    return str(owners.pop())


def main():
    try:
        verify_owner()
    except PilotError as error:
        print(str(error), file=sys.stderr)
        return 1
    print("Pilot bot and private owner verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
