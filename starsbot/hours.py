"""Singapore-time helpers. NTU's Check Vacancies page is open 09:00-22:00 SGT."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

SGT = timezone(timedelta(hours=8), "SGT")
OPEN_HOUR = 9
CLOSE_HOUR = 22


def _sgt(when: datetime | float) -> datetime:
    if isinstance(when, datetime):
        if when.tzinfo is None:
            raise ValueError("naive datetime")
        return when.astimezone(SGT)
    return datetime.fromtimestamp(when, SGT)


def is_open(when: datetime | float) -> bool:
    """True from 09:00:00 up to (not including) 22:00:00 SGT."""
    return OPEN_HOUR <= _sgt(when).hour < CLOSE_HOUR


def close_time(when: datetime | float) -> float:
    """Epoch seconds of 22:00 SGT on the same SGT day."""
    t = _sgt(when).replace(hour=CLOSE_HOUR, minute=0, second=0, microsecond=0)
    return t.timestamp()


def next_open(when: datetime | float) -> float:
    """Epoch seconds of the next 09:00 SGT strictly after `when` (or now if exactly 09:00)."""
    s = _sgt(when)
    t = s.replace(hour=OPEN_HOUR, minute=0, second=0, microsecond=0)
    if s > t:
        t += timedelta(days=1)
    return t.timestamp()


def fmt_time(ts: float, now: float | None = None) -> str:
    """'14:05' for today (SGT), otherwise '6 Dec 14:05'."""
    t = _sgt(ts)
    if now is not None and _sgt(now).date() == t.date():
        return t.strftime("%H:%M")
    return f"{t.day} {t.strftime('%b %H:%M')}"
