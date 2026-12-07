"""Alert rule.

Per watched index, one of two rules:
  default ("no"):  available when vacancies > 0
  "yes" (waitlist): available when vacancies > 0 and vacancies > waitlist
Alert only on the transition not-available -> available (unknown counts as
not available), send a short note when it fills again, nothing otherwise.
"""
from __future__ import annotations

OPENED = "opened"
FILLED = "filled"


def is_available(vacancies: int, waitlist: int, use_waitlist: bool = False) -> bool:
    if use_waitlist:
        return vacancies > 0 and vacancies > waitlist
    return vacancies > 0


def rule_text(use_waitlist: bool) -> str:
    return "vacancies > 0 and > waitlist" if use_waitlist else "vacancies > 0"


def transition(previous: bool | None, current: bool) -> str | None:
    if current and not previous:
        return OPENED
    if previous and not current:
        return FILLED
    return None


def age_text(data_at: float, now: float) -> str:
    seconds = max(0.0, now - data_at)
    if seconds < 90:
        return "just now"
    minutes = round(seconds / 60)
    if minutes < 90:
        return f"about {minutes} min old"
    return f"about {round(minutes / 60)} h old"
