import contextlib
import io
import unittest
from unittest import mock

from starsbot import ntu, ntumods, poller, state as st
from starsbot.telegram import TelegramError
from tests.helpers import FakeClock, fixture, sgt

CHAT = "555000111"


class FakeTelegram:
    def __init__(self, clock):
        self.clock = clock
        self.sent = []
        self.inbox = []      # (deliver_at, update)
        self.offsets = []
        self.fail_send = False

    def queue(self, text, at=None, chat=CHAT):
        uid = 100 + len(self.inbox)
        self.inbox.append((self.clock() if at is None else at,
                           {"update_id": uid, "message": {"chat": {"id": int(chat)}, "text": text}}))

    def get_updates(self, offset, timeout):
        self.offsets.append(offset)
        ready = [u for t, u in self.inbox if t <= self.clock() and u["update_id"] >= offset]
        if not ready:
            self.clock.t += max(timeout, 0.5)
        return ready

    def send(self, chat_id, text):
        if self.fail_send:
            raise TelegramError("api 500")
        assert chat_id == CHAT
        self.sent.append(text)

    def delete_webhook(self):
        pass

    def set_commands(self, commands):
        self.commands = commands


class FakeStore:
    def __init__(self, initial=None):
        self.initial = initial
        self.saves = []
        self._last = None

    def load(self):
        s = st.normalise(self.initial) if self.initial else st.default_state()
        self._last = st.dumps(s)
        return s

    def save_if_changed(self, s):
        data = st.dumps(s)
        if data == self._last:
            return False
        self._last = data
        self.saves.append(st.json.loads(data))
        return True


class FakeNtu:
    def __init__(self):
        self.pages = {}  # code -> CourseResult
        self.calls = []
        self.fail = None

    def set(self, code, indexes, schedules=None):
        self.pages[code] = ntu.CourseResult("ok", "2026_2", dict(indexes), dict(schedules or {}))

    def __call__(self, code):
        self.calls.append(code)
        if self.fail:
            raise self.fail
        return self.pages.get(code, ntu.CourseResult("not_offered")), 0.2


def make_cfg(**kw):
    base = dict(token="t", chat_id=CHAT, state_key="k", shift_seconds=3 * 60, poll_seconds=30,
                data_source="auto", chain=False, repo=None, ref=None, gh_token=None,
                in_actions=False)
    base.update(kw)
    return poller.Config(**base)


class BotTestCase(unittest.TestCase):
    start = sgt(2026, 12, 7, 14, 0)

    def make(self, store=None, **cfg):
        self.clock = FakeClock(self.start)
        self.tg = FakeTelegram(self.clock)
        self.store = store or FakeStore()
        self.ntu = FakeNtu()
        self.ntu.set("AB1234", {"12345": (0, 3), "12346": (5, 1)})
        self.mods = mock.Mock()
        self.mods.get.return_value = ntumods.parse(fixture("ntumods_sample.json"))
        self.commits = []
        self.dispatches = []
        bot = poller.Bot(make_cfg(**cfg), self.tg, self.store, clock=self.clock, sleep=self.clock.sleep,
                         fetch_ntu=self.ntu, ntumods_client=self.mods,
                         committer=lambda: self.commits.append(self.clock()) or True,
                         dispatcher=lambda: self.dispatches.append(self.clock()))
        self.out = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.out))
        bot.start()
        return bot

    def say(self, bot, text, chat=CHAT):
        self.tg.sent.clear()
        with contextlib.redirect_stdout(self.out):
            bot.handle_update({"update_id": 1, "message": {"chat": {"id": int(chat)}, "text": text}})
        return list(self.tg.sent)


