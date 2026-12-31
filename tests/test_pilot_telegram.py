"""Entirely synthetic pilot identity tests. Block network at the transport boundary."""

import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import Mock, call, patch

from scripts import pilot_telegram as pilot

NOW = 1_900_000_000
BOT_ID = 123456789
CHAT = 123456789123
USERNAME = "Example_PilotBot"
TOKEN = f"{BOT_ID}:" + "x" * 35
CODE = "mocked_marker_" + "x" * 18
BOT = {"id": BOT_ID, "username": USERNAME, "is_bot": True}
EMPTY = {"url": ""}
ENV = {
    "PILOT_TELEGRAM_BOT_TOKEN": TOKEN,
    "PILOT_BOT_USERNAME": "@" + USERNAME.lower(),
    "PILOT_CHAT_CODE": CODE,
}


def start(owner=CHAT, **changes):
    return {
        "message": {
            "chat": {"id": owner, "type": "private"},
            "from": {"id": owner, "is_bot": False},
            "date": NOW - 10,
            "text": "/start " + CODE,
            **changes,
        }
    }


def response(result):
    fake = Mock(status=200)
    fake.read.return_value = json.dumps({"ok": True, "result": result}).encode()
    return fake


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ENV, clear=True))
        self.enterContext(patch.object(pilot.time, "time", return_value=NOW))
        self.client = self.enterContext(patch.object(pilot, "HTTPSConnection"))
        self.http = self.client.return_value
        self.sleep = self.enterContext(patch.object(pilot.time, "sleep"))

    def queue(self, *updates):
        self.http.getresponse.side_effect = [
            response(BOT),
            response(EMPTY),
            response(list(updates)),
        ]

    def run_cli(self, status):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(pilot.main(), status)
        for secret in (
            TOKEN,
            str(BOT_ID),
            CODE,
            USERNAME,
            str(CHAT),
            "raw-private-data",
        ):
            self.assertNotIn(secret, output.getvalue())

    def test_success_is_read_only_and_owner_stays_in_memory(self):
        self.queue(start(), start(), start(text="raw-private-data"))
        self.assertEqual(pilot.verify_owner(), str(CHAT))
        self.assertEqual(
            self.client.call_args_list, [call("api.telegram.org", timeout=12)] * 3
        )
        self.assertEqual(
            self.http.request.call_args_list,
            [
                call("GET", f"/bot{TOKEN}/getMe"),
                call("GET", f"/bot{TOKEN}/getWebhookInfo"),
                call(
                    "POST",
                    f"/bot{TOKEN}/getUpdates",
                    body=json.dumps({"timeout": 0}),
                    headers={
                        "Content-Type": "application/json",
                        "Cache-Control": "no-store",
                    },
                ),
            ],
        )
        self.assertEqual(self.http.close.call_count, 3)
        self.assertEqual(dict(os.environ), ENV)
        self.queue(start(date=NOW - 86400))
        self.run_cli(0)

    def test_listen_does_not_acknowledge_updates(self):
        self.http.getresponse.side_effect = [
            response(BOT),
            response(EMPTY),
            response([]),
            response([start(text="/start")]),
            response([start()]),
        ]
        with (
            patch.dict(os.environ, PILOT_LISTEN="true"),
            patch.object(pilot.time, "sleep"),
        ):
            self.run_cli(0)
        for req in self.http.request.call_args_list[2:]:
            self.assertEqual(json.loads(req.kwargs["body"]), {"timeout": 30})
        self.http.getresponse.side_effect = [
            response(BOT),
            response(EMPTY),
            Mock(status=409),
        ]
        self.run_cli(1)
        self.http.getresponse.side_effect = [
            response(BOT),
            response(dict(url="", allowed_updates=["callback_query"])),
        ]
        self.run_cli(1)

    def test_no_fallback_to_standard_credentials(self):
        for key in ENV:
            with (
                self.subTest(key=key),
                patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": TOKEN}),
            ):
                del os.environ[key]
                self.run_cli(1)
        for key, value in [
            ("PILOT_BOT_USERNAME", "Example"),
            ("PILOT_CHAT_CODE", "short"),
            ("PILOT_CHAT_CODE", "a" * 65),
            ("PILOT_CHAT_CODE", CODE + " "),
            ("PILOT_TELEGRAM_BOT_TOKEN", TOKEN + "/extra"),
        ]:
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                self.run_cli(1)
        self.client.assert_not_called()

    def test_unexpected_bot_or_webhook_stops_before_updates(self):
        for bad in [
            BOT | {"username": "UnexpectedBot"},
            BOT | {"id": BOT_ID + 1},
            BOT | {"is_bot": False},
            None,
        ]:
            self.http.reset_mock()
            self.http.getresponse.side_effect = [response(bad)]
            self.run_cli(1)
            self.assertEqual(self.http.request.call_count, 1)
        for bad in [{"url": "https://example.org/raw-private-data"}, {}, None]:
            self.http.reset_mock()
            self.http.getresponse.side_effect = [response(BOT), response(bad)]
            self.run_cli(1)
            self.assertEqual(self.http.request.call_count, 2)

    def test_wrong_private_message_is_rejected(self):
        for wrong in [
            {"edited_message": start()["message"]},
            start(chat={"id": CHAT, "type": "group"}),
            start(-3),
            start(True),
            start(2**53),
            start(**{"from": {"id": CHAT + 1, "is_bot": False}}),
            start(**{"from": {"id": CHAT, "is_bot": True}}),
            start(forward_origin={}),
            start(via_bot={}),
            start(edit_date=NOW),
            start(business_connection_id="forwarded"),
            start(sender_chat={"id": CHAT}),
            start(text=CODE),
            start(text="/start " + CODE + " extra"),
            start(text="/start ☃"),
            start(date=NOW - 86401),
            start(date=NOW + 1),
            start(date="now"),
        ]:
            self.queue(wrong)
            self.run_cli(1)

    def test_static_diagnostics_and_paste_spacing(self):
        self.queue(start(text=" /start  " + CODE + "\n"))
        self.run_cli(0)
        for rows, cause in [
            ([], "empty update queue"),
            ([start(text=CODE)], "code alone"),
            ([start(text="/start")], "without the code"),
            ([start(text="/start raw-private-data")], "differs"),
            ([start(date=NOW - 86402)], "timestamp"),
            ([start(forward_origin={})], "original direct"),
            ([{"edited_message": start()["message"]}], "no original"),
        ]:
            detail = pilot._diagnosis(rows, "/start " + CODE)
            self.assertIn(cause, detail)
            self.queue(*rows)
            self.run_cli(1)

    def test_empty_ambiguous_and_truncated_claims(self):
        self.queue()
        self.run_cli(1)
        self.queue(start(), start(CHAT + 1))
        self.run_cli(1)
        self.queue(start(), *[{} for _ in range(99)])
        self.run_cli(1)

    def test_identity_checks_recover_from_transient_errors_without_replaying_updates(
        self,
    ):
        limited = Mock(status=429)
        limited.read.return_value = b'{"parameters":{"retry_after":5}}'
        self.http.getresponse.side_effect = [
            OSError(TOKEN + CODE),
            Mock(status=503),
            response(BOT),
            limited,
            response(EMPTY),
            response([start()]),
        ]
        self.run_cli(0)
        self.assertEqual(self.sleep.call_args_list, [call(1), call(3), call(5)])
        self.assertEqual(
            [req.args[1].split("/")[-1] for req in self.http.request.call_args_list],
            ["getMe"] * 3 + ["getWebhookInfo"] * 2 + ["getUpdates"],
        )
        self.assertEqual(self.http.close.call_count, 6)

    def test_bounded_identity_retries_do_not_weaken_verification(self):
        for error in [Mock(status=500), Mock(status=408), TimeoutError(TOKEN)]:
            self.http.reset_mock()
            self.sleep.reset_mock()
            self.http.getresponse.side_effect = [error] * 3 + [response(BOT)]
            self.run_cli(1)
            self.assertEqual(self.sleep.call_args_list, [call(1), call(3)])
            self.assertEqual(self.http.close.call_count, 3)
        self.http.reset_mock()
        self.http.getresponse.side_effect = [
            Mock(status=502),
            response(BOT | {"username": "WrongBot"}),
        ]
        self.run_cli(1)
        self.assertEqual(self.http.request.call_count, 2)

    def test_no_retry_on_certificate_failure_or_queue_errors(self):
        self.http.getresponse.side_effect = [pilot.ssl.SSLCertVerificationError(TOKEN)]
        self.run_cli(1)
        self.http.getresponse.side_effect = [
            response(BOT),
            response(EMPTY),
            Mock(status=503),
        ]
        self.run_cli(1)
        self.sleep.assert_not_called()
        self.assertEqual(self.http.close.call_count, 4)

    def test_permanent_failures_are_redacted_and_never_followed(self):
        for code, payload in [
            (302, b"raw-private-data"),
            (401, b"raw-private-data"),
            (403, b"raw-private-data"),
            (404, b"raw-private-data"),
            (429, b"raw-private-data"),
            (429, b'{"parameters":{"retry_after":21}}'),
            (429, b'{"parameters":{"retry_after":true}}'),
            (200, b"raw-private-data"),
            (200, b'{"ok":false,"description":"raw-private-data"}'),
            (200, b" " * (pilot._MAX_BODY + 1)),
        ]:
            self.http.reset_mock()
            bad = Mock(status=code)
            bad.read.return_value = payload
            self.http.getresponse.side_effect = [bad]
            self.run_cli(1)
            self.assertEqual(self.http.request.call_count, 1)
            self.http.close.assert_called_once()
        self.sleep.assert_not_called()
        self.http.request.side_effect = OSError(TOKEN + CODE)
        self.run_cli(1)
        with (
            redirect_stderr(StringIO()),
            self.assertRaises(pilot.PilotError) as failure,
        ):
            pilot.verify_owner()
        self.assertIsNone(failure.exception.__context__)
