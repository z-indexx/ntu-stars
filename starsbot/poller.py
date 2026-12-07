"""One poller "shift" (one GitHub Actions run).

Open hours (09:00-22:00 SGT): run until min(shift length, 22:00 SGT). Each
iteration long-polls Telegram getUpdates (~POLL_SECONDS) so commands get quick
replies, then checks vacancies when due. Near the end of a full-length shift
that finishes before 22:00, dispatch the next run of poll.yml.

Closed hours: handle pending commands, reply that NTU's page is closed, save
state and exit within about a minute (or, if 09:00 is less than 15 minutes
away, keep answering commands until 09:00 and then start checking).

PUBLIC LOGS: only generic lines and exception class names are printed.
"""
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass

from . import alerts, gitops, hours, ntu
from .commands import COMMANDS, MAX_WATCH, parse_command
from .log import error_name, log
from .sources import MODES, NTUMODS, Sources
from .state import StateError, StateStore, new_item
from .telegram import Telegram, TelegramError

STATE_PATH = "state.enc"
WORKFLOW_FILE = "poll.yml"
DEFAULT_SHIFT_MINUTES = 350          # 5h50m, inside the 360-minute job timeout
DEFAULT_POLL_SECONDS = 30
CLOSED_LISTEN_SECONDS = 30           # closed hours: listen this long, then exit
PRE_OPEN_WAIT_SECONDS = 15 * 60      # closed but 09:00 is this close: wait for it
DISPATCH_LEAD_SECONDS = 120          # dispatch the next shift this long before the end
MAX_ERRORS_KEPT = 5

HELP_TEXT = (
    "I watch NTU course indexes and tell you when one has a vacancy.\n\n"
    "/add CODE INDEX - watch an index; alert when vacancies > 0 (e.g. /add AB1234 12345)\n"
    "/add CODE INDEX yes - alert only when vacancies > 0 and vacancies > waitlist\n"
    "   (send /add again with yes or no to change an index's rule)\n"
    "/remove CODE INDEX - stop watching one index\n"
    "/remove CODE - stop watching every index of a course\n"
    "/list - watchlist with the latest numbers\n"
    "/check - check now\n"
    "/pause, /resume - stop or restart automatic checks\n"
    "/status - data source, last check, shift end, recent errors\n"
    "/help - this message\n\n"
    "I alert once when it becomes available and send a short note when it fills again. "
    f"Up to {MAX_WATCH} indexes. NTU's page is only open 09:00-22:00 Singapore time."
)
CLOSED_NOTE = "NTU's Check Vacancies page is closed until 9:00 SGT."


class ConfigError(Exception):
    pass


@dataclass
class Config:
    token: str
    chat_id: str
    state_key: str
    shift_seconds: int
    poll_seconds: int
    data_source: str
    chain: bool          # dispatch the next shift (only for normal-length shifts)
    repo: str | None
    ref: str | None
    gh_token: str | None
    in_actions: bool


def _int_input(raw: str | None, lo: int, hi: int) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if not raw.isdigit():
        raise ConfigError("bad number input")
    return max(lo, min(hi, int(raw)))


def load_config(env=os.environ) -> Config:
    token = env.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = env.get("TELEGRAM_CHAT_ID", "").strip()
    key = env.get("STATE_KEY", "")
    if not token or not chat_id or not key:
        raise ConfigError("missing secret")
    shift_minutes = _int_input(env.get("SHIFT_MINUTES"), 1, DEFAULT_SHIFT_MINUTES)
    poll_seconds = _int_input(env.get("POLL_SECONDS"), 10, 300)
    source = (env.get("DATA_SOURCE") or "auto").strip().lower()
    in_actions = env.get("GITHUB_ACTIONS") == "true"
    return Config(
        token=token,
        chat_id=chat_id,
        state_key=key,
        shift_seconds=(shift_minutes or DEFAULT_SHIFT_MINUTES) * 60,
        poll_seconds=poll_seconds or DEFAULT_POLL_SECONDS,
        data_source=source if source in MODES else "auto",
        chain=shift_minutes is None,
        repo=env.get("GITHUB_REPOSITORY"),
        ref=env.get("GITHUB_REF_NAME"),
        gh_token=env.get("GITHUB_TOKEN"),
        in_actions=in_actions,
    )


