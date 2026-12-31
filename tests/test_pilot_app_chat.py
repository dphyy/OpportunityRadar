"""No Telegram or database access. Check private commands and exact requests."""

from contextlib import redirect_stdout
from io import StringIO
import time
import unittest
from unittest.mock import call, patch

from scripts import pilot_app_chat as chat
from scripts.pilot_telegram import PilotError
from scripts.telegram_io import Bot, PollRetry, PromptUnavailable
from tests.test_telegram_onboarding import BINDING, BOT, CHAT, OWNER, input_message

ORIGIN = "https://trial-123.trycloudflare.com"
CONFIRMED = {"chat": CHAT, "message_id": 46, "from": BOT}


def update(command="/app", number=21, **extra):
    return {"update_id": number, **input_message(number, command, **extra)}


class PrivateAppChat(unittest.TestCase):
    def setUp(self):
        self.log = self.enterContext(redirect_stdout(StringIO()))
        with patch(
            "scripts.telegram_io.verify_bot",
            return_value=("test", BOT["id"], "TestBot"),
        ):
            self.bot = Bot.from_env()
        self.post = self.enterContext(
            patch.object(self.bot, "_post", return_value=CONFIRMED)
        )
        self.updates = self.enterContext(patch.object(self.bot, "updates"))

    def tearDown(self):
        for secret in (str(OWNER), ORIGIN, BINDING, "private detail"):
            self.assertNotIn(secret, self.log.getvalue())

    def request(self):
        self.updates.side_effect = [[update("/app@TestBot"), update("/digest", 23)], []]
        self.assertEqual(chat.wait_for_app(self.bot, BINDING), OWNER)
        self.assertEqual(self.updates.call_args_list, [call(None, 30), call(22, 0)])

    def test_only_original_recent_owner_messages(self):
        now = int(time.time())
        for bad in (
            update("/app@OtherBot"),
            update("/app extra"),
            update("/start"),
            update(date=now - 901),
            update(date=now + 1),
            update(edit_date=now),
            update(forward_origin={}),
            update(via_bot={}),
            update(chat={"id": OWNER, "type": "group"}),
            update(**{"from": {"is_bot": False, "id": 42}}),
            update(**{"from": {"is_bot": True, "id": OWNER}}),
            update(
                chat={"id": 12, "type": "private"},
                **{"from": {"is_bot": False, "id": 12}},
            ),
            {"update_id": 1, "edited_message": input_message(1, "/app")["message"]},
        ):
            self.assertIsNone(chat._request([bad], BINDING, "TestBot", now))
        self.assertEqual(
            chat._request([update(date=now - 900)], BINDING, "TestBot", now),
            (OWNER, 21),
        )
        with self.assertRaises(PilotError):
            chat.wait_for_app(self.bot, BINDING, seconds=0)
        self.updates.assert_not_called()
        self.post.assert_not_called()

    def test_cancellation_and_unrelated_prefix_are_never_acknowledged(self):
        for rows in (
            [update(), update("/cancel", 22)],
            [update(), update("/stop@TestBot", 22)],
            [update("/digest"), update(number=22)],
            [update(number=n) for n in range(1, 101)],
        ):
            self.updates.side_effect = [rows]
            with self.assertRaises(PilotError):
                chat.wait_for_app(self.bot, BINDING)
            self.updates.assert_called_once_with(None, 30)
            self.updates.reset_mock()
        self.post.assert_not_called()

    def test_poll_retries_but_uncertain_ack_does_not_send(self):
        self.updates.side_effect = [PollRetry(2), [update()], PollRetry()]
        with patch.object(time, "sleep") as sleep, self.assertRaises(PilotError):
            chat.wait_for_app(self.bot, BINDING)
        sleep.assert_called_once_with(2)
        with self.assertRaises(PilotError):
            self.bot.open_app(OWNER, ORIGIN)
        self.post.assert_not_called()

    def test_current_owner_and_exact_origin_only(self):
        with self.assertRaises(PilotError):
            self.bot.open_app(OWNER, ORIGIN)
        self.request()
        for origin in (
            None,
            "http://test.trycloudflare.com",
            ORIGIN + "/",
            ORIGIN + "?secret=1",
            ORIGIN + "#private",
            ORIGIN + "\n",
            ORIGIN + ".example.org",
            ORIGIN + ":443",
            "https://test@abc.trycloudflare.com",
            "https://a.b.trycloudflare.com",
            "https://-bad.trycloudflare.com",
            "https://.trycloudflare.com",
        ):
            with self.assertRaises(PilotError):
                self.bot.open_app(OWNER, origin)
        for wrong in (OWNER + 1, -OWNER, True):
            with self.assertRaises(PilotError):
                self.bot.open_app(wrong, ORIGIN)
        self.post.assert_not_called()

    def test_single_private_button_and_only_its_own_expiry(self):
        self.request()
        self.assertEqual(self.bot.open_app(OWNER, ORIGIN), 46)
        self.post.assert_called_once_with(
            "sendMessage",
            {
                "chat_id": OWNER,
                "text": "Your private Mini App trial lasts up to one hour. Use only the current button below. Send /app during your next session for a new link. Alerts remain off.",
                "disable_notification": True,
                "protect_content": True,
                "link_preview_options": {"is_disabled": True},
                "reply_markup": {
                    "inline_keyboard": [
                        [{"text": "Open OpportunityRadar", "web_app": {"url": ORIGIN}}]
                    ]
                },
            },
        )
        for target, message in ((OWNER, 45), (OWNER + 1, 46), (OWNER, False)):
            with self.assertRaises(PilotError):
                self.bot.close_app(target, message)
        with self.assertRaises(PilotError):
            self.bot.edit(OWNER, 46, "not onboarding", [])
        self.bot.close_app(OWNER, 46)
        self.post.assert_called_with(
            "editMessageText",
            {
                "chat_id": OWNER,
                "message_id": 46,
                "text": "This private Mini App trial has ended. Send /app during your next session for a new link. Alerts remain off.",
                "reply_markup": {"inline_keyboard": []},
                "link_preview_options": {"is_disabled": True},
            },
        )
        with self.assertRaises(PilotError):
            self.bot.close_app(OWNER, 46)
        self.assertEqual(self.post.call_count, 2)

    def test_ambiguous_or_mismatched_reply_never_retried_or_edited(self):
        for outcome in (
            PromptUnavailable("private detail"),
            {"chat": CHAT, "message_id": 46},
            CONFIRMED | {"from": BOT | {"id": 12}},
            CONFIRMED | {"chat": CHAT | {"type": "group"}},
            CONFIRMED | {"chat": CHAT | {"id": 12}},
            CONFIRMED | {"message_id": False},
        ):
            self.updates.reset_mock()
            self.request()
            self.post.reset_mock()
            self.post.side_effect = [outcome]
            for _ in range(2):
                with self.assertRaises(PilotError):
                    self.bot.open_app(OWNER, ORIGIN)
            with self.assertRaises(PilotError):
                self.bot.close_app(OWNER, 46)
            self.post.assert_called_once()
