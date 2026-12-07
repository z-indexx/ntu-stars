"""Encrypted state (state.enc).

Encrypted with the openssl CLI through stdin/stdout pipes:
  openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass env:STATE_KEY
Plaintext state only ever lives in memory; it is never written to disk.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess

OPENSSL = os.environ.get("OPENSSL_BIN", "openssl")
CIPHER_ARGS = ["enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt", "-pass", "env:STATE_KEY"]
MAGIC = b"Salted__"
VERSION = 1

DEFAULT_STATE = {
    "version": VERSION,
    "watch": [],          # list of watch items, see new_item()
    "paused": False,
    "offset": 0,          # Telegram update offset
    "last_check": None,   # {"at": epoch, "ok": bool}
    "errors": [],         # last few [epoch, ExceptionClassName]
    "source": {"fallback": False, "streak": 0},
}


class StateError(Exception):
    pass


def default_state() -> dict:
    return copy.deepcopy(DEFAULT_STATE)


def new_item(code: str, index: str, now: float, waitlist: bool = False) -> dict:
    return {
        "code": code,
        "index": index,
        "waitlist": waitlist,  # True: also require vacancies > waitlist
        "added": now,
        "status": "pending",   # pending | ok | missing | not_offered
        "avail": None,         # None (unknown) | True | False
        "vac": None,
        "wait": None,
        "at": None,            # data timestamp
        "checked": None,       # when we checked
        "source": None,        # "NTU" | "NTUMods"
        "sched": None,         # class times, e.g. "LEC MON 1230-1430 · TUT WED 1230-1330" (from NTU)
    }


def _openssl(extra: list[str], data: bytes, key: str) -> bytes:
    if not key:
        raise StateError("missing key")
    env = dict(os.environ)
    env["STATE_KEY"] = key
    try:
        proc = subprocess.run(
            [OPENSSL, *CIPHER_ARGS, *extra],
            input=data, capture_output=True, env=env, check=False,
        )
    except OSError:
        raise StateError("openssl not available") from None
    if proc.returncode != 0:
        raise StateError("openssl failed")  # stderr deliberately not included
    return proc.stdout


def encrypt(plain: bytes, key: str) -> bytes:
    return _openssl(["-e"], plain, key)


def decrypt(blob: bytes, key: str) -> bytes:
    if not blob.startswith(MAGIC):
        raise StateError("not an encrypted state file")
    return _openssl(["-d"], blob, key)


def dumps(state: dict) -> bytes:
    return json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")


def normalise(data: dict) -> dict:
    state = default_state()
    if isinstance(data, dict):
        for key in state:
            if key in data:
                state[key] = data[key]
    return state


class StateStore:
    def __init__(self, path: str, key: str):
        self.path = path
        self._key = key
        self._last_saved: bytes | None = None

    def __repr__(self) -> str:
        return "StateStore(***)"

    def load(self) -> dict:
        if not os.path.exists(self.path):
            self._last_saved = None
            return default_state()
        with open(self.path, "rb") as f:
            blob = f.read()
        try:
            data = json.loads(decrypt(blob, self._key))
        except ValueError:
            raise StateError("bad state json") from None
        state = normalise(data)
        self._last_saved = dumps(state)
        return state

    def save_if_changed(self, state: dict) -> bool:
        plain = dumps(state)
        if plain == self._last_saved:
            return False
        blob = encrypt(plain, self._key)
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(blob)
        os.replace(tmp, self.path)
        self._last_saved = plain
        return True
