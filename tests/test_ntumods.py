import unittest

from starsbot import ntumods
from tests.helpers import FakeClock, fixture


class ParseTests(unittest.TestCase):
    def test_sample(self):
        snap = ntumods.parse(fixture("ntumods_sample.json"))
        self.assertEqual(snap.semester, "2026_2")
        self.assertEqual(snap.mode, "registration")
        self.assertEqual(snap.interval_minutes, 10)
        self.assertEqual(snap.courses["LK5001"].indexes["18137"], (22, 3))
        self.assertAlmostEqual(snap.courses["AB1234"].at, 1796622329.0)

    def test_bad_json(self):
        with self.assertRaises(ntumods.NtuModsError):
            ntumods.parse("<html>")

    def test_bad_shape(self):
        for text in ('{"courses": []}', '{"courses": {"AB1234": {"at": 1, "indexes": {"1": [1]}}}}',
                     '{"courses": {"AB1234": {"at": "x", "indexes": {}}}}',
                     '{"courses": {"AB1234": {"at": 1, "indexes": {"1": ["a", 0]}}}}'):
            with self.assertRaises(ntumods.NtuModsError, msg=text):
                ntumods.parse(text)


class ClientTests(unittest.TestCase):
    def test_at_most_once_a_minute(self):
        clock = FakeClock(1000.0)
        calls = []

        def fetcher():
            calls.append(clock())
            return ntumods.parse(fixture("ntumods_sample.json"))

        client = ntumods.NtuModsClient(clock=clock, fetcher=fetcher)
        client.get()
        clock.t += 30
        client.get()
        self.assertEqual(len(calls), 1)
        clock.t += 31
        client.get()
        self.assertEqual(len(calls), 2)

    def test_failure_also_rate_guarded(self):
        clock = FakeClock(1000.0)
        calls = []

        def fetcher():
            calls.append(1)
            raise ntumods.NtuModsError("network")

        client = ntumods.NtuModsClient(clock=clock, fetcher=fetcher)
        with self.assertRaises(ntumods.NtuModsError):
            client.get()
        with self.assertRaises(ntumods.NtuModsError):
            client.get()
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