class CommandHandlingTests(BotTestCase):
    def test_add_confirms_index_with_numbers(self):
        bot = self.make()
        [msg] = self.say(bot, "/add ab1234 12345")
        self.assertIn("Now watching AB1234 12345", msg)
        self.assertIn("0 vacancies, 3 waitlist", msg)
        item = bot.state["watch"][0]
        self.assertEqual((item["avail"], item["status"], item["source"]), (False, "ok", "NTU"))
        self.assertTrue(bot.urgent)

    def test_add_is_idempotent(self):
        bot = self.make()
        self.say(bot, "/add AB1234 12345")
        [msg] = self.say(bot, "/add AB1234 12345")
        self.assertIn("Already watching", msg)
        self.assertEqual(len(bot.state["watch"]), 1)

    def test_add_unknown_index_and_course(self):
        bot = self.make()
        [msg] = self.say(bot, "/add AB1234 99999")
        self.assertIn("isn't in AB1234", msg)
        [msg] = self.say(bot, "/add ZZ9999 12345")
        self.assertIn("not offered", msg)
        self.assertEqual(bot.state["watch"], [])

    def test_add_when_closed_accepts_with_note(self):
        self.start = sgt(2026, 12, 7, 23, 0)
        bot = self.make()
        [msg] = self.say(bot, "/add AB1234 12345")
        self.assertIn("closed", msg)
        self.assertEqual(self.ntu.calls, [])
        self.assertEqual(bot.state["watch"][0]["status"], "pending")

    def test_add_rule_shown_and_changeable(self):
        bot = self.make()
        [msg] = self.say(bot, "/add AB1234 12346")
        self.assertIn("[rule: vacancies > 0]", msg)
        self.assertFalse(bot.state["watch"][0]["waitlist"])
        [msg] = self.say(bot, "/add AB1234 12346")
        self.assertIn("Already watching", msg)
        bot.urgent = False
        [msg] = self.say(bot, "/add AB1234 12346 yes")
        self.assertIn("Updated AB1234 12346: alert when vacancies > 0 and > waitlist", msg)
        self.assertTrue(bot.state["watch"][0]["waitlist"])
        self.assertTrue(bot.urgent)
        self.assertEqual(len(bot.state["watch"]), 1)
        self.assertEqual(self.ntu.calls.count("AB1234"), 1)  # rule change needs no request

    def test_add_yes_sets_rule_from_current_numbers(self):
        bot = self.make()
        self.ntu.set("AB1234", {"12345": (2, 3)})
        [msg] = self.say(bot, "/add AB1234 12345 yes")
        self.assertIn("not available [rule: vacancies > 0 and > waitlist]", msg)
        [msg] = self.say(bot, "/add AB1234 12345 no")
        self.assertIn("✅ available [rule: vacancies > 0]", msg)

    def test_watchlist_cap(self):
        bot = self.make()
        for i in range(poller.MAX_WATCH):
            bot.state["watch"].append(st.new_item("AB1234", str(20000 + i), 0))
        [msg] = self.say(bot, "/add AB1234 12345")
        self.assertIn("full", msg)
        self.assertEqual(len(bot.state["watch"]), poller.MAX_WATCH)

    def test_remove_one_and_all(self):
        bot = self.make()
        self.say(bot, "/add AB1234 12345")
        self.say(bot, "/add AB1234 12346")
        [msg] = self.say(bot, "/remove AB1234 12345")
        self.assertIn("Stopped watching AB1234 12345", msg)
        [msg] = self.say(bot, "/remove AB1234 12345")
        self.assertIn("weren't watching", msg)
        [msg] = self.say(bot, "/remove ab1234")
        self.assertIn("1 index(es)", msg)
        self.assertEqual(bot.state["watch"], [])

    def test_list_status_help_pause_resume(self):
        bot = self.make()
        self.assertIn("empty", self.say(bot, "/list")[0])
        self.say(bot, "/add AB1234 12346")
        [msg] = self.say(bot, "/list")
        self.assertIn("AB1234 12346: 5 vacancies, 1 waitlist, ✅ available", msg)
        self.assertIn("/add CODE INDEX", self.say(bot, "/help")[0])
        self.say(bot, "/pause")
        self.assertTrue(bot.state["paused"])
        [msg] = self.say(bot, "/status")
        self.assertIn("Data source: NTU (setting: auto)", msg)
        self.assertIn("paused", msg)
        self.say(bot, "/resume")
        self.assertFalse(bot.state["paused"])

    def test_other_chats_ignored_silently(self):
        bot = self.make()
        self.assertEqual(self.say(bot, "/add AB1234 12345", chat="999"), [])
        self.assertEqual(bot.state["watch"], [])

    def test_invalid_input_gets_usage(self):
        bot = self.make()
        [msg] = self.say(bot, "/add AB1234")
        self.assertIn("Usage", msg)
        [msg] = self.say(bot, "hello")
        self.assertIn("/help", msg)


