"""NTU's public "Check Vacancies" page: fetch and parse.

POST https://wish.wis.ntu.edu.sg/webexe/owa/aus_vacancy.check_vacancy2 with
subj=<COURSE CODE>. One reply lists every index of the course. Each index
starts a table row whose first three cells are index, vacancies, waitlist;
the index's further class rows leave those three cells blank.

Exceptions raised here carry no course codes, URLs or numbers.
"""
from __future__ import annotations

import email.utils
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

NTU_URL = "https://wish.wis.ntu.edu.sg/webexe/owa/aus_vacancy.check_vacancy2"
USER_AGENT = "Mozilla/5.0 (compatible)"
TIMEOUT_SECONDS = 10
MAX_BODY_BYTES = 2_000_000

CLOSED_MARKER = "Check Vacancies is only available from"
NOT_OFFERED_MARKER = "Invalid Course or Course not offered"

_HEADER_RE = re.compile(r"Check\s+Vacancies,\s*(\d{4})\s+([0-9A-Za-z]{1,3})\b")
_COURSE_RE = re.compile(r"(?i:<b>)\s*([A-Z0-9]{2,8})\s*(?i:</b>)")
_TABLE_RE = re.compile(r"<table\b", re.I)
_TR_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.I | re.S)
_TD_RE = re.compile(r"<td\b[^>]*>(.*?)</td\s*>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]*>")
_INDEX_RE = re.compile(r"\d{5,6}")
_INT_RE = re.compile(r"-?\d+")


class NtuError(Exception):
    """Base class: any failed NTU check."""


class NtuHttpError(NtuError):
    def __init__(self, status: int, retry_after: float | None = None):
        super().__init__(f"http {status}")
        self.status = status
        self.retry_after = retry_after


class NtuRateLimited(NtuHttpError):
    """HTTP 429 or 503."""


class NtuNetworkError(NtuError):
    pass


class NtuTimeout(NtuNetworkError):
    pass


class NtuUnrecognisedPage(NtuError):
    pass


class NtuClosed(NtuError):
    """The page answered 'closed' while we expected it to be open."""


@dataclass
class CourseResult:
    kind: str  # "ok" | "closed" | "not_offered"
    semester: str | None = None  # e.g. "2026_2"
    indexes: dict[str, tuple[int, int]] = field(default_factory=dict)
    # index -> [(class type, day, time)], e.g. ("TUT", "W", "1030-1150")
    schedules: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)


DAY_LABELS = {"M": "MON", "T": "TUE", "W": "WED", "TH": "THU", "F": "FRI", "S": "SAT", "SU": "SUN"}
_DAY_ORDER = {code: i for i, code in enumerate(["M", "T", "W", "TH", "F", "S", "SU"])}


def format_schedule(classes: list[tuple[str, str, str]]) -> str:
    """'LEC MON 1230-1430 THU 1030-1230 · TUT WED 1230-1330' (types in page order, days Mon->Sun)."""
    by_type: dict[str, set[tuple[str, str]]] = {}
    for ctype, day, time_ in classes:
        if not ctype:
            continue
        slots = by_type.setdefault(ctype, set())
        if day or time_:
            slots.add((day, time_))
    parts = []
    for ctype, slots in by_type.items():
        ordered = sorted(slots, key=lambda s: (_DAY_ORDER.get(s[0], 99), s[0], s[1]))
        words = [ctype] + [" ".join(x for x in (DAY_LABELS.get(d, d), t) if x) for d, t in ordered]
        parts.append(" ".join(words))
    return " · ".join(parts)


def _cell_text(raw: str) -> str:
    text = _TAG_RE.sub(" ", raw)
    text = text.replace("&nbsp;", " ").replace("&#160;", " ").replace("\xa0", " ")
    return " ".join(text.split())


def parse_vacancy_page(html: str, expected_code: str | None = None) -> CourseResult:
    """Parse one reply. Raises NtuUnrecognisedPage if the layout is unknown."""
    if CLOSED_MARKER.lower() in html.lower():
        return CourseResult("closed")
    if NOT_OFFERED_MARKER.lower() in html.lower():
        return CourseResult("not_offered")

    header = _HEADER_RE.search(html)
    if not header or not _TABLE_RE.search(html):
        raise NtuUnrecognisedPage("no header or table")
    semester = f"{header.group(1)}_{header.group(2).upper()}"

    if expected_code:
        shown = _COURSE_RE.search(html, header.end())
        if shown and shown.group(1) != expected_code:
            raise NtuUnrecognisedPage("course mismatch")

    indexes: dict[str, tuple[int, int]] = {}
    schedules: dict[str, list[tuple[str, str, str]]] = {}
    current: str | None = None  # index whose class rows we are reading
    for row in _TR_RE.findall(html):
        cells = [_cell_text(c) for c in _TD_RE.findall(row)]
        if len(cells) < 3:
            continue
        first, vac, wait = cells[0], cells[1], cells[2]
        if _INDEX_RE.fullmatch(first):
            if not (_INT_RE.fullmatch(vac) and _INT_RE.fullmatch(wait)):
                raise NtuUnrecognisedPage("bad numbers")
            indexes.setdefault(first, (int(vac), int(wait)))
            current = first
        elif first or vac or wait:
            current = None  # header row or something else: not a class row
        # columns: index, vacancies, waitlist, type, group, day, time, venue
        if current is not None and len(cells) >= 7:
            schedules.setdefault(current, []).append((cells[3], cells[5], cells[6]))

    if not indexes:
        raise NtuUnrecognisedPage("no index rows")
    return CourseResult("ok", semester, indexes, schedules)


def parse_retry_after(value: str | None, now: float | None = None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    now = time.time() if now is None else now
    return max(0.0, when.timestamp() - now)


def fetch_course(code: str, timeout: float = TIMEOUT_SECONDS,
                 opener=urllib.request.urlopen) -> tuple[CourseResult, float]:
    """One POST for one course. Returns (result, seconds taken)."""
    body = urllib.parse.urlencode({"subj": code}).encode("ascii")
    req = urllib.request.Request(
        NTU_URL,
        data=body,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    started = time.monotonic()
    try:
        with opener(req, timeout=timeout) as resp:
            raw = resp.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as e:
        retry_after = parse_retry_after(e.headers.get("Retry-After") if e.headers else None)
        cls = NtuRateLimited if e.code in (429, 503) else NtuHttpError
        raise cls(e.code, retry_after) from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise NtuTimeout("timeout") from None
        raise NtuNetworkError("network") from None
    except TimeoutError:
        raise NtuTimeout("timeout") from None
    except OSError:
        raise NtuNetworkError("network") from None
    elapsed = time.monotonic() - started
    html = raw.decode("utf-8", errors="replace")
    return parse_vacancy_page(html, expected_code=code), elapsed
