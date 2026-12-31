import subprocess
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout, chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from io import StringIO
from scripts.check_secrets import matches, private_path, main, scan


class SecretTests(unittest.TestCase):
    def test_private_paths(self):
        for path in [
            ".env",
            "test/.env.production",
            "run-output/preview.html",
            "x.key",
            "private.dump",
            "preview-key.txt",
            "downloads/preview.json",
            "preview.json.age",
        ]:
            self.assertTrue(private_path(path))
        self.assertFalse(private_path(".env.example"))

    def test_private_name_is_detected_even_for_reused_blob_and_renamed_file(self):
        with TemporaryDirectory() as temp, chdir(temp):

            def git(*args):
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "user.name=Example",
                        "-c",
                        "user.email=test@example.org",
                        "-c",
                        "commit.gpgSign=false",
                        *args,
                    ],
                    check=True,
                    capture_output=True,
                )

            git("init")
            Path("public.txt").write_text("example")
            Path(".env").write_text("example")
            git("add", "-f", ".env", "public.txt")
            self.assertEqual([rule for _, _, rule in scan()], ["private file"])
            git("commit", "-m", "Synthetic fixture")
            git("mv", ".env", "renamed.txt")
            git("commit", "-m", "Rename reused file")
            self.assertFalse(list(scan()))
            self.assertEqual([rule for _, _, rule in scan(True)], ["private file"])

    def test_pattern_signals(self):
        for credential in [
            b"123456789:" + b"x" * 35,
            b"ghp_" + b"a" * 38,
            b"postgresql://tester:" + b"synthetic" + b"@localhost",
            b"-----BEGIN " + b"PRIVATE KEY-----",
            b"AGE-SECRET-KEY-1" + b"X" * 58,
            b"person@" + b"gmail.com",
            b"TELEGRAM_CHAT_ID=" + b"9" * 9,
            b"postgres." + b"a" * 20 + b"@host",
            b"https://" + b"a" * 20 + b".supabase.co",
            b"PILOT_PROJECT_REF=" + b"b" * 20,
            b"PILOT_CHAT_CODE=" + b"c" * 32,
            b"PILOT_DB_PASSWORD=" + b"d" * 18,
            b"export PILOT_DB_PASSWORD=" + b"small",
        ]:
            self.assertTrue(list(matches(credential)))
        self.assertFalse(
            list(matches(b"TELEGRAM_BOT_TOKEN: \x24{{ secrets.TELEGRAM_BOT_TOKEN }}"))
        )

    def test_report_redaction(self):
        with (
            patch("sys.argv", ["scan"]),
            patch(
                "scripts.check_secrets.scan",
                return_value=[("123abc", 42, "GitHub token")],
            ),
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(main(), 1)
            self.assertIn("123abc line 42", output.getvalue())

    def test_github_checks_are_read_only_and_fail_closed(self):
        for response, code, expected in [
            (b"0\n", 0, "Checked counts are zero"),
            (b"1\n", 1, "Actions secrets — 1"),
            (b"private response", 1, "UNVERIFIED"),
            (FileNotFoundError("private error"), 1, "UNVERIFIED"),
            (
                subprocess.CalledProcessError(1, "gh", stderr=b"private error"),
                1,
                "UNVERIFIED",
            ),
        ]:
            with (
                self.subTest(expected=expected),
                patch("sys.argv", ["scan", "--github", "owner/example"]),
                patch("scripts.check_secrets.scan", return_value=[]),
                patch("scripts.check_secrets.subprocess.run") as api,
                redirect_stdout(StringIO()) as out,
            ):
                if isinstance(response, bytes):
                    api.return_value.stdout = response
                else:
                    api.side_effect = response
                self.assertEqual(main(), code)
                self.assertIn(expected, out.getvalue())
                self.assertNotIn("private", out.getvalue())
                self.assertEqual(api.call_count, 10)
                for call in api.call_args_list:
                    args = call.args[0]
                    self.assertEqual(args[args.index("--method") + 1], "GET")
                    self.assertIn(".total_count", args)
                    self.assertTrue(call.kwargs["capture_output"])

    def test_default_scan_never_invokes_the_github_cli(self):
        with (
            patch("sys.argv", ["scan"]),
            patch("scripts.check_secrets.scan", return_value=[]),
            patch("scripts.check_secrets.subprocess.run") as api,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(main(), 0)
            api.assert_not_called()
