import unittest

from starsbot import alerts, hours
from starsbot.commands import parse_command
from tests.helpers import sgt


class AlertTests(unittest.TestCase):
    def test_default_rule_ignores_waitlist(self):
        self.assertTrue(alerts.is_available(3, 2))
        self.assertTrue(alerts.is_available(2, 2))
        self.assertTrue(alerts.is_available(1, 5))
        self.assertFalse(alerts.is_available(0, 0))
        self.assertFalse(alerts.is_available(0, 5))

    def test_waitlist_rule(self):
        self.assertTrue(alerts.is_available(3, 2, use_waitlist=True))
        self.assertFalse(alerts.is_available(2, 2, use_waitlist=True))
        self.assertFalse(alerts.is_available(1, 5, use_waitlist=True))
        self.assertFalse(alerts.is_available(0, 0, use_waitlist=True))
        self.assertTrue(alerts.is_available(1, 0, use_waitlist=True))

    def test_transitions(self):
        self.assertEqual(alerts.transition(False, True), alerts.OPENED)
        self.assertEqual(alerts.transition(None, True), alerts.OPENED)  # unknown -> available
        self.assertIsNone(alerts.transition(True, True))                # no repeats
        self.assertEqual(alerts.transition(True, False), alerts.FILLED)
        self.assertIsNone(alerts.transition(False, False))
        self.assertIsNone(alerts.transition(None, False))

    def test_age_text(self):
        self.assertEqual(alerts.age_text(100, 130), "just now")
        self.assertEqual(alerts.age_text(0, 600), "about 10 min old")


class CommandTests(unittest.TestCase):
    def test_add(self):
        c = parse_command("/add ab1234 12345")
        self.assertEqual((c.name, c.code, c.index, c.error), ("add", "AB1234", "12345", None))

    def test_add_waitlist_flag(self):
        self.assertFalse(parse_command("/add AB1234 12345").waitlist)
        self.assertFalse(parse_command("/add AB1234 12345 no").waitlist)
        c = parse_command("/add AB1234 12345 YES")
        self.assertEqual((c.waitlist, c.error), (True, None))
        self.assertIsNotNone(parse_command("/add AB1234 12345 maybe").error)
        self.assertIsNotNone(parse_command("/add AB1234 12345 yes extra").error)

    def test_add_with_bot_suffix_and_spaces(self):
        c = parse_command("  /ADD@my_test_bot   AB1234   123456 ")
        self.assertEqual((c.name, c.code, c.index, c.error), ("add", "AB1234", "123456", None))

    def test_add_validation(self):
        self.assertIsNotNone(parse_command("/add AB1234").error)
        self.assertIsNotNone(parse_command("/add AB-1234 12345").error)
        self.assertIsNotNone(parse_command("/add A 12345").error)
        self.assertIsNotNone(parse_command("/add ABCDEFGHI 12345").error)
        self.assertIsNotNone(parse_command("/add AB1234 1234").error)
        self.assertIsNotNone(parse_command("/add AB1234 1234567").error)
        self.assertIsNotNone(parse_command("/add AB1234 12a45").error)

    def test_remove(self):
        c = parse_command("/remove ab1234 12345")
        self.assertEqual((c.code, c.index, c.error), ("AB1234", "12345", None))
        c = parse_command("/remove ab1234")
        self.assertEqual((c.code, c.index, c.error), ("AB1234", None, None))
        self.assertIsNotNone(parse_command("/remove").error)
        self.assertIsNotNone(parse_command("/remove AB1234 1").error)

    def test_simple_and_unknown(self):
        for name in ("list", "check", "pause", "resume", "status", "help"):
            self.assertEqual(parse_command(f"/{name}").name, name)
        self.assertEqual(parse_command("/start").name, "help")
        self.assertEqual(parse_command("/foo").name, "unknown")
        self.assertIsNotNone(parse_command("/foo").error)
        self.assertIsNone(parse_command("hello"))
        self.assertIsNone(parse_command(""))


class HoursTests(unittest.TestCase):
    def test_boundaries(self):
        self.assertFalse(hours.is_open(sgt(2026, 12, 7, 8, 59)))
        self.assertFalse(hours.is_open(sgt(2026, 12, 7, 8, 59, 59)))
        self.assertTrue(hours.is_open(sgt(2026, 12, 7, 9, 0)))
        self.assertTrue(hours.is_open(sgt(2026, 12, 7, 21, 59)))
        self.assertTrue(hours.is_open(sgt(2026, 12, 7, 21, 59, 59)))
        self.assertFalse(hours.is_open(sgt(2026, 12, 7, 22, 0)))

    def test_utc_conversion(self):
        # 01:00 UTC is 09:00 SGT; 13:59 UTC is 21:59 SGT
        from datetime import datetime, timezone
        self.assertTrue(hours.is_open(datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc)))
        self.assertTrue(hours.is_open(datetime(2026, 12, 7, 13, 59, tzinfo=timezone.utc)))
        self.assertFalse(hours.is_open(datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc)))

    def test_close_and_next_open(self):
        self.assertEqual(hours.close_time(sgt(2026, 12, 7, 15, 30)), sgt(2026, 12, 7, 22, 0))
        self.assertEqual(hours.next_open(sgt(2026, 12, 7, 8, 50)), sgt(2026, 12, 7, 9, 0))
        self.assertEqual(hours.next_open(sgt(2026, 12, 7, 22, 30)), sgt(2026, 12, 8, 9, 0))

    def test_fmt_time(self):
        now = sgt(2026, 12, 7, 15, 0)
        self.assertEqual(hours.fmt_time(sgt(2026, 12, 7, 9, 5), now), "09:05")
        self.assertEqual(hours.fmt_time(sgt(2026, 12, 6, 21, 5), now), "6 Dec 21:05")


if __name__ == "__main__":
    unittest.main()
