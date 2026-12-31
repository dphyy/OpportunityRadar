"""Wait for one verified private /app request without opening the application."""

from scripts.pilot_telegram import PilotError, complete_queue, owner_command
from scripts.telegram_io import wait_for_request


def _request(updates, owner_hash, username, now):
    """Find the newest owner request or cancellation without consuming updates."""
    pending = None
    unrelated = False
    cancelled = False
    for row in complete_queue(updates):
        entry = owner_command(row, owner_hash, username, now)
        if not entry:
            unrelated = True
            continue
        chat, command, age = entry
        if command not in ("/app", "/cancel", "/stop"):
            unrelated = True
            continue
        if age > 900:
            continue
        if command in ("/cancel", "/stop"):
            cancelled = True
            pending = None
        elif not unrelated:
            cancelled = False
            pending = chat, row["update_id"]
        elif not pending:
            raise PilotError(
                "Resolve earlier pending Telegram updates before requesting the Mini App."
            )
    if cancelled:
        raise PilotError("The private Mini App request was cancelled.")
    return pending


def wait_for_app(bot, owner_hash, seconds=1200):
    print("Waiting for /app from the verified private owner.", flush=True)
    request = wait_for_request(bot, owner_hash, seconds, _request)
    if not request:
        raise PilotError("No recent private /app request from the owner. Nothing sent.")
    chat, update_id = request
    # Telegram only acknowledges prefixes. Leave every later update
    # queued, and never retry an ambiguous acknowledgement or send.
    bot.updates(update_id + 1, 0)
    bot._app_chat = chat
    return chat
