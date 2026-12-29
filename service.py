"""Long polling only. The bot never listens for incoming network connections."""

import decimal
import logging
import os
import sqlite3
import time
from pathlib import Path

from api import Api, TelegramError
from backup import periodic
from bot import Bot
from channels import refresh_ranking, repair_price_link
from domain import Issue
from storage import Store

log = logging.getLogger("life-token")


class RateLimit:
    def __init__(self):
        self.buckets = {}
        self.budget = 16.0
        self.render_budget = 3.0
        self.last = None
        self.sweep = 0

    def allow(self, u, now, *, owner=False, heavy=False):
        if self.last is not None:
            elapsed = max(0, now - self.last)
            self.budget = min(16, self.budget + elapsed * 5)
            self.render_budget = min(3, self.render_budget + elapsed * 0.7)
        self.last = now
        if now >= self.sweep:
            self.buckets = {k: v for k, v in self.buckets.items() if v[1] > now - 60}
            self.sweep = now + 15
        if not owner and (self.budget < 1 or (heavy and self.render_budget < 1)):
            return False
        if not owner and len(self.buckets) >= 4000 and u not in self.buckets:
            return False
        burst = 35 if owner else 8
        quota, last = self.buckets.get(u, (burst, now))
        quota = min(burst, quota + (now - last) * (5 if owner else 0.8))
        if quota < 1:
            return False
        self.buckets[u] = (quota - 1, now)
        if not owner:
            self.budget -= 1
            if heavy:
                self.render_budget -= 1
        return True


def costly(update):
    cb = update.get("callback_query", {}).get("data", "")
    if cb:
        return cb.startswith(
            (
                "demo",
                "win:",
                "game:close:",
                "chart",
                "view_",
                "style_",
                "month",
                "move:",
                "public:",
                "private:",
                "undo:",
                "reason:",
            )
        )
    text = update.get("message", {}).get("text", "").strip()
    return bool(
        text
        and (
            not text.startswith("/")
            or text.startswith(
                ("/demo", "/chart", "/up", "/down", "/set ", "/retry", "/result")
            )
            or (text.startswith("/start ") and text.split(maxsplit=1)[-1] == "crash")
        )
    )


def dispatch(bot, update, limiter, *, last=True):
    n = update["update_id"]
    if n < bot.db.offset():
        return
    if "edited_channel_post" in update:
        try:
            repair_price_link(
                bot.api, bot.bot_id, bot.db, update["edited_channel_post"]
            )
        except (
            Issue,
            TelegramError,
            LookupError,
            ValueError,
            TypeError,
            sqlite3.Error,
        ) as exc:
            log.warning("Price link refresh skipped: %s", type(exc).__name__)
        if last:
            bot.db.advance(n + 1)
        return
    sender = (
        (
            update.get("callback_query")
            or update.get("message")
            or update.get("my_chat_member")
            or {}
        )
        .get("from", {})
        .get("id")
    )
    msg = update.get("message") or update.get("callback_query", {}).get("message", {})
    chat = msg.get("chat", {})
    private = chat.get("type") == "private" and chat.get("id") == sender
    accepted = (
        sender
        and (private or "my_chat_member" in update)
        and limiter.allow(
            sender, time.monotonic(), owner=sender == bot.admin, heavy=costly(update)
        )
    )
    if accepted:
        try:
            bot.handle(update)
        except TelegramError as exc:
            log.warning("Telegram response failed (%d)", exc.code)
        except (
            sqlite3.Error,
            ValueError,
            TypeError,
            RuntimeError,
            LookupError,
            OSError,
            decimal.DecimalException,
        ) as exc:
            log.error("Update failed: %s", type(exc).__name__)
            if update.get("message", {}).get("chat", {}).get("type") == "private":
                try:
                    bot.say(sender, "Не получилось. Проверь /history перед повтором.")
                except TelegramError as error:
                    log.warning("Notification failed (%d)", error.code)
    # Persist every processed command. A run of ignored group messages or
    # over-quota updates needs only one synchronous write at the end of the batch.
    if accepted or last:
        bot.db.advance(n + 1)


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    api = Api()
    me = api("getMe")
    if me["username"].lower() != os.environ["BOT_USERNAME"].lower() or api("getWebhookInfo")["url"]:
        raise SystemExit("Incorrect bot or existing webhook")
    db = Store(Path(os.environ.get("STATE_DIRECTORY", ".")) / "life.db")
    bot = Bot(db, api, me["id"], api.admin)
    limiter = RateLimit()
    log.info("Ready @%s", me["username"])
    # Never resend a post whose delivery outcome is unknown.
    for row in list(
        db.q(
            """SELECT uid FROM moves m WHERE state IN ('pending','pin') AND
            id=(SELECT MAX(id) FROM moves WHERE uid=m.uid) ORDER BY id DESC LIMIT 20"""
        )
    ):
        try:
            from channels import deliver

            last = db.latest(row["uid"])
            if last["state"] in ("pending", "pin"):
                bot.say(row["uid"], deliver(api, me["id"], db, row["uid"]))
        except (Issue, TelegramError, sqlite3.Error, ValueError, LookupError) as exc:
            log.warning("Recovery deferred: %s", type(exc).__name__)
    errors = 0
    sweep = 0
    rank_retry = 0
    while True:
        if time.monotonic() >= rank_retry:
            try:
                refresh_ranking(api, me["id"], db)
            except (
                Issue,
                TelegramError,
                sqlite3.Error,
                OSError,
                LookupError,
                ValueError,
            ) as exc:
                log.warning("Ranking update deferred: %s", type(exc).__name__)
                rank_retry = time.monotonic() + max(30, getattr(exc, "delay", 0))
            else:
                rank_retry = time.monotonic() + 3
        if time.monotonic() >= sweep:
            with db.conn:
                db.q("DELETE FROM drafts WHERE ts<?", (int(time.time()) - 3600,))
            try:
                periodic()
            except (OSError, RuntimeError, sqlite3.Error) as exc:
                log.warning("Backup deferred: %s", type(exc).__name__)
            sweep = time.monotonic() + 3600
        try:
            updates = api(
                "getUpdates",
                offset=db.offset(),
                timeout=24,
                limit=20,
                allowed_updates=[
                    "message",
                    "callback_query",
                    "my_chat_member",
                    "edited_channel_post",
                ],
            )
            errors = 0
            for index, update in enumerate(updates):
                dispatch(bot, update, limiter, last=index + 1 == len(updates))
        except TelegramError as exc:
            log.warning("Polling retry (%d)", exc.code)
            errors = min(errors + 1, 6)
            time.sleep(max(exc.delay, min(60, 2**errors)))


if __name__ == "__main__":
    main()

