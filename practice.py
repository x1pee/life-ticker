"""Owner-only practice. The exchange, history and balances exist in memory only."""

import re
import secrets
import time
from decimal import ROUND_HALF_UP

import results
import trading
from api import TelegramError
from domain import MAX, MIN, D, Issue, fmt, units
from storage import Store
from wide import render

STEPS = (-30, -10, -5, -2, 2, 5, 10, 30)
PRESETS = {"reset": (100, 0), "large": (1500, 0), "debt": (100, 100)}
CHANNEL = -1


class Session:
    def __init__(self, owner, preset="reset"):
        self.owner = owner
        self.db = db = Store(":memory:")
        self.rev = secrets.token_hex(5)
        self.message = None
        self.photo = None
        self.amount, self.lev = 25, 5
        self.notice = ""
        self.mode = "trade"
        db.create(owner, "VMT", 88, "TEST", 0, style="candles")
        db.bind(owner, "channel", {"id": CHANNEL, "title": "Тест"})
        with db.conn:
            p = trading.register(db, owner)
            cash, debt = PRESETS[preset]
            db.q(
                "UPDATE players SET cash=?,debt=? WHERE player=?",
                (str(cash), str(debt), p["player"]),
            )
        for price in (
            "89",
            "88.5",
            "90",
            "94",
            "93",
            "93.4",
            "91",
            "89.5",
            "91.8",
            "92",
            "95",
            "96",
            "95.7",
            "94",
            "96",
            "99",
            "101",
            "100",
        ):
            self.record(D(price))

    def account(self):
        return self.db.one(
            "SELECT * FROM players WHERE player=?",
            trading.identity(self.db, self.owner),
        )

    def record(self, price):
        db, u = self.db, self.owner
        p = db.profile(u)
        if not MIN <= price <= MAX or price == D(p["price"]):
            raise Issue("Достигнут предел тестовой цены. Выбери другой шаг.")
        n = secrets.token_hex(8)
        now = int(time.time())
        draft = {
            "type": "price",
            "before": p["price"],
            "after": str(price),
            "reason": "",
            "rev": p["revision"],
            "time": now,
        }
        if price <= D(p["price"]) * D(".85"):
            draft["drop_style"] = db.art(u, -1, "drop")
        db.save(u, n, draft)
        e = db.confirm(u, n, False, now)
        # Reuse settlement without invoking any Telegram delivery or pin code.
        db.mark(e, "done", "practice/" + n)
        self.photo = None

    def change(self, action):
        p = self.account()
        e = self.db.latest(self.owner)
        price = D(e["after"])
        self.notice = ""
        if action in ("trade", "settings", "scenarios", "confirm", "help"):
            self.mode = action
            return
        if action.startswith("size") and action[4:] in {str(n) for n in trading.SIZES}:
            self.amount = int(action[4:])
            self.mode = "settings"
            return
        if action.startswith("lev") and action[3:] in {
            str(n) for n in trading.LEV_PRESETS
        }:
            if int(action[3:]) > trading.leverage_cap(p):
                raise Issue(trading.locked_message(int(action[3:])))
            self.lev = int(action[3:])
            self.mode = "settings"
            return
        if action in ("long", "short", "close"):
            side = 1 if action == "long" else -1
            if action == "close" and self.mode != "confirm":
                raise Issue("Сначала выбери закрытие позиции.")
            self.notice = trading.transact(
                self.db,
                self.owner,
                self.owner,
                trading.version(p, e),
                "close" if action == "close" else "open",
                side,
                self.size(p),
                self.lev,
            )
        elif action in {str(v) for v in STEPS}:
            price = (price * (100 + int(action)) / 100).quantize(MIN, ROUND_HALF_UP)
            self.record(price)
            if p["side"] and not self.account()["side"]:
                self.notice = (
                    f"Ликвидация · −{fmt(p['margin'])} PXP. Сумма вернулась в долг."
                )
        else:
            raise Issue("Открой тест заново через /test.")
        self.lev = min(self.lev, trading.leverage_cap(self.account()))
        self.mode = "trade"

    def size(self, p):
        return trading.share(p["cash"], self.amount)

    def screen(self):
        e = self.db.latest(self.owner)
        p = self.account()
        lines = ["ТЕСТ · только в личке"]
        rows = []
        if self.notice:
            lines.append(self.notice)
        balance = "Баланс" if self.mode == "settings" and not p["side"] else "Свободно"
        lines.append(f"{balance} {fmt(p['cash'])} PXP · долг {fmt(p['debt'])}")
        if p["side"]:
            pnl, roi, _ = trading.mark(p, e["after"])
            lines.extend(
                [
                    f"{trading.SIDE[p['side']]} ×{p['lev']} · вход {fmt(p['entry'])} · в сделке {fmt(p['margin'])} PXP",
                    f"Результат {trading.signed(pnl)} PXP ({trading.percentage(roi)})",
                    "Ликвидация по "
                    + trading.money(
                        trading.liquidation(p["entry"], p["side"], p["lev"])
                    ),
                ]
            )
        if self.mode == "scenarios":
            lines.append(
                "Новый тест заменит текущую пробную сделку. Цена на старте 100."
            )
            rows = [
                [("С нуля · 100 PXP", "reset")],
                [("Отбить долг · 100 PXP", "debt")],
                [("Баланс 1 500 · до ×500", "large")],
                [("Назад", "trade")],
            ]
        elif self.mode == "help":
            lines.append(
                "\nВыбери долю баланса и плечо. Например, 25% из 100 PXP — это 25 PXP в сделке. На плече ×5 объём составит 125 PXP, а 75 PXP останутся свободными.\n\nЛонг зарабатывает на росте, шорт на падении. Меняй цену кнопками. При ×5 движение на 20% против тебя закроет сделку. Вложенная сумма вернётся в долг. Прибыль сначала погасит его.\n\nДля ×100–×500 нужен баланс от 1 000 PXP. Попробуй сценарий «Баланс 1 500». Тест не меняет канал, рейтинг или основной счёт."
            )
            rows = [[("К тесту", "trade")]]
        elif self.mode == "settings" and not p["side"]:
            lines.extend(trading.allocation(p, self.size(p), self.amount, self.lev))
            risk = fmt((D(100) / self.lev).quantize(D(".01"), ROUND_HALF_UP))
            lines.append(f"До ликвидации ≈ {risk}% против позиции.")
            rows.append(
                [
                    (("✓ " if n == self.amount else "") + str(n) + "%", f"size{n}")
                    for n in trading.SIZES
                ]
            )
            rows.extend(trading.leverage_rows(p, self.lev, lambda n: f"lev{n}"))
            rows.append([("Готово", "trade")])
        elif self.mode == "confirm" and p["side"]:
            lines.append(f"Закрыть по {fmt(e['after'])}?" + trading.breakdown(p, pnl))
            rows.append([("Закрыть", "close"), ("Оставить", "trade")])
        else:
            if p["side"]:
                rows.append([("Закрыть позицию", "confirm")])
            else:
                rows.append([("Лонг", "long"), ("Шорт", "short")])
                rows.append(
                    [(f"Сумма и плечо · {self.amount}% · ×{self.lev}", "settings")]
                )
                lines.append(
                    f"В сделку · {fmt(self.size(p))} PXP ({self.amount}% баланса)"
                )
            lines.append("Измени тестовую цену кнопками. Шаг точный.")
            rows.extend(
                [
                    [(f"{n:+d}%".replace("-", "−"), str(n)) for n in group]
                    for group in [STEPS[:4], STEPS[4:]]
                ]
            )
            rows.extend(
                [
                    [("Сценарии", "scenarios"), ("Как торговать", "help")],
                    [("Выйти из теста", "exit")],
                ]
            )
        return "\n".join(lines), {
            "inline_keyboard": [
                [
                    {
                        "text": t,
                        "callback_data": cmd
                        if cmd.startswith("locked:")
                        else f"lab:{self.rev}:{cmd}",
                    }
                    for t, cmd in row
                ]
                for row in rows
            ]
        }

    def show(self, bot, new=False):
        text, buttons = self.screen()
        assert units(text) <= 1024
        target = {"chat_id": self.owner, "reply_markup": buttons}
        if self.photo is None:
            e = self.db.latest(self.owner)
            png = render(
                "VMT",
                D(e["before"]),
                D(e["after"]),
                self.db.movement_bars(self.db.profile(self.owner)),
                style="candles",
            )
        else:
            png = self.photo
        if new or not self.message:
            sent = bot.api(
                "sendPhoto", **target, photo=png, caption=text, protect_content=True
            )
            self.message = sent["message_id"]
        elif self.photo is None:
            bot.api(
                "editMessageMedia",
                **target,
                message_id=self.message,
                media={"type": "photo", "media": "attach://card", "caption": text},
                _files={"card": ("card.png", "image/png", png)},
            )
        else:
            bot.api(
                "editMessageCaption", **target, message_id=self.message, caption=text
            )
        self.photo = png


