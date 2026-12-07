import io
import unittest
import urllib.error
from email.message import Message

from starsbot import ntu
from tests.helpers import fixture


class ParseTests(unittest.TestCase):
    def test_real_course_page(self):
        r = ntu.parse_vacancy_page(fixture("ntu_lk5001.html"), expected_code="LK5001")
        self.assertEqual(r.kind, "ok")
        self.assertEqual(r.semester, "2026_2")
        self.assertEqual(len(r.indexes), 10)  # continuation rows are not indexes
        self.assertEqual(r.indexes["18129"], (22, 1))
        self.assertEqual(r.indexes["18130"], (22, 0))
        self.assertEqual(r.indexes["18137"], (22, 3))

    def test_real_course_schedules(self):
        r = ntu.parse_vacancy_page(fixture("ntu_lk5001.html"), expected_code="LK5001")
        self.assertEqual(set(r.schedules), set(r.indexes))  # header row not included
        self.assertEqual(r.schedules["18129"], [("TUT", "W", "1030-1150"), ("TUT", "M", "1030-1150")])
        self.assertEqual(ntu.format_schedule(r.schedules["18129"]), "TUT MON 1030-1150 WED 1030-1150")
        self.assertEqual(ntu.format_schedule(r.schedules["18133"]), "TUT TUE 1030-1150 THU 1030-1150")

    def test_format_schedule_groups_types_and_sorts_days(self):
        classes = [("LEC", "TH", "1030-1230"), ("LEC", "M", "1230-1430"), ("TUT", "W", "1230-1330"),
                   ("LAB", "F", "0930-1130"), ("LEC", "M", "1230-1430")]  # duplicate row
        self.assertEqual(ntu.format_schedule(classes),
                         "LEC MON 1230-1430 THU 1030-1230 · TUT WED 1230-1330 · LAB FRI 0930-1130")

    def test_format_schedule_odd_values(self):
        self.assertEqual(ntu.format_schedule([("SEM", "", "")]), "SEM")
        self.assertEqual(ntu.format_schedule([("LEC", "SAT?", "0900-1000")]), "LEC SAT? 0900-1000")
        self.assertEqual(ntu.format_schedule([]), "")

    def test_closed_notice(self):
        self.assertEqual(ntu.parse_vacancy_page(fixture("ntu_closed.html")).kind, "closed")

    def test_not_offered(self):
        self.assertEqual(ntu.parse_vacancy_page(fixture("ntu_not_offered.html")).kind, "not_offered")

    def test_unrecognised_page(self):
        with self.assertRaises(ntu.NtuUnrecognisedPage):
            ntu.parse_vacancy_page(fixture("ntu_unrecognised.html"))

    def test_changed_layout(self):
        with self.assertRaises(ntu.NtuUnrecognisedPage):
            ntu.parse_vacancy_page(fixture("ntu_changed_layout.html"))

    def test_course_mismatch(self):
        with self.assertRaises(ntu.NtuUnrecognisedPage):
            ntu.parse_vacancy_page(fixture("ntu_lk5001.html"), expected_code="AB1234")

    def test_bad_numbers(self):
        html = ("<h2>Check Vacancies, 2026 1</h2><table><tr><td>12345</td><td>x</td>"
                "<td>0</td></tr></table>")
        with self.assertRaises(ntu.NtuUnrecognisedPage):
            ntu.parse_vacancy_page(html)

    def test_minimal_synthetic(self):
        html = ("<h2>Check Vacancies, 2027 S</h2><table border>"
                "<TR><TD>Index<BR>Number</TD><TD>V</TD><TD>W</TD></TR>"
                "<TR><TD>\n123456\n</TD><TD>\n3\n</TD><TD>\n0\n</TD><TD>LEC</TD></TR>"
                "<TR><TD>&nbsp;</TD><TD>&nbsp;</TD><TD>&nbsp;</TD><TD>TUT</TD></TR>"
                "</table>")
        r = ntu.parse_vacancy_page(html)
        self.assertEqual(r.semester, "2027_S")
        self.assertEqual(r.indexes, {"123456": (3, 0)})
        self.assertEqual(r.schedules, {})  # fewer than 7 columns: no class times, still fine


class RetryAfterTests(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual(ntu.parse_retry_after("120"), 120.0)

    def test_http_date(self):
        self.assertEqual(ntu.parse_retry_after("Thu, 01 Jan 1970 00:01:40 GMT", now=40), 60.0)

    def test_garbage(self):
        self.assertIsNone(ntu.parse_retry_after("soon"))
        self.assertIsNone(ntu.parse_retry_after(None))


class FetchTests(unittest.TestCase):
    def _opener_returning(self, body: str):
        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        seen = {}

        def opener(req, timeout):
            seen["req"], seen["timeout"] = req, timeout
            return Resp(body.encode())
        return opener, seen

    def test_post_body_and_timeout(self):
        opener, seen = self._opener_returning(fixture("ntu_lk5001.html"))
        result, elapsed = ntu.fetch_course("LK5001", opener=opener)
        self.assertEqual(result.kind, "ok")
        self.assertEqual(seen["req"].data, b"subj=LK5001")
        self.assertEqual(seen["req"].get_method(), "POST")
        self.assertEqual(seen["timeout"], 10)
        self.assertGreaterEqual(elapsed, 0)

    def test_429_is_rate_limited_with_retry_after(self):
        def opener(req, timeout):
            headers = Message()
            headers["Retry-After"] = "90"
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many", headers, None)
        with self.assertRaises(ntu.NtuRateLimited) as cm:
            ntu.fetch_course("LK5001", opener=opener)
        self.assertEqual(cm.exception.retry_after, 90.0)
        self.assertNotIn("http", str(cm.exception.__cause__ or ""))
        self.assertTrue(cm.exception.__suppress_context__)

    def test_timeout(self):
        def opener(req, timeout):
            raise urllib.error.URLError(TimeoutError("timed out"))
        with self.assertRaises(ntu.NtuTimeout):
            ntu.fetch_course("LK5001", opener=opener)


if __name__ == "__main__":
    unittest.main()
