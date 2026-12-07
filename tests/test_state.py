import os
import shutil
import tempfile
import unittest

from starsbot import state as st

HAVE_OPENSSL = shutil.which(st.OPENSSL) is not None
TEST_KEY = "unit-test-key-not-a-secret"


@unittest.skipUnless(HAVE_OPENSSL, "openssl CLI not available")
class StateTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "state.enc")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_round_trip(self):
        plain = b'{"hello":"world"}'
        blob = st.encrypt(plain, TEST_KEY)
        self.assertTrue(blob.startswith(b"Salted__"))
        self.assertNotIn(b"hello", blob)
        self.assertEqual(st.decrypt(blob, TEST_KEY), plain)

    def test_wrong_key_fails(self):
        blob = st.encrypt(b'{"a":1}' * 10, TEST_KEY)
        # openssl usually reports "bad decrypt"; in the rare case the padding happens
        # to be valid, the output is garbage that isn't JSON.
        with self.assertRaises((st.StateError, ValueError)):
            st.json.loads(st.decrypt(blob, "wrong-key"))

    def test_empty_key_rejected(self):
        with self.assertRaises(st.StateError):
            st.encrypt(b"x", "")

    def test_store_load_save(self):
        store = st.StateStore(self.path, TEST_KEY)
        s = store.load()
        self.assertEqual(s, st.default_state())
        s["watch"].append(st.new_item("AB1234", "12345", 1.0))
        self.assertTrue(store.save_if_changed(s))
        self.assertFalse(store.save_if_changed(s))  # unchanged -> no write
        with open(self.path, "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(b"Salted__"))
        self.assertNotIn(b"AB1234", raw)
        again = st.StateStore(self.path, TEST_KEY).load()
        self.assertEqual(again["watch"][0]["code"], "AB1234")
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_store_wrong_key(self):
        store = st.StateStore(self.path, TEST_KEY)
        s = store.load()
        s["paused"] = True
        store.save_if_changed(s)
        with self.assertRaises(st.StateError):
            st.StateStore(self.path, "wrong-key").load()

    def test_plaintext_file_rejected(self):
        with open(self.path, "wb") as f:
            f.write(b'{"watch": []}')
        with self.assertRaises(st.StateError):
            st.StateStore(self.path, TEST_KEY).load()

    def test_normalise_fills_missing_keys(self):
        s = st.normalise({"paused": True, "junk": 1})
        self.assertTrue(s["paused"])
        self.assertNotIn("junk", s)
        self.assertEqual(s["watch"], [])


if __name__ == "__main__":
    unittest.main()
