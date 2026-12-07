#!/usr/bin/env python3
"""Decrypt state.enc and print it to THIS terminal only (never to a file).

Only useful if you kept a copy of STATE_KEY. The key is read from a hidden
prompt. Run `git pull` first to get the latest state.enc.
Don't redirect the output to a file inside the repo.
"""
from __future__ import annotations

import getpass
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from starsbot.state import StateError, StateStore  # noqa: E402


def main() -> int:
    path = os.path.join(ROOT, "state.enc")
    if not os.path.exists(path):
        print("No state.enc yet (run git pull?).")
        return 1
    key = getpass.getpass("STATE_KEY (typing is hidden): ")
    try:
        state = StateStore(path, key).load()
    except StateError:
        print("Couldn't decrypt: wrong key or damaged file.")
        return 1
    print(json.dumps(state, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
