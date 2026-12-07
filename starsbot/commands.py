"""Telegram command parsing and validation."""
from __future__ import annotations

import re
from dataclasses import dataclass

CODE_RE = re.compile(r"^[A-Z0-9]{2,8}$")
INDEX_RE = re.compile(r"^\d{5,6}$")
MAX_WATCH = 20

COMMANDS = [
    ("add", "CODE INDEX [yes] - watch an index (yes: must beat waitlist)"),
    ("remove", "CODE [INDEX] - stop watching"),
    ("list", "Watchlist with latest numbers"),
    ("check", "Check now"),
    ("pause", "Pause automatic checks"),
    ("resume", "Resume automatic checks"),
    ("status", "Data source, last check, shift end, errors"),
    ("help", "How to use this bot"),
]
_KNOWN = {name for name, _ in COMMANDS} | {"start"}

ADD_USAGE = ("Usage: /add CODE INDEX [yes|no] (e.g. /add AB1234 12345)\n"
             "no (default): alert when vacancies > 0\n"
             "yes: alert only when vacancies > 0 and vacancies > waitlist")
REMOVE_USAGE = "Usage: /remove CODE INDEX, or /remove CODE to drop every index of that course"


@dataclass
class Command:
    name: str
    code: str | None = None
    index: str | None = None
    error: str | None = None
    waitlist: bool = False  # "/add ... yes": also require vacancies > waitlist


def _validate(code: str, index: str | None) -> str | None:
    if not CODE_RE.match(code):
        return "Course code should be 2-8 letters/digits, e.g. AB1234."
    if index is not None and not INDEX_RE.match(index):
        return "Index should be 5-6 digits, e.g. 12345."
    return None


def parse_command(text: str) -> Command | None:
    """None if the text is not a command at all."""
    text = (text or "").strip()
    if not text.startswith("/"):
        return None
    parts = text.split()
    name = parts[0][1:].split("@", 1)[0].lower()
    args = parts[1:]
    if name not in _KNOWN:
        return Command("unknown", error="Unknown command. Send /help to see what I can do.")
    if name == "start":
        name = "help"

    if name == "add":
        if len(args) not in (2, 3):
            return Command(name, error=ADD_USAGE)
        code, index = args[0].upper(), args[1]
        err = _validate(code, index)
        waitlist = False
        if not err and len(args) == 3:
            flag = args[2].lower()
            if flag not in ("yes", "no"):
                err = "The optional third word must be yes or no."
            waitlist = flag == "yes"
        return Command(name, code, index, error=err and f"{err}\n{ADD_USAGE}", waitlist=waitlist)

    if name == "remove":
        if len(args) not in (1, 2):
            return Command(name, error=REMOVE_USAGE)
        code = args[0].upper()
        index = args[1] if len(args) == 2 else None
        err = _validate(code, index)
        return Command(name, code, index, error=err and f"{err}\n{REMOVE_USAGE}")

    return Command(name)
