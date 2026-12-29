"""Isolated linear VMT/PXP positions. One public price feed, one position per account."""

import os
import hashlib
import hmac
import json
import re
import sqlite3
from decimal import ROUND_DOWN, ROUND_HALF_UP

import results
from domain import D, Issue, fmt, units

BASE = "https://t.me/" + os.environ["BOT_USERNAME"] + "?start="
STEP = D("0.00000001")
LEV_PRESETS = (1, 2, 3, 5, 10, 20, 25, 50, 100, 200, 350, 500)
HIGH_BALANCE = 1000


def leverage_cap(p):
    return 500 if D(p["cash"]) + D(p["margin"]) >= HIGH_BALANCE else 50


def locked_message(lev):
    return f"Плечо ×{lev} доступно при балансе от 1 000 PXP. До этого можно выбрать плечо до ×50."


def leverage_rows(p, selected, action):
    cap = leverage_cap(p)
    buttons = []
    for level in LEV_PRESETS:
        if level > cap:
            buttons.append((f"🔒 ×{level}", f"locked:{level}"))
        else:
            buttons.append(
                (("✓ " if level == selected else "") + f"×{level}", action(level))
            )
    return [buttons[i : i + 4] for i in range(0, len(buttons), 4)]


def share(cash, percent):
    return max(STEP, (D(cash) * percent / 100).quantize(STEP, rounding=ROUND_DOWN))


def allocation(p, size, percent, lev):
    cash = D(p["cash"])
    if not percent:
        fraction = size * 100 / cash
        portion = (
            fmt(fraction.quantize(D(".01"), ROUND_HALF_UP)) + "% баланса"
            if D(".01") <= fraction <= D("99.99")
            else "своя сумма"
        )
    else:
        portion = f"{percent}% баланса"
    return [
        f"В сделку · {money(size)} PXP ({portion})",
        f"Останется свободно · {money(cash - size)} PXP",
        f"Плечо ×{lev} · объём {money(size * lev)} PXP",
    ]


def repayment(p, pnl):
    return min(D(p["debt"]), max(D(0), pnl))


def breakdown(p, pnl):
    paid = repayment(p, pnl)
    if not paid:
        return ""
    return f"\nВ погашение {money(paid)} PXP · тебе {money(pnl - paid)} PXP. Остаток долга {money(D(p['debt']) - paid)}."


