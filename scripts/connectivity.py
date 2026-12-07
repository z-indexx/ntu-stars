#!/usr/bin/env python3
"""Connectivity test: can this machine reach NTU's page, NTUMods and Telegram?

Env: COURSE (a GENERIC course code, not one you track; it is public in run
inputs), TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (optional locally).
Prints only public-safe lines. Exit code 1 if any check failed.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from starsbot import ntu, ntumods  # noqa: E402
from starsbot.commands import CODE_RE  # noqa: E402
from starsbot.log import error_name  # noqa: E402
from starsbot.telegram import Telegram  # noqa: E402


def check_ntu(course: str) -> bool:
    try:
        result, _ = ntu.fetch_course(course)
    except ntu.NtuHttpError as e:
        print(f"NTU: FAIL (HTTP {e.status})")
        return False
    except Exception as e:  # noqa: BLE001
        print(f"NTU: FAIL ({error_name(e)})")
        return False
    if result.kind == "ok":
        print(f"NTU reachable: yes, indexes parsed: {len(result.indexes)}, semester: {result.semester}")
    elif result.kind == "closed":
        print("NTU reachable: yes (page closed)")
    else:
        print("NTU reachable: yes (course not offered: pick another generic course)")
    return True


def check_ntumods() -> bool:
    try:
        snap = ntumods.fetch()
    except Exception as e:  # noqa: BLE001
        print(f"NTUMods: FAIL ({error_name(e)})")
        return False
    print(f"NTUMods reachable: yes, mode: {snap.mode}, intervalMinutes: {snap.interval_minutes}")
    return True


def check_telegram(token: str, chat_id: str) -> bool:
    tg = Telegram(token)
    ok = True
    try:
        tg.call("getMe")
        print("Telegram getMe: ok")
    except Exception:  # noqa: BLE001
        print("Telegram getMe: fail")
        return False
    try:
        tg.send(chat_id, "Connectivity test OK")
        print("Telegram sendMessage: ok")
    except Exception:  # noqa: BLE001
        print("Telegram sendMessage: fail")
        ok = False
    return ok


def main() -> int:
    course = os.environ.get("COURSE", "").strip().upper()
    if not CODE_RE.match(course):
        print("course input invalid")
        return 1
    results = [check_ntu(course), check_ntumods()]
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat_id:
        results.append(check_telegram(token, chat_id))
    else:
        print("Telegram: skipped (no token/chat id)")
    return 0 if all(results) else 1


if __name__ == "__main__":
    try:
        exit_code = main()
    except Exception as e:  # noqa: BLE001 - class name only, never a traceback
        print(f"error: {error_name(e)}")
        exit_code = 1
    sys.exit(exit_code)
