"""Test the private launch, host and expiry with no live providers."""

from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import os
from unittest import TestCase
from unittest.mock import Mock, patch

import yaml

from scripts import pilot_miniapp as app
from scripts.telegram_store import SavedPreferences
from tests.test_pilot_setup import ENV
from tests.test_telegram_store import OWNER, PAUSED
from tests.test_telegram_workflow import WORKFLOWS

HOST = "synthetic-123.trycloudflare.com"
ORIGIN = "https://" + HOST
PRIVATE = ENV | {
    "PILOT_TELEGRAM_BOT_TOKEN": "private token",
    "BOT_ENABLED": "false",
    "DELIVERY_ENABLED": "false",
    "FEEDBACK_ENABLED": "false",
}


class PrivateHost(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PRIVATE, clear=True))
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(self.out))
        self.bot = self.enterContext(patch.object(app.Bot, "from_env"))
        self.read = self.enterContext(patch.object(app, "read_preferences"))
        self.saved = SavedPreferences(OWNER, 1, PAUSED)
        self.read.return_value = self.saved
        self.tunnel = Mock()
        self.tunnel.poll.return_value = None
        self.route = self.enterContext(
            patch.object(app, "_route", return_value=nullcontext((HOST, self.tunnel)))
        )
        self.build = self.enterContext(patch.object(app, "_build"))
        self.check = self.enterContext(patch.object(app, "_check"))
        self.request = self.enterContext(
            patch.object(app, "wait_for_app", return_value=5)
        )

    def tearDown(self):
        for secret in [
            OWNER,
            HOST,
            PRIVATE["PILOT_TELEGRAM_BOT_TOKEN"],
            PRIVATE["PILOT_DB_PASSWORD"],
        ]:
            self.assertNotIn(secret, self.out.getvalue())

    def test_manual_only_workflow(self):
        source = (WORKFLOWS / "pilot-miniapp.yml").read_text()
        workflow = yaml.load(source, Loader=yaml.BaseLoader)
        inputs = workflow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs), {"action"})
        self.assertEqual(inputs["action"]["default"], "check")
        self.assertEqual(inputs["action"]["options"], ["check", "history", "start"])
        job = workflow["jobs"]["trial"]
        self.assertIn("github.run_attempt == 1", job["if"])
        self.assertEqual(
            workflow["concurrency"],
            {
                "group": "${{ inputs.action == 'history' && 'private-readback' || 'opportunity-radar' }}",
                "cancel-in-progress": "false",
            },
        )
        self.assertLessEqual(int(job["timeout-minutes"]), 85)
        env = next(s["env"] for s in job["steps"] if "env" in s)
        for key in ("BOT_ENABLED", "DELIVERY_ENABLED", "FEEDBACK_ENABLED"):
            self.assertEqual(env[key], "false")
        self.assertEqual(source.count("secrets."), 5)
        self.assertIn("sha256sum -c -", source)
        self.assertNotIn("upload-artifact", source)

    def test_check_never_polls_or_sends(self):
        self.assertEqual(app.main(), 0)
        self.build.assert_called_once_with(ORIGIN)
        self.check.assert_called_once_with(ORIGIN, OWNER)
        self.request.assert_not_called()
        self.bot.return_value.open_app.assert_not_called()

    def test_credentials_do_not_reach_proxy_or_command_line(self):
        self.assertFalse(any(k.startswith("PILOT_") for k in app._base()))
        for options, missing in (
            ({"chat": 5}, "PILOT_OWNER_HASH"),
            ({"owner": OWNER}, "PILOT_CHAT_ID"),
        ):
            args, env = app._command(ORIGIN, **options)
            self.assertNotIn(missing, env)
            self.assertEqual("--check" in args, "owner" in options)
            self.assertIn("--cached-only", args)
            self.assertNotIn("--allow-all", args)
            for secret in ("PILOT_DB_PASSWORD", "PILOT_TELEGRAM_BOT_TOKEN"):
                self.assertNotIn(env[secret], " ".join(args))

    def test_wrong_credentials_or_active_delivery_cannot_start(self):
        for key in (
            "BOT_ENABLED",
            "DELIVERY_ENABLED",
            "FEEDBACK_ENABLED",
            "DATABASE_URL",
            "TELEGRAM_BOT_TOKEN",
            "PILOT_OWNER_HASH",
            "PILOT_CHAT_ID",
        ):
            with patch.dict(os.environ, {key: "true"}):
                self.assertEqual(app.main(), 1)
        self.bot.assert_not_called()
        self.read.return_value = SavedPreferences(
            OWNER, 2, PAUSED | {"frequency": "daily"}
        )
        self.assertEqual(app.main(), 1)
        self.route.assert_not_called()

    def test_changed_profile_stops_before_launch(self):
        os.environ["PILOT_APP_ACTION"] = "start"
        self.read.side_effect = [self.saved, SavedPreferences(OWNER, 2, PAUSED)]
        with patch.object(app, "_session") as session:
            self.assertEqual(app.main(), 1)
            session.assert_not_called()
        self.request.assert_called_once_with(self.bot.return_value, OWNER)

    def test_failure_before_and_after_confirmation(self):
        os.environ["PILOT_APP_ACTION"] = "start"
        bot = self.bot.return_value
        bot.open_app.return_value = 78
        server = Mock()
        server.poll.return_value = None
        with (
            patch.object(app, "_child", return_value=nullcontext(server)),
            patch.object(app, "_ready", return_value=False) as ready,
            patch.object(app.time, "sleep"),
        ):
            self.assertEqual(app.main(), 1)
            bot.open_app.assert_not_called()
            bot.close_app.assert_not_called()
            ready.return_value = True
            server.poll.side_effect = [None, 1]
            self.assertEqual(app.main(), 1)
            bot.open_app.assert_called_once_with(5, ORIGIN)
            bot.close_app.assert_called_once_with(5, 78)
