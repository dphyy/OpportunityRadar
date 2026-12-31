"""One owner, one bounded setup session, no scheduled work or digest delivery."""

import os
import secrets
import sys
import time
from contextlib import suppress

from oppbot.onboarding import InvalidReply, Preferences, Wizard
from oppbot.profile import Profile
from scripts.pilot_telegram import PilotError, _private_owner
from scripts.telegram_io import Bot, PollRetry, PromptUnavailable
from scripts.telegram_store import (
    read_binding,
    read_preferences,
    require_private_pilot,
    save_first_profile,
    save_preferences,
)


class Conversation:
    def __init__(self, bot, owner, earliest, *, saved=None):
        if saved is not None and saved.owner != owner:
            raise PilotError("Settings owner mismatch.")
        self.bot = bot
        self.owner = owner
        self.saved = saved
        self.command = "/settings" if saved is not None else "/setup"
        self.earliest = earliest
        self.draft = None
        self.actions = {}
        self.prompt = 0
        self.last_command = 0
        self.awaiting_resume = False
        self.done = False

    def _show(self, chat, *, edit=False, hint=None):
        text, rows = self.draft.screen()
        if hint:
            text = hint + "\n\n" + text
        self.actions = {}
        buttons = []
        for row in rows:
            buttons.append([])
            for label, action in row:
                key = "setup." + secrets.token_urlsafe(12)
                self.actions[key] = action
                buttons[-1].append((label, key))
        first = not self.prompt
        try:
            if edit:
                self.bot.edit(chat, self.prompt, text, buttons)
            else:
                self.prompt = self.bot.send(chat, text, buttons)
        except PromptUnavailable:
            # Telegram may have received the prompt. Retire both keyboards
            # and wait for the owner to explicitly request the current step.
            self.actions.clear()
            self.awaiting_resume = True
            print(
                f"Private prompt unconfirmed. Send {self.command} to resume.",
                flush=True,
            )
            return
        self.awaiting_resume = False
        if first and self.saved is None:
            print("First private prompt confirmed.", flush=True)

    def _cancel(self, chat, stop=False):
        self.draft = None
        self.actions.clear()
        self.awaiting_resume = False
        self.done = stop
        text = "Draft discarded. Nothing was saved."
        if not stop:
            text += f" Send {self.command} to start again during this session."
        self.bot.send(chat, text, [])

    def _save(self, chat):
        profile = self.draft.profile()
        self.done = True
        self.actions.clear()
        self.draft = None
        try:
            if self.saved is None:
                save_first_profile(self.owner, profile)
            else:
                save_preferences(self.saved, profile)
        except PilotError:
            self.bot.send(
                chat,
                "I couldn't confirm the save. Check the private run and reopen the session to review your settings.",
                [],
            )
            raise
        if self.saved is not None:
            print("Saved and verified private preferences.", flush=True)
            state = Profile.parse(self.saved.raw | profile).frequency
            note = (
                "Alerts are paused."
                if state == "off"
                else f"You chose {state} alerts. Automatic delivery also needs an enabled collector and delivery switch."
            )
            self.bot.send(chat, "Your preferences are saved. " + note, [])
            return
        print("First profile saved and verified. Alerts remain off.", flush=True)
        self.bot.send(
            chat,
            "Your OpportunityRadar profile is saved. Alerts are off. Whoever set up this bot can now run a private preview of your matches.",
            [],
        )

    def _message(self, m):
        chat = _private_owner(m, m.get("from"), self.owner)
        stamp = m.get("date")
        text = m.get("text")
        if (
            not chat
            or not isinstance(text, str)
            or type(stamp) is not int
            or not self.earliest <= stamp <= int(time.time()) + 30
            or "edit_date" in m
            or m["message_id"] <= max(self.prompt, self.last_command)
        ):
            return
        text = text.strip()
        if self.awaiting_resume and text not in (self.command, "/cancel", "/stop"):
            return
        if text == self.command or (
            self.saved is None and text in ("/start", "/start setup")
        ):
            self.last_command = m["message_id"]
            if not self.draft:
                self.draft = (
                    Wizard()
                    if self.saved is None
                    else Preferences(Profile.parse(self.saved.raw))
                )
            self._show(chat)
        elif text in ("/cancel", "/stop"):
            self._cancel(chat, stop=text == "/stop")
        elif self.draft and not text.startswith("/start "):
            try:
                self.draft.reply(text)
            except InvalidReply as error:
                self._show(chat, hint=str(error))
            else:
                self._show(chat)

    def _answer(self, identifier, note=""):
        try:
            self.bot.answer(identifier, note)
        except PilotError:
            # Expired callback acknowledgements do not justify resending a prompt.
            pass

    def _callback(self, q):
        message = q.get("message")
        if not isinstance(message, dict):
            return
        chat = _private_owner(message, q.get("from"), self.owner)
        author = message.get("from")
        identifier = q.get("id")
        data = q.get("data")
        if (
            not chat
            or not isinstance(author, dict)
            or author.get("is_bot") is not True
            or author.get("id") != self.bot.bot_id
            or not isinstance(identifier, str)
            or not identifier
            or not isinstance(data, str)
            or not data.startswith("setup.")
        ):
            return
        if (
            not self.draft
            or message["message_id"] != self.prompt
            or data not in self.actions
        ):
            self._answer(identifier, f"Use the newest question or send {self.command}.")
            return
        try:
            result = self.draft.choose(self.actions[data])
        except InvalidReply as error:
            self._answer(identifier, str(error))
            return
        self._answer(identifier)
        if result == "cancel":
            self._cancel(chat)
        elif result == "save":
            self._save(chat)
        else:
            self._show(chat, edit=result == "toggle")

    def receive(self, update):
        if self.done:
            return
        if isinstance(update.get("message"), dict):
            self._message(update["message"])
        elif isinstance(update.get("callback_query"), dict):
            self._callback(update["callback_query"])


