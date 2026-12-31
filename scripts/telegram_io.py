"""Restrict a verified pilot bot to polling and private owner replies.

The caller checks private updates and the stored owner before using send or
answer. This transport never retries an outbound prompt or changes a webhook.
"""

import json
import ssl
import time
from http.client import HTTPException, HTTPSConnection

from scripts.pilot_telegram import (
    _MAX_BODY,
    _TELEGRAM,
    _UPDATE_LIMIT,
    PilotError,
    _valid_id,
    verify_bot,
)


class PollRetry(PilotError):
    """A transient poll failure. The caller controls the total time budget."""

    def __init__(self, delay=3):
        super().__init__("Telegram polling is temporarily unavailable.")
        self.delay = delay


class PromptUnavailable(PilotError):
    """The owner can explicitly request the current prompt again."""


def wait_for_request(bot, owner, seconds, select):
    """Poll without advancing the queue. Only the caller can acknowledge a request."""
    end = time.monotonic() + seconds
    while (remaining := int(end - time.monotonic())) > 0:
        try:
            updates = bot.updates(None, min(30, remaining))
        except PollRetry as error:
            time.sleep(min(remaining, error.delay))
            continue
        if updates:
            result = select(updates, owner, bot.username, int(time.time()))
            if result:
                return result
            # A pending update makes the next long poll return immediately.
            time.sleep(min(remaining, 10))
    return None


def _connect(timeout, polling):
    # Complete the TLS handshake before writing the bot path or any payload.
    # Only retry while we know no HTTP request could have reached Telegram.
    for delay in (0,) if polling else (1, 3, 0):
        client = HTTPSConnection(_TELEGRAM, timeout=timeout)
        client.set_debuglevel(0)
        try:
            client.connect()
            return client
        except ssl.SSLCertVerificationError:
            client.close()
            raise
        except (OSError, HTTPException):
            client.close()
            if not delay:
                raise
        time.sleep(delay)


def _keyboard(buttons):
    if not isinstance(buttons, (list, tuple)):
        raise PilotError("Invalid onboarding keyboard.")
    keyboard = []
    for row in buttons:
        if not isinstance(row, (list, tuple)) or not 1 <= len(row) <= 8:
            raise PilotError("Invalid onboarding keyboard row.")
        keys = []
        for button in row:
            if not isinstance(button, (list, tuple)) or len(button) != 2:
                raise PilotError("Invalid onboarding button.")
            label, data = button
            if (
                not isinstance(label, str)
                or not label.strip()
                or not isinstance(data, str)
                or not data.isascii()
                or not 1 <= len(data) <= 64
            ):
                raise PilotError("Invalid onboarding button values.")
            keys.append({"text": label, "callback_data": data})
        keyboard.append(keys)
    if sum(map(len, keyboard)) > 100:
        raise PilotError("Too many onboarding buttons.")
    return keyboard


