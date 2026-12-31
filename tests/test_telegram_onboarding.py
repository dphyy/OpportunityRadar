"""Private synthetic Telegram conversations and an actual loopback profile commit."""

import hashlib
import os
import re
import time
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import Mock, call, patch

import psycopg

from oppbot.profile import load_profile
from scripts import pilot_setup, telegram_store
from scripts import telegram_onboarding as tg
from scripts.pilot_saved import saved_profile
from tests.test_pilot_setup import DSN
from tests.test_telegram_store import PAUSED

OWNER = 5342
BINDING = hashlib.sha256(str(OWNER).encode()).hexdigest()
HUMAN = {"id": OWNER, "is_bot": False}
BOT = {"id": 8080, "is_bot": True}
CHAT = {"type": "private", "id": OWNER}


def input_message(number, text, **extra):
    return {
        "message": {
            "chat": CHAT,
            "from": HUMAN,
            "date": int(time.time()),
            "message_id": number,
            "text": text,
            **extra,
        }
    }


class Journey:
    def __init__(self, saved=None):
        self.counter = 0
        self.prompts = []
        self.bot = Mock(bot_id=BOT["id"])
        self.bot.send.side_effect = self._post
        self.bot.edit.side_effect = self._edit
        self.session = tg.Conversation(
            self.bot, BINDING, int(time.time()) - 1, saved=saved
        )

    def _post(self, chat, text, buttons):
        if chat != OWNER:
            raise AssertionError("Wrong recipient")
        self.counter += 1
        self.prompts.append((text, buttons))
        return self.counter

    def _edit(self, chat, message, text, buttons):
        if chat != OWNER or message != self.counter:
            raise AssertionError("Wrong edit")
        self.prompts[-1] = (text, buttons)

    def say(self, text):
        self.counter += 1
        self.session.receive(input_message(self.counter, text))

    def button(self, label):
        data = next(
            key for row in self.prompts[-1][1] for title, key in row if title == label
        )
        return {
            "callback_query": {
                "message": {"chat": CHAT, "from": BOT, "message_id": self.counter},
                "from": HUMAN,
                "id": "synthetic",
                "data": data,
            }
        }

    def tap(self, label):
        self.session.receive(self.button(label))

    def review(self):
        self.say("/start setup")
        self.say("Example Academy")
        self.say("2034")
        self.say("product design, UX")
        self.tap("Both")
        self.tap("Scholarships")
        self.tap("Continue")
        self.tap("Student or recent graduate")
        self.tap("Include remote")
        self.say("May to August 2031")


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.save = self.enterContext(patch.object(tg, "save_first_profile"))
        self.app = Journey()

    def test_unconfirmed_first_prompt_waits_for_a_fresh_owner_command(self):
        app = self.app
        with redirect_stdout(StringIO()) as log:
            app.bot.send.side_effect = tg.PromptUnavailable("private transport detail")
            app.say("/setup")
            self.assertEqual(
                log.getvalue(), "Private prompt unconfirmed. Send /setup to resume.\n"
            )
            self.assertFalse(app.session.actions)
            app.bot.send.side_effect = app._post
            app.session.receive(input_message(1, "/setup"))
            app.session.receive(input_message(2, "/setup", forward_date=1))
            app.say("/start")
            app.say("Unconfirmed school")
            app.bot.send.assert_called_once()
            self.assertEqual(app.session.draft.key, "university")
            app.say("/setup")
            self.assertIn("School", app.prompts[-1][0])
            app.say("Example Academy")
            self.assertEqual(app.session.draft.key, "graduation_year")
            app.say("/cancel")
            app.say("/setup")
        self.assertEqual(log.getvalue().count("First private prompt confirmed."), 1)
        self.assertNotIn("Example Academy", log.getvalue())
        self.save.assert_not_called()

    def test_mid_question_send_failure_keeps_answer_and_rejects_stale_button(self):
        app = self.app
        app.say("/setup")
        stale = app.button("Skip")
        app.bot.send.side_effect = tg.PromptUnavailable("private transport detail")
        with redirect_stdout(StringIO()) as log:
            app.say("Example Academy")
            app.session.receive(stale)
            self.assertIn("/setup", app.bot.answer.call_args.args[1])
            app.say("2034")
            self.assertFalse(app.session.actions)
            self.assertEqual(app.bot.send.call_count, 2)
            app.bot.send.side_effect = app._post
            app.say("/setup")
            app.session.receive(stale)
            self.assertEqual(app.session.draft.key, "graduation_year")
            self.assertEqual(app.session.draft.draft["university"], "Example Academy")
            app.tap("Skip")
            self.assertEqual(app.session.draft.key, "interests")
        self.assertEqual(
            log.getvalue(), "Private prompt unconfirmed. Send /setup to resume.\n"
        )
        self.save.assert_not_called()

    def test_failed_prompt_can_be_cancelled_or_stopped(self):
        for command in ("/cancel", "/stop"):
            app = Journey()
            app.bot.send.side_effect = tg.PromptUnavailable()
            app.say("/setup")
            app.bot.send.side_effect = app._post
            app.say(command)
            self.assertIsNone(app.session.draft)
            self.assertEqual(app.session.done, command == "/stop")
            self.assertIn("discarded", app.prompts[-1][0])
        self.save.assert_not_called()

    def test_other_errors_and_a_failed_save_acknowledgement_still_stop(self):
        app = self.app
        app.bot.send.side_effect = tg.PilotError("Rejected")
        with self.assertRaises(tg.PilotError):
            app.say("/setup")
        app = Journey()
        app.review()
        app.bot.send.side_effect = tg.PromptUnavailable()
        with self.assertRaises(tg.PromptUnavailable):
            app.tap("Save profile")
        self.assertTrue(app.session.done)
        app.say("/setup")
        self.save.assert_called_once()

    def test_stale_messages_forwarding_and_mismatched_users(self):
        app = self.app
        for override in [
            {"date": 0},
            {"edit_date": 1},
            {"forward_origin": {}},
            {"via_bot": {}},
            {"from": {"id": OWNER, "is_bot": True}},
            {"chat": {"id": OWNER, "type": "group"}},
            {"from": {"id": 11, "is_bot": False}},
            {"message_id": True},
            {
                "from": {"id": 11, "is_bot": False},
                "chat": {"id": 11, "type": "private"},
            },
        ]:
            app.session.receive(input_message(1, "/start", **override))
        app.say("/start previousprivatecode")
        app.say("a stray answer")
        app.bot.send.assert_not_called()
        app.say("/start")
        app.say("/start privatepreviouscode")
        app.session.receive(input_message(1, "Stale College"))
        self.assertEqual(app.session.draft.key, "university")
        self.assertEqual(len(app.prompts), 1)
        app.say("/cancel")
        self.assertIsNone(app.session.draft)
        app.say("/setup")
        self.assertEqual(app.session.draft.key, "university")
        self.save.assert_not_called()

    def test_save_requires_current_owner_button_and_cannot_be_replayed(self):
        app = self.app
        app.review()
        self.assertEqual(app.bot.edit.call_count, 1)
        self.assertIn("Example Academy", app.prompts[-1][0])
        old = app.button("Save profile")
        app.tap("Change an answer")
        app.tap("School")
        app.say("New Academy")
        app.session.receive(old)
        app.say("save")
        current = app.button("Save profile")
        query = current["callback_query"]
        for changes in [
            {"from": {"id": 11, "is_bot": False}},
            {"message": query["message"] | {"from": {"id": 11, "is_bot": True}}},
            {"message": query["message"] | {"message_id": 1}},
            {"data": "setup.save"},
            {"data": old["callback_query"]["data"]},
        ]:
            app.session.receive({"callback_query": query | changes})
        self.save.assert_not_called()
        app.session.receive(current)
        app.session.receive(current)
        self.save.assert_called_once()
        owner, profile = self.save.call_args.args
        self.assertEqual(owner, BINDING)
        self.assertEqual(profile["university"], "New Academy")
        self.assertEqual(profile["frequency"], "off")
        self.assertEqual(profile["experience"], "early")
        self.assertTrue(profile["full_time_jobs_only"])
        self.assertEqual(
            profile["categories"],
            ("internship", "job", "event", "hackathon", "scholarship"),
        )
        self.assertEqual(profile["ai_mode"], "smart")
        self.assertEqual(profile["timezone"], "Asia/Singapore")
        self.assertEqual(profile["countries"], ("Singapore",))
        self.assertEqual(profile["source_packs"], ("singapore",))
        self.assertTrue(app.session.done)
        self.assertIsNone(app.session.draft)

    def test_invalid_choices_and_old_keyboard_after_toggle(self):
        app = self.app
        app.say("/setup")
        app.tap("Skip")
        app.say("not a year")
        self.assertIn("four-digit", app.prompts[-1][0])
        app.tap("Skip")
        app.tap("Skip")
        app.tap("Full-time jobs only")
        stale = app.button("Scholarships")
        app.session.receive(stale)
        app.session.receive(stale)
        app.bot.edit.assert_called_once()
        self.assertIn("job", app.session.draft.draft["categories"])
        self.assertNotIn("internship", app.session.draft.draft["categories"])
        self.assertIn("scholarship", app.session.draft.draft["categories"])
        self.assertIn("newest", app.bot.answer.call_args.args[1])
        # Telegram marks a keyboard edited by the bot with edit_date. A fresh
        # button press on that message remains a valid private owner action.
        current = app.button("Continue")
        current["callback_query"]["message"]["edit_date"] = int(time.time())
        app.session.receive(current)
        self.assertEqual(app.session.draft.key, "experience")

    def test_failed_write_has_no_success_reply(self):
        app = self.app
        app.review()
        self.save.side_effect = tg.PilotError("Unable to verify.")
        with self.assertRaises(tg.PilotError):
            app.tap("Save profile")
        self.assertIn("couldn't confirm", app.prompts[-1][0])
        self.assertTrue(app.session.done)

    def test_bounded_polling_and_final_acknowledgement(self):
        bot = self.app.bot
        bot.updates.side_effect = [
            tg.PollRetry(1),
            [{"update_id": 12, **input_message(1, "/stop")}, {"update_id": 13}],
            tg.PollRetry(2),
        ]
        with patch.object(time, "sleep") as sleep:
            tg.listen(bot, BINDING)
            sleep.assert_called_once_with(1)
        self.assertEqual(
            bot.updates.call_args_list, [call(None, 30), call(None, 30), call(13, 0)]
        )
        self.save.assert_not_called()

    def test_timeout_and_retries_end_without_persisting(self):
        bot = self.app.bot
        tg.listen(bot, BINDING, seconds=0)
        bot.updates.assert_not_called()
        bot.updates.side_effect = tg.PollRetry()
        with patch.object(time, "sleep"), self.assertRaises(tg.PilotError):
            tg.listen(bot, BINDING)
        self.assertEqual(bot.updates.call_count, 6)
        self.save.assert_not_called()

    def test_read_only_default_isolation_and_log_redaction(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(tg.Bot, "from_env", return_value=self.app.bot) as create,
            patch.object(tg, "read_binding", return_value=BINDING) as read,
            patch.object(tg, "listen") as listen,
            redirect_stdout(StringIO()) as out,
            redirect_stderr(StringIO()) as err,
        ):
            for key in (
                "TELEGRAM_BOT_TOKEN",
                "DATABASE_URL",
                "BOT_ENABLED",
                "DELIVERY_ENABLED",
                "FEEDBACK_ENABLED",
                "PILOT_PROFILE",
                "PILOT_CHAT_CODE",
                "PILOT_ONBOARDING",
                "SEMANTIC_MODE",
            ):
                with patch.dict(os.environ, {key: "true"}):
                    self.assertEqual(tg.main(), 1)
            create.assert_not_called()
            self.assertEqual(tg.main(), 0)
            self.app.bot.updates.assert_called_once_with(None, 0)
            listen.assert_not_called()
            read.side_effect = ValueError("PRIVATE")
            self.assertEqual(tg.main(), 1)
            for value in ("PRIVATE", BINDING, str(OWNER)):
                self.assertNotIn(value, out.getvalue() + err.getvalue())


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.first = self.enterContext(patch.object(tg, "save_first_profile"))
        self.save = self.enterContext(patch.object(tg, "save_preferences"))
        raw = PAUSED | {
            "frequency": "weekly",
            "weekday": 4,
            "delivery_time": "08:15",
            "categories": ["job", "event"],
            "excluded_keywords": ["hidden keyword"],
        }
        self.saved = telegram_store.SavedPreferences(BINDING, 8, raw)
        self.app = Journey(self.saved)

    def tearDown(self):
        self.first.assert_not_called()

    def test_unconfirmed_edit_resumes_settings_with_fresh_buttons_only(self):
        app = self.app

        def unconfirmed(*args):
            app._edit(*args)
            raise tg.PromptUnavailable("private transport detail")

        with redirect_stdout(StringIO()) as log:
            app.say("/settings")
            app.tap("Other opportunities")
            previous = app.button("Continue")
            app.bot.edit.side_effect = unconfirmed
            app.tap("Hackathons")
            uncertain = app.button("Continue")
            self.assertFalse(app.session.actions)
            app.session.receive(previous)
            app.session.receive(uncertain)
            self.assertIn("/settings", app.bot.answer.call_args.args[1])
            app.say("/setup")
            app.say("ignored answer")
            app.bot.edit.assert_called_once()
            self.assertEqual(app.bot.send.call_count, 2)
            app.say("/settings")
            app.session.receive(uncertain)
            self.assertEqual(app.session.draft.key, "categories")
            app.tap("Continue")
            self.assertIn("Hackathons", app.prompts[-1][0])
        self.assertEqual(
            log.getvalue(), "Private prompt unconfirmed. Send /settings to resume.\n"
        )
        self.save.assert_not_called()

    def test_private_command_and_explicit_current_button_only(self):
        app = self.app
        for text in ("/start", "/setup", "/start setup", "settings"):
            app.say(text)
        for override in (
            {"date": 0},
            {"forward_date": 1},
            {"edit_date": 1},
            {"chat": {"id": OWNER, "type": "group"}},
            {"from": {"id": 11, "is_bot": False}},
        ):
            app.session.receive(input_message(6, "/settings", **override))
        app.bot.send.assert_not_called()
        app.say("/settings")
        self.assertIn("Illustration", app.prompts[-1][0])
        self.assertIn("Friday at 08:15", app.prompts[-1][0])
        self.assertIn("saved hours", app.prompts[-1][0])
        self.assertNotIn("hidden keyword", app.prompts[-1][0])
        with self.assertRaises(StopIteration):
            app.button("Save changes")
        app.tap("Work")
        app.tap("Internships only")
        stale = app.button("Save changes")
        app.tap("Other opportunities")
        app.tap("Hackathons")
        app.tap("Continue")
        app.tap("Interests")
        app.say("token=private")
        self.assertNotIn("private", app.prompts[-1][0])
        app.say("Design, business")
        app.tap("Notifications")
        app.say("daily")
        self.assertIn("Choose a notification", app.prompts[-1][0])
        app.tap("Off (pause)")
        app.session.receive(stale)
        app.say("save")
        button = app.button("Save changes")
        app.session.receive(
            {
                "callback_query": button["callback_query"]
                | {"from": {"id": 11, "is_bot": False}}
            }
        )
        self.save.assert_not_called()
        app.session.receive(button)
        app.session.receive(button)
        self.save.assert_called_once_with(
            self.saved,
            {
                "categories": ["internship", "event", "hackathon"],
                "interests": ["Design", "business"],
                "frequency": "off",
            },
        )
        self.assertIn("paused", app.prompts[-1][0])
        self.assertTrue(app.session.done)

    def test_undo_cancel_resume_and_safe_interests(self):
        app = self.app
        app.say("/settings")
        app.tap("Other opportunities")
        app.tap("✓ Events")
        app.tap("Back")
        self.assertIn("Other opportunities — Events", app.prompts[-1][0])
        app.tap("Work")
        app.tap("Both")
        app.say("/cancel")
        self.assertIsNone(app.session.draft)
        self.assertIn("/settings", app.prompts[-1][0])
        app.say("/settings")
        self.assertEqual(app.session.draft.profile(), {})
        app.tap("Notifications")
        app.tap("Back")
        app.tap("Notifications")
        app.tap("Daily")
        app.tap("Save changes")
        self.save.assert_called_once_with(self.saved, {"frequency": "daily"})

        edited = telegram_store.SavedPreferences(
            BINDING,
            9,
            self.saved.raw | {"interests": ["x" * 400] * 100, "frequency": "off"},
        )
        app = Journey(edited)
        app.say("/settings")
        self.assertIn("hidden", app.prompts[-1][0])
        app.tap("Interests")
        self.assertNotIn("x" * 200, app.prompts[-1][0])
        app.tap("Clear interests")
        app.tap("Notifications")
        app.tap("Weekly")
        app.tap("Save changes")
        self.save.assert_called_with(edited, {"frequency": "weekly", "interests": []})

    def test_neither_requires_extras_and_returning_to_work_keeps_advanced_settings(
        self,
    ):
        raw = PAUSED | {"categories": ["internship"], "experience": "any"}
        saved = telegram_store.SavedPreferences(BINDING, 4, raw)
        app = Journey(saved)
        app.say("/settings")
        app.tap("Work")
        app.tap("Neither")
        app.tap("Continue")
        self.assertIn("at least one", app.bot.answer.call_args.args[1])
        app.tap("Scholarships")
        app.tap("Continue")
        self.assertEqual(app.session.draft.profile(), {"categories": ["scholarship"]})
        app.tap("Work")
        app.tap("Full-time jobs only")
        app.tap("Save changes")
        self.save.assert_called_once_with(
            saved, {"categories": ["job", "scholarship"], "full_time_jobs_only": True}
        )

    def test_edit_conflict_avoids_false_confirmation_and_session_is_bounded(self):
        app = self.app
        app.say("/settings")
        app.tap("Notifications")
        app.tap("Daily")
        self.save.side_effect = tg.PilotError("Conflict")
        with self.assertRaises(tg.PilotError):
            app.tap("Save changes")
        self.assertIn("couldn't confirm", app.prompts[-1][0])
        self.assertNotIn("Alerts are off", app.prompts[-1][0])
        self.assertTrue(app.session.done)
        with self.assertRaises(tg.PilotError):
            tg.Conversation(app.bot, "bad", 0, saved=self.saved)
        tg.listen(app.bot, BINDING, seconds=0, saved=self.saved)
        app.bot.updates.assert_not_called()

    def test_edit_mode_has_dedicated_read_and_never_logs_answers(self):
        with (
            patch.dict(os.environ, {"PILOT_ONBOARDING": "edit"}, clear=True),
            patch.object(tg.Bot, "from_env", return_value=self.app.bot),
            patch.object(tg, "read_preferences", return_value=self.saved) as read,
            patch.object(tg, "read_binding") as first,
            redirect_stdout(StringIO()) as out,
            redirect_stderr(StringIO()) as err,
        ):
            self.app.bot.updates.side_effect = [
                [
                    {
                        "update_id": 20,
                        **input_message(1, "/settings", date=int(time.time()) - 30),
                    },
                    {"update_id": 21, **input_message(2, "/stop")},
                ],
                [],
            ]
            self.assertEqual(tg.main(), 0)
            first.assert_not_called()
            read.assert_called_once()
            self.app.bot.send.assert_called_once()
            self.assertIn("discarded", self.app.prompts[-1][0])
            self.save.assert_not_called()
            for value in (BINDING, "Illustration", "hidden keyword"):
                self.assertNotIn(value, out.getvalue() + err.getvalue())


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class RoundTrip(unittest.TestCase):
    def test_chat_to_first_profile(self):
        with psycopg.connect(DSN) as db, db.transaction(force_rollback=True):
            pilot_setup.prepare(db, str(OWNER))
            db.execute(
                "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role"
            )
            with (
                patch.object(telegram_store, "connection_settings", return_value={}),
                patch.object(telegram_store, "check_connection"),
                patch.object(telegram_store, "psycopg") as connector,
            ):
                connector.connect.return_value = nullcontext(db)
                app = Journey()
                app.review()
                self.assertEqual(telegram_store.read_binding(), BINDING)
                app.tap("Save profile")
                db.execute("SET LOCAL search_path TO opportunity_bot")
                p = load_profile(db)
                self.assertEqual(p.interests, ("product design", "UX"))
                self.assertEqual(p.source_packs, ("singapore",))
                self.assertEqual(p.experience, "early")
                self.assertTrue(p.full_time_jobs_only)
                self.assertIn("internship", p.categories)
                self.assertIn("job", p.categories)
                self.assertEqual(p.frequency, "off")
                self.assertEqual(p.windows[0].end, "2031-08")
                self.assertEqual(
                    db.execute("SELECT mode,zone FROM runtime_settings").fetchone(),
                    ("smart", "Asia/Singapore"),
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM deliveries").fetchone(), (0,)
                )
                edit = Journey(telegram_store.read_preferences())
                edit.say("/settings")
                edit.tap("Work")
                edit.tap("Internships only")
                edit.tap("Save changes")
                updated = saved_profile(db)
                self.assertNotIn("job", updated.categories)
                self.assertIn("event", updated.categories)
                self.assertEqual(updated.windows, p.windows)
                self.assertEqual(updated.frequency, "off")
                resume = Journey(telegram_store.read_preferences())
                resume.say("/settings")
                resume.tap("Notifications")
                resume.tap("Daily")
                resume.tap("Save changes")
                with self.assertRaises(tg.PilotError):
                    saved_profile(db)
                self.assertEqual(
                    telegram_store.read_preferences().raw["frequency"], "daily"
                )
