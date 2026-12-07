"""Public-safe logging.

Workflow logs of a public repo are public. Only ever log fixed, generic
strings and exception CLASS names (never messages: they may contain URLs
with the bot token, course codes or numbers).
"""
from __future__ import annotations


def log(message: str) -> None:
    print(message, flush=True)


def error_name(exc: BaseException) -> str:
    return type(exc).__name__