class Bot:
    @classmethod
    def from_env(cls):
        return cls()

    def __init__(self):
        self._token, self.bot_id, self.username = verify_bot(callbacks=True)
        self._latest = None
        self._app_chat = None
        self._app_message = None

    def _post(self, method, payload):
        if method not in (
            "getUpdates",
            "sendMessage",
            "editMessageText",
            "answerCallbackQuery",
        ):
            raise PilotError("Unsupported Telegram onboarding operation.")
        polling = method == "getUpdates"
        timeout = (payload["timeout"] if polling else 0) + 12
        # Fixed host, system TLS trust and no redirects. Neither provider response
        # text nor an underlying exception containing the token may reach logs.
        try:
            client = _connect(timeout, polling)
            try:
                client.request(
                    "POST",
                    f"/bot{self._token}/{method}",
                    body=json.dumps(payload),
                    headers={
                        "Content-Type": "application/json",
                        "Cache-Control": "no-store",
                    },
                )
                response = client.getresponse()
                status = response.status
                if polling and status == 409:
                    raise PilotError("Telegram reported a competing poller or webhook.")
                if polling and (status == 408 or 500 <= status < 600):
                    raise PollRetry()
                if method in ("sendMessage", "editMessageText") and (
                    status in (408, 429) or 500 <= status < 600
                ):
                    raise PromptUnavailable("Telegram could not confirm the message.")
                if status != 200 and not (polling and status == 429):
                    raise PilotError(f"Telegram {method} request was rejected.")
                raw = response.read(_MAX_BODY + 1)
            finally:
                client.close()
            if len(raw) > _MAX_BODY:
                raise PilotError(f"Telegram {method} response was too large.")
            envelope = json.loads(raw)
            if isinstance(envelope, dict):
                if polling and status == 429:
                    wait = envelope.get("parameters", {}).get("retry_after", 10)
                    if type(wait) is int and 1 <= wait <= 3600:
                        raise PollRetry(wait)
                elif envelope.get("ok") is True:
                    return envelope["result"]
            raise PilotError(f"Telegram {method} response was invalid.")
        except PilotError:
            raise
        except ssl.SSLCertVerificationError:
            failure = PilotError("Telegram certificate verification failed.")
        except (OSError, HTTPException):
            if polling:
                failure = PollRetry()
            elif method in ("sendMessage", "editMessageText"):
                failure = PromptUnavailable(f"Telegram {method} transport failed.")
            else:
                failure = PilotError(f"Telegram {method} transport failed.")
        except Exception:  # noqa: BLE001 - strip parser and provider details
            failure = PilotError(f"Telegram {method} response was invalid.")
        raise failure

    def updates(self, offset: int | None, timeout: int) -> list:
        if type(timeout) is not int or not 0 <= timeout <= 60:
            raise PilotError("Invalid Telegram polling timeout.")
        payload = {"timeout": timeout}
        if offset is not None:
            if type(offset) is not int or offset < 0:
                raise PilotError("Invalid Telegram polling offset.")
            payload["offset"] = offset
        rows = self._post("getUpdates", payload)
        if not isinstance(rows, list) or len(rows) > _UPDATE_LIMIT:
            raise PilotError("Invalid Telegram update queue.")
        minimum = offset or 0
        for row in rows:
            identifier = row.get("update_id") if isinstance(row, dict) else None
            if type(identifier) is not int or identifier < minimum:
                raise PilotError("Unexpected Telegram update order.")
            minimum = identifier + 1
        return rows

    def _prompt(self, chat, text, buttons, message_id=None, *, digest=False):
        if not _valid_id(chat) or not isinstance(text, str):
            raise PilotError("Invalid private reply.")
        if digest:
            from oppbot.delivery import length

            units = length(text)
        else:
            units = len(text.encode("utf-16-le")) // 2
        if not 1 <= units <= 4096:
            raise PilotError("Invalid private reply length.")
        payload = {
            "chat_id": chat,
            "text": text,
            "link_preview_options": {"is_disabled": True},
        }
        if digest:
            payload["parse_mode"] = "HTML"
        keyboard = _keyboard(buttons)
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        if message_id is None:
            self._latest = None
            payload.update(disable_notification=True, protect_content=True)
            result = self._post("sendMessage", payload)
        else:
            payload["message_id"] = message_id
            result = self._post("editMessageText", payload)
        return self._confirm(result, chat, message_id)

    def _confirm(self, result, chat, message_id=None, *, require_author=False):
        target = result.get("chat") if isinstance(result, dict) else None
        if (
            not isinstance(target, dict)
            or target.get("type") != "private"
            or not _valid_id(target.get("id"))
            or target["id"] != chat
            or not _valid_id(result.get("message_id"))
            or (message_id is not None and result["message_id"] != message_id)
        ):
            raise PilotError("Telegram did not confirm the private prompt.")
        if require_author or "from" in result:
            author = result.get("from")
            if (
                not isinstance(author, dict)
                or author.get("is_bot") is not True
                or not _valid_id(author.get("id"))
                or author["id"] != self.bot_id
            ):
                raise PilotError("Telegram did not confirm the message author.")
        return result["message_id"]

    def send(self, chat: int, text: str, buttons: list[list[tuple[str, str]]]) -> int:
        message_id = self._prompt(chat, text, buttons)
        self._latest = chat, message_id
        return message_id

    def send_digest(self, chat: int, text: str) -> int:
        """The single escaped HTML reply. Wizard prompts are always plain text."""
        return self._prompt(chat, text, [], digest=True)

    def open_app(self, chat: int, origin: str) -> int:
        """Consume the verified /app request before the only send attempt."""
        import re

        if (
            not _valid_id(chat)
            or self._app_chat != chat
            or not isinstance(origin, str)
            or not re.fullmatch(
                r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com",
                origin,
            )
        ):
            raise PilotError("Invalid private Mini App request or origin.")
        self._app_chat = None
        button = {"text": "Open OpportunityRadar", "web_app": {"url": origin}}
        result = self._post(
            "sendMessage",
            {
                "chat_id": chat,
                "text": (
                    "Your private Mini App trial lasts up to one hour. "
                    "Use only the current button below. Send /app during your next "
                    "session for a new link. Alerts remain off."
                ),
                "disable_notification": True,
                "protect_content": True,
                "link_preview_options": {"is_disabled": True},
                "reply_markup": {"inline_keyboard": [[button]]},
            },
        )
        message_id = self._confirm(result, chat, require_author=True)
        self._app_message = chat, message_id
        return message_id

    def close_app(self, chat: int, message_id: int) -> None:
        """Retire only this session's confirmed button in its original chat."""
        if (
            not _valid_id(chat)
            or not _valid_id(message_id)
            or self._app_message != (chat, message_id)
        ):
            raise PilotError("Only the current Mini App button can be retired.")
        self._app_message = None
        result = self._post(
            "editMessageText",
            {
                "chat_id": chat,
                "message_id": message_id,
                "text": (
                    "This private Mini App trial has ended. Send /app during your "
                    "next session for a new link. Alerts remain off."
                ),
                "reply_markup": {"inline_keyboard": []},
                "link_preview_options": {"is_disabled": True},
            },
        )
        self._confirm(result, chat, message_id, require_author=True)

    def edit(
        self,
        chat: int,
        message_id: int,
        text: str,
        buttons: list[list[tuple[str, str]]],
    ) -> None:
        if not _valid_id(message_id) or self._latest != (chat, message_id):
            raise PilotError("Only the current onboarding prompt can be edited.")
        self._prompt(chat, text, buttons, message_id)

    def answer(self, query_id: str, text: str = "") -> None:
        if (
            not isinstance(query_id, str)
            or not query_id
            or not isinstance(text, str)
            or len(text) > 200
        ):
            raise PilotError("Invalid onboarding button acknowledgement.")
        payload = {"callback_query_id": query_id}
        if text:
            payload["text"] = text
        if self._post("answerCallbackQuery", payload) is not True:
            raise PilotError("Telegram did not confirm the button acknowledgement.")