def listen(bot, owner, seconds=3600, *, saved=None):
    # Allow an early Start during initial setup only. Showing saved answers
    # requires a fresh /settings command after the edit listener starts.
    earliest = int(time.time()) - (120 if saved is None else 0)
    session = Conversation(bot, owner, earliest, saved=saved)
    until = time.monotonic() + seconds
    offset = None
    retries = 0
    print(
        f"Listening for {session.command} from the private owner. No digest delivery.",
        flush=True,
    )
    while (remaining := int(until - time.monotonic())) > 0:
        try:
            updates = bot.updates(offset, min(30, remaining))
        except PollRetry as error:
            retries += 1
            if retries > 5:
                raise PilotError("Repeated Telegram polling failures.") from None
            time.sleep(min(remaining, error.delay))
            continue
        retries = 0
        for update in updates:
            if time.monotonic() >= until:
                break
            session.receive(update)
            offset = update["update_id"] + 1
            if session.done:
                # Confirm only the processed prefix. Acknowledging a terminal
                # /stop prevents it from immediately stopping a new session.
                with suppress(PilotError):
                    bot.updates(offset, 0)
                return
    print("Setup window closed. Unsaved drafts were discarded.")


def run():
    action = os.getenv("PILOT_ONBOARDING", "check")
    if action not in ("check", "start", "edit"):
        raise PilotError("Choose check, start or edit for Telegram setup.")
    require_private_pilot()
    bot = Bot.from_env()
    if action == "edit":
        saved = read_preferences()
        listen(bot, saved.owner, saved=saved)
        return
    owner = read_binding()
    if action == "check":
        bot.updates(None, 0)
        print(
            "Verified the dedicated bot, empty webhook, private owner binding and pending profile."
        )
        return
    listen(bot, owner)


def main():
    try:
        run()
    except PilotError as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 - never expose a transport exception, input or connection
        print(
            "Telegram setup stopped. No provider details were logged.", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
