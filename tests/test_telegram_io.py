"""Synthetic Telegram replies. Both HTTP clients are always mocked."""

import json
import os
import unittest
from unittest.mock import Mock, call, patch

from scripts import pilot_telegram, telegram_io
from scripts.pilot_telegram import PilotError
from scripts.telegram_io import Bot, PollRetry, PromptUnavailable
from tests.test_pilot_telegram import (
    BOT,
    BOT_ID,
    CHAT,
    EMPTY,
    TOKEN,
    USERNAME,
    response,
)

PILOT = {
    "PILOT_TELEGRAM_BOT_TOKEN": TOKEN,
    "PILOT_BOT_USERNAME": "@" + USERNAME.lower(),
}
PROMPT = {"message_id": 34, "chat": {"id": CHAT, "type": "private"}}
KEYS = [[("✓ Internships", "nonce:work"), ("Events", "nonce:events")]]
PRIVATE = "sensitive test message"


def error(status, value):
    out = Mock(status=status)
    out.read.return_value = json.dumps(value).encode()
    return out


class TelegramTransport(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PILOT, clear=True))
        self.identity = self.enterContext(
            patch.object(pilot_telegram, "HTTPSConnection")
        )
        self.identity.return_value.getresponse.side_effect = [
            response(BOT),
            response(EMPTY),
        ]
        self.client = self.enterContext(patch.object(telegram_io, "HTTPSConnection"))
        self.http = self.client.return_value

    def sent(self, method):
        args, kw = self.http.request.call_args
        self.assertEqual(args, ("POST", f"/bot{TOKEN}/{method}"))
        self.assertEqual(kw["headers"]["Content-Type"], "application/json")
        self.http.set_debuglevel.assert_called_with(0)
        return json.loads(kw["body"])

    def test_verified_identity_without_owner_challenge(self):
        bot = Bot.from_env()
        self.assertEqual((bot.bot_id, bot.username), (BOT_ID, USERNAME))
        self.assertNotIn(TOKEN, repr(bot))
        self.assertEqual(
            self.identity.return_value.request.call_args_list,
            [
                call("GET", f"/bot{TOKEN}/getMe"),
                call("GET", f"/bot{TOKEN}/getWebhookInfo"),
            ],
        )
        self.client.assert_not_called()

    def test_preflight_never_uses_generic_credentials(self):
        with (
            patch.dict(
                os.environ,
                {"TELEGRAM_BOT_TOKEN": TOKEN, "PILOT_BOT_USERNAME": USERNAME},
                clear=True,
            ),
            self.assertRaises(PilotError),
        ):
            Bot.from_env()
        self.identity.assert_not_called()
        for bot, webhook in [
            (BOT | {"username": "WrongBot"}, EMPTY),
            (BOT | {"id": BOT_ID + 1}, EMPTY),
            (BOT, {"url": "https://example.invalid/"}),
            (BOT, EMPTY | {"allowed_updates": ["message"]}),
            (BOT, EMPTY | {"allowed_updates": ["callback_query"]}),
            (BOT, EMPTY | {"allowed_updates": "message callback_query"}),
        ]:
            self.identity.return_value.getresponse.side_effect = [
                response(bot),
                response(webhook),
            ]
            with self.assertRaises(PilotError):
                Bot.from_env()
        self.client.assert_not_called()

    def test_poll_omits_subscription_and_only_acknowledges_explicit_offsets(self):
        self.identity.return_value.getresponse.side_effect = [
            response(BOT),
            response(EMPTY | {"allowed_updates": ["message", "callback_query"]}),
        ]
        bot = Bot.from_env()
        rows = [{"update_id": 7}, {"update_id": 9}]
        self.http.getresponse.side_effect = [response(rows), response([])]
        self.assertEqual(bot.updates(None, 0), rows)
        self.assertEqual(self.sent("getUpdates"), {"timeout": 0})
        self.assertEqual(bot.updates(10, 30), [])
        self.assertEqual(self.sent("getUpdates"), {"timeout": 30, "offset": 10})
        self.assertEqual(
            self.client.call_args_list,
            [
                call("api.telegram.org", timeout=12),
                call("api.telegram.org", timeout=42),
            ],
        )
        self.assertEqual(self.http.close.call_count, 2)

    def test_reject_bad_input_before_any_send_or_acknowledgement(self):
        bot = Bot.from_env()
        for offset, timeout in [(-1, 30), (False, 0), (3, -1), (3, True), (3, 70)]:
            with self.assertRaises(PilotError):
                bot.updates(offset, timeout)
        for chat, text, buttons in [
            (-CHAT, PRIVATE, KEYS),
            (True, PRIVATE, KEYS),
            (CHAT, "", KEYS),
            (CHAT, "x" * 4097, KEYS),
            (CHAT, PRIVATE, [[("A", "x" * 65)]]),
            (CHAT, PRIVATE, [[("A",)]]),
            (CHAT, PRIVATE, [[]]),
        ]:
            with self.assertRaises(PilotError):
                bot.send(chat, text, buttons)
        with self.assertRaises(PilotError):
            bot.answer("", PRIVATE)
        with self.assertRaises(PilotError):
            bot.edit(CHAT, 34, PRIVATE, KEYS)
        self.client.assert_not_called()

    def test_private_plain_prompt_edit_and_callback(self):
        bot = Bot.from_env()
        self.http.getresponse.side_effect = [
            response(PROMPT),
            response(PROMPT),
            response(True),
            response(PROMPT | {"message_id": 35}),
            response(True),
        ]
        self.assertEqual(bot.send(CHAT, PRIVATE, KEYS), 34)
        self.assertEqual(
            self.sent("sendMessage"),
            {
                "chat_id": CHAT,
                "text": PRIVATE,
                "protect_content": True,
                "disable_notification": True,
                "link_preview_options": {"is_disabled": True},
                "reply_markup": {
                    "inline_keyboard": [
                        [
                            {"text": "✓ Internships", "callback_data": "nonce:work"},
                            {"text": "Events", "callback_data": "nonce:events"},
                        ]
                    ]
                },
            },
        )
        bot.edit(CHAT, 34, "Updated", [])
        self.assertEqual(
            self.sent("editMessageText"),
            {
                "chat_id": CHAT,
                "text": "Updated",
                "message_id": 34,
                "link_preview_options": {"is_disabled": True},
            },
        )
        bot.answer("opaque")
        self.assertEqual(
            self.sent("answerCallbackQuery"), {"callback_query_id": "opaque"}
        )
        self.assertEqual(bot.send(CHAT, "Saved", []), 35)
        self.assertNotIn("reply_markup", self.sent("sendMessage"))
        bot.answer("other", "Saved")
        self.assertEqual(
            self.sent("answerCallbackQuery"),
            {"callback_query_id": "other", "text": "Saved"},
        )
        for chat, message in [(CHAT + 1, 35), (CHAT, 34)]:
            with self.assertRaises(PilotError):
                bot.edit(chat, message, PRIVATE, KEYS)
        self.assertEqual(self.http.request.call_count, 5)

    def test_private_html_reply_counts_only_displayed_utf16_units(self):
        bot = Bot.from_env()
        # Markup itself takes space in the request, not in Telegram's 4096 units.
        message = "<b>" + "𠮷" * 2047 + "&amp;A</b>"
        with self.assertRaises(PilotError):
            bot.send_digest(CHAT, message + "!")
        with self.assertRaises(PilotError):
            bot.send(CHAT, "𠮷" * 2049, [])
        self.client.assert_not_called()
        self.http.getresponse.return_value = response(PROMPT)
        self.assertEqual(bot.send_digest(CHAT, message), 34)
        self.assertEqual(
            self.sent("sendMessage"),
            {
                "chat_id": CHAT,
                "text": message,
                "parse_mode": "HTML",
                "protect_content": True,
                "disable_notification": True,
                "link_preview_options": {"is_disabled": True},
            },
        )
        with self.assertRaises(PilotError):
            bot.edit(CHAT, 34, PRIVATE, KEYS)
        self.http.request.assert_called_once()

    def test_invalid_or_mismatched_response_is_fatal(self):
        bot = Bot.from_env()
        for bad in (
            False,
            None,
            {},
            PROMPT | {"message_id": True},
            PROMPT | {"from": BOT | {"is_bot": False}},
            PROMPT | {"from": BOT | {"id": BOT_ID + 1}},
            PROMPT | {"chat": {"type": "private", "id": CHAT + 1}},
            PROMPT | {"chat": {"type": "group", "id": CHAT}},
        ):
            self.http.getresponse.return_value = response(bad)
            with self.assertRaises(PilotError):
                bot.send(CHAT, PRIVATE, KEYS)
        for rows in (
            None,
            {},
            [{}],
            [{"update_id": False}],
            [{"update_id": 2}, {"update_id": 1}],
            [{"update_id": 0}],
        ):
            self.http.getresponse.return_value = response(rows)
            with self.assertRaises(PilotError):
                bot.updates(1, 10)
        self.http.getresponse.side_effect = [
            response(PROMPT),
            response(PROMPT | {"message_id": 35}),
            response(1),
        ]
        bot.send(CHAT, PRIVATE, KEYS)
        with self.assertRaises(PilotError):
            bot.edit(CHAT, 34, PRIVATE, KEYS)
        with self.assertRaises(PilotError):
            bot.answer("opaque")

    def test_poll_backoff_without_replaying_sends_or_disclosing_errors(self):
        bot = Bot.from_env()
        wait = error(429, {"description": PRIVATE, "parameters": {"retry_after": 18}})
        self.http.getresponse.side_effect = [
            wait,
            Mock(status=502),
            TimeoutError(TOKEN),
        ]
        for delay in (18, 3, 3):
            with self.assertRaises(PollRetry) as retry:
                bot.updates(None, 30)
            self.assertEqual(retry.exception.delay, delay)
            self.assertNotIn(TOKEN, str(retry.exception))
            self.assertIsNone(retry.exception.__context__)
        for invalid in [
            OSError(TOKEN + PRIVATE),
            wait,
            Mock(status=302),
            Mock(status=500),
            error(200, {"ok": False, "description": PRIVATE}),
        ]:
            self.http.reset_mock()
            self.http.getresponse.side_effect = [invalid]
            with self.assertRaises(PilotError) as failure:
                bot.send(CHAT, PRIVATE, KEYS)
            self.assertNotIsInstance(failure.exception, PollRetry)
            self.assertIsNone(failure.exception.__context__)
            self.assertNotIn(TOKEN, str(failure.exception))
            self.assertNotIn(PRIVATE, str(failure.exception))
            self.http.request.assert_called_once()
            self.http.close.assert_called_once()

    def test_outbound_connect_can_retry_only_before_the_post(self):
        bot = Bot.from_env()
        self.http.connect.side_effect = [TimeoutError(TOKEN), OSError(PRIVATE), None]
        self.http.getresponse.return_value = response(PROMPT)
        with patch.object(telegram_io.time, "sleep") as sleep:
            self.assertEqual(bot.send(CHAT, PRIVATE, KEYS), 34)
            self.assertEqual(sleep.call_args_list, [call(1), call(3)])
        self.assertEqual(self.http.connect.call_count, 3)
        self.assertEqual(self.http.close.call_count, 3)
        self.http.request.assert_called_once()

    def test_connection_failures_never_send_or_disclose_data(self):
        bot = Bot.from_env()
        for failure, attempts, recoverable in (
            (OSError(TOKEN), 3, True),
            (telegram_io.ssl.SSLCertVerificationError(PRIVATE), 1, False),
        ):
            self.http.reset_mock()
            self.http.connect.side_effect = failure
            with (
                patch.object(telegram_io.time, "sleep"),
                self.assertRaises(PilotError) as problem,
            ):
                bot.send(CHAT, PRIVATE, KEYS)
            self.assertEqual(
                isinstance(problem.exception, PromptUnavailable), recoverable
            )
            self.assertEqual(self.http.connect.call_count, attempts)
            self.assertEqual(self.http.close.call_count, attempts)
            self.http.request.assert_not_called()
            self.assertIsNone(problem.exception.__context__)
            self.assertNotIn(TOKEN, str(problem.exception))
            self.assertNotIn(PRIVATE, str(problem.exception))

    def test_ambiguous_send_is_never_repeated_even_for_a_digest(self):
        bot = Bot.from_env()
        for send in (
            lambda: bot.send(CHAT, PRIVATE, KEYS),
            lambda: bot.send_digest(CHAT, PRIVATE),
        ):
            for error in (TimeoutError(TOKEN), Mock(status=502), Mock(status=429)):
                self.http.reset_mock()
                self.http.getresponse.side_effect = [error]
                with self.assertRaises(PromptUnavailable):
                    send()
                self.http.request.assert_called_once()
                self.http.connect.assert_called_once()

    def test_poll_conflicts_redirects_and_invalid_data_stop(self):
        bot = Bot.from_env()
        malformed = Mock(status=200)
        malformed.read.return_value = PRIVATE.encode()
        for bad in (Mock(status=409), Mock(status=301), malformed):
            self.http.getresponse.side_effect = [bad]
            with self.assertRaises(PilotError) as failure:
                bot.updates(None, 30)
            self.assertNotIsInstance(failure.exception, PollRetry)
            self.assertNotIn(PRIVATE, str(failure.exception))
            self.assertIsNone(failure.exception.__context__)
