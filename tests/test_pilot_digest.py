"""One manual pilot reply, using synthetic updates only."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import time
import unittest
from unittest.mock import Mock, call, patch

import yaml

from oppbot.profile import Profile
from scripts import pilot_digest as digest
from scripts.pilot_preview import isolated_scan
from scripts.pilot_telegram import PilotError
from scripts.telegram_io import PollRetry
from tests.test_telegram_onboarding import BINDING, OWNER, input_message
from tests.test_telegram_store import PAUSED
from tests.test_telegram_workflow import WORKFLOWS


def update(text="/digest", number=23, **extra):
    return {"update_id": number, **input_message(number, text, **extra)}


class PrivateDigest(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(
            patch.dict(os.environ, {"PILOT_DIGEST": "send"}, clear=True)
        )
        self.log = self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(self.log))
        self.profile = Profile.parse(PAUSED | {"source_packs": ["technology"]})
        self.read = self.enterContext(
            patch.object(digest, "read_saved", return_value=(self.profile, BINDING))
        )
        self.bot = Mock()
        self.session = self.enterContext(
            patch.object(
                digest,
                "open_digest_session",
                return_value=(self.bot, self.profile, BINDING),
            )
        )
        self.receipt = self.enterContext(patch.object(digest, "save_receipt"))
        self.bot.username = "ExampleTestBot"
        self.bot.updates.side_effect = [[update()], [update()], []]
        self.scan = self.enterContext(patch.object(digest, "isolated_scan"))
        self.scan.return_value = dict(
            expected=4,
            productive=4,
            records=10,
            eligible=7,
            scoring="MiniLM",
            baseline=0,
            organisations=1,
            largest=1,
            statuses={"active": 4},
            categories={"internship": 1},
            candidates={"internship": 7},
            cards=[
                dict(
                    title="Design Intern",
                    company="Fictional Studio",
                    category="internship",
                    location="Singapore",
                    url="https://www.internsg.com/job/design-intern/",
                )
            ],
        )

    def test_manual_scope(self):
        source = (WORKFLOWS / "pilot-digest.yml").read_text()
        flow = yaml.load(source, Loader=yaml.BaseLoader)
        self.assertEqual(set(flow["on"]), {"workflow_dispatch"})
        inputs = flow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(
            set(inputs),
            {"action", "work_scope", "keep_receipt"},
        )
        self.assertEqual(inputs["keep_receipt"]["default"], "false")
        self.assertEqual(inputs["action"]["default"], "check")
        self.assertEqual(inputs["action"]["options"], ["check", "send"])
        self.assertEqual(flow["permissions"], {"contents": "read"})
        self.assertEqual(
            flow["concurrency"],
            {"group": "opportunity-radar", "cancel-in-progress": "false"},
        )
        job = flow["jobs"]["digest"]
        self.assertEqual(
            job["if"],
            "github.event.repository.private == true && github.ref == 'refs/heads/main' && github.run_attempt == 1",
        )
        env = job["steps"][-1]["env"]
        self.assertEqual(env["PILOT_KEEP_RECEIPT"], "${{ inputs.keep_receipt }}")
        self.assertEqual(source.count("secrets."), 5)
        for key in (
            "PILOT_DB_PASSWORD",
            "PILOT_TELEGRAM_BOT_TOKEN",
            "PILOT_BOT_USERNAME",
            "PILOT_POOLER_HOST",
            "PILOT_PROJECT_REF",
        ):
            self.assertEqual(env[key], "${{ secrets." + key + " }}")
        for key in ("BOT_ENABLED", "DELIVERY_ENABLED", "FEEDBACK_ENABLED"):
            self.assertEqual(env[key], "false")
        self.assertNotIn("upload-artifact", source)

    def test_check_does_not_poll_or_send(self):
        os.environ.clear()
        self.assertEqual(digest.main(), 0)
        os.environ["PILOT_DIGEST"] = "daily"
        self.assertEqual(digest.main(), 1)
        self.read.assert_called_once_with(with_owner=True)
        self.session.assert_not_called()
        self.scan.assert_not_called()

    def test_accept_only_fresh_original_owner_request(self):
        now = int(time.time())
        for bad in [
            update("/start"),
            update("/digest@otherbot"),
            update("/digest 23"),
            update(date=now - 3601),
            update(date=now + 42),
            update(edit_date=now),
            update(forward_date=now),
            update(sender_business_bot={}),
            update(chat={"type": "group", "id": OWNER}),
            update(**{"from": {"id": OWNER, "is_bot": True}}),
            update(
                chat={"type": "private", "id": 7},
                **{"from": {"id": 7, "is_bot": False}},
            ),
            {"update_id": 8, "edited_message": input_message(8, "/digest")["message"]},
        ]:
            self.assertIsNone(digest.request([bad], BINDING, self.bot.username, now))
        self.assertEqual(
            digest.request(
                [update("/digest@ExampleTestBot", date=now)],
                BINDING,
                self.bot.username,
                now,
            ),
            (OWNER, 23),
        )
        with self.assertRaises(PilotError):
            digest.listen(self.bot, BINDING, seconds=0)
        self.bot.send_digest.assert_not_called()

    def test_poll_waits_without_acking_then_confirms_only_the_owner_request(self):
        self.bot.updates.side_effect = [
            PollRetry(1),
            [update("/start")],
            [update(date=int(time.time()) - 3590)],
        ]
        with patch.object(time, "sleep") as sleep:
            self.assertEqual(digest.listen(self.bot, BINDING), (OWNER, 23))
        self.assertEqual(sleep.call_args_list, [call(1), call(10)])
        self.assertEqual(self.bot.updates.call_args_list, [call(None, 30)] * 3)
        self.bot.send_digest.assert_not_called()

    def test_truncated_queue_cannot_hide_cancellation(self):
        full = [update(number=n) for n in range(1, 101)]
        for polls in ([full], [[update()], full]):
            self.bot.updates.reset_mock()
            self.bot.updates.side_effect = polls
            self.assertEqual(digest.main(), 1)
            self.assertTrue(
                all(c.args[0] is None for c in self.bot.updates.call_args_list)
            )
            self.bot.send_digest.assert_not_called()

    def test_exactly_one_private_reply_after_recheck_and_ack(self):
        self.assertEqual(digest.main(), 0)
        self.receipt.assert_not_called()
        self.session.assert_called_once_with()
        self.read.assert_called_once_with(with_owner=True)
        self.assertEqual(self.scan.call_args.args[0].source_packs, ("singapore",))
        self.assertEqual(self.profile.source_packs, ("technology",))
        self.assertEqual(
            self.bot.method_calls[:3],
            [
                call.updates(None, 30),
                call.updates(None, 0),
                call.updates(24, 0),
            ],
        )
        self.bot.send_digest.assert_called_once()
        chat, text = self.bot.send_digest.call_args.args
        self.assertEqual(chat, OWNER)
        self.bot.send.assert_not_called()
        self.assertIn("<b>🚨 Internship Alert</b>", text)
        self.assertIn('">Apply</a>', text)
        self.assertIn("Design Intern", text)
        self.assertIn("Telegram confirmed one private test digest", self.log.getvalue())
        for value in (
            str(OWNER),
            BINDING,
            "Fictional Studio",
            "Design Intern",
            "Illustration",
        ):
            self.assertNotIn(value, self.log.getvalue())

    def test_only_confirmed_displayed_cards_can_reach_history(self):
        os.environ["PILOT_KEEP_RECEIPT"] = "true"
        self.bot.send_digest.return_value = 42
        cards = self.scan.return_value["cards"]
        cards.extend([cards[0], cards[0] | {"url": "https://example.org/undisplayed"}])
        self.assertEqual(digest.main(), 0)
        self.receipt.assert_called_once()
        profile, owner, day, message, shown = self.receipt.call_args.args
        self.assertEqual((profile, owner, message), (self.profile, BINDING, 42))
        self.assertEqual([i.url for i in shown], [cards[0]["url"]])
        self.assertEqual(self.receipt.call_args.kwargs, {"scoring": "MiniLM"})

    def test_failed_history_does_not_resend(self):
        os.environ["PILOT_KEEP_RECEIPT"] = "true"
        self.receipt.side_effect = RuntimeError("private data")
        self.assertEqual(digest.main(), 1)
        self.assertIn("Digest delivered", self.log.getvalue())
        self.assertNotIn("private data", self.log.getvalue())
        self.bot.send_digest.assert_called_once()

    def test_changed_owner_or_profile_aborts_before_ack(self):
        self.read.return_value = (self.profile, "different")
        self.assertEqual(digest.main(), 1)
        self.bot.updates.assert_called_once_with(None, 30)
        self.bot.send_digest.assert_not_called()

    def test_cancel_missing_command_or_failed_ack_prevents_send(self):
        for result in (
            [],
            [update(), update("/cancel", 24)],
            PilotError("poll failed"),
        ):
            self.bot.updates.side_effect = [[update()], result]
            self.assertEqual(digest.main(), 1)
        self.bot.updates.side_effect = [
            [update()],
            [update()],
            PilotError("ack failed"),
        ]
        self.assertEqual(digest.main(), 1)
        self.bot.send_digest.assert_not_called()

    def test_timeout_cannot_cause_retry_or_leak(self):
        os.environ["PILOT_KEEP_RECEIPT"] = "true"
        self.bot.send_digest.side_effect = TimeoutError("private token")
        self.assertEqual(digest.main(), 1)
        self.receipt.assert_not_called()
        self.bot.send_digest.assert_called_once()
        self.assertIn("delivery unconfirmed", self.log.getvalue())
        self.assertNotIn("private token", self.log.getvalue())
        self.assertNotIn("Telegram confirmed", self.log.getvalue())

    def test_empty_or_incomplete_scan_leaves_command_pending(self):
        self.scan.return_value["cards"] = []
        self.assertEqual(digest.main(), 1)
        self.bot.updates.assert_called_once_with(None, 30)
        self.bot.send_digest.assert_not_called()

    def test_digest_child_cannot_access_deployment_credentials(self):
        env = dict(
            PATH="/usr/bin",
            TEST_DATABASE_URL="loopback",
            PILOT_DB_PASSWORD="private",
            PILOT_AGE_RECIPIENT="not used",
            PILOT_TELEGRAM_BOT_TOKEN="secret",
        )
        with patch.dict(os.environ, env), patch("subprocess.run") as launch:
            launch.return_value.stdout = '{"cards":[]}'
            self.assertEqual(isolated_scan(self.profile, cards=True), {"cards": []})
        args, opts = launch.call_args
        self.assertIn("--cards", args[0])
        self.assertEqual(
            opts["env"],
            {
                "PATH": "/usr/bin",
                "TEST_DATABASE_URL": "loopback",
                "PILOT_SAMPLE": "private-profile",
                "PILOT_AGE_RECIPIENT": "",
            },
        )
        self.assertEqual(json.loads(opts["input"])["source_packs"], ["technology"])
        self.assertTrue(opts["capture_output"])