SCHED = {"12345": [("LEC", "M", "1230-1430"), ("LEC", "TH", "1030-1230"), ("TUT", "W", "1230-1330")]}
SCHED_TEXT = "LEC MON 1230-1430 THU 1030-1230 · TUT WED 1230-1330"


class ScheduleTests(BotTestCase):
    def test_add_list_and_alert_show_class_times(self):
        bot = self.make()
        self.ntu.set("AB1234", {"12345": (0, 3)}, SCHED)
        [msg] = self.say(bot, "/add AB1234 12345")
        self.assertIn(f"\n    {SCHED_TEXT}", msg)
        [msg] = self.say(bot, "/list")
        self.assertIn(SCHED_TEXT, msg)
        self.tg.sent.clear()
        self.ntu.set("AB1234", {"12345": (2, 0)}, SCHED)
        bot.run_check()
        [alert] = self.tg.sent
        self.assertTrue(alert.startswith(f"🟢 VACANCY: AB1234 index 12345\n{SCHED_TEXT}\nVacancies: 2"))

    def test_added_while_closed_gets_times_at_first_check(self):
        self.start = sgt(2026, 12, 7, 23, 0)
        bot = self.make()
        self.say(bot, "/add AB1234 12345")
        self.assertIsNone(bot.state["watch"][0]["sched"])
        self.clock.t = sgt(2026, 12, 8, 9, 5)
        self.ntu.set("AB1234", {"12345": (0, 3)}, SCHED)
        bot.run_check()
        self.assertEqual(bot.state["watch"][0]["sched"], SCHED_TEXT)

    def test_times_kept_when_data_comes_from_ntumods(self):
        bot = self.make()
        item = st.new_item("AB1234", "12345", 0)
        item["sched"] = SCHED_TEXT
        bot.state["watch"].append(item)
        bot.sources.mode = "ntumods"
        bot.run_check()  # NTUMods sample: AB1234 12345 = (0, 4), no class times
        self.assertEqual(item["source"], "NTUMods")
        self.assertEqual(item["sched"], SCHED_TEXT)

    def test_no_times_line_without_schedule(self):
        bot = self.make()
        [msg] = self.say(bot, "/add AB1234 12345")
        self.assertNotIn("\n    ", msg)


