"""One private Telegram reply to the bound owner's /digest command."""

import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from oppbot.model import Listing
from scripts.pilot_message import format_digest
from scripts.pilot_preview import KINDS, baseline, isolated_scan, report, work_scope
from scripts.pilot_receipt import save_receipt
from scripts.pilot_saved import open_digest_session, read_saved
from scripts.pilot_telegram import PilotError, complete_queue, owner_command
from scripts.telegram_io import wait_for_request


def request(updates, owner, username, now):
    """Use only a recent original command from the private, verified sender."""
    for row in reversed(complete_queue(updates)):
        entry = owner_command(row, owner, username, now)
        if not entry:
            continue
        chat, command, age = entry
        if age > 3600:
            continue
        if command in ("/cancel", "/stop"):
            return None
        if command == "/digest":
            return chat, row["update_id"]
    return None


def listen(bot, owner, seconds=1200):
    print("Waiting for /digest from the verified owner. Schedules off.", flush=True)
    result = wait_for_request(bot, owner, seconds, request)
    if not result:
        raise PilotError(
            "No recent private /digest command from the owner. Nothing sent."
        )
    return result


def run():
    action = os.getenv("PILOT_DIGEST", "check")
    if action not in ("check", "send"):
        raise PilotError("Choose check or send.")
    if action == "check":
        read_saved(with_owner=True)
        print("Verified dedicated bot, private owner and paused profile.", flush=True)
        return
    bot, profile, owner = open_digest_session()
    keep = os.getenv("PILOT_KEEP_RECEIPT", "false") == "true"

    search = work_scope(baseline(profile))
    chat, update = listen(bot, owner)
    print("Owner command verified. Scanning the Singapore baseline.", flush=True)
    stats = isolated_scan(search, cards=True)
    report(stats)
    if stats["expected"] != 4:
        raise PilotError("Expected four general Singapore sites. Nothing sent.")
    day = datetime.now(ZoneInfo("Asia/Singapore")).date()
    selected = []
    message, counts = format_digest(
        [Listing(source="", **row) for row in stats["cards"]], day, selected=selected
    )

    # Recheck the destination, unchanged profile and command after the scan.
    # No database connection is held while polling, fetching or replying.
    if read_saved(with_owner=True) != (profile, owner):
        raise PilotError("The pilot changed during collection. Nothing sent.")
    current = request(bot.updates(None, 0), owner, bot.username, int(time.time()))
    if not current or current[0] != chat or current[1] < update:
        raise PilotError("The private command was cancelled or expired. Nothing sent.")

    # Acknowledge the processed prefix before the only outbound attempt. Replaying
    # a workflow must never retry a send after an ambiguous network result.
    bot.updates(current[1] + 1, 0)
    try:
        message_id = bot.send_digest(chat, message)
    except Exception:
        raise PilotError(
            "Telegram delivery unconfirmed. Check the private chat before requesting another digest."
        ) from None
    print("Telegram confirmed one private test digest. Scheduled alerts remain off.")
    print("Sent counts", " | ".join(f"{k}={int(counts.get(k, 0))}" for k in KINDS))
    if keep:
        try:
            save_receipt(
                profile, owner, day, message_id, selected, scoring=stats["scoring"]
            )
        except Exception:
            raise PilotError(
                "Digest delivered. Could not verify the Mini App history. Do not resend."
            ) from None
        print("Verified Mini App history for the confirmed cards.")


def main():
    try:
        run()
    except PilotError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("Test digest stopped. No private details logged.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