class Bot:
    def __init__(self, cfg: Config, tg, store, *, clock=time.time, sleep=time.sleep,
                 fetch_ntu=ntu.fetch_course, ntumods_client=None,
                 committer=None, dispatcher=None):
        self.cfg = cfg
        self.tg = tg
        self.store = store
        self.clock = clock
        self.sleep = sleep
        self._fetch_ntu = fetch_ntu
        self._ntumods_client = ntumods_client
        self.committer = committer
        self.dispatcher = dispatcher
        self.state: dict = {}
        self.sources: Sources | None = None
        self.shift_end: float | None = None
        self.next_check = 0.0
        self.urgent = False

    # --- helpers --------------------------------------------------------------
    def now(self) -> float:
        return self.clock()

    def is_open_now(self) -> bool:
        return hours.is_open(self.now())

    def hm(self, ts: float) -> str:
        return hours.fmt_time(ts, self.now())

    def record_error(self, exc: BaseException) -> None:
        name = error_name(exc)
        log(f"error: {name}")
        errors = list(self.state.get("errors") or [])
        errors.append([int(self.now()), name])
        self.state["errors"] = errors[-MAX_ERRORS_KEPT:]

    def send(self, text: str) -> bool:
        try:
            self.tg.send(self.cfg.chat_id, text)
            return True
        except TelegramError as e:
            self.record_error(e)
            return False

    def reply(self, text: str, closed_note: bool = True) -> None:
        if closed_note and not self.is_open_now():
            text = f"{text}\n\n{CLOSED_NOTE}"
        self.send(text)

    def find(self, code: str, index: str) -> dict | None:
        for item in self.state["watch"]:
            if item["code"] == code and item["index"] == index:
                return item
        return None

    def fmt_item(self, item: dict) -> str:
        head = f"{item['code']} {item['index']}"
        if item["status"] == "not_offered":
            return f"{head}: NTU says invalid course / not offered"
        if item["status"] == "missing":
            return f"{head}: index not found in this course"
        if item["vac"] is None:
            return f"{head}: not checked yet"
        mark = "✅ available" if item["avail"] else "not available"
        mark += f" [rule: {alerts.rule_text(item.get('waitlist', False))}]"
        when = self.hm(item["checked"]) if item.get("checked") else "?"
        extra = ""
        if item.get("source") == NTUMODS and item.get("at"):
            extra = f", data {alerts.age_text(item['at'], item['checked'] or self.now())}"
        line = (f"{head}: {item['vac']} vacancies, {item['wait']} waitlist, {mark} "
                f"(checked {when} via {item['source']}{extra})")
        if item.get("sched"):
            line += f"\n    {item['sched']}"
        return line

    # --- lifecycle ------------------------------------------------------------
    def start(self) -> None:
        try:
            self.state = self.store.load()
        except StateError:
            self.send("⚠️ I couldn't decrypt my saved state (state.enc). Check the STATE_KEY "
                      "secret. I haven't changed anything.")
            raise
        self.sources = Sources(
            self.cfg.data_source, self.cfg.poll_seconds, self.state.get("source"),
            fetch_ntu=self._fetch_ntu, ntumods_client=self._ntumods_client,
            clock=self.clock, notify=self.send, on_error=self.record_error,
        )
        for method, args in (("delete_webhook", ()), ("set_commands", (COMMANDS,))):
            try:
                getattr(self.tg, method)(*args)
            except TelegramError as e:
                self.record_error(e)

    def run(self) -> None:
        log("shift start")
        self.start()
        t0 = self.now()
        if hours.is_open(t0):
            self.open_shift(t0)
        elif hours.next_open(t0) - t0 <= PRE_OPEN_WAIT_SECONDS:
            log("ntu closed: waiting for opening time")
            self.listen_until(hours.next_open(t0))
            self.open_shift(t0)
        else:
            log("ntu closed: handling commands only")
            self.listen_until(t0 + CLOSED_LISTEN_SECONDS)
        self.finish()
        log("shift end")

    def listen_until(self, deadline: float) -> None:
        while True:
            remaining = deadline - self.now()
            if remaining <= 0:
                return
            self.poll_updates(int(min(self.cfg.poll_seconds, max(1, remaining))))

    def open_shift(self, t0: float) -> None:
        close = hours.close_time(t0)
        self.shift_end = min(t0 + self.cfg.shift_seconds, close)
        chain = self.cfg.chain and self.dispatcher is not None and close - self.shift_end > DISPATCH_LEAD_SECONDS
        dispatched = False
        log("ntu open: checking")
        self.next_check = self.now()
        while True:
            now = self.now()
            if now >= self.shift_end:
                break
            if chain and not dispatched and now >= self.shift_end - DISPATCH_LEAD_SECONDS:
                dispatched = True
                self.dispatch_next()
            timeout = max(0.0, min(self.cfg.poll_seconds, self.next_check - now, self.shift_end - now))
            self.poll_updates(int(timeout))
            now = self.now()
            if now >= self.next_check and now < self.shift_end:
                if not self.state["paused"]:
                    self.run_check()
                self.next_check = self.now() + self.sources.interval()

    def dispatch_next(self) -> None:
        try:
            self.dispatcher()
            log("next shift dispatched")
        except Exception as e:  # noqa: BLE001
            self.record_error(e)

    def finish(self) -> None:
        try:  # confirms every processed update with Telegram
            self.tg.get_updates(self.state["offset"], 0)
        except TelegramError:
            pass
        self.persist()

    def persist(self) -> None:
        self.urgent = False
        if self.sources is not None:
            self.state["source"] = self.sources.persisted()
        try:
            changed = self.store.save_if_changed(self.state)
        except StateError as e:
            self.record_error(e)
            return
        if not changed:
            return
        log("state saved")
        if self.committer is None:
            return
        try:
            if self.committer():
                log("state committed")
        except Exception as e:  # noqa: BLE001
            self.record_error(e)

    # --- telegram -------------------------------------------------------------
    def poll_updates(self, timeout: int) -> None:
        try:
            updates = self.tg.get_updates(self.state["offset"], timeout)
        except TelegramError as e:
            self.record_error(e)
            pause = e.retry_after if e.retry_after else 5
            self.sleep(min(30, max(1, pause)))
            return
        for update in updates:
            uid = update.get("update_id") if isinstance(update, dict) else None
            if isinstance(uid, int):
                self.state["offset"] = max(self.state["offset"], uid + 1)
            try:
                self.handle_update(update)
            except Exception as e:  # noqa: BLE001
                self.record_error(e)
                self.send("Sorry, something went wrong handling that command.")
        if updates:
            log("commands handled")
        if self.urgent:
            self.persist()

    def handle_update(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat = msg.get("chat") or {}
        if str(chat.get("id")) != self.cfg.chat_id:
            return  # silently ignore everyone else
        cmd = parse_command(msg.get("text") or "")
        if cmd is None:
            self.reply("Send /help to see what I can do.")
            return
        if cmd.error:
            self.reply(cmd.error)
            return
        getattr(self, f"cmd_{cmd.name}")(cmd)

    # --- commands ---------------------------------------------------------------
    def cmd_help(self, cmd) -> None:
        self.reply(HELP_TEXT)

    def cmd_add(self, cmd) -> None:
        code, index = cmd.code, cmd.index
        existing = self.find(code, index)
        if existing:
            rule = alerts.rule_text(cmd.waitlist)
            if existing.get("waitlist", False) == cmd.waitlist:
                self.reply(f"Already watching {code} {index} (alert when {rule}).")
                return
            existing["waitlist"] = cmd.waitlist
            if existing["vac"] is not None:  # re-evaluate quietly; the reply shows the numbers
                existing["avail"] = alerts.is_available(existing["vac"], existing["wait"], cmd.waitlist)
            self.urgent = True
            self.reply(f"Updated {code} {index}: alert when {rule}.\n{self.fmt_item(existing)}")
            return
        if len(self.state["watch"]) >= MAX_WATCH:
            self.reply(f"Your watchlist is full ({MAX_WATCH} indexes). /remove one first.")
            return
        item = new_item(code, index, self.now(), cmd.waitlist)
        if not self.is_open_now():
            self._add(item)
            self.reply(f"Added {code} {index}. NTU's page is closed until 9:00 SGT, "
                       "so I'll confirm the index when it opens.", closed_note=False)
            return
        found = self.sources.lookup(code)
        if found:
            obs, source = found
            if obs.kind == "not_offered":
                self.reply(f"{code}: NTU says invalid course or not offered this semester. Not added.")
                return
            if obs.kind == "ok":
                if index not in obs.indexes:
                    listed = ", ".join(sorted(obs.indexes))
                    self.reply(f"Index {index} isn't in {code} ({source}). "
                               f"Its indexes are: {listed}. Not added.")
                    return
                self.update_sched(item, obs)
                self.apply(item, obs.indexes[index], obs.at, source)
                self._add(item)
                self.reply(f"Now watching {code} {index}.\n{self.fmt_item(item)}")
                return
        self._add(item)
        self.reply(f"Added {code} {index}, but I couldn't confirm it right now. "
                   "I'll check it on the next round.")

    def _add(self, item: dict) -> None:
        self.state["watch"].append(item)
        self.urgent = True

    def cmd_remove(self, cmd) -> None:
        before = len(self.state["watch"])
        self.state["watch"] = [
            w for w in self.state["watch"]
            if not (w["code"] == cmd.code and (cmd.index is None or w["index"] == cmd.index))
        ]
        removed = before - len(self.state["watch"])
        if removed:
            self.urgent = True
        if cmd.index:
            text = (f"Stopped watching {cmd.code} {cmd.index}." if removed
                    else f"You weren't watching {cmd.code} {cmd.index}.")
        else:
            text = (f"Stopped watching {removed} index(es) of {cmd.code}." if removed
                    else f"You weren't watching any index of {cmd.code}.")
        self.reply(text)

    def cmd_list(self, cmd) -> None:
        watch = self.state["watch"]
        if not watch:
            self.reply("Your watchlist is empty. Add an index with /add CODE INDEX "
                       "(e.g. /add AB1234 12345).")
            return
        lines = [f"Watchlist ({len(watch)}/{MAX_WATCH}):"]
        lines += [self.fmt_item(w) for w in watch]
        if self.state["paused"]:
            lines.append("\nAutomatic checks are paused (/resume).")
        self.reply("\n".join(lines))

    def cmd_check(self, cmd) -> None:
        if not self.is_open_now():
            self.reply(f"I can't check now. {CLOSED_NOTE}", closed_note=False)
            return
        if not self.state["watch"]:
            self.cmd_list(cmd)
            return
        result = self.run_check()
        if result is None:
            when = self.hm(max(self.now(), self.sources.next_ntu_at))
            self.reply("Skipped: I'm backing off after errors from NTU's page. "
                       f"Next try around {when}. See /status.")
        elif result is False:
            self.reply("The check failed. I'll keep trying. See /status.")
        else:
            lines = ["Checked just now:"] + [self.fmt_item(w) for w in self.state["watch"]]
            if self.state["paused"]:
                lines.append("\nAutomatic checks are paused (/resume).")
            self.reply("\n".join(lines))

    def cmd_pause(self, cmd) -> None:
        if not self.state["paused"]:
            self.state["paused"] = True
            self.urgent = True
        self.reply("Paused. No automatic checks until /resume. (/check still works.)")

    def cmd_resume(self, cmd) -> None:
        if self.state["paused"]:
            self.state["paused"] = False
            self.urgent = True
        self.next_check = self.now()
        self.reply("Resumed. Automatic checks are on.")

    def cmd_status(self, cmd) -> None:
        src = self.sources
        line = f"Data source: {src.in_use()} (setting: {src.mode})"
        if src.fallback:
            line += ", using the fallback because NTU's page is failing"
        lines = [line]
        last = self.state.get("last_check")
        if last:
            lines.append(f"Last check: {self.hm(last['at'])} SGT ({'ok' if last['ok'] else 'failed'})")
        else:
            lines.append("Last check: none yet")
        if self.shift_end:
            lines.append(f"This shift ends: {self.hm(self.shift_end)} SGT")
        else:
            lines.append("No checking shift running now (NTU's page is closed 22:00-09:00 SGT).")
        lines.append(f"Automatic checks: {'paused' if self.state['paused'] else 'on'}; "
                     f"watching {len(self.state['watch'])}/{MAX_WATCH}")
        errors = self.state.get("errors") or []
        if errors:
            lines.append("Recent errors:")
            lines += [f"  {self.hm(t)} {name}" for t, name in errors]
        else:
            lines.append("Recent errors: none")
        self.reply("\n".join(lines))

    # --- checking ----------------------------------------------------------------
    @staticmethod
    def update_sched(item: dict, obs) -> None:
        """Class times come from NTU only; keep the last known ones (NTUMods has none)."""
        classes = (obs.schedules or {}).get(item["index"])
        if classes:
            item["sched"] = ntu.format_schedule(classes) or item.get("sched")

    def apply(self, item: dict, pair: tuple[int, int], data_at: float, source: str) -> None:
        vac, wait = pair
        avail = alerts.is_available(vac, wait, item.get("waitlist", False))
        item.update(vac=vac, wait=wait, avail=avail, at=data_at,
                    checked=self.now(), source=source, status="ok")

    def run_check(self) -> bool | None:
        """True ok, False failed, None skipped (backing off)."""
        codes = sorted({w["code"] for w in self.state["watch"]})
        if not codes:
            return True
        try:
            result = self.sources.check(codes)
        except ntu.NtuError:
            outcome = False  # already recorded by Sources
        except Exception as e:  # noqa: BLE001
            self.record_error(e)
            outcome = False
        else:
            if result is None:
                return None
            for item in self.state["watch"]:
                self.process(item, result)
            outcome = True
        self.state["last_check"] = {"at": self.now(), "ok": outcome}
        log("check ok" if outcome else "check failed")
        return outcome

    def process(self, item: dict, result) -> None:
        code, index = item["code"], item["index"]
        obs = result.courses.get(code)
        if obs is None or obs.kind == "missing":
            return
        if obs.kind == "not_offered":
            if item["status"] != "not_offered":
                item["status"] = "not_offered"
                self.send(f"⚠️ NTU says {code} is an invalid course or not offered. "
                          f"Remove it with /remove {code}")
            return
        pair = obs.indexes.get(index)
        if pair is None:
            if item["status"] != "missing":
                item["status"] = "missing"
                self.send(f"⚠️ Index {index} isn't listed in {code}. "
                          f"Remove it with /remove {code} {index}")
            return
        self.update_sched(item, obs)
        vac, wait = pair
        event = alerts.transition(item["avail"],
                                  alerts.is_available(vac, wait, item.get("waitlist", False)))
        if event == alerts.OPENED:
            age = alerts.age_text(obs.at, self.now())
            sent = self.send(
                f"🟢 VACANCY: {code} index {index}\n"
                + (f"{item['sched']}\n" if item.get("sched") else "")
                + f"Vacancies: {vac}, waitlist: {wait}\n"
                f"Data: {age} (via {result.source})\n"
                "Go to STARS now!"
            )
            if not sent:  # keep the old state so the alert is retried next check
                return
        elif event == alerts.FILLED:
            self.send(f"⚪ {code} {index} is no longer available "
                      f"(vacancies {vac}, waitlist {wait}).")
        self.apply(item, pair, obs.at, result.source)


def build_bot(cfg: Config) -> Bot:
    committer = dispatcher = None
    if cfg.in_actions and cfg.ref:
        committer = lambda: gitops.commit_state(STATE_PATH, cfg.ref)  # noqa: E731
        if cfg.repo and cfg.gh_token:
            dispatcher = lambda: gitops.dispatch_workflow(  # noqa: E731
                cfg.repo, WORKFLOW_FILE, cfg.ref, cfg.gh_token)
    return Bot(cfg, Telegram(cfg.token), StateStore(STATE_PATH, cfg.state_key),
               committer=committer, dispatcher=dispatcher)


def main() -> int:
    try:
        build_bot(load_config()).run()
        return 0
    except KeyboardInterrupt:
        log("interrupted")
        return 130
    except BaseException as e:  # noqa: BLE001 - print only the class name, never a traceback
        log(f"error: {error_name(e)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
