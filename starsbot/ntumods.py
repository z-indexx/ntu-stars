"""NTUMods fallback: GET https://ntumods.com/api/vacancies (no key).

JSON: {semester, mode, intervalMinutes,
       courses: {CODE: {at: epoch_ms, indexes: {INDEX: [vacancies, waitlist]}}}}
Refreshed about every 10 minutes and edge-cached 60s, so it is never fetched
more than once a minute (personal, non-commercial use; don't overload).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

NTUMODS_URL = "https://ntumods.com/api/vacancies"
USER_AGENT = "Mozilla/5.0 (compatible)"
MIN_INTERVAL_SECONDS = 60
TIMEOUT_SECONDS = 15
MAX_BODY_BYTES = 20_000_000


class NtuModsError(Exception):
    pass


@dataclass
class CourseSnap:
    at: float  # epoch seconds of NTUMods' own fetch
    indexes: dict[str, tuple[int, int]] = field(default_factory=dict)


@dataclass
class Snapshot:
    semester: str
    mode: str
    interval_minutes: int | None
    courses: dict[str, CourseSnap]


def _int(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise NtuModsError("bad number")
    return v


def parse(text: str | bytes) -> Snapshot:
    try:
        data = json.loads(text)
    except ValueError:
        raise NtuModsError("bad json") from None
    if not isinstance(data, dict) or not isinstance(data.get("courses"), dict):
        raise NtuModsError("bad format")
    interval = data.get("intervalMinutes")
    courses: dict[str, CourseSnap] = {}
    for code, entry in data["courses"].items():
        if not isinstance(entry, dict) or not isinstance(entry.get("indexes"), dict):
            raise NtuModsError("bad course")
        at = entry.get("at")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            raise NtuModsError("bad time")
        idx: dict[str, tuple[int, int]] = {}
        for index, pair in entry["indexes"].items():
            if not isinstance(pair, list) or len(pair) < 2:
                raise NtuModsError("bad index")
            idx[str(index)] = (_int(pair[0]), _int(pair[1]))
        courses[str(code).upper()] = CourseSnap(at / 1000.0, idx)
    return Snapshot(
        semester=str(data.get("semester", "")),
        mode=str(data.get("mode", "")),
        interval_minutes=interval if isinstance(interval, int) and not isinstance(interval, bool) else None,
        courses=courses,
    )


def fetch(opener=urllib.request.urlopen, timeout: float = TIMEOUT_SECONDS) -> Snapshot:
    req = urllib.request.Request(NTUMODS_URL, headers={"User-Agent": USER_AGENT})
    try:
        with opener(req, timeout=timeout) as resp:
            raw = resp.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as e:
        raise NtuModsError(f"http {e.code}") from None
    except (urllib.error.URLError, OSError):
        raise NtuModsError("network") from None
    return parse(raw)


class NtuModsClient:
    """Fetches at most once per MIN_INTERVAL_SECONDS (also after a failure)."""

    def __init__(self, clock=time.time, fetcher=fetch):
        self._clock = clock
        self._fetcher = fetcher
        self._snapshot: Snapshot | None = None
        self._last_attempt = float("-inf")

    def get(self) -> Snapshot:
        now = self._clock()
        if now - self._last_attempt < MIN_INTERVAL_SECONDS:
            if self._snapshot is None:
                raise NtuModsError("rate guard")
            return self._snapshot
        self._last_attempt = now
        self._snapshot = self._fetcher()
        return self._snapshot
