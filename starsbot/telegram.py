"""Minimal Telegram Bot API client.

Request URLs contain the bot token, so errors raised here never carry a URL,
response body or chained exception.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


MAX_MESSAGE_CHARS = 4000  # Telegram's limit is 4096


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split a long message into chunks at line breaks (hard-cut only overlong lines)."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current or not chunks:
        chunks.append(current)
    return chunks


class TelegramError(Exception):
    def __init__(self, kind: str, retry_after: float | None = None):
        super().__init__(kind)
        self.retry_after = retry_after


class Telegram:
    def __init__(self, token: str, opener=urllib.request.urlopen, sleep=time.sleep):
        self._token = token
        self._opener = opener
        self._sleep = sleep

    def __repr__(self) -> str:
        return "Telegram(***)"

    def call(self, method: str, params: dict | None = None, timeout: float = 20):
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self._token}/{method}",
            data=json.dumps(params or {}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener(req, timeout=timeout) as resp:
                body = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read())
            except Exception:
                raise TelegramError(f"http {e.code}") from None
        except Exception as e:  # noqa: BLE001 - deliberately broad, message dropped
            raise TelegramError(type(e).__name__) from None
        if not isinstance(body, dict) or not body.get("ok"):
            params_ = body.get("parameters") if isinstance(body, dict) else None
            retry = params_.get("retry_after") if isinstance(params_, dict) else None
            code = body.get("error_code") if isinstance(body, dict) else None
            raise TelegramError(f"api {code}", retry_after=retry)
        return body.get("result")

    def get_updates(self, offset: int, timeout: int) -> list:
        result = self.call(
            "getUpdates",
            {"offset": offset, "timeout": max(0, int(timeout)), "allowed_updates": ["message"]},
            timeout=max(0, int(timeout)) + 15,
        )
        return result if isinstance(result, list) else []

    def send(self, chat_id: str, text: str) -> None:
        for chunk in split_message(text):
            params = {"chat_id": chat_id, "text": chunk,
                      "link_preview_options": {"is_disabled": True}}
            try:
                self.call("sendMessage", params)
            except TelegramError as e:
                if e.retry_after and e.retry_after <= 30:
                    self._sleep(e.retry_after)
                    self.call("sendMessage", params)
                else:
                    raise

    def delete_webhook(self) -> None:
        self.call("deleteWebhook", {"drop_pending_updates": False})

    def set_commands(self, commands: list[tuple[str, str]]) -> None:
        self.call("setMyCommands",
                  {"commands": [{"command": c, "description": d} for c, d in commands]})
