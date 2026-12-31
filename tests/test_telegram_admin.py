"""No real Telegram updates or webhook registration."""

from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

from scripts import telegram_admin as admin

TOKEN = "42:" + "x" * 32
BOT = {"id": 42, "is_bot": True, "username": "ExampleBot"}
SECRET = "y" * 32
REF = "a" * 20


class TelegramAdminTests(TestCase):
    def setUp(self):
        self.read = self.enterContext(patch("scripts.pilot_telegram._read"))
        self.enterContext(patch.object(admin, "_read", self.read))
        self.post = self.enterContext(patch("requests.post"))
        self.enterContext(patch.object(admin, "getpass", side_effect=[TOKEN, SECRET]))
        self.prompts = self.enterContext(patch("builtins.input"))
        self.prompts.side_effect = ["@ExampleBot", REF, "YES"]
        self.enterContext(patch("sys.argv", ["admin", "register-feedback"]))
        self.output = self.enterContext(redirect_stdout(StringIO()))

    def tearDown(self):
        for value in (SECRET, TOKEN, REF):
            self.assertNotIn(value, self.output.getvalue())

    def test_wrong_bot(self):
        self.read.return_value = dict(BOT, username="OtherBot")
        with self.assertRaisesRegex(SystemExit, "identity"):
            admin.main()
        self.read.assert_called_once_with(TOKEN, "getMe")
        self.post.assert_not_called()

    def test_existing_webhook(self):
        self.read.side_effect = [BOT, {"url": "https://example.org/"}]
        with self.assertRaisesRegex(SystemExit, "existing webhook"):
            admin.main()
        self.post.assert_not_called()

    def test_redirect_is_not_a_confirmation(self):
        self.read.side_effect = [BOT, {"url": ""}]
        self.post.return_value.status_code = 307
        with self.assertRaisesRegex(SystemExit, "unconfirmed"):
            admin.main()
        self.assertFalse(self.post.call_args.kwargs["allow_redirects"])
        self.post.assert_called_once()

    def test_verifies_new_webhook(self):
        url = f"https://{REF}.supabase.co/functions/v1/feedback"
        self.read.side_effect = [BOT, {"url": ""}, {"url": url}]
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = {"ok": True, "result": True}
        admin.main()
        self.assertEqual(self.post.call_args.kwargs["json"]["url"], url)
        self.assertIn("registered", self.output.getvalue())

    def test_chat_id_requires_a_direct_private_challenge(self):
        self.prompts.side_effect = ["ExampleBot", ""]
        message = {
            "chat": {"id": 5, "type": "private"},
            "from": {"id": 5, "is_bot": False},
            "date": 100,
            "text": "/start abc",
        }
        self.read.side_effect = [BOT, {"url": ""}, [{"message": message}]]
        with (
            patch("sys.argv", ["admin", "chat-id"]),
            patch("time.time", return_value=101),
            patch("secrets.token_hex", return_value="abc"),
        ):
            admin.main()
        self.assertIn("TELEGRAM_CHAT_ID = 5", self.output.getvalue())
        self.post.assert_not_called()
