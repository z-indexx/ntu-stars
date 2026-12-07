import unittest

from starsbot import ntu, ntumods
from starsbot.sources import NTU, NTUMODS, Sources
from tests.helpers import FakeClock, fixture


class FakeNtu:
    """Scripted NTU fetcher: each call pops the next behaviour."""

    def __init__(self, clock):
        self.clock = clock
        self.calls = []
        self.fail_with = None  # exception instance or None
        self.elapsed = 0.5

    def __call__(self, code):
        self.calls.append((self.clock(), code))
        if self.fail_with is not None:
            raise self.fail_with
        if code == "ZZ9999":
            return ntu.CourseResult("not_offered"), self.elapsed
        return ntu.CourseResult("ok", "2026_2", {"12345": (1, 0), "12346": (0, 0)}), self.elapsed


class FakeModsClient:
    def __init__(self):
        self.calls = 0

    def get(self):
        self.calls += 1
        return ntumods.parse(fixture("ntumods_sample.json"))


def make(mode="auto", persisted=None):
    clock = FakeClock(1_000_000.0)
    fetch = FakeNtu(clock)
    mods = FakeModsClient()
    notes, errors = [], []
    s = Sources(mode, 30, persisted, fetch_ntu=fetch, ntumods_client=mods, clock=clock,
                notify=notes.append, on_error=errors.append)
    return s, clock, fetch, mods, notes, errors


class SourceTests(unittest.TestCase):
    def test_ntu_ok_one_request_per_course(self):
        s, clock, fetch, mods, notes, errors = make()
        r = s.check(["AB1234", "CD5678"])
        self.assertEqual(r.source, NTU)
        self.assertEqual([c for _, c in fetch.calls], ["AB1234", "CD5678"])
        self.assertEqual(mods.calls, 0)

    def test_fallback_after_three_failures_and_back(self):
        s, clock, fetch, mods, notes, errors = make()
        fetch.fail_with = ntu.NtuTimeout("timeout")
        with self.assertRaises(ntu.NtuError):
            s.check(["AB1234"])
        self.assertIsNone(s.check(["AB1234"]))  # backing off, no request
        self.assertEqual(len(fetch.calls), 1)
        clock.t = s.next_ntu_at
        with self.assertRaises(ntu.NtuError):
            s.check(["AB1234"])
        clock.t = s.next_ntu_at
        r = s.check(["AB1234"])  # third failure -> fallback, answered by NTUMods
        self.assertEqual(r.source, NTUMODS)
        self.assertTrue(s.fallback)
        self.assertEqual(len(notes), 1)
        self.assertEqual(len(errors), 3)
        # while backing off, NTUMods only
        r = s.check(["AB1234"])
        self.assertEqual(r.source, NTUMODS)
        self.assertEqual(len(fetch.calls), 3)
        self.assertEqual(s.interval(), 60)
        # NTU recovers at the next probe
        fetch.fail_with = None
        clock.t = s.next_ntu_at
        r = s.check(["AB1234"])
        self.assertEqual(r.source, NTU)
        self.assertFalse(s.fallback)
        self.assertEqual(len(notes), 2)  # told once each way

    def test_backoff_is_exponential_and_capped(self):
        s, clock, fetch, mods, notes, errors = make(mode="ntu")
        fetch.fail_with = ntu.NtuNetworkError("network")
        delays = []
        for _ in range(8):
            start = clock()
            with self.assertRaises(ntu.NtuError):
                s.check(["AB1234"])
            delays.append(s.next_ntu_at - start)
            clock.t = s.next_ntu_at
        self.assertEqual(delays[:4], [60, 120, 240, 480])
        self.assertEqual(max(delays), 600)
        self.assertFalse(s.fallback)  # mode "ntu" never falls back
        self.assertEqual(mods.calls, 0)

    def test_retry_after_respected(self):
        s, clock, fetch, mods, notes, errors = make()
        fetch.fail_with = ntu.NtuRateLimited(429, retry_after=900)
        with self.assertRaises(ntu.NtuError):
            s.check(["AB1234"])
        self.assertEqual(s.next_ntu_at - clock(), 900)

    def test_slow_reply_backs_off(self):
        s, clock, fetch, mods, notes, errors = make()
        fetch.elapsed = 8.0
        self.assertEqual(s.check(["AB1234"]).source, NTU)
        self.assertEqual(s.next_ntu_at - clock(), 60)
        self.assertIsNone(s.check(["AB1234"]))

    def test_stops_at_first_failure(self):
        s, clock, fetch, mods, notes, errors = make()
        fetch.fail_with = ntu.NtuTimeout("timeout")
        with self.assertRaises(ntu.NtuError):
            s.check(["AB1234", "CD5678", "EF9012"])
        self.assertEqual(len(fetch.calls), 1)

    def test_closed_page_counts_as_failure(self):
        s, clock, fetch, mods, notes, errors = make()
        s._fetch_ntu = lambda code: (ntu.CourseResult("closed"), 0.1)
        with self.assertRaises(ntu.NtuClosed):
            s.check(["AB1234"])

    def test_ntumods_mode(self):
        s, clock, fetch, mods, notes, errors = make(mode="ntumods")
        r = s.check(["AB1234", "XY0000"])
        self.assertEqual(r.source, NTUMODS)
        self.assertEqual(r.courses["AB1234"].indexes["12346"], (3, 1))
        self.assertEqual(r.courses["XY0000"].kind, "missing")
        self.assertEqual(fetch.calls, [])

    def test_persisted_fallback_probes_ntu_first(self):
        s, clock, fetch, mods, notes, errors = make(persisted={"fallback": True, "streak": 3})
        r = s.check(["AB1234"])
        self.assertEqual(r.source, NTU)
        self.assertEqual(len(notes), 1)

    def test_lookup(self):
        s, clock, fetch, mods, notes, errors = make()
        obs, src = s.lookup("ZZ9999")
        self.assertEqual((obs.kind, src), ("not_offered", NTU))
        fetch.fail_with = ntu.NtuTimeout("timeout")
        obs, src = s.lookup("AB1234")  # NTU failed once -> NTUMods answers /add
        self.assertEqual((obs.kind, src), ("ok", NTUMODS))
        self.assertFalse(s.fallback)


if __name__ == "__main__":
    unittest.main()
