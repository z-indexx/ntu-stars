#!/usr/bin/env python3
"""Print your Telegram chat ID (run on your own machine, in your own terminal).

The bot token is read from a hidden prompt (getpass), never from arguments,
environment or files, so it does not end up in shell history.

Before running: open a chat with your new bot in Telegram and send it any
message (a bot can't see you until you've messaged it).
"""
from __future__ import annotations

import getpass
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from starsbot.telegram import Telegram, TelegramError  # noqa: E402

PATTERNS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             ".leak_patterns.local")


def main() -> int:
    token = getpass.getpass("Paste your bot token (typing is hidden), then press Enter: ").strip()
    if not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", token):
        print("That doesn't look like a bot token (expected digits:letters). Try again.")
        return 1
    tg = Telegram(token)
    try:
        me = tg.call("getMe")
    except TelegramError as e:
        print(f"Telegram rejected the token ({e}). Check you copied the whole token from @BotFather.")
        return 1
    print(f"Token OK for bot @{me.get('username')}.")
    try:
        updates = tg.call("getUpdates", {"timeout": 0})
    except TelegramError as e:
        print(f"Couldn't read messages ({e}).")
        return 1

    chats = {}
    for u in updates or []:
        chat = (u.get("message") or {}).get("chat") or {}
        if chat.get("type") == "private" and "id" in chat:
            chats[chat["id"]] = chat.get("first_name", "")
    if not chats:
        print(f"No messages found. In Telegram, open @{me.get('username')}, press Start (or send 'hi'), "
              "then run this script again.")
        return 1

    for chat_id, name in chats.items():
        print(f"\nYour chat ID: {chat_id}   (private chat with '{name}')")
    print("\nNext: run  gh secret set TELEGRAM_CHAT_ID  and paste the number above at its hidden prompt.")

    answer = input("\nAlso add this chat ID to your local leak-check patterns "
                   "(.leak_patterns.local, never committed)? [Y/n] ").strip().lower()
    if answer in ("", "y", "yes"):
        existing = ""
        if os.path.exists(PATTERNS_FILE):
            with open(PATTERNS_FILE, encoding="utf-8") as f:
                existing = f.read()
        with open(PATTERNS_FILE, "a", encoding="utf-8") as f:
            for chat_id in chats:
                if str(chat_id) not in existing.split():
                    f.write(f"{chat_id}\n")
        print("Added.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
