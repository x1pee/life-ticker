"""SQLite, single writer. A confirmed move and its outbox entry share a row."""

import json
import sqlite3
import time
from datetime import date

import trading
from domain import D, Issue, Movement, candles, local_day
from series import INTERVAL, VISIBLE, combine, interval_bars, slot_start

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles(
 uid INTEGER PRIMARY KEY, ticker TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
 initial TEXT NOT NULL, price TEXT NOT NULL, created INTEGER NOT NULL,
 offset INTEGER NOT NULL DEFAULT 180, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS links(
 uid INTEGER NOT NULL, role TEXT NOT NULL, chat INTEGER UNIQUE NOT NULL,
 title TEXT NOT NULL, pin INTEGER, marker TEXT, last_url TEXT,
 PRIMARY KEY(uid, role));
CREATE TABLE IF NOT EXISTS drafts(
 uid INTEGER PRIMARY KEY, token TEXT NOT NULL, data TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS moves(
 id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, ts INTEGER NOT NULL,
 before TEXT NOT NULL, after TEXT NOT NULL, reason TEXT NOT NULL, public INTEGER NOT NULL,
 channel INTEGER, pin_chat INTEGER, pin_id INTEGER, state TEXT NOT NULL, url TEXT, photo TEXT,
 nonce TEXT UNIQUE NOT NULL, ticker TEXT NOT NULL, offset INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS timeline ON moves(uid,id);
CREATE INDEX IF NOT EXISTS recent ON moves(uid,ts);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value INTEGER);
CREATE TABLE IF NOT EXISTS high_history(uid INTEGER, seq INTEGER, day TEXT, opening TEXT, closing TEXT, PRIMARY KEY(uid,seq));
CREATE TABLE IF NOT EXISTS decks(uid INTEGER,sign INTEGER,scope TEXT,remaining TEXT,last INTEGER,PRIMARY KEY(uid,sign,scope));
"""


class Store:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.q = self.conn.execute
        self.q("PRAGMA journal_mode=WAL")
        self.q("PRAGMA synchronous=FULL")
        self.q("PRAGMA max_page_count=32768")
        self.q("PRAGMA journal_size_limit=8388608")
        self.conn.executescript(SCHEMA + trading.SCHEMA)
        with self.conn:
            for table, field, spec in [
                ("moves", "photo_unique", "TEXT"),
                ("moves", "art", "INTEGER"),
                ("moves", "drop_style", "INTEGER NOT NULL DEFAULT 3"),
                ("moves", "second_id", "INTEGER"),
                ("moves", "style", "TEXT NOT NULL DEFAULT 'classic'"),
                ("profiles", "style", "TEXT NOT NULL DEFAULT 'classic'"),
                ("profiles", "automatic", "INTEGER NOT NULL DEFAULT 0"),
                ("profiles", "currency", "TEXT NOT NULL DEFAULT 'PXP'"),
                ("moves", "currency", "TEXT NOT NULL DEFAULT 'PXP'"),
                ("links", "direct", "INTEGER NOT NULL DEFAULT 0"),
                ("links", "read_pin", "INTEGER NOT NULL DEFAULT 0"),
            ]:
                if field not in {r[1] for r in self.q(f"PRAGMA table_info({table})")}:
                    self.q(f"ALTER TABLE {table} ADD COLUMN {field} {spec}")
            self.q("UPDATE moves SET state='unknown' WHERE state='sending'")
            self.q("DELETE FROM drafts WHERE ts<?", (int(time.time()) - 86400,))

    def one(self, sql, *params):
        r = self.q(sql, params).fetchone()
        return dict(r) if r else None

    def profile(self, u):
        return self.one("SELECT * FROM profiles WHERE uid=?", u)

    def create(self, u, ticker, initial, name, now, *, currency="PXP", style="classic"):
        try:
            with self.conn:
                self.q(
                    "INSERT INTO profiles(uid,ticker,name,initial,price,created,currency,style) VALUES(?,?,?,?,?,?,?,?)",
                    (u, ticker, name, str(initial), str(initial), now, currency, style),
                )
                self.clear(u)
        except sqlite3.IntegrityError:
            raise Issue("Тикер уже занят. Выбери другой.")

    def change(self, u, key, v):
        assert key in ("ticker", "name", "offset", "style", "currency")
        if key == "style" and v not in ("candles", "line", "classic", "album"):
            raise Issue("Неизвестный вид графика.")
        try:
            with self.conn:
                self.q(
                    f"UPDATE profiles SET {key}=?, revision=revision+1 WHERE uid=?",
                    (v, u),
                )
                self.clear(u)
        except sqlite3.IntegrityError:
            raise Issue("Тикер уже занят.")

    def link(self, u, role):
        return self.one("SELECT * FROM links WHERE uid=? AND role=?", u, role)

    def bind(self, u, role, record):
        try:
            with self.conn:
                current = self.link(u, "channel")
                if role == "channel" and (
                    not record or not current or current["chat"] != record["id"]
                ):
                    self.q("UPDATE profiles SET automatic=0 WHERE uid=?", (u,))
                if not record or (
                    role == "channel" and current and current["chat"] != record["id"]
                ):
                    self.q("DELETE FROM links WHERE uid=? AND role='pin'", (u,))
                self.q("DELETE FROM links WHERE uid=? AND role=?", (u, role))
                if record:
                    self.q(
                        "INSERT INTO links(uid,role,chat,title,pin,marker) VALUES(?,?,?,?,?,?)",
                        (
                            u,
                            role,
                            record["id"],
                            record["title"],
                            record.get("pin"),
                            record.get("marker"),
                        ),
                    )
                self.q("UPDATE profiles SET revision=revision+1 WHERE uid=?", (u,))
                self.clear(u)
        except sqlite3.IntegrityError:
            raise Issue(
                "Канал уже подключён к другому токену или используется для другой цели."
            )

    def draft(self, u, token=None):
        d = self.one("SELECT * FROM drafts WHERE uid=?", u)
        if not d or time.time() - d["ts"] > 3600 or (token and d["token"] != token):
            return None
        return dict(json.loads(d["data"]), token=d["token"])

    def save(self, u, token, data):
        with self.conn:
            self.q(
                "INSERT OR REPLACE INTO drafts VALUES(?,?,?,?)",
                (u, token, json.dumps(data, ensure_ascii=False), int(time.time())),
            )

    def clear(self, u):
        self.q("DELETE FROM drafts WHERE uid=?", (u,))

    def art(self, u, sign, scope, commit=False):
        """Shuffle a complete bag per direction. A preview only peeks at its next item."""
        import secrets

        with self.conn:
            row = self.one(
                "SELECT * FROM decks WHERE uid=? AND sign=? AND scope=?", u, sign, scope
            )
            bag = row["remaining"] if row else ""
            if not bag:
                options = list(
                    {"themes": "578", "drop": "123", "demo-drop": "123"}.get(
                        scope, "0123456789abcd"
                    )
                )
                secrets.SystemRandom().shuffle(options)
                if row and int(options[0], 16) == row["last"]:
                    options[0], options[1] = options[1], options[0]
                bag = "".join(options)
            variant = int(bag[0], 16)
            self.q(
                "INSERT OR REPLACE INTO decks VALUES(?,?,?,?,?)",
                (u, sign, scope, bag[1:] if commit else bag, variant),
            )
            return variant

    def latest(self, u):
        return self.one("SELECT * FROM moves WHERE uid=? ORDER BY id DESC LIMIT 1", u)

    def confirm(self, u, nonce, public, now, update_id=None):
        with self.conn:
            self.q("BEGIN IMMEDIATE")
            p = self.profile(u)
            d = self.draft(u, nonce)
            if (
                not d
                or d["type"] != "price"
                or d["rev"] != p["revision"]
                or d["before"] != p["price"]
            ):
                raise Issue("Этот черновик устарел. Введи изменение ещё раз.")
            if p["style"] in ("album", "candles") and slot_start(
                now, p["offset"], p["created"]
            ) != slot_start(d["time"], p["offset"], p["created"]):
                raise Issue("Началась новая свеча. Создай свежий предпросмотр.")
            if local_day(now, p["offset"]) != local_day(d["time"], p["offset"]):
                raise Issue("Начался новый день. Создай свежий предпросмотр.")
            channel = self.link(u, "channel") or {}
            pin = self.link(u, "pin") or {}
            last = self.latest(u)
            if (
                last
                and last["state"] in ("unknown", "pending", "sending", "failed")
                and last["channel"] == channel.get("chat")
            ):
                raise Issue("Предыдущий пост не подтверждён. Сначала проверь /retry.")
            self.q(
                "UPDATE profiles SET price=?,revision=revision+1 WHERE uid=?",
                (d["after"], u),
            )
            self.q(
                """INSERT INTO moves(uid,ts,before,after,reason,public,channel,pin_chat,pin_id,state,photo,nonce,ticker,offset)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    u,
                    now,
                    p["price"],
                    d["after"],
                    d["reason"],
                    int(public),
                    channel.get("chat"),
                    pin.get("chat"),
                    pin.get("pin"),
                    "pending" if channel else "private",
                    d.get("photo"),
                    nonce,
                    p["ticker"],
                    p["offset"],
                ),
            )
            self.q(
                "UPDATE moves SET photo_unique=?,art=?,style=?,currency=?,drop_style=? WHERE nonce=?",
                (
                    d.get("photo_unique"),
                    d.get("art"),
                    p["style"],
                    p["currency"],
                    d.get("drop_style", 3),
                    nonce,
                ),
            )
            if "drop_style" in d:
                self.q(
                    "UPDATE decks SET remaining=substr(remaining,2),last=? WHERE uid=? AND sign=-1 AND scope='drop' AND substr(remaining,1,1)=?",
                    (d["drop_style"], u, str(d["drop_style"])),
                )
            if "art" in d:
                sign = 1 if D(d["after"]) > D(d["before"]) else -1
                self.q(
                    "UPDATE decks SET remaining=substr(remaining,2),last=? WHERE uid=? AND sign=? AND scope='post' AND substr(remaining,1,1)=?",
                    (d["art"], u, sign, format(d["art"], "x")),
                )
            if update_id is not None:
                self.q(
                    "INSERT OR REPLACE INTO meta VALUES('update',?)", (update_id + 1,)
                )
            self.clear(u)
        return self.latest(u)

    def set_auto(self, u, on):
        with self.conn:
            self.q(
                "UPDATE profiles SET automatic=?, revision=revision+1 WHERE uid=?",
                (int(on), u),
            )
            self.clear(u)

    def rollback_latest(self, e):
        u = e["uid"]
        with self.conn:
            self.q("BEGIN IMMEDIATE")
            if (
                self.latest(u)["nonce"] != e["nonce"]
                or self.profile(u)["price"] != e["after"]
            ):
                raise Issue("Цена уже изменилась. Удаление отменено.")
            trading.undo(self, e)
            self.q("DELETE FROM moves WHERE uid=? AND nonce=?", (u, e["nonce"]))
            self.q(
                "UPDATE profiles SET price=?,revision=revision+1 WHERE uid=?",
                (e["before"], u),
            )
            self.clear(u)

    def mark(self, event, state, url=None, photo=None, second_id=None):
        with self.conn:
            if url and state in ("pin", "done"):
                self.q("BEGIN IMMEDIATE")
                fresh = self.one(
                    "SELECT * FROM moves WHERE id=? AND nonce=?",
                    event["id"],
                    event["nonce"],
                )
                if fresh and not fresh["url"]:
                    trading.settle(self, fresh)
            self.q(
                "UPDATE moves SET state=?,url=coalesce(?,url),photo=coalesce(?,photo),photo_unique=coalesce(?,photo_unique),second_id=coalesce(?,second_id) WHERE id=? AND nonce=?",
                (
                    state,
                    url,
                    (photo or {}).get("file_id"),
                    (photo or {}).get("file_unique_id"),
                    second_id,
                    event["id"],
                    event["nonce"],
                ),
            )

    def time_bars(self, p, now, extra=None, *, through=None, drop_style=3):
        """Up to 18 consecutive slots, including the open one, as of this card."""
        u, offset = p["uid"], p["offset"]
        first = slot_start(now, offset, p["created"]) - (VISIBLE - 1) * INTERVAL
        start = max(first, slot_start(p["created"], offset, p["created"]))
        price = D(p["initial"])
        history = []
        if first < p["created"]:
            # The legacy import stores calendar dates, without a time of day.
            expected = price
            for day, a, b in self.q(
                "SELECT day,opening,closing FROM high_history WHERE uid=? ORDER BY seq DESC",
                (u,),
            ):
                if D(b) != expected:
                    break
                stamp = (
                    date.fromisoformat(day) - date(1970, 1, 1)
                ).days * 86400 - offset * 60
                if stamp >= p["created"]:
                    break
                start = min(start, max(first, slot_start(stamp, offset, p["created"])))
                if stamp < first:
                    break
                expected = D(a)
                history.append((stamp, expected, D(b), 1))
            price = expected
        prev = self.one(
            "SELECT after FROM moves WHERE uid=? AND ts<? AND (? IS NULL OR id<=?) ORDER BY ts DESC,id DESC LIMIT 1",
            u,
            start,
            through,
            through,
        )
        if prev:
            price = D(prev["after"])

        def events():
            yield from reversed(history)
            for ts, a, b, style in self.q(
                "SELECT ts,before,after,drop_style FROM moves WHERE uid=? AND ts BETWEEN ? AND ? AND (? IS NULL OR id<=?) ORDER BY ts,id",
                (u, start, now, through, through),
            ):
                yield ts, D(a), D(b), style
            if extra is not None:
                yield now, D(p["price"]), D(extra), drop_style

        return interval_bars(start, now, offset, price, events())

    def graph_bars(self, p, now, style, extra=None, *, through=None, drop_style=3):
        if style == "classic":
            return self.bars(p, now, extra)
        if style == "line":
            return self.movement_bars(p, extra, through=through, drop_style=drop_style)
        return self.time_bars(p, now, extra, through=through, drop_style=drop_style)

    def movement_bars(self, p, extra=None, *, through=None, drop_style=3):
        """One body per actual change, with imported steps only at the start."""
        u = p["uid"]
        rows = []
        if extra is not None:
            rows.append(Movement(D(p["price"]), D(extra), drop_style))
        for r in self.q(
            "SELECT before,after,drop_style FROM moves WHERE uid=? AND (? IS NULL OR id<=?) ORDER BY id DESC LIMIT ?",
            (u, through, through, 18 - len(rows)),
        ):
            rows.append(Movement(D(r[0]), D(r[1]), r[2]))
        if len(rows) < 18:
            expected = rows[-1][0] if rows else D(p["initial"])
            for r in self.q(
                "SELECT opening,closing FROM high_history WHERE uid=? ORDER BY seq DESC LIMIT ?",
                (u, 18 - len(rows)),
            ):
                if D(r[1]) != expected:
                    break
                expected = D(r[0])
                rows.append(Movement(expected, D(r[1])))
        return list(reversed(rows)) or [(D(p["price"]),) * 4]

    def bars(self, p, now, extra=None):
        u = p["uid"]
        cutoff = now - 31 * 86400
        prev = self.one(
            "SELECT after FROM moves WHERE uid=? AND ts<? ORDER BY id DESC LIMIT 1",
            u,
            cutoff,
        )
        initial = prev["after"] if prev else p["initial"]
        records = [
            (r[0], D(r[1]))
            for r in self.q(
                "SELECT ts,after FROM moves WHERE uid=? AND ts>=? AND ts<=? ORDER BY id",
                (u, cutoff, now),
            )
        ]
        if extra is not None:
            records.append((now, D(extra)))
        bars = candles(initial, p["created"], records, now, p["offset"])
        history = self.q(
            "SELECT * FROM high_history WHERE uid=? ORDER BY seq", (u,)
        ).fetchall()
        return combine(history, bars, now, p["offset"])

    def offset(self):
        r = self.one("SELECT value FROM meta WHERE key='update'")
        return r["value"] if r else 0

    def advance(self, offset):
        with self.conn:
            self.q("INSERT OR REPLACE INTO meta VALUES('update',?)", (offset,))
