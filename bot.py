"""Telegram conversation. The private sender ID is the only owner identity."""

import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import keypad
import practice
import results
import trading
from api import TelegramError
from card import render
from channels import (
    binding,
    delete_latest,
    deliver,
    inspect,
    link_for,
    owned_post,
    pin_content,
    post_caption,
    restore_card,
    send_pair,
    set_reason,
)
from domain import D, Issue, Movement, candles, fmt, line_for, parse, pct, quote

HELP = (
    "5 или +5 — рост на 5 единиц\n−5% — снижение на 5%\n"
    "5% сдал экзамен — рост с причиной\n=130 — точная цена\n\n"
    "У шагов есть разброс ±20%. При автопубликации текст останется в личной истории, пока ты не добавишь его к посту."
)
INTRO = (
    "Создай свой токен жизни.\n\nНапиши тикер и стартовую цену, например AM 100. "
    "Тикер можно изменить. Начальная цена без разброса.\n\nПока канал не подключён, график видишь только ты.\n/demo — посмотреть пример.\n/trade — торговля VMT без своего токена."
)
MENU = [[("График", "chart"), ("История", "history")], [("Настройки", "settings")]]
STYLES = {
    "candles": "Свечи",
    "line": "Линия",
    "classic": "Классика",
    "album": "Свечи + линия",
}


def keys(rows):
    return {
        "inline_keyboard": [
            [{"text": txt, "callback_data": value} for txt, value in row]
            for row in rows
        ]
    }


def ticker_of(s):
    v = s.removeprefix("$").upper()
    if not re.fullmatch("[A-Z][A-Z0-9]{0,9}", v):
        raise Issue("Тикер — от 1 до 10 латинских букв и цифр. Начни с буквы.")
    return v


def currency_of(s):
    if not re.fullmatch("[a-zA-Z]{2,6}", s):
        raise Issue("Код валюты — от 2 до 6 латинских букв, например LUN.")
    return s.upper()


def offset_name(v):
    return f"UTC{v // 60:+d}"


