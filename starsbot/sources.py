"""Data-source selection, politeness and fallback.

mode "auto" (default): NTU's page; after 3 failed NTU checks in a row switch to
NTUMods (tell the user once), keep probing NTU on the backoff schedule and
switch back when it recovers. "ntu": NTU only. "ntumods": NTUMods only.

NTU politeness: one request per distinct course per check, sequential, 10s
timeout. On errors / 429 / 503 / slow replies back off exponentially (cap 10
min) and respect Retry-After.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import ntu, ntumods

MODES = ("auto", "ntu", "ntumods")
FAILS_BEFORE_FALLBACK = 3
BACKOFF_CAP_SECONDS = 600
RETRY_AFTER_CAP_SECONDS = 3600
SLOW_REPLY_SECONDS = 5.0

NTU = "NTU"
NTUMODS = "NTUMods"


@dataclass
class Obs:
    kind: str  # "ok" | "not_offered" | "missing" (course absent from NTUMods)
    indexes: dict[str, tuple[int, int]] = field(default_factory=dict)
    at: float = 0.0  # when the data was fetched at its source
    schedules: dict = field(default_factory=dict)  # NTU only: index -> class rows


@dataclass
class CheckResult:
    source: str
    courses: dict[str, Obs]


class Sources:
    def __init__(self, mode: str, poll_seconds: int, persisted: dict | None = None, *,
                 fetch_ntu=ntu.fetch_course, ntumods_client=None, clock=time.time,
                 notify=lambda text: None, on_error=lambda exc: None):
        persisted = persisted or {}
        self.mode = mode if mode in MODES else "auto"
        self.poll_seconds = poll_seconds
        self.fallback = bool(persisted.get("fallback")) and self.mode == "auto"
        self.streak = int(persisted.get("streak", 0) or 0)
        self.slow_streak = 0
        self.next_ntu_at = 0.0  # a new shift probes NTU straight away
        self._fetch_ntu = fetch_ntu
        self._clock = clock
        self._ntumods = ntumods_client or ntumods.NtuModsClient(clock=clock)
        self._notify = notify
        self._on_error = on_error

    # --- info -------------------------------------------------------------
    def persisted(self) -> dict:
        return {"fallback": self.fallback, "streak": self.streak}

    def in_use(self) -> str:
        return NTUMODS if (self.mode == "ntumods" or self.fallback) else NTU

    def interval(self) -> int:
        if self.in_use() == NTUMODS:
            return max(ntumods.MIN_INTERVAL_SECONDS, self.poll_seconds)
        return self.poll_seconds

    # --- NTU --------------------------------------------------------------
    def _ntu_allowed(self) -> bool:
        return self._clock() >= self.next_ntu_at

    def _fetch_ntu_all(self, codes: list[str]) -> tuple[dict[str, Obs], bool]:
        out: dict[str, Obs] = {}
        slow = False
        for code in codes:  # sequential, stops at the first failure
            result, elapsed = self._fetch_ntu(code)
            if result.kind == "closed":
                raise ntu.NtuClosed("closed")
            if elapsed > SLOW_REPLY_SECONDS:
                slow = True
            kind = "ok" if result.kind == "ok" else "not_offered"
            out[code] = Obs(kind, result.indexes, self._clock(), result.schedules)
        return out, slow

    def _on_ntu_success(self, slow: bool) -> None:
        was_fallback = self.fallback
        self.streak = 0
        self.fallback = False
        if slow:
            self.slow_streak += 1
            delay = min(BACKOFF_CAP_SECONDS, self.poll_seconds * 2 ** self.slow_streak)
            self.next_ntu_at = self._clock() + delay
        else:
            self.slow_streak = 0
            self.next_ntu_at = 0.0
        if was_fallback:
            self._notify("✅ NTU's page is responding again. Back to live NTU data.")

    def _on_ntu_failure(self, exc: Exception) -> None:
        self._on_error(exc)
        self.streak += 1
        delay = min(BACKOFF_CAP_SECONDS, self.poll_seconds * 2 ** self.streak)
        retry_after = getattr(exc, "retry_after", None)
        if retry_after:
            delay = max(delay, min(float(retry_after), RETRY_AFTER_CAP_SECONDS))
        self.next_ntu_at = self._clock() + delay
        if self.mode == "auto" and not self.fallback and self.streak >= FAILS_BEFORE_FALLBACK:
            self.fallback = True
            self._notify(
                "⚠️ NTU's page failed 3 checks in a row, so I'm using NTUMods data for now "
                "(it can be about 10 minutes old). I'll switch back when NTU recovers."
            )

    # --- NTUMods ------------------------------------------------------------
    def _from_ntumods(self, codes: list[str]) -> CheckResult:
        snap = self._ntumods.get()
        courses = {}
        for code in codes:
            c = snap.courses.get(code)
            courses[code] = Obs("ok", c.indexes, c.at) if c else Obs("missing")
        return CheckResult(NTUMODS, courses)

    # --- public -------------------------------------------------------------
    def check(self, codes: list[str]) -> CheckResult | None:
        """None = skipped (backing off). Raises on failure (NTU errors are
        already reported through on_error)."""
        if self.mode != "ntumods":
            if not self._ntu_allowed():
                if not self.fallback:
                    return None
            else:
                try:
                    data, slow = self._fetch_ntu_all(codes)
                except ntu.NtuError as e:
                    self._on_ntu_failure(e)
                    if not self.fallback:
                        raise
                else:
                    self._on_ntu_success(slow)
                    return CheckResult(NTU, data)
        return self._from_ntumods(codes)

    def lookup(self, code: str) -> tuple[Obs, str] | None:
        """One course, for /add. None if no source could answer."""
        if self.mode != "ntumods" and not self.fallback and self._ntu_allowed():
            try:
                data, slow = self._fetch_ntu_all([code])
            except ntu.NtuError as e:
                self._on_ntu_failure(e)
            else:
                self._on_ntu_success(slow)
                return data[code], NTU
        if self.mode != "ntu":
            try:
                return self._from_ntumods([code]).courses[code], NTUMODS
            except Exception as e:  # noqa: BLE001
                self._on_error(e)
        return None