class AlertFlowTests(BotTestCase):
    def test_alert_on_transition_only_waitlist_rule(self):
        bot = self.make()
        self.say(bot, "/add AB1234 12345 yes")  # 0 vac / 3 wait -> not available
        self.tg.sent.clear()
        self.assertTrue(bot.run_check())
        self.assertEqual(self.tg.sent, [])
        self.ntu.set("AB1234", {"12345": (4, 3), "12346": (5, 1)})
        bot.run_check()
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("VACANCY: AB1234 index 12345", self.tg.sent[0])
        self.assertIn("Vacancies: 4, waitlist: 3", self.tg.sent[0])
        self.assertIn("just now (via NTU)", self.tg.sent[0])
        bot.run_check()  # still available: no repeat
        self.assertEqual(len(self.tg.sent), 1)
        self.ntu.set("AB1234", {"12345": (3, 3), "12346": (5, 1)})
        bot.run_check()
        self.assertEqual(len(self.tg.sent), 2)
        self.assertIn("no longer available", self.tg.sent[1])

    def test_default_rule_alerts_as_soon_as_vacancies(self):
        bot = self.make()
        self.say(bot, "/add AB1234 12345")  # 0 vac / 3 wait -> not available
        self.tg.sent.clear()
        self.ntu.set("AB1234", {"12345": (1, 5)})  # 1 vacancy, long waitlist
        bot.run_check()
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("VACANCY: AB1234 index 12345", self.tg.sent[0])
        self.ntu.set("AB1234", {"12345": (0, 5)})
        bot.run_check()
        self.assertIn("no longer available", self.tg.sent[1])

    def test_waitlist_rule_ignores_vacancies_below_waitlist(self):
        bot = self.make()
        self.say(bot, "/add AB1234 12345 yes")
        self.tg.sent.clear()
        self.ntu.set("AB1234", {"12345": (1, 5)})
        bot.run_check()
        self.assertEqual(self.tg.sent, [])

    def test_failed_alert_is_retried(self):
        bot = self.make()
        self.say(bot, "/add AB1234 12345")
        self.ntu.set("AB1234", {"12345": (4, 0)})
        self.tg.fail_send = True
        with contextlib.redirect_stdout(self.out):
            bot.run_check()
        self.tg.fail_send = False
        self.tg.sent.clear()
        with contextlib.redirect_stdout(self.out):
            bot.run_check()
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("VACANCY", self.tg.sent[0])

    def test_added_while_closed_alerts_on_first_check_if_available(self):
        bot = self.make()
        bot.state["watch"].append(st.new_item("AB1234", "12346", 0))
        bot.run_check()
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("VACANCY: AB1234 index 12346", self.tg.sent[0])

    def test_missing_index_notified_once(self):
        bot = self.make()
        bot.state["watch"].append(st.new_item("AB1234", "77777", 0))
        bot.run_check()
        bot.run_check()
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("isn't listed", self.tg.sent[0])

    def test_ntumods_alert_shows_age(self):
        bot = self.make(data_source="ntumods")
        self.clock.t = 1796622329.0 + 420  # 7 min after NTUMods' fetch of AB1234
        bot.state["watch"].append(st.new_item("AB1234", "12346", 0))
        bot.run_check()
        self.assertIn("about 7 min old (via NTUMods)", self.tg.sent[0])


