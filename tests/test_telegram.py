import unittest

from starsbot.telegram import Telegram, split_message


class SplitTests(unittest.TestCase):
    def test_short_message_unchanged(self):
        self.assertEqual(split_message("hello\nworld"), ["hello\nworld"])
        self.assertEqual(split_message(""), [""])

    def test_splits_at_line_breaks(self):
        lines = [f"line {i:03d} " + "x" * 40 for i in range(200)]
        text = "\n".join(lines)
        chunks = split_message(text, limit=1000)
        self.assertTrue(all(len(c) <= 1000 for c in chunks))
        self.assertEqual("\n".join(chunks), text)  # nothing lost, split only between lines
        self.assertGreater(len(chunks), 1)

    def test_overlong_line_is_hard_cut(self):
        chunks = split_message("a" * 2500, limit=1000)
        self.assertEqual([len(c) for c in chunks], [1000, 1000, 500])


class SendTests(unittest.TestCase):
    def test_long_text_sent_as_several_messages(self):
        tg = Telegram("t")
        sent = []
        tg.call = lambda method, params=None, timeout=20: sent.append(params["text"])
        tg.send("1", "\n".join("y" * 100 for _ in range(100)))  # ~10,100 chars
        self.assertEqual(len(sent), 3)
        self.assertTrue(all(len(t) <= 4000 for t in sent))


if __name__ == "__main__":
    unittest.main()
