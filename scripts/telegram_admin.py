"""Local operator commands for a dedicated Telegram bot. No credentials in arguments."""

import argparse
from getpass import getpass
import re
import secrets

from scripts.pilot_telegram import PilotError, _owner_from_queue, _read, verify_identity


def webhook_url(token):
    info = _read(token, "getWebhookInfo")
    if not isinstance(info, dict) or not isinstance(info.get("url"), str):
        raise PilotError("Unable to verify the webhook.")
    return info["url"]


def register(token):
    import requests

    ref = input("Supabase project reference ").strip()
    secret = getpass("Feedback secret (hidden) ").strip()
    if not re.fullmatch("[a-z0-9]{20}", ref) or not re.fullmatch(
        "[A-Za-z0-9_-]{32,128}", secret
    ):
        raise PilotError("Invalid project reference or secret format.")
    if input("Confirm this bot has no active polling consumer by typing YES ") != "YES":
        raise PilotError("No changes made.")
    if webhook_url(token):
        raise PilotError("An existing webhook is registered. No changes made.")
    url = f"https://{ref}.supabase.co/functions/v1/feedback"
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/setWebhook",
            json=dict(
                url=url,
                secret_token=secret,
                allowed_updates=["callback_query"],
                max_connections=1,
            ),
            timeout=(4, 10),
            allow_redirects=False,
        )
        result = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError):
        result = None
    if (
        not isinstance(result, dict)
        or result.get("ok") is not True
        or result.get("result") is not True
        or webhook_url(token) != url
    ):
        raise PilotError("Webhook unconfirmed. Check its registration before retrying.")
    print("Telegram registered the feedback endpoint. No messages sent.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("chat-id", "register-feedback"))
    args = parser.parse_args()
    username = input("Dedicated bot username ").strip()
    token = getpass("Telegram bot token (hidden) ").strip()
    try:
        verify_identity(token, username)
        if args.action == "register-feedback":
            register(token)
            return
        if webhook_url(token):
            raise PilotError("Use chat-id before registering a webhook.")
        marker = secrets.token_hex(16)
        print("Send this command in your bot's private chat, then press Enter here.")
        print("/start", marker)
        input()
        print("TELEGRAM_CHAT_ID =", _owner_from_queue(token, marker, listen=False))
    except PilotError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
