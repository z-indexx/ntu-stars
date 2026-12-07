# ntu-stars: NTU index-vacancy alerts on Telegram

A small personal Telegram bot that tells you when an NTU course index has a vacancy.
You add and remove course/index pairs from the Telegram chat. It runs on GitHub Actions
in this public repo and is kicked off by cron-job.org. Nothing personal is stored in
plaintext or printed in the public logs.

## How it works

```
cron-job.org (every 15 min, watchdog) ─┐
                                       ├─> poll.yml run = one "shift" (up to 5h50m, ends by 22:00 SGT)
previous shift (self-dispatch) ────────┘      │
                                              ├─ Telegram getUpdates long poll (~30 s) → commands answered quickly
                                              ├─ every 30 s: one request per watched course to NTU's Check Vacancies page
                                              │     (fallback: NTUMods, at most once a minute)
                                              ├─ alert when an index goes from not available to available
                                              └─ state.enc (AES-256, key in Actions secrets) committed back to the repo
```

* **Data source.** NTU's public Check Vacancies page (`POST .../aus_vacancy.check_vacancy2`, `subj=<COURSE>`).
  It is only open 09:00-22:00 Singapore time and is never requested outside that window.
  After 3 failed NTU checks in a row the bot switches to [NTUMods](https://ntumods.com)
  (`/api/vacancies`, refreshed about every 10 min), tells you once, and switches back when NTU recovers.
  You can force a source with the repository variable `DATA_SOURCE` = `auto` (default) | `ntu` | `ntumods`
  (GitHub > repo > Settings > Secrets and variables > Actions > Variables).
* **Politeness.** One request per distinct course per check, sequential, 10 s timeout, generic User-Agent.
  On errors, HTTP 429/503 or slow replies it backs off exponentially (up to 10 min) and respects `Retry-After`.
* **Alert rule** (chosen per index when you `/add` it):
  * default (`no`): *available* when vacancies > 0
  * `yes`: *available* only when vacancies > 0 **and** vacancies > waitlist (useful when the
    waitlist gets the seats first)

  You get one alert when it becomes available (with vacancies, waitlist and data age), and a short
  note when it fills again. There are no repeat alerts while it stays available.
* **Shifts.** `concurrency: poller` allows one running shift plus one pending one. About 2 minutes before a
  full-length shift ends (if it's still before 22:00) it dispatches the next run itself. cron-job.org
  restarts the chain if it ever breaks. Dispatches that arrive while a shift is running show up as
  queued or cancelled runs: that is expected.
* **Overnight** (22:00-09:00 SGT) a run only answers pending commands (saying NTU's page is closed),
  saves state and exits within about a minute. A run started in the 15 minutes before 09:00 waits and
  begins checking at 09:00.

## Telegram commands

| Command | What it does |
|---|---|
| `/add AB1234 12345` | Watch index 12345 of course AB1234 and alert when vacancies > 0. While NTU's page is open it checks the index exists and replies with its current numbers. |
| `/add AB1234 12345 yes` | Same, but alert only when vacancies > 0 **and** vacancies > waitlist. Send `/add` again with `yes` or `no` to change the rule of an index you already watch. |
| `/remove AB1234 12345` | Stop watching one index |
| `/remove AB1234` | Stop watching every index of that course |
| `/list` | Watchlist with the latest numbers, when they were checked, and each index's class times |
| `/check` | Check now |
| `/pause`, `/resume` | Turn automatic checks off and on |
| `/status` | Data source in use, last check time, shift end time, recent errors |
| `/help` | Help |

Replies and alerts show each index's class times from NTU's page under it, e.g.
`LEC MON 1230-1430 THU 1030-1230 · TUT WED 1230-1330` (no venues). They are kept while the bot is on the
NTUMods fallback, which has no timetable. For indexes added overnight they appear after the first check at 09:00.

The bot only answers your own chat (`TELEGRAM_CHAT_ID`) and silently ignores everyone else.
The watchlist holds up to 20 indexes.

## Setup (one time)

You need a GitHub account with the `gh` CLI logged in (`gh auth status`, with `repo` and `workflow` scopes),
git, Python 3.11+ and Telegram.

1. **Git identity.** Commits must use your GitHub no-reply email: GitHub > Settings > Emails. Tick
   "Keep my email addresses private" and "Block command line pushes that expose my email", then
   `git config --global user.email <id>+<username>@users.noreply.github.com`.
2. **Leak-check hooks.** `bash scripts/install_hooks.sh`. Then create `.leak_patterns.local`
   (gitignored) with one personal string per line, e.g. your name, machine name, emails and the course
   codes you track. The hooks and `scripts/leak_check.sh` refuse anything that matches.
3. **Bot.** In Telegram, open @BotFather, send `/newbot`, pick a display name and a username ending in `bot`.
   Open a chat with your new bot and send it any message.
4. **Secrets.** In a separate terminal in this folder (each prompt is hidden, so paste the value there):
   ```
   gh secret set TELEGRAM_BOT_TOKEN
   python scripts/get_chat_id.py        # asks for the token (hidden), prints your chat ID
   gh secret set TELEGRAM_CHAT_ID
   openssl rand -base64 32 | gh secret set STATE_KEY
   ```
   If you want to be able to read the state yourself (`python scripts/show_state.py`), generate
   the key in your password manager instead and paste it into `gh secret set STATE_KEY`.
   Check with `gh secret list` (it shows names only).
5. **Connectivity test.** `gh workflow run test-connectivity.yml -f course=<GENERIC_COURSE>`, then
   `gh run watch`. Use a course you are **not** tracking: run inputs are public.
6. **cron-job.org watchdog.** See the next section.

### cron-job.org (watchdog that starts the shifts)

1. **GitHub token** (GitHub > Settings > Developer settings > Personal access tokens > Fine-grained tokens >
   Generate new token):
   * Token name: e.g. `cron-job-ntu-stars`. Expiration: **90 days** (set a calendar reminder to rotate it).
   * Repository access: **Only select repositories** → this repo only.
   * Repository permissions → **Actions: Read and write**. Nothing else.
   * Generate, copy it, and paste it **only** into cron-job.org (next step). Never into a file, issue, chat or commit.
2. **cron-job.org** (sign up free) > Dashboard > **Create cronjob**:
   * URL: `https://api.github.com/repos/<owner>/<repo>/actions/workflows/poll.yml/dispatches`
   * Schedule: every 15 minutes, time zone **Asia/Singapore**, all day (overnight runs only answer
     commands and exit).
   * **Advanced** tab: request method **POST**. Headers:
     * `Authorization: Bearer <token>`
     * `Accept: application/vnd.github+json`
     * `X-GitHub-Api-Version: 2022-11-28`
     * `Content-Type: application/json`
   * Request body: `{"ref":"main"}`
   * Save, then press **Test run**: success is HTTP **204**.
3. Confirm: `gh run list --workflow poll.yml` shows a new `workflow_dispatch` run.

## Privacy (this repo is public)

* Secrets live only in GitHub Actions secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `STATE_KEY`.
* The watchlist, pause flag, last-seen numbers and alert state live in `state.enc`, encrypted with
  `openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass env:STATE_KEY` through pipes.
  Plaintext state is never written to disk. It is committed by `github-actions[bot]` as "update state".
* Logs print only generic lines (`shift start`, `check ok`, `error: <ExceptionClassName>`): never course
  codes, indexes, numbers, the chat ID, message text, Telegram URLs (they contain the token) or tracebacks.
* Never put personal data in workflow inputs or run names: they are public.
* `scripts/leak_check.sh` scans staged files, tracked files and the full git history (diffs, commit
  messages, authors, file and branch names) for tokens, matric numbers, emails, phone numbers, home folder
  paths, forbidden files (plaintext state, `.env`, screenshots) and your personal patterns. It runs as a
  pre-commit/pre-push hook and in CI. To audit a saved workflow log: `gh run view <id> --log > /tmp/run.log`
  (outside the repo), then `bash scripts/leak_check.sh --file /tmp/run.log`.
* Turn on GitHub secret scanning and push protection: repo > Settings > Advanced Security (free for public repos).

## Maintenance

* **Rotate the bot token:** Telegram > @BotFather > `/revoke` > pick the bot, then
  `gh secret set TELEGRAM_BOT_TOKEN` and paste the new token at the hidden prompt.
* **Rotate the cron-job.org GitHub token** (before it expires every 90 days): GitHub > Settings > Developer
  settings > Fine-grained tokens > the token > **Regenerate token**, then cron-job.org > the job > Advanced >
  update the `Authorization: Bearer <token>` header > Save > Test run (expect 204).
* **Pause alerts** without stopping anything: `/pause` in Telegram.
* **Stop everything:** `gh workflow disable poll.yml`, and in cron-job.org disable (or delete) the job.
  Re-enable with `gh workflow enable poll.yml` and switching the job back on.
* **Read the state** (only if you kept STATE_KEY): `git pull`, then `python scripts/show_state.py`.

## Development

```
python -m unittest discover -s tests -t . -v
bash scripts/leak_check.sh
```
Standard library only. Test fixtures in `tests/fixtures/` hold one real reply for a generic course
and synthetic pages, with no personal data.
