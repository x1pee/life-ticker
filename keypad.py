"""Stateless price keyboard. Each amount button is tied to one profile revision."""

import re

from domain import D, Issue, fmt


def directions():
    return [[("− Снизить", "step:-"), ("+ Поднять", "step:+")]]


def handle(bot, u, data, message_id, update_id):
    profile = bot.db.profile(u)
    if not profile:
        return bot.home(u)
    rev = str(profile["revision"])
    if data in ("step:-", "step:+"):
        sign = data[-1]
        rows = []
        for unit in ("", "%"):
            rows.append(
                [
                    (sign + str(v) + unit, f"move:{rev}:{sign}{v}{unit}")
                    for v in (1, 2, 5, 10)
                ]
            )
        rows.append(
            [
                ("Другое число", f"pad:{rev}:{sign}:n:"),
                ("Другой %", f"pad:{rev}:{sign}:p:"),
            ]
        )
        rows.append(
            [
                ("Сменить знак", "flip:" + ("+" if sign == "-" else "-")),
                ("Меню", "home"),
            ]
        )
        action = "Снижение" if sign == "-" else "Рост"
        mode = (
            "Нажатие на сумму сразу опубликует пост."
            if profile["automatic"]
            else "Перед записью покажу результат."
        )
        return bot.say(
            u,
            f"{action} · {fmt(profile['price'])} {profile['currency']}\nРазброс ±20%. {mode}",
            rows,
        )
    if data in ("flip:-", "flip:+"):
        return handle(bot, u, "step:" + data[-1], message_id, update_id)
    if data.split(":")[1] != rev:
        return bot.say(u, "Цена уже изменилась. Выбери новый шаг.", directions())
    if data.startswith("move:"):
        value = data.split(":")[-1]
        if not re.fullmatch(r"[+-][0-9]{1,9}(?:\.[0-9]{1,8})?%?", value):
            raise Issue("Выбери сумму заново.")
        if (bot.db.draft(u) or {}).get("type") not in (None, "price"):
            raise Issue("Сначала закончи предыдущий ввод или нажми /cancel.")
        return bot.input(u, {"text": value}, update_id)
    m = re.fullmatch(r"pad:\d+:([+-]):([np]):((?:[0-9]{1,9}(?:\.[0-9]{0,8})?)?)", data)
    if not m:
        raise Issue("Открой клавиши заново через /start.")
    sign, unit, number = m.groups()
    suffix = "%" if unit == "p" else ""

    def pad(n):
        return f"pad:{rev}:{sign}:{unit}:{n}"

    rows = [[(c, pad(number + c)) for c in r] for r in ("123", "456", "789")]
    rows.append(
        [
            (",", pad(number if "." in number else (number or "0") + ".")),
            ("0", pad(number + "0")),
            ("⌫", pad(number[:-1])),
        ]
    )
    if number and D(number) > 0:
        value = sign + number.rstrip(".") + suffix
        label = "Опубликовать" if profile["automatic"] else "Предпросмотр"
        rows.append([(label + " " + value.replace(".", ","), f"move:{rev}:{value}")])
    rows.append([("Назад", f"flip:{sign}"), ("Очистить", pad(""))])
    return bot.say(
        u,
        "Изменение · "
        + sign
        + (number or "0").replace(".", ",")
        + suffix
        + "\nРазброс ±20%",
        rows,
    )
