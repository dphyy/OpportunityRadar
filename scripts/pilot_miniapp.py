"""A single bounded, owner-requested Telegram Mini App integration test."""

from contextlib import contextmanager
from http.client import HTTPSConnection, HTTPException
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

from scripts.pilot_app_chat import wait_for_app
from scripts.pilot_setup import connection_settings
from scripts.pilot_telegram import PilotError
from scripts.telegram_io import Bot
from scripts.telegram_store import read_preferences, require_private_pilot

API = "/functions/v1/miniapp"
HOST = re.compile(
    rb"https://([a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.trycloudflare\.com)(?=[\s|])"
)
SERVER = "scripts/pilot_miniapp_server.ts"


def _base():
    return {k: os.environ[k] for k in ("HOME", "PATH", "DENO_DIR") if k in os.environ}


@contextmanager
def _child(args, env, log):
    with subprocess.Popen(
        args, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(4)
                except subprocess.TimeoutExpired:
                    process.kill()


def _output(log):
    return os.pread(log.fileno(), 65536, 0)


@contextmanager
def _route():
    # Keep the temporary hostname out of logs. Never pass credentials to the proxy.
    with (
        tempfile.TemporaryFile() as log,
        _child(
            [
                str(Path(os.environ["RUNNER_TEMP"]) / "cloudflared"),
                "tunnel",
                "--no-autoupdate",
                "--protocol",
                "http2",
                "--url",
                "http://127.0.0.1:8787",
            ],
            _base(),
            log,
        ) as tunnel,
    ):
        for _ in range(80):
            if tunnel.poll() is not None:
                break
            output = _output(log)
            match = HOST.search(output)
            if match and b"Registered tunnel connection" in output:
                yield match[1].decode("ascii"), tunnel
                return
            time.sleep(0.5)
        raise PilotError("The temporary HTTPS route did not connect. No button sent.")


def _build(origin):
    subprocess.run(
        ["node", "miniapp/build.mjs"],
        env={**_base(), "MINI_API_URL": origin + API},
        check=True,
        capture_output=True,
        timeout=20,
    )


def _command(origin, *, chat=None, owner=None):
    host = connection_settings()["host"]
    if (chat is None) == (owner is None):
        raise PilotError("Expected one owner verification method.")
    env = {
        key: os.environ[key]
        for key in (
            "PILOT_PROJECT_REF",
            "PILOT_POOLER_HOST",
            "PILOT_DB_PASSWORD",
            "PILOT_TELEGRAM_BOT_TOKEN",
        )
    }
    env["PILOT_MINI_ORIGIN"] = origin
    if owner is not None:
        env["PILOT_OWNER_HASH"] = owner
    else:
        env["PILOT_CHAT_ID"] = str(chat)
    args = [
        "deno",
        "run",
        "--no-prompt",
        "--no-lock",
        "--cached-only",
        "--allow-read=miniapp/dist,scripts/certs/supabase-prod-ca-2021.crt",
        "--allow-net=127.0.0.1:8787," + host + ":5432",
        "--allow-env=" + ",".join(env) + ",PGAPPNAME,PGTARGETSESSIONATTRS",
        SERVER,
    ]
    if owner is not None:
        args.append("--check")
    return args, {**_base(), **env}


def _failure(output):
    for stage in ("config", "build", "database", "owner", "start"):
        if b"Private Mini App failed at " + stage.encode() in output:
            return PilotError("Mini App failed during " + stage + " verification.")
    return PilotError("Mini App process unavailable. Check the runtime.")


def _check(origin, owner):
    args, env = _command(origin, owner=owner)
    result = subprocess.run(args, env=env, capture_output=True, timeout=35)
    if result.returncode:
        raise _failure(result.stderr)
    print("Verified Mini App build, database and private owner.", flush=True)


def _ready(host):
    # Check the actual external route, including rejection of unsigned access.
    for path in ("/", "/app.mjs", API):
        client = HTTPSConnection(host, timeout=5)
        try:
            if path == API:
                client.request(
                    "POST",
                    path,
                    b'{"op":"index","init":""}',
                    {"Content-Type": "application/json", "Origin": "https://" + host},
                )
            else:
                client.request("GET", path, headers={"Accept-Encoding": "identity"})
            response = client.getresponse()
            body = response.read(500001)
            if path == API:
                return response.status == 401
            if (
                response.status != 200
                or body
                != Path("miniapp/dist", path.lstrip("/") or "index.html").read_bytes()
            ):
                return False
        except (OSError, HTTPException):
            return False
        finally:
            client.close()


def _session(host, tunnel, bot, chat):
    origin = "https://" + host
    args, env = _command(origin, chat=chat)
    with tempfile.TemporaryFile() as log, _child(args, env, log) as server:
        deadline = time.monotonic() + 3540
        for _ in range(14):
            if server.poll() is not None:
                raise _failure(_output(log))
            if _ready(host):
                break
            time.sleep(2)
        else:
            raise PilotError(
                "Public HTTPS or unsigned-access check failed. No button sent."
            )
        print("Verified HTTPS assets and rejection of unsigned access.", flush=True)
        message = bot.open_app(chat, origin)
        try:
            print("Private Mini App button confirmed. Test session open.", flush=True)
            loaded = False
            while time.monotonic() < deadline:
                if tunnel.poll() is not None or server.poll() is not None:
                    raise PilotError("Mini App test host disconnected.")
                if not loaded and b"Owner loaded a private page." in _output(log):
                    loaded = True
                    print("Authenticated feed loaded.", flush=True)
                time.sleep(3)
        finally:
            bot.close_app(chat, message)
            print("Retired this session's Telegram button.", flush=True)


def _profile():
    saved = read_preferences()
    if saved.raw.get("frequency") != "off":
        raise PilotError("Pause notifications before starting a Mini App trial.")
    return saved


def run():
    action = os.getenv("PILOT_APP_ACTION", "check")
    require_private_pilot(explicit=True)
    if action not in ("check", "start"):
        raise PilotError("Choose check or start.")
    bot = Bot.from_env()
    saved = _profile()
    with _route() as (host, tunnel):
        origin = "https://" + host
        _build(origin)
        _check(origin, saved.owner)
        if action == "check":
            return
        chat = wait_for_app(bot, saved.owner)
        if _profile() != saved or tunnel.poll() is not None:
            raise PilotError(
                "The profile or session changed. Start a new private test."
            )
        _session(host, tunnel, bot, chat)


def main():
    try:
        run()
    except PilotError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print(
            "Private Mini App test stopped. Provider details withheld.", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