def active(bot, u):
    return u == bot.admin and bool(
        bot.lab or bot.db.one("SELECT 1 FROM meta WHERE key='practice_active'")
    )


def remind(bot, u):
    return bot.say(
        u,
        "Идёт тест. В канал ничего не отправлено. Меняй цену кнопками под тестовым графиком. /exit — выйти.",
        [[("К тесту", "lab:menu")]],
    )


def leave(bot):
    if bot.lab:
        bot.lab.db.conn.close()
        bot.lab = None
    with bot.db.conn:
        bot.db.q("DELETE FROM meta WHERE key='practice_active'")


def handle(bot, u, data):
    if u != bot.admin:
        raise Issue("Тест доступен только автору. Обычный терминал — /trade.")
    if data == "lab:menu":
        if not bot.lab:
            bot.lab = Session(u)
            with bot.db.conn:
                bot.db.q("INSERT OR REPLACE INTO meta VALUES('practice_active',1)")
        bot.lab.rev = secrets.token_hex(5)
        bot.lab.mode = "trade"
        return bot.lab.show(bot, new=True)
    s = bot.lab
    match = re.fullmatch(r"lab:([0-9a-f]{10}):([a-z0-9-]+)", data)
    if not s or not match or match[1] != s.rev or s.message != bot.edit_target:
        raise Issue("Эта кнопка устарела. Вернись к последнему тесту через /test.")
    action = match[2]
    if action == "exit":
        leave(bot)
        try:
            bot.api(
                "editMessageCaption",
                chat_id=u,
                message_id=s.message,
                caption="Тест завершён. Курс в канале не менялся.",
                reply_markup={"inline_keyboard": []},
            )
        except TelegramError:
            pass
        bot.edit_target = None
        return bot.home(u)
    if action in PRESETS and s.mode == "scenarios":
        session = Session(u, action)
        session.message = s.message
        s.db.conn.close()
        s = bot.lab = session
    else:
        s.change(action)
    s.rev = secrets.token_hex(5)
    try:
        updated = s.show(bot)
    except TelegramError as exc:
        if exc.code == 403:
            raise
        # Never apply a trade twice when Telegram failed to display its result.
        bot.edit_target = None
        return bot.say(
            u,
            "Проверь результат в тесте. В канале ничего не изменилось.",
            [[("Показать тест", "lab:menu")]],
        )
    if action == "close":
        results.won(bot, u, s.db, demo=True)
    return updated