SIZES = (10, 25, 50, 100)
SIDE = {1: "Лонг", -1: "Шорт"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS game_secret (id INTEGER PRIMARY KEY CHECK(id=1), k BLOB NOT NULL);
INSERT OR IGNORE INTO game_secret VALUES(1,randomblob(32));
CREATE TABLE IF NOT EXISTS players(
 player TEXT PRIMARY KEY, alias TEXT, folded TEXT UNIQUE,
 rev INTEGER NOT NULL DEFAULT 0, cash TEXT NOT NULL DEFAULT '100',
 side INTEGER NOT NULL DEFAULT 0 CHECK(side IN (-1,0,1)), margin TEXT NOT NULL DEFAULT '0',
 entry TEXT NOT NULL DEFAULT '0', lev INTEGER NOT NULL DEFAULT 1,
 debt TEXT NOT NULL DEFAULT '0', owner INTEGER);
CREATE INDEX IF NOT EXISTS positions ON players(owner,side);
CREATE TABLE IF NOT EXISTS trades(
 id INTEGER PRIMARY KEY, player TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL,
 price TEXT NOT NULL, pnl TEXT NOT NULL, snapshot TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS trade_source ON trades(source,id);
CREATE INDEX IF NOT EXISTS trade_history ON trades(player,id);
CREATE TABLE IF NOT EXISTS pin_ranking (
 chat INTEGER, msg INTEGER, current TEXT, pending TEXT, PRIMARY KEY(chat,msg));
"""
GUIDE = (
    "VMT / PXP · как открыть сделку\n\n"
    "1. Лонг приносит прибыль при росте VMT, шорт — при падении. Курс задаёт автор VMT. Учитываются только новые цены в канале, без теней свечей.\n\n"
    "2. Проценты показывают, какую часть баланса ты берёшь в сделку. При балансе 100 PXP кнопка 25% выделит 25 PXP, а 75 останутся свободными. Выделенная сумма называется маржой. Плечо ×5 увеличивает объём сделки до 125 PXP. Остальные 75 PXP не участвуют.\n\n"
    "3. Пример лонга на 25 PXP с плечом ×5 и входом по 100. При цене 110 заработаешь 12,50 PXP, при 90 потеряешь 12,50. При цене 80 потеряешь все 25 PXP. Для шорта направления обратные, ликвидация по 120.\n\n"
    "4. Чем выше плечо, тем ближе ликвидация. При ×2 опасно движение на 50% против тебя, при ×10 хватит 10%. Начни с маленькой суммы и ×1, чтобы разобраться.\n\n"
    "5. Держи позицию сколько хочешь. Проверь /trade и закрой, чтобы зафиксировать результат. При потере 100% маржи бот закроет сделку сам. После ликвидации потерянная маржа сразу возвращается в долг. При обычном закрытии в минус возврата нет.\n\n"
    "6. Две ликвидации по 100 дают 200 долга. Если закроешь сделку с прибылью 250, долг погасится и баланс вырастет на 50. Процентов по долгу нет.\n\n"
    "7. Пока на балансе меньше 1 000 PXP, доступно плечо до ×50. От 1 000 PXP доступно до ×500. На ×50 достаточно 2% движения против позиции, на ×500 всего 0,2%.\n\n"
    "Каждая опубликованная цена учитывается сразу, даже когда несколько записей попали в одну свечу. Декоративные свечи не влияют на сделки.\n\n"
    "Это симулятор без комиссий, пополнений и вывода. PXP — виртуальные монеты. В топе счета без долга выше стартовых 100 PXP. Видны псевдоним и баланс. Бот получает Telegram ID."
)


def enabled(event, owner):
    return bool(
        owner
        and event
        and event["uid"] == owner
        and event["ticker"] == "VMT"
        and event["channel"]
    )


def key(event):
    # Don't expose the private nonce used for owner actions. Row ids can be reused after undo.
    return hashlib.sha256(("vmt:" + event["nonce"]).encode()).hexdigest()[:20]


def legacy_buttons():
    return {
        "inline_keyboard": [
            [
                {
                    "text": "Лонг / Шорт",
                    "url": BASE + "trade",
                },
                {"text": "🏆 Топ-5", "url": BASE + "top"},
            ]
        ]
    }


def pin_buttons(event=None):
    dest = "play_" + key(event) if event else "trade"
    return {
        "inline_keyboard": [
            [
                {"text": "Long / Short", "url": BASE + dest},
                {"text": "Свой токен", "url": BASE + "create"},
            ]
        ]
    }


def linked_caption(event, owner, text):
    if not enabled(event, owner):
        return text, []
    entities = []
    text += "\n\n"
    for label, payload in [
        ("Long / Short", "play_" + key(event)),
        ("Свой токен", "create"),
    ]:
        if entities:
            text += "   ·   "
        entities.append(
            {
                "type": "text_link",
                "url": BASE + payload,
                "offset": units(text),
                "length": units(label),
            }
        )
        text += label
    return text, entities


def current(db, owner):
    e = db.latest(owner)
    if not enabled(e, owner) or not e["url"] or e["state"] not in ("done", "pin"):
        return None
    p = db.profile(owner)
    ch = db.link(owner, "channel")
    if (
        p
        and p["ticker"] == "VMT"
        and p["price"] == e["after"]
        and ch
        and ch["chat"] == e["channel"]
    ):
        return e
    return None


def identity(db, u):
    secret = db.q("SELECT k FROM game_secret WHERE id=1").fetchone()[0]
    return hmac.digest(secret, str(u).encode(), "sha256").hex()


def name(row):
    return row["alias"] or ("Игрок " + row["player"][:6].upper())


def register(db, u):
    pid = identity(db, u)
    db.q("INSERT OR IGNORE INTO players(player) VALUES(?)", (pid,))
    return db.one("SELECT * FROM players WHERE player=?", pid)


def rename(db, u, alias):
    if alias is not None and not re.fullmatch(
        r"[a-zA-Zа-яА-ЯёЁ][a-zA-Zа-яА-ЯёЁ0-9_]{1,15}", alias
    ):
        raise Issue(
            "Напиши /nick и имя из 2–16 букв, цифр или знаков _. Начни с буквы. Вернуть анонимность — /anon."
        )
    try:
        with db.conn:
            pid = register(db, u)["player"]
            db.q(
                "UPDATE players SET alias=?, folded=? WHERE player=?",
                (alias, alias.casefold() if alias else None, pid),
            )
            if db.one(
                "SELECT 1 FROM players WHERE player=? AND owner IS NOT NULL", pid
            ):
                mark_ranking(db)
    except sqlite3.IntegrityError:
        raise Issue("Такое имя уже занято. Выбери другое через /nick.")


def money(x):
    return fmt(D(x).quantize(STEP, rounding=ROUND_HALF_UP))


def signed(x):
    return ("+" if x > 0 else "−" if x < 0 else "") + money(abs(x))


def percentage(x):
    return signed(x.quantize(D(".01"), rounding=ROUND_HALF_UP)) + "%"


def liquidation(entry, side, lev):
    return D(entry) * (lev - side) / lev


def mark(p, price):
    """Use exact price differences at the bankruptcy boundary, before display rounding."""
    entry, price, margin = D(p["entry"]), D(price), D(p["margin"])
    move = (price - entry) * p["side"] * p["lev"]
    if move <= -entry:
        return -margin, D(-100), True
    pnl = (margin * move / entry).quantize(STEP, rounding=ROUND_DOWN)
    return pnl, move * 100 / entry, False


def version(p, e):
    return hashlib.sha256(f"{p['player']}:{p['rev']}:{key(e)}".encode()).hexdigest()[
        :16
    ]


def mark_ranking(db):
    db.q("INSERT OR REPLACE INTO meta VALUES('refresh_top',1)")


def journal(db, p, e, kind, pnl, **changes):
    # A before-image per operation makes a deleted post reversible, including loans and manual trades.
    state = {
        field: p[field]
        for field in ("cash", "entry", "margin", "side", "lev", "debt", "owner")
    }
    db.q(
        "INSERT INTO trades(player,source,kind,price,pnl,snapshot) VALUES(?,?,?,?,?,?)",
        (p["player"], e["nonce"], kind, e["after"], str(pnl), json.dumps(state)),
    )
    store(db, p["player"], dict(state, **changes))
    if kind != "open" and p["player"] != identity(db, e["uid"]):
        mark_ranking(db)


def store(db, pid, state):
    db.q(
        """UPDATE players SET cash=?,entry=?,margin=?,side=?,lev=?,debt=?,owner=?,rev=rev+1
         WHERE player=?""",
        (
            str(state["cash"]),
            str(state["entry"]),
            str(state["margin"]),
            state["side"],
            state["lev"],
            str(state["debt"]),
            state["owner"],
            pid,
        ),
    )


def settle(db, e):
    if e["ticker"] != "VMT" or not e["channel"]:
        return
    for row in db.q(
        "SELECT * FROM players WHERE owner=? AND side!=0", (e["uid"],)
    ).fetchall():
        p = dict(row)
        if mark(p, e["after"])[2]:
            loss = D(p["margin"])
            journal(
                db,
                p,
                e,
                "liquidated",
                -loss,
                side=0,
                margin=0,
                entry=0,
                lev=1,
                cash=D(p["cash"]) + loss,
                debt=D(p["debt"]) + loss,
            )


def undo(db, e):
    rows = db.q(
        "SELECT * FROM trades WHERE source=? ORDER BY id DESC", (e["nonce"],)
    ).fetchall()
    for r in rows:
        store(db, r["player"], json.loads(r["snapshot"]))
    db.q("DELETE FROM trades WHERE source=?", (e["nonce"],))
    if rows:
        mark_ranking(db)


def validate(p, side, size, lev):
    if p["side"]:
        raise Issue("Уже есть открытая позиция. Сначала закрой её в /trade.")
    if leverage_cap(p) < lev <= 500:
        raise Issue(locked_message(lev))
    if (
        side not in SIDE
        or not 1 <= lev <= leverage_cap(p)
        or not STEP <= size <= D(p["cash"])
    ):
        raise Issue(
            f"Доступно {money(p['cash'])} PXP. Выбери целое плечо от ×1 до ×{leverage_cap(p)}."
        )


def transact(db, u, owner, token, action, side=0, size=0, lev=1):
    with db.conn:
        db.q("BEGIN IMMEDIATE")
        p = register(db, u)
        e = current(db, owner)
        if not e or token != version(p, e):
            raise Issue("Курс или позиция изменились. Проверь /trade перед сделкой.")
        if action == "open":
            validate(p, side, size, lev)
            journal(
                db,
                p,
                e,
                "open",
                0,
                cash=D(p["cash"]) - size,
                side=side,
                margin=size,
                entry=e["after"],
                lev=lev,
                owner=owner,
            )
            return f"{SIDE[side]} ×{lev} открыт по {fmt(e['after'])}."
        if action == "close" and p["side"]:
            pnl, _, liquidated = mark(p, e["after"])
            if liquidated:
                raise Issue("Цена достигла порога ликвидации. Обнови /trade.")
            paid = repayment(p, pnl)
            journal(
                db,
                p,
                e,
                "close",
                pnl,
                cash=D(p["cash"]) + D(p["margin"]) + pnl - paid,
                debt=D(p["debt"]) - paid,
                entry=0,
                margin=0,
                side=0,
                lev=1,
            )
            return (
                f"Позиция закрыта по {fmt(e['after'])}. Итог {signed(pnl)} PXP."
                + breakdown(p, pnl)
            )
        raise Issue("Действие устарело. Открой /trade.")


def ranking(db, owner):
    players = db.q(
        "SELECT player,alias,cash,margin,debt FROM players WHERE owner=? AND player<>?",
        (owner, identity(db, owner)),
    )
    board = [
        (D(r["cash"]) + D(r["margin"]), name(r)) for r in players if not D(r["debt"])
    ]
    return sorted((r for r in board if r[0] > 100), key=lambda r: (-r[0], r[1]))[:5]


def ranking_text(db, owner):
    winners = ranking(db, owner)
    lines = ["🏆 Топ-5 · VMT"]
    lines.extend(
        f"{i}. {alias}  ·  {money(total)} PXP  ({signed(total - 100)})"
        for i, (total, alias) in enumerate(winners, 1)
    )
    if not winners:
        lines.append("Пока никто не зафиксировал прибыль.")
    return "\n".join(lines)


def top(bot, u):
    lines = [
        ranking_text(bot.db, bot.admin),
        "\nВ топе счета без долга выше 100 PXP. Только закрытые сделки.",
        "Имя в топе · /nick Имя или /anon",
    ]
    return bot.say(
        u, "\n".join(lines), [[("Торговать", "game:play"), ("Обновить", "game:top")]]
    )


def history(bot, u):
    rows = bot.db.q(
        """SELECT * FROM trades WHERE player=? ORDER BY id DESC LIMIT 10""",
        (identity(bot.db, u),),
    ).fetchall()
    lines = ["Последние операции · VMT"]
    for row in rows:
        snap = json.loads(row["snapshot"])
        text = {"open": "Вход", "close": "Закрытие", "liquidated": "Ликвидация"}[
            row["kind"]
        ]
        if row["kind"] in ("close", "liquidated"):
            text += f" · {SIDE[snap['side']]} ×{snap['lev']}"
        text += " · " + fmt(row["price"])
        if row["kind"] != "open":
            text += " · " + signed(D(row["pnl"])) + " PXP"
        if row["kind"] == "liquidated":
            text += f" · в долг +{money(-D(row['pnl']))}"
        if row["kind"] == "close" and repayment(snap, D(row["pnl"])):
            text += " · погашено " + money(repayment(snap, D(row["pnl"])))
        lines.append(text)
    if not rows:
        lines.append("Сделок пока нет.")
    return bot.say(u, "\n".join(lines), [[("Моя позиция", "game:play")]])


def panel(bot, u, requested="", notice=""):
    db = bot.db
    e = current(db, bot.admin)
    lines = [notice + "\n"] if notice else []
    buttons = []
    if requested and (not e or key(e) != requested):
        lines.append("Это старый пост. Ниже последний доступный курс.")
    if e:
        lines.append("VMT / PXP · " + fmt(e["after"]))
    else:
        lines.append("Торговля приостановлена до подтверждения курса в канале.")
    if u == bot.admin:
        lines.append("Тестовый счёт · вне топа")
    with db.conn:
        p = register(db, u)
    token = version(p, e) if e else ""
    lines.append(f"Доступно {money(p['cash'])} PXP")
    if D(p["debt"]):
        lines.append(f"Долг {money(p['debt'])} PXP · прибыль сначала погашает долг.")
    if p["side"]:
        lines.append(f"\n{SIDE[p['side']]} ×{p['lev']} · вход {fmt(p['entry'])}")
        lines.append(
            f"В сделке {money(p['margin'])} PXP · объём {money(D(p['margin']) * p['lev'])} PXP"
        )
        lines.append(
            "Ликвидация · " + money(liquidation(p["entry"], p["side"], p["lev"]))
        )
        if e:
            pnl, roi, _ = mark(p, e["after"])
            lines.append(f"Результат {signed(pnl)} PXP ({percentage(roi)})")
            lines.append(
                "Баланс при закрытии · "
                + money(D(p["cash"]) + D(p["margin"]) + pnl - repayment(p, pnl))
                + " PXP"
                + breakdown(p, pnl)
            )
            buttons.append([("Закрыть позицию", "game:exit:" + token)])
    else:
        last = db.one(
            "SELECT kind,pnl,price FROM trades WHERE player=? AND kind IN ('close','liquidated') ORDER BY id DESC LIMIT 1",
            p["player"],
        )
        if last:
            lines.append(
                ("Ликвидация" if last["kind"] == "liquidated" else "Закрытие")
                + f" по {fmt(last['price'])} · {signed(D(last['pnl']))} PXP"
            )
            if last["kind"] == "liquidated":
                lines.append(
                    "Сумма сделки вернулась в долг. Можешь открыть новую сделку."
                )
        if e and D(p["cash"]) > 0:
            lines.append("\nВыбери направление сделки.")
            buttons.append(
                [("Лонг · рост", "game:long"), ("Шорт · падение", "game:short")]
            )
    if p["side"]:
        buttons.append([("Обновить", "game:play"), ("Сделки", "game:history")])
    else:
        buttons.append([("Как торговать", "game:rules"), ("Сделки", "game:history")])
    if u == bot.admin:
        buttons.append([("Тест сделок", "lab:menu")])
    if db.profile(u):
        buttons.append([("Мой токен", "home")])
    return bot.say(u, "\n".join(lines), buttons)


def ticket(bot, u, side, size=None, lev=1, token=None):
    e = current(bot.db, bot.admin)
    if not e:
        return panel(bot, u)
    with bot.db.conn:
        p = register(bot.db, u)
    stamp = version(p, e)
    if token and stamp != token:
        raise Issue("Курс или счёт изменился. Открой /trade заново.")
    if not size:
        size = share(p["cash"], 25)
    validate(p, side, size, lev)
    entry = D(e["after"])
    selected = next((v for v in reversed(SIZES) if share(p["cash"], v) == size), None)
    threshold = liquidation(entry, side, lev)
    lines = [
        f"{SIDE[side]} VMT ×{lev} · вход {fmt(entry)}",
        f"Баланс · {money(p['cash'])} PXP",
        *allocation(p, size, selected, lev),
        "",
        f"Ликвидация по {money(threshold)} ({percentage(-side * D(100) / lev)})",
        f"При ликвидации {money(size)} PXP вернутся в долг.",
    ]

    def action(kind, amount, mult):
        value = f"game:{kind}:{stamp}:{side}:{amount}:{mult}"
        if len(value) > 64:
            raise Issue("Укажи меньшую сумму через /long или /short.")
        return value

    sizes = []
    for percent in SIZES:
        amount = share(p["cash"], percent)
        sizes.append(
            (
                ("✓ " if percent == selected else "") + str(percent) + "%",
                action("set", money(amount).replace(",", "."), lev),
            )
        )
    amount = money(size).replace(",", ".")
    leverage = leverage_rows(p, lev, lambda m: action("set", amount, m))
    return bot.say(
        u,
        "\n".join(lines),
        [
            sizes,
            *leverage,
            [
                (
                    f"Открыть · {SIDE[side]} ×{lev} · {money(size)} PXP",
                    action("open", amount, lev),
                )
            ],
            [("Назад", "game:play"), ("Как торговать", "game:rules")],
        ],
    )


def command(bot, u, cmd, val):
    if cmd == "/start" and re.fullmatch("play(_[0-9a-f]{20})?|top|trade|guide", val):
        cmd, _, val = ("/" + val).partition("_")
    if cmd in ("/play", "/balance", "/trade"):
        panel(bot, u, val)
    elif cmd == "/top":
        top(bot, u)
    elif cmd == "/trades":
        history(bot, u)
    elif cmd == "/guide":
        bot.say(u, GUIDE, [[("Открыть терминал", "game:play")]])
    elif cmd in ("/long", "/short"):
        m = re.fullmatch(r"([0-9]{1,20}(?:[.,][0-9]{1,8})?)(?:\s+([0-9]{1,3}))?", val)
        if val and (not m or not D(m[1].replace(",", "."))):
            raise Issue(
                "Например, /long 20 5 берёт в сделку 20 PXP с плечом ×5. Перед входом будет подтверждение."
            )
        ticket(
            bot,
            u,
            1 if cmd == "/long" else -1,
            D(m[1].replace(",", ".")) if m else None,
            int(m[2] or 1) if m else 1,
        )
    elif cmd == "/close":
        e = current(bot.db, bot.admin)
        if not e:
            panel(bot, u)
        else:
            with bot.db.conn:
                p = register(bot.db, u)
            click(bot, u, "game:exit:" + version(p, e))
    elif cmd in ("/nick", "/anon"):
        if u == bot.admin:
            raise Issue("Автор VMT вне рейтинга. Открыть топ — /top.")
        rename(bot.db, u, val if cmd == "/nick" else None)
        panel(
            bot,
            u,
            notice="Имя обновлено." if cmd == "/nick" else "Включён анонимный режим.",
        )
    else:
        return False
    return True


def click(bot, u, data):
    if data in (
        "game:play",
        "game:top",
        "game:rules",
        "game:history",
        "game:short",
        "game:long",
    ):
        command(
            bot,
            u,
            {"game:rules": "/guide", "game:history": "/trades"}.get(
                data, "/" + data[5:]
            ),
            "",
        )
        return
    m = re.fullmatch(
        r"game:(set|open):([0-9a-f]+):(-?1):([0-9]{1,22}(?:\.[0-9]{1,8})?):([0-9]{1,3})",
        data,
    )
    if m:
        side, size, lev = int(m[3]), D(m[4]), int(m[5])
        if m[1] == "set":
            return ticket(bot, u, side, size, lev, m[2])
        result = transact(bot.db, u, bot.admin, m[2], "open", side, size, lev)
        return panel(bot, u, notice=result)
    m = re.fullmatch("game:(exit|close):([0-9a-f]+)", data)
    if not m:
        raise Issue("Открой терминал заново — /trade.")
    if m[1] == "exit":
        e = current(bot.db, bot.admin)
        p = bot.db.one("SELECT * FROM players WHERE player=?", identity(bot.db, u))
        if not p or not p["side"] or not e or m[2] != version(p, e):
            raise Issue("Нет такой позиции или курс изменился. Открой /trade.")
        pnl, roi, _ = mark(p, e["after"])
        return bot.say(
            u,
            f"Закрыть {SIDE[p['side']].lower()} ×{p['lev']} по {fmt(e['after'])}?\nИтог {signed(pnl)} PXP ({percentage(roi)})"
            + breakdown(p, pnl),
            [[("Закрыть", "game:close:" + m[2]), ("Оставить", "game:play")]],
        )
    notice = transact(bot.db, u, bot.admin, m[2], m[1])
    try:
        return panel(bot, u, notice=notice)
    finally:
        results.won(bot, u, bot.db, demo=False)