class ShiftTests(BotTestCase):
    def run_bot(self, bot):
        with contextlib.redirect_stdout(self.out):
            bot.run()
        return self.out.getvalue()

    def test_short_open_shift(self):
        bot = self.make()
        self.tg.queue("/add AB1234 12345")
        self.tg.queue("/list", at=self.start + 40)
        logs = self.run_bot(bot)
        self.assertGreaterEqual(self.clock(), self.start + 180)
        self.assertLess(self.clock(), self.start + 260)
        self.assertEqual(len(self.tg.sent), 2)
        self.assertIn("shift start", logs)
        self.assertIn("shift end", logs)
        self.assertIn("check ok", logs)
        # watchlist change saved + committed straight away, then again at shift end
        self.assertGreaterEqual(len(self.commits), 2)
        self.assertEqual(self.store.saves[-1]["offset"], 102)
        self.assertEqual(self.tg.offsets[-1], 102)  # confirmed at the end
        self.assertEqual(self.dispatches, [])     # test shift: no chaining
        # checks roughly every 30s, one NTU request per course per check
        self.assertTrue(4 <= self.ntu.calls.count("AB1234") <= 9)

    def test_full_shift_dispatches_next_before_end(self):
        bot = self.make(shift_seconds=10 * 60, chain=True)
        self.run_bot(bot)
        self.assertEqual(len(self.dispatches), 1)
        self.assertGreaterEqual(self.dispatches[0], self.start + 10 * 60 - poller.DISPATCH_LEAD_SECONDS)

    def test_shift_ending_at_22_does_not_dispatch(self):
        self.start = sgt(2026, 12, 7, 21, 55)
        bot = self.make(shift_seconds=350 * 60, chain=True)
        self.run_bot(bot)
        self.assertEqual(self.dispatches, [])
        self.assertLessEqual(self.clock(), sgt(2026, 12, 7, 22, 1))

    def test_closed_hours_commands_only(self):
        self.start = sgt(2026, 12, 7, 23, 30)
        bot = self.make()
        self.tg.queue("/check")
        logs = self.run_bot(bot)
        self.assertIn("handling commands only", logs)
        self.assertEqual(self.ntu.calls, [])
        self.assertIn("closed", self.tg.sent[0])
        self.assertLess(self.clock() - self.start, 90)

    def test_just_before_opening_waits_then_checks(self):
        self.start = sgt(2026, 12, 7, 8, 50)
        bot = self.make(store=FakeStore({"watch": [st.new_item("AB1234", "12345", 0)]}),
                        shift_seconds=30 * 60)  # measured from job start (08:50)
        self.run_bot(bot)
        self.assertTrue(self.ntu.calls)
        self.assertGreaterEqual(self.clock(), sgt(2026, 12, 7, 9, 0))

    def test_run_logs_are_generic(self):
        bot = self.make()
        self.tg.queue("/add AB1234 12345")
        self.ntu.set("AB1234", {"12345": (9, 0)}, SCHED)
        logs = self.run_bot(bot)
        self.assertIn("check ok", logs)
        for leak in ("AB1234", "12345", CHAT, "vacanc", "VACANCY", "LEC", "MON", "1230"):
            self.assertNotIn(leak, logs)

    def test_paused_makes_no_requests(self):
        bot = self.make(store=FakeStore({"paused": True, "watch": [st.new_item("AB1234", "12345", 0)]}))
        self.run_bot(bot)
        self.assertEqual(self.ntu.calls, [])


class PrivacyTests(unittest.TestCase):
    def test_main_prints_only_class_name(self):
        secret = "123456789:" + "A" * 35

        def boom(cfg):
            raise RuntimeError(f"https://api.telegram.org/bot{secret}/getUpdates AB1234 12345")

        out = io.StringIO()
        env = {"TELEGRAM_BOT_TOKEN": secret, "TELEGRAM_CHAT_ID": CHAT, "STATE_KEY": "k"}
        with mock.patch.dict("os.environ", env, clear=True), \
                mock.patch.object(poller, "build_bot", boom), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            self.assertEqual(poller.main(), 1)
        self.assertEqual(out.getvalue().strip(), "error: RuntimeError")

    def test_missing_secrets(self):
        out = io.StringIO()
        with mock.patch.dict("os.environ", {}, clear=True), contextlib.redirect_stdout(out):
            self.assertEqual(poller.main(), 1)
        self.assertEqual(out.getvalue().strip(), "error: ConfigError")

    def test_config_inputs(self):
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1", "STATE_KEY": "k"}
        cfg = poller.load_config(env)
        self.assertEqual((cfg.shift_seconds, cfg.poll_seconds, cfg.chain, cfg.data_source),
                         (350 * 60, 30, True, "auto"))
        cfg = poller.load_config({**env, "SHIFT_MINUTES": "3", "POLL_SECONDS": "30",
                                  "DATA_SOURCE": "NTUMODS"})
        self.assertEqual((cfg.shift_seconds, cfg.chain, cfg.data_source), (180, False, "ntumods"))
        cfg = poller.load_config({**env, "SHIFT_MINUTES": "9999", "POLL_SECONDS": "1"})
        self.assertEqual((cfg.shift_seconds, cfg.poll_seconds), (350 * 60, 10))
        with self.assertRaises(poller.ConfigError):
            poller.load_config({**env, "SHIFT_MINUTES": "3; rm -rf /"})


if __name__ == "__main__":
    unittest.main()