class Bot:
    def __init__(self, db, api, bot_id, admin):
        self.db, self.api, self.bot_id, self.admin = db, api, bot_id, admin
        self.edit_target = None
        self.lab = None

    def say(self, u, text, rows=None, markup=None):
        opts = {}
        if rows:
            opts["reply_markup"] = keys(rows)
        if markup:
            opts["reply_markup"] = markup
        if self.edit_target:
            try:
                return self.api(
                    "editMessageText",
                    chat_id=u,
                    message_id=self.edit_target,
                    text=text,
                    link_preview_options={"is_disabled": True},
                    **opts,
                )
            except TelegramError as exc:
                if exc.unchanged:
                    return
                if exc.code != 400:
                    raise
        return self.api(
            "sendMessage",
            chat_id=u,
            text=text,
            link_preview_options={"is_disabled": True},
            **opts,
        )

    def home(self, u):
        p = self.db.profile(u)
        if not p:
            return self.say(
                u, INTRO, [[("Свой токен", "create"), ("Long / Short", "game:play")]]
            )
        last = self.db.latest(u)
        summary = " · " + pct(D(last["before"]), D(last["after"])) if last else ""
        channel = self.db.link(u, "channel")
        status = "Канал · " + channel["title"] if channel else "Личный график"
        if channel and p["automatic"]:
            status += "\nСразу публикую график. Причина — по кнопке."
        return self.say(
            u,
            "$"
            + p["ticker"]
            + " · "
            + fmt(p["price"])
            + " "
            + p["currency"]
            + summary
            + "\n"
            + status
            + "\n\nВыбери шаг или напиши 5%, −2 или 5 с причиной.",
            keypad.directions()
            + MENU
            + ([[("Тест сделок", "lab:menu")]] if u == self.admin else []),
        )

    def settings(self, u):
        p = self.db.profile(u)
        ch = self.db.link(u, "channel")
        pin = self.db.link(u, "pin")
        rows = [
            [("Название", "rename"), ("Тикер", "ticker"), ("Время", "zone")],
            [("Канал монеты", "channel"), ("Группа", "group"), ("Закреп", "pin")],
            [("Валюта · " + p["currency"], "currency")],
            [
                (("✓ " if p["style"] == style else "") + title, "style_" + style)
                for style, title in STYLES.items()
                if style != "album"
            ],
            [
                (
                    ("✓ " if p["style"] == "album" else "") + STYLES["album"],
                    "style_album",
                )
            ],
        ]
        if u == self.admin and p["ticker"] == "VMT":
            rows[0] = [("Название", "rename"), ("Время", "zone")]
            del rows[2]
        if ch:
            rows.append(
                [
                    (
                        "Автопубликация · " + ("вкл" if p["automatic"] else "выкл"),
                        "autooff" if p["automatic"] else "autoon",
                    )
                ]
            )
            rows.append(
                [("Отключить канал", "offchannel")]
                + ([("Отключить закреп", "offpin")] if pin else [])
            )
        rows.append([("Готово", "home")])
        self.say(
            u,
            p["name"]
            + " · $"
            + p["ticker"]
            + " · "
            + offset_name(p["offset"])
            + "\nКанал монеты · "
            + (ch["title"] if ch else "не подключён")
            + (
                "\nПост №" + str(pin["pin"]) + " · "
                if pin and pin["direct"]
                else "\nЗакреп · "
            )
            + (pin["title"] if pin else "не подключён"),
            rows,
        )

    def save(self, u, kind, **data):
        nonce = secrets.token_hex(8)
        self.db.save(u, nonce, dict(type=kind, **data))
        return nonce

    def cancel(self, u):
        with self.db.conn:
            self.db.clear(u)

    def invited(self, member):
        who = member["from"]["id"]
        chat = member["chat"]
        bot = member["new_chat_member"]
        if (
            chat["type"] not in ("channel", "group", "supergroup")
            or bot["user"]["id"] != self.bot_id
            or bot["status"] != "administrator"
            or not self.db.profile(who)
        ):
            return
        active = self.db.draft(who)
        if active and active["type"] != "pick":
            return
        if self.db.one("SELECT uid FROM links WHERE chat=?", chat["id"]):
            return
        if active:
            role = active["role"]
        elif not self.db.link(who, "channel") and (
            bot.get("can_post_messages") or chat["type"] != "channel"
        ):
            role = "channel"
        else:
            return
        try:
            self.pick(who, role, chat["id"])
        except Issue as e:
            self.say(who, str(e))
        except TelegramError:
            return

    def handle(self, update):
        uid = update.get("update_id", 0)
        if uid < self.db.offset():
            return
        if "my_chat_member" in update:
            return self.invited(update["my_chat_member"])
        cb = update.get("callback_query")
        msg = cb.get("message", {}) if cb else update.get("message", {})
        u = (cb or msg).get("from", {}).get("id")
        if (
            not u
            or msg.get("chat", {}).get("type") != "private"
            or msg["chat"].get("id") != u
        ):
            return
        try:
            if cb:
                lock = re.fullmatch(r"locked:(100|200|350|500)", cb.get("data", ""))
                if lock:
                    text = trading.locked_message(int(lock[1]))
                    try:
                        self.api(
                            "answerCallbackQuery",
                            callback_query_id=cb["id"],
                            text=text,
                            show_alert=True,
                        )
                    except TelegramError:
                        self.say(u, text)
                    return
                try:
                    self.api("answerCallbackQuery", callback_query_id=cb["id"])
                except TelegramError:
                    pass
                self.click(u, cb.get("data", ""), msg["message_id"], uid)
            else:
                self.input(u, msg, uid)
        except Issue as e:
            self.say(u, str(e))
        except TelegramError as e:
            if e.code == 403:
                return
            self.say(
                u,
                "Telegram временно недоступен. Проверь /history перед повтором."
                if e.code == 0
                else "Не удалось выполнить действие. Проверь канал и права бота. Вернуться — /start.",
            )

    def demo(
        self,
        u,
        down=False,
        theme=None,
        style="candles",
        *,
        crash=False,
        drop_style=None,
    ):
        if theme is None:
            theme = self.db.art(u, 0, "themes", True)
        scenario = 2 if crash else int(down)
        now = int(time.time())
        closes = [
            98,
            101,
            99,
            97.5,
            92.4,
            94,
            96.8,
            96.2,
            101.5,
            104,
            108.7,
            105.5,
            107.8,
            103.6,
            100.8,
            104.8,
            106.1,
            111.2,
            110.3,
            112.5,
            117.9,
            122.4,
            120.8,
            117.4,
            118.6,
            114.3,
            115.5,
            119,
            120,
            126.28,
        ]
        if crash:
            closes[-1] = 79.25
        elif down:
            closes[-1] = 114.32
        events = []
        opening = D(96)
        for i, v in enumerate(closes):
            stamp = now - (29 - i) * 86400
            closing = D(str(v))
            if i == 29:
                events.append((stamp, closing))
                break
            events.extend(
                [
                    (stamp, max(opening, closing) + D(i % 5 + 1) / 2),
                    (stamp, min(opening, closing) - D(i % 3 + 1) / 2),
                    (stamp, closing),
                ]
            )
            opening = closing
        bars = candles(96, now - 29 * 86400, events, now, 180)
        if crash:
            drop_style = drop_style or self.db.art(u, -1, "demo-drop", True)
            bars[-1] = Movement(D(120), closing, drop_style)
        image = render(
            "VMT",
            D(120),
            closing,
            bars,
            now,
            180,
            style=style,
            theme=theme,
        )
        return self.api(
            "sendPhoto",
            chat_id=u,
            photo=image,
            caption=(
                "Пример · $VMT"
                + (f" · Тема {theme}" if theme else "")
                + (
                    f"\nОбвал {drop_style}/3 · "
                    + {1: "одна свеча", 2: "три ступени", 3: "с отскоком"}[drop_style]
                    if crash and style == "candles"
                    else ""
                )
                + "\nДанные вымышлены. В каналы не отправлено."
            ),
            reply_markup=keys(
                [
                    [
                        ("Рост", f"demo:{theme}:0:{style}"),
                        ("Падение", f"demo:{theme}:1:{style}"),
                        ("Обвал", "demo:0:2:candles"),
                    ],
                    *(
                        [
                            [
                                ("Свеча", "demo:drop:1"),
                                ("Ступени", "demo:drop:2"),
                                ("Отскок", "demo:drop:3"),
                            ]
                        ]
                        if crash and style == "candles"
                        else []
                    ),
                    [
                        (
                            "Свечи" if style == "line" else "Линия",
                            f"demo:{theme}:{scenario}:"
                            + ("candles" if style == "line" else "line")
                            + (f":{drop_style}" if crash else ""),
                        ),
                        (
                            "Другая тема",
                            f"demo:next:{scenario}:{style}"
                            + (f":{drop_style}" if crash else ""),
                        ),
                    ],
                ]
            ),
        )

    def input(self, u, msg, update_id=None):
        p = self.db.profile(u)
        if not msg.get("forward_origin") and msg.get("text", "").strip() == "/result":
            demo = practice.active(self, u)
            if demo and not self.lab:
                return practice.remind(self, u)
            return results.won(
                self, u, self.lab.db if demo else self.db, demo=demo, manual=True
            )
        if practice.active(self, u):
            s = msg.get("text", "").strip()
            if not msg.get("forward_origin") and s in ("/start", "/cancel", "/exit"):
                practice.leave(self)
                return self.home(u)
            if not msg.get("forward_origin") and s in ("/test", "/start test"):
                return practice.handle(self, u, "lab:menu")
            return practice.remind(self, u)
        if "forward_origin" in msg:
            return self.forward(u, msg) if p else self.home(u)
        s = msg.get("text", "").strip()
        cmd, _, val = s.partition(" ")
        val = val.strip()
        if cmd == "/create" or (cmd == "/start" and val == "create"):
            if p:
                return self.say(
                    u,
                    "У тебя уже есть $" + p["ticker"] + ". История и цена сохранятся.",
                    [
                        [("Канал", "channel"), ("Группа", "group")],
                        [("Настройки", "settings")],
                    ],
                )
            self.save(u, "create")
            return self.say(
                u,
                "Придумай свой токен\n\nОтправь тикер, стартовую цену и валюту одной строкой. В конце можно дописать название.\n\nНапример, FOX 250 LUN Лунный лис\n\nПосле создания выберешь канал или группу. /cancel — отмена.",
            )
        if cmd == "/test" or (cmd == "/start" and val == "test"):
            return practice.handle(self, u, "lab:menu")
        if trading.command(self, u, cmd, val):
            return
        if cmd in ("/start", "/demo") and val == "crash":
            return self.demo(u, theme=0, crash=True)
        if cmd in ("/start", "/cancel"):
            self.cancel(u)
            return self.home(u)
        if cmd == "/help":
            return self.say(
                u,
                HELP
                + "\n\n/chart — мой график\n/chart candles — свечи по 40 часов\n/chart 30 — обзор за месяц\n/chart album — обе картинки\n/settings — вид графика для публикаций\n/demo 5, /demo 7, /demo 8 — темы\n/trade — торговля VMT\n/guide — как работают плечо и ликвидация\n/trades — мои сделки\n/result — карточка прибыли\n/top — топ-5\n/nick Имя · /anon — имя в топе\n/history · /cancel",
            )
        if cmd == "/demo":
            num = val.strip("-− ")
            return self.demo(
                u,
                val.startswith(("-", "−")),
                int(num) if num in ("5", "7", "8") else None,
            )
        if not p:
            if not s or not re.match(r"^\$?[a-zA-Z]", s):
                return self.home(u)
            parts = s.split()
            wizard = (self.db.draft(u) or {}).get("type") == "create"
            if wizard and len(parts) < 3:
                raise Issue("Укажи тикер, старт и валюту, например FOX 250 LUN.")
            if len(parts) > 2:
                wizard = True
            ticker = ticker_of(parts[0])
            k, n, reason = parse("=" + (parts[1] if len(parts) >= 2 else "100"))
            if k != "=" or reason:
                raise Issue(INTRO)
            if wizard:
                currency = currency_of(parts[2])
                name = " ".join(parts[3:]) or ticker
                if not name.isprintable() or len(name) > 40 or currency == ticker:
                    raise Issue(
                        "Выбери отдельное обозначение валюты и название до 40 символов."
                    )
                self.db.create(
                    u,
                    ticker,
                    n,
                    name,
                    int(time.time()),
                    currency=currency,
                    style="candles",
                )
                return self.say(
                    u,
                    f"{name} · ${ticker}\nСтарт {fmt(n)} {currency}\n\nКуда отправлять изменения?",
                    [
                        [("В канал", "channel"), ("В группу", "group")],
                        [("Оставить в личке", "home")],
                    ],
                )
            self.db.create(u, ticker, n, ticker, int(time.time()))
            self.say(
                u, "Токен $" + ticker + " создан. Цена " + fmt(n) + ".\n\n" + HELP, MENU
            )
            return
        if cmd == "/high":
            imported = self.db.q(
                "SELECT day,opening,closing FROM high_history WHERE uid=? ORDER BY seq LIMIT 50",
                (u,),
            ).fetchall()
            return self.say(
                u,
                "\n".join(
                    f"{r['day']}   {fmt(r['opening'])} → {fmt(r['closing'])}"
                    for r in imported
                )
                or "У этого токена нет данных из High.",
                MENU,
            )
        if cmd == "/chart" and val == "30":
            return self.nav(u, "month")
        if cmd == "/chart" and val in ("candles", "line", "album"):
            return self.nav(u, "view_" + val)
        if cmd in ("/settings", "/chart", "/history"):
            return self.nav(u, cmd[1:])
        if cmd == "/retry":
            if not self.db.latest(u) and (self.db.link(u, "pin") or {}).get("direct"):
                restore_card(self.api, self.bot_id, self.db, u)
                return self.say(u, "Карточка обновлена.")
            return self.receipt(u, deliver(self.api, self.bot_id, self.db, u))
        if cmd == "/resolve":
            return self.resolve(u)
        if cmd == "/group":
            return self.pick(u, "group", val)
        if cmd in ("/channel", "/pin"):
            return self.pick(u, cmd[1:], val)
        if cmd in ("/name", "/ticker", "/zone", "/currency"):
            if not val:
                return self.nav(
                    u,
                    {
                        "/name": "rename",
                        "/ticker": "ticker",
                        "/zone": "zone",
                        "/currency": "currency",
                    }[cmd],
                )
            return self.configure(u, cmd[1:], val)
        d = self.db.draft(u)
        if "chat_shared" in msg:
            shared = msg["chat_shared"]
            if not d or d["type"] != "pick" or shared["request_id"] != d["request_id"]:
                raise Issue("Выбор канала устарел. Открой /settings.")
            return self.pick(u, d["role"], shared["chat_id"])
        if not s:
            raise Issue("Пришли число или открой /help.")
        if d and not cmd.startswith("/"):
            if d["type"] == "postreason":
                try:
                    parse(s)
                except Issue:
                    return self.write_reason(u, d["event"], s)
                raise Issue("Сейчас жду текст причины. Для новой цены сначала /cancel.")
            if d["type"] == "config":
                return self.configure(u, d["key"], s)
            if d["type"] == "pick" and s.startswith(("@", "https://t.me/", "t.me/")):
                return self.pick(u, d["role"], s)
            if d["type"] == "reason":
                if len(s) > 400:
                    raise Issue("Максимум 400 символов.")
                d["reason"] = "" if s == "-" else s
                d["type"] = "price"
                return self.preview(u, p, d)
        kind, n, reason = parse(s)
        new = quote(p["price"], kind, n)
        if (
            d
            and d["type"] == "price"
            and d["rev"] == p["revision"]
            and d["kind"] == kind
            and D(d["amount"]) == n
        ):
            new = D(d["after"])
        self.preview(
            u,
            p,
            {
                "type": "price",
                "before": p["price"],
                "after": str(new),
                "rev": p["revision"],
                "reason": reason,
                "kind": kind,
                "amount": str(n),
                "time": int(time.time()),
                "update_id": update_id,
            },
        )

    def preview(self, u, p, d):
        a, b = D(d["before"]), D(d["after"])
        if d["rev"] != p["revision"]:
            raise Issue("Настройки изменились. Введи изменение ещё раз.")
        if b <= a * D(".85") and "drop_style" not in d:
            d["drop_style"] = self.db.art(u, -1, "drop")
        if p["style"] == "classic":
            d["art"] = self.db.art(u, 1 if b > a else -1, "post")
        if p["automatic"] and self.db.link(u, "channel") and "update_id" in d:
            nonce = secrets.token_hex(8)
            self.db.save(u, nonce, d)
            self.db.confirm(u, nonce, False, d["time"], d["update_id"])
            return self.receipt(u, deliver(self.api, self.bot_id, self.db, u))
        bars = self.db.graph_bars(
            p, d["time"], p["style"], b, drop_style=d.get("drop_style", 3)
        )
        image = render(
            p["ticker"],
            a,
            b,
            bars,
            d["time"],
            p["offset"],
            variant=d.get("art", 0),
            style=p["style"],
            currency=p["currency"],
        )
        ch = self.db.link(u, "channel")
        nonce = secrets.token_hex(8)

        def btn(name, key):
            return (name, key + ":" + nonce)

        caption = (
            "$" + p["ticker"] + " · " + fmt(a) + " → " + fmt(b) + " · " + pct(a, b)
        )
        if d["reason"]:
            caption += "\n\n" + d["reason"]
        if ch:
            caption += "\n\nКанал · " + ch["title"]
            row = (
                [btn("С причиной", "public"), btn("Без причины", "private")]
                if d["reason"]
                else [btn("Опубликовать", "private")]
            )
        else:
            caption += "\n\nТолько в личной истории"
            row = [btn("Сохранить", "private")]
        rows = [row, [btn("Изменить причину", "reason"), btn("Отмена", "cancel")]]
        if p["style"] == "album":
            other = render(
                p["ticker"],
                a,
                b,
                self.db.movement_bars(p, b),
                d["time"],
                p["offset"],
                style="line",
                currency=p["currency"],
            )
            sent, _ = send_pair(self.api, u, image, other, caption, private=True)
            self.say(
                u, "Опубликовать обе картинки?" if ch else "Сохранить изменение?", rows
            )
        else:
            sent = self.api(
                "sendPhoto",
                chat_id=u,
                photo=image,
                caption=caption,
                reply_markup=keys(rows),
                protect_content=True,
            )
        d["photo"] = sent["photo"][-1]["file_id"]
        d["photo_unique"] = sent["photo"][-1].get("file_unique_id")
        d.pop("token", None)
        self.db.save(u, nonce, d)

    def receipt(self, u, status):
        e = self.db.latest(u)
        if not e or not e["url"] or e["state"] not in ("pin", "done"):
            return self.say(u, status, keypad.directions())
        n = e["nonce"]
        reason = "Изменить причину" if e["public"] else "Добавить причину"
        action = "publishwhy:" if e["reason"] and not e["public"] else "why:"
        rows = keypad.directions() + [[(reason, action + n), ("Удалить", "undo:" + n)]]
        if e["public"]:
            rows.append([("Скрыть причину", "hide:" + n)])
        if e["reason"] and not e["public"]:
            status += "\nТолько у тебя · " + e["reason"]
            rows.append([("Изменить причину", "why:" + n)])
        return self.say(
            u,
            line_for(e["ticker"], D(e["before"]), D(e["after"])) + "\n" + status,
            rows,
        )

    def revise(self, u, action, n):
        e, _ = owned_post(self.api, self.bot_id, self.db, u, n)
        if action == "undo":
            delete_latest(self.api, self.bot_id, self.db, u, n)
            return self.say(
                u, "Пост удалён. Цена вернулась к " + fmt(e["before"]) + ".", MENU
            )
        if action == "why":
            self.save(u, "postreason", event=n)
            return self.say(
                u, "Пришли текст для публикации в канале монеты. /cancel — отмена."
            )
        if action == "publishwhy" and not e["reason"]:
            raise Issue("Сначала напиши причину.")
        self.write_reason(u, n, e["reason"] if action == "publishwhy" else "")

    def write_reason(self, u, n, text):
        if len(text) > 400:
            raise Issue("Сократи причину до 400 символов.")
        set_reason(self.api, self.bot_id, self.db, u, n, text)
        result = "Причина добавлена." if text else "Причина скрыта."
        if self.db.latest(u)["nonce"] == n:
            return self.receipt(u, result + " " + self.db.latest(u)["url"])
        return self.say(u, result)

    def nav(self, u, action):
        p = self.db.profile(u)
        if not p:
            return self.home(u)
        if action in ("autoon", "autooff") and self.db.link(u, "channel"):
            self.db.set_auto(u, action == "autoon")
            return self.home(u)
        if action == "home":
            return self.home(u)
        if action == "settings":
            return self.settings(u)
        if action.startswith("style_") and action[6:] in STYLES:
            if self.db.draft(u):
                raise Issue(
                    "Сначала заверши запись или нажми /cancel. Черновик сохранён."
                )
            if p["style"] != action[6:]:
                self.db.change(u, "style", action[6:])
            return self.nav(u, "chart")
        if action in ("chart", "month", "view_line", "view_candles", "view_album"):
            style = (
                "classic"
                if action == "month"
                else action[5:]
                if action.startswith("view_")
                else p["style"]
            )
            now = int(time.time())
            e = self.db.latest(u)
            a, b = D(e["before"] if e else p["initial"]), D(p["price"])
            if style == "album":
                args = (p["ticker"], a, b, self.db.time_bars(p, now), now, p["offset"])
                return send_pair(
                    self.api,
                    u,
                    render(*args, style="candles", currency=p["currency"]),
                    render(
                        p["ticker"],
                        a,
                        b,
                        self.db.movement_bars(p),
                        now,
                        p["offset"],
                        style="line",
                        currency=p["currency"],
                    ),
                    line_for(p["ticker"], a, b),
                    private=True,
                )
            return self.api(
                "sendPhoto",
                chat_id=u,
                photo=render(
                    p["ticker"],
                    a,
                    b,
                    self.db.graph_bars(p, now, style),
                    now,
                    p["offset"],
                    variant=self.db.art(u, 1 if b >= a else -1, "chart", True)
                    if style == "classic"
                    else 0,
                    limit=15 if action == "month" else 5,
                    style=style,
                    currency=p["currency"],
                ),
                caption="$" + p["ticker"] + " · " + fmt(b) + " · " + pct(a, b),
                reply_markup=keys(
                    [
                        [("Свечи", "view_candles"), ("Линия", "view_line")],
                        [("Настройки", "settings")],
                    ]
                ),
            )
        if action == "history":
            tz = timezone(timedelta(minutes=p["offset"]))
            lines = []
            for r in self.db.q(
                "SELECT * FROM moves WHERE uid=? ORDER BY id DESC LIMIT 10", (u,)
            ):
                d = datetime.fromtimestamp(r["ts"], tz)
                line = (
                    d.strftime("%d.%m %H:%M")
                    + " · "
                    + fmt(r["after"])
                    + "  "
                    + pct(D(r["before"]), D(r["after"]))
                )
                if r["reason"]:
                    line += "\n" + r["reason"][:120]
                if r["state"] in ("pending", "failed", "pin", "sending", "unknown"):
                    line += "\nПроверь доставку · /retry"
                lines.append(line)
            n = self.db.one(
                "SELECT count(*) AS total FROM high_history WHERE uid=?", u
            )["total"]
            if n:
                lines.append(f"High · {n} изменений · /high")
            rows = MENU
            last = self.db.latest(u)
            if last and last["state"] in ("done", "pin"):
                n = last["nonce"]
                rows = [
                    [("Добавить причину", "why:" + n), ("Удалить", "undo:" + n)]
                ] + MENU
            return self.say(
                u,
                "\n\n".join(lines) or "Изменений пока нет. Напиши, например, 5%.",
                rows,
            )
        if action in ("channel", "pin", "group"):
            return self.pick(u, action, "")
        if action in ("rename", "ticker", "zone", "currency"):
            self.save(u, "config", key="name" if action == "rename" else action)
            return self.say(
                u,
                {
                    "rename": "Пришли новое название.",
                    "ticker": "Пришли новый тикер, например LIFE.",
                    "currency": "Код валюты от 2 до 6 латинских букв, например LUN.",
                    "zone": "Смещение от UTC в часах, например +3 для Москвы. Изменится группировка по дням.",
                }[action]
                + "\n/cancel — отмена",
            )
        if action in ("offchannel", "offpin"):
            role = action[3:]
            nonce = self.save(u, "off", role=role)
            return self.say(
                u,
                "Отключить публикации и закреп?"
                if role == "channel"
                else "Отключить обновление закрепа?",
                [[("Отключить", "unlink:" + nonce), ("Отмена", "cancel:" + nonce)]],
            )

    def configure(self, u, key, v):
        if (
            key in ("ticker", "currency")
            and u == self.admin
            and self.db.profile(u)["ticker"] == "VMT"
        ):
            raise Issue("Для торговли VMT / PXP тикер и валюта закреплены.")
        if key == "ticker":
            value = ticker_of(v)
            if value == self.db.profile(u)["currency"]:
                raise Issue("Тикер должен отличаться от валюты.")
        elif key == "currency":
            value = currency_of(v)
            if value == self.db.profile(u)["ticker"]:
                raise Issue("Валюта должна отличаться от тикера.")
        elif key == "zone":
            if not re.fullmatch("[+-]?[0-9]{1,2}", v) or not -12 <= int(v) <= 14:
                raise Issue("Введи целое число от −12 до +14.")
            key, value = "offset", int(v) * 60
        else:
            if not 1 <= len(v) <= 40 or not v.isprintable():
                raise Issue("Название — одна строка до 40 символов.")
            value = v
        self.db.change(u, key, value)
        self.settings(u)

    def click(self, u, data, message_id, update_id=None):
        if data.startswith("win:"):
            return results.change(self, u, data, message_id)
        if practice.active(self, u) and not data.startswith("lab:"):
            return practice.remind(self, u)
        if data == "create":
            return self.input(u, {"text": "/create"}, update_id)
        if data.startswith(("step:", "flip:", "pad:", "move:")):
            if data.startswith(("flip:", "pad:")):
                self.edit_target = message_id
            try:
                return keypad.handle(self, u, data, message_id, update_id)
            finally:
                self.edit_target = None
        if data.startswith("lab:"):
            self.edit_target = message_id
            try:
                return practice.handle(self, u, data)
            finally:
                self.edit_target = None
        if data.startswith("game:"):
            self.edit_target = message_id
            try:
                return trading.click(self, u, data)
            finally:
                self.edit_target = None
        if re.fullmatch("demo:drop:[123]", data):
            return self.demo(u, theme=0, crash=True, drop_style=int(data[-1]))
        demo = re.fullmatch(
            r"demo:([0578]|next):([012]):(line|candles)(?::([123]))?", data
        )
        if demo:
            theme = (
                None
                if demo[1] == "next" or (demo[1] == "0" and demo[2] != "2")
                else int(demo[1])
            )
            return self.demo(
                u,
                demo[2] == "1",
                theme,
                demo[3],
                crash=demo[2] == "2",
                drop_style=int(demo[4]) if demo[4] else None,
            )
        if data in ("demo_up", "demo_down"):
            return self.demo(u, data == "demo_down")
        if not self.db.profile(u):
            return self.home(u)
        action, _, nonce = data.partition(":")
        if not nonce:
            return self.nav(u, action)
        if action in ("why", "undo", "hide", "publishwhy"):
            return self.revise(u, action, nonce)
        d = self.db.draft(u, nonce)
        if not d:
            raise Issue(
                "Эта кнопка устарела. Смотри /history или введи новое изменение."
            )
        if action == "cancel":
            self.cancel(u)
            self.say(u, "Отменено.", MENU)
        elif d["type"] == "price" and action == "reason":
            d["type"] = "reason"
            self.db.save(u, nonce, d)
            return self.say(
                u,
                "Пришли новую причину или «-», чтобы убрать её. Цена сохранится.\n/cancel — отменить запись",
            )
        elif d["type"] == "price" and action in ("public", "private"):
            self.db.confirm(u, nonce, action == "public", int(time.time()))
            result = deliver(self.api, self.bot_id, self.db, u)
            self.receipt(u, result)
        elif d["type"] == "bind" and action == "bind":
            chat = inspect(self.api, self.bot_id, u, d["chat"]["id"], d["role"])
            record = binding(chat, d["role"])
            if record != d["chat"] or (
                d["role"] == "pin" and pin_content(chat)["text"] != d["text"]
            ):
                raise Issue("Канал или закреп изменился. Подключи его заново.")
            self.db.bind(u, d["role"], record)
            self.say(
                u, "Подключено. Режим публикации можно изменить в /settings.", MENU
            )
        elif d["type"] == "off" and action == "unlink":
            self.db.bind(u, d["role"], None)
            self.settings(u)
        elif d["type"] == "resolve" and action == "skip":
            event = self.db.latest(u)
            if (
                not event
                or event["id"] != d["id"]
                or event["state"] not in ("sending", "unknown")
            ):
                raise Issue("Уже обработано.")
            self.db.mark(event, "private")
            self.cancel(u)
            self.say(u, "Запись осталась в истории. Повторно отправлять её не буду.")
        else:
            raise Issue("Кнопка больше неактуальна.")
        try:
            self.api(
                "editMessageReplyMarkup",
                chat_id=u,
                message_id=message_id,
                reply_markup={"inline_keyboard": []},
            )
        except TelegramError:
            pass

    def pick(self, u, role, target):
        ch = self.db.link(u, "channel")
        group = role == "group"
        if group:
            role = "channel"
        if (
            role == "pin"
            and ch
            and self.api("getChat", chat_id=ch["chat"]).get("type") == "group"
        ):
            raise Issue("Для ссылки в закрепе нужна супергруппа или канал.")
        if role == "pin" and not ch:
            raise Issue("Сначала подключи канал монеты — /channel.")
        if not target:
            right = "post_messages" if role == "channel" else "edit_messages"
            if group:
                req = secrets.randbelow(2**30)
                self.save(u, "pick", role=role, request_id=req)
                self.say(
                    u,
                    "Добавь бота администратором своей группы. Сообщения участников не меняют курс. Управление останется в личке.",
                    markup={
                        "inline_keyboard": [
                            [
                                {
                                    "text": "Добавить в группу",
                                    "url": "https://t.me/" + os.environ["BOT_USERNAME"] + "?startgroup=token&admin=manage_chat",
                                }
                            ]
                        ]
                    },
                )
                return self.say(
                    u,
                    "Если бот уже в группе, выбери её ниже.",
                    markup={
                        "keyboard": [
                            [
                                {
                                    "text": "Выбрать группу",
                                    "request_chat": {
                                        "request_id": req,
                                        "chat_is_channel": False,
                                        "chat_is_created": True,
                                    },
                                }
                            ]
                        ],
                        "one_time_keyboard": True,
                        "resize_keyboard": True,
                    },
                )
            self.say(
                u,
                "Добавь бота в канал монеты. Он сможет отправлять карточки после подтверждения."
                if role == "channel"
                else "Добавь бота в личный канал. Он будет менять картинку и ссылку только в выбранном закрепе.",
                markup={
                    "inline_keyboard": [
                        [
                            {
                                "text": "Добавить бота в канал",
                                "url": "https://t.me/" + os.environ["BOT_USERNAME"] + "?startchannel&admin="
                                + right,
                            }
                        ]
                    ]
                },
            )
            request_id = secrets.randbelow(2**30)
            self.save(u, "pick", role=role, request_id=request_id)
            hint = (
                "Если бот уже администратор, выбери канал кнопкой ниже."
                if role == "channel"
                else "Закрепи текст или фото с отдельной строкой {coin} в подписи. Дай боту право редактирования сообщений. "
                "Если закрепов несколько, бот видит самый новый по дате публикации."
            )
            return self.say(
                u,
                hint + "\nМожно прислать @имя или ссылку t.me.\n/cancel — отменить",
                markup={
                    "keyboard": [
                        [
                            {
                                "text": "Выбрать канал",
                                "request_chat": {
                                    "request_id": request_id,
                                    "chat_is_channel": True,
                                    "chat_is_created": True,
                                },
                            }
                        ]
                    ],
                    "one_time_keyboard": True,
                    "resize_keyboard": True,
                },
            )
        if isinstance(target, str):
            link = re.fullmatch(r"(?:https?://)?t\.me/([a-zA-Z0-9_]{4,32})/?", target)
            if link:
                target = "@" + link[1]
        if isinstance(target, str) and not re.fullmatch(r"@[a-zA-Z0-9_]{4,32}", target):
            raise Issue("Пришли @имя канала или выбери его кнопкой.")
        chat = inspect(self.api, self.bot_id, u, target, role)
        if group and chat["type"] == "channel":
            raise Issue("Выбери группу или используй /channel.")
        if role == "channel" and chat["type"] == "group" and self.db.link(u, "pin"):
            raise Issue("Отключи закреп перед переходом в обычную группу.")
        if role == "pin" and chat["id"] == ch["chat"]:
            raise Issue("Для закрепа нужен другой канал.")
        record = binding(chat, role)
        existing = self.db.one("SELECT uid FROM links WHERE chat=?", chat["id"])
        if existing and existing["uid"] != u:
            raise Issue("Канал уже подключён другим владельцем.")
        p = self.db.profile(u)
        text = ""
        if role == "pin":
            pin = pin_content(chat)
            text = pin["text"]
            sample = "📈 $" + p["ticker"] + " · " + fmt(p["price"]) + " · +… (+…%)"
            pos = text.index("{coin}")
            summary = (
                "Закреп · "
                + record["title"]
                + "\n\n"
                + text[max(0, pos - 260) : pos + 266].replace("{coin}", sample)
            )
            summary += "\n\nК закрепу прикреплю актуальную картинку. Строка станет ссылкой на новый пост. Остальной текст сохранится."
        else:
            summary = (
                "Отправлять картинку и цену после каждого подтверждения в «"
                + record["title"]
                + "»?"
            )
            if chat["type"] == "group":
                summary += "\nУ обычной группы нет прямых ссылок на сообщения."
            elif not chat.get("username"):
                summary += "\nСсылки на посты откроются только участникам канала."
            if ch and ch["chat"] != record["id"]:
                summary += "\nПосле замены канала подключи закреп заново."
        token = self.save(u, "bind", role=role, chat=record, text=text)
        self.say(
            u,
            summary,
            [[("Подключить", "bind:" + token), ("Отмена", "cancel:" + token)]],
        )

    def resolve(self, u):
        e = self.db.latest(u)
        if not e or e["state"] not in ("unknown", "sending"):
            raise Issue("Неопределённых отправок нет.")
        n = self.save(u, "resolve", id=e["id"])
        self.say(
            u,
            (
                "Если альбом вышел, перешли обе фотографии вместе из канала."
                if e["style"] == "album"
                else "Если пост вышел, перешли его сюда из канала."
            )
            + " Иначе можно оставить запись в истории без повторной публикации.",
            [[("Не отправлять повторно", "skip:" + n)]],
        )

    def forward(self, u, msg):
        e = self.db.latest(u)
        origin = msg["forward_origin"]
        if e and e["style"] == "album" and e["state"] in ("unknown", "sending"):
            return self.forward_pair(u, e, msg)
        if (
            not e
            or e["state"] not in ("unknown", "sending")
            or origin.get("type") != "channel"
            or origin["chat"]["id"] != e["channel"]
            or not msg.get("photo")
            or msg.get("media_group_id")
            or origin.get("message_id", 0) <= 0
            or msg.get("caption") != post_caption(e, self.admin)
            or (
                (e["photo"] or e["photo_unique"])
                and not any(
                    f.get("file_id") == e["photo"]
                    or (
                        e["photo_unique"]
                        and f.get("file_unique_id") == e["photo_unique"]
                    )
                    for f in msg["photo"]
                )
            )
            or origin["date"] < e["ts"] - 5
        ):
            raise Issue("Это не ожидаемый пост. Проверь /history.")
        chat = inspect(self.api, self.bot_id, u, e["channel"], "channel")
        self.db.mark(
            e,
            "pin" if e["pin_id"] else "done",
            link_for(chat, origin["message_id"]),
            msg["photo"][-1],
        )
        self.cancel(u)
        self.receipt(u, deliver(self.api, self.bot_id, self.db, u))

    def forward_pair(self, u, e, msg):
        source = msg["forward_origin"]
        group = msg.get("media_group_id")
        if not (
            group
            and msg.get("photo")
            and source.get("type") == "channel"
            and source["chat"]["id"] == e["channel"]
            and source["date"] >= e["ts"] - 5
            and source["message_id"] > 0
        ):
            raise Issue("Перешли обе фотографии одним альбомом из канала монеты.")
        data = self.db.draft(u) or {}
        if (
            data.get("type") != "pair"
            or data.get("group") != group
            or data.get("id") != e["id"]
        ):
            data = {
                "type": "pair",
                "group": group,
                "id": e["id"],
                "date": source["date"],
            }
        if abs(data["date"] - source["date"]) > 5:
            raise Issue("Время публикации фотографий не совпадает.")
        if msg.get("caption"):
            if msg["caption"] != post_caption(e, self.admin) or (
                e["photo_unique"]
                and not any(
                    f.get("file_unique_id") == e["photo_unique"] for f in msg["photo"]
                )
            ):
                raise Issue("Подпись или фото не совпадает с последней записью.")
            data["first"] = source["message_id"]
            data["photo"] = msg["photo"][-1]
        else:
            data["second"] = source["message_id"]
        if not data.get("first") or not data.get("second"):
            self.db.save(u, secrets.token_hex(8), data)
            return
        if data["first"] >= data["second"]:
            raise Issue("Не удалось проверить порядок фотографий.")
        chat = inspect(self.api, self.bot_id, u, e["channel"], "channel")
        self.db.mark(
            e,
            "pin" if e["pin_id"] else "done",
            link_for(chat, data["first"]),
            data["photo"],
            data["second"],
        )
        self.cancel(u)
        self.receipt(u, deliver(self.api, self.bot_id, self.db, u))

