"""Git commit of state.enc and self-dispatch of the next shift (GitHub Actions only)."""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request

BOT_IDENTITY = {
    "GIT_AUTHOR_NAME": "github-actions[bot]",
    "GIT_AUTHOR_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "github-actions[bot]",
    "GIT_COMMITTER_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
}


class GitError(Exception):
    pass


class DispatchError(Exception):
    pass


def _git(args: list[str], runner=subprocess.run):
    # Output captured (never printed): it can include branch names and hashes.
    return runner(["git", *args], capture_output=True, check=False,
                  env={**os.environ, **BOT_IDENTITY})


def commit_state(path: str, ref: str, runner=subprocess.run, sleep=time.sleep) -> bool:
    """Commit and push `path` if it changed. Returns True if a commit was pushed."""
    status = _git(["status", "--porcelain", "--", path], runner)
    if status.returncode != 0:
        raise GitError("status")
    if not status.stdout.strip():
        return False
    if _git(["add", "--", path], runner).returncode != 0:
        raise GitError("add")
    if _git(["commit", "-q", "-m", "update state", "--", path], runner).returncode != 0:
        raise GitError("commit")
    for attempt in range(3):
        pull = _git(["pull", "--rebase", "-q", "-X", "theirs", "origin", ref], runner)
        if pull.returncode != 0:
            _git(["rebase", "--abort"], runner)
            raise GitError("pull")
        if _git(["push", "-q", "origin", f"HEAD:{ref}"], runner).returncode == 0:
            return True
        sleep(2 * (attempt + 1))
    raise GitError("push")


def dispatch_workflow(repo: str, workflow: str, ref: str, token: str,
                      opener=urllib.request.urlopen) -> None:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches",
        data=json.dumps({"ref": ref}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "stars-bot",
        },
        method="POST",
    )
    try:
        with opener(req, timeout=20) as resp:
            status = resp.status
    except urllib.error.HTTPError as e:
        raise DispatchError(f"http {e.code}") from None
    except Exception as e:  # noqa: BLE001
        raise DispatchError(type(e).__name__) from None
    if not 200 <= status < 300:
        raise DispatchError(f"http {status}")
