"""Independent of Telegram, disk and rendering."""

import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, getcontext
from decimal import Decimal as D

getcontext().prec = 48
MIN = D("0.00000001")
MAX = D("999999999.99999999")
NUMBER = r"(?:[0-9]{1,9}(?:[.,][0-9]{1,8})?|[.,][0-9]{1,8})"
INPUT = re.compile(r"([+=-]?)\s*(" + NUMBER + r")([ \t]*%)?(?:\s+(.+))?", re.DOTALL)


class Movement(tuple):
    """Keep OHLC compatible with plain tuples and carry an optional display choice."""

    def __new__(cls, opening, closing, drop_style=3):
        bar = super().__new__(
            cls, (opening, max(opening, closing), min(opening, closing), closing)
        )
        bar.drop_style = drop_style
        return bar


class Issue(Exception):
    """Expected user-facing error, safe for a personal chat."""


def parse(raw):
    s = raw.strip()
    if s.startswith("−"):
        s = "-" + s[1:]
    if s.startswith("/"):
        cmd, _, value = s.partition(" ")
        prefix = {"/up": "+", "/down": "-", "/set": "="}.get(cmd)
        if not prefix or value.strip().startswith(("+", "-", "−", "=")):
            raise Issue("Например, /up 5% или /down 2.")
        s = prefix + value.strip()
    m = INPUT.fullmatch(s)
    if not m:
        raise Issue("Напиши число, например 5, −2 или 5% сдал экзамен.")
    sign, number, percent, reason = m.groups()
    n = D(number.replace(",", "."))
    if n <= 0 or (percent and sign == "="):
        raise Issue(
            "Нужна ненулевая величина. Точная цена задаётся без %, например =130."
        )
    reason = (reason or "").strip()
    if len(reason) > 400:
        raise Issue("Сократи причину до 400 символов.")
    return (sign or "+") + ("%" if percent else ""), n, reason


def fmt(value):
    t = f"{D(value):.8f}".rstrip("0").rstrip(".")
    a, _, b = t.partition(".")
    return a + "," + b.ljust(2, "0")


def pct(a, b):
    v = (D(b) - D(a)) * 100 / D(a)
    if not v:
        return "0,00%"
    r = abs(v).quantize(D("0.01"), ROUND_HALF_UP)
    if not r:
        return "<+0,01%" if v > 0 else ">−0,01%"
    return ("+" if v > 0 else "−") + fmt(r) + "%"


def line_for(ticker, a, b):
    return "$" + ticker + f" · {fmt(b)} · {pct(a, b)}"


def quote(before, kind, n):
    """Uniform random grid on the requested step, rounded once at price precision."""
    a, n = D(before), D(n)
    if kind == "=":
        after = n
    else:
        factor = a / 100 if "%" in kind else D(1)
        if kind.startswith("-") and n * factor >= a:
            raise Issue("Снижение должно оставлять цену выше нуля.")
        if kind.startswith("+") and a + n * factor > MAX:
            raise Issue("Слишком высокая цена.")
        candidates = []
        for precision in range(max(2, 2 - n.adjusted()), 12):
            step = D(1).scaleb(-precision)
            lo = int((n * D(".8") / step).to_integral_value(rounding=ROUND_CEILING))
            hi = int((n * D("1.2") / step).to_integral_value(rounding=ROUND_FLOOR))
            for _ in range(40):
                draw = D(lo + secrets.randbelow(hi - lo + 1)) * step
                if draw == draw.to_integral_value():
                    continue
                quantum = D(1).scaleb(-max(2, min(8, 2 - (n * factor).adjusted())))
                delta = (draw * factor).quantize(quantum, ROUND_HALF_UP)
                p = a - delta if kind.startswith("-") else a + delta
                if MIN <= p <= MAX and n * D(".8") <= delta / factor <= n * D("1.2"):
                    candidates.append(p)
                    if delta / factor != int(delta / factor):
                        return p
            if candidates:
                return candidates[0]
        raise Issue("Слишком маленькое изменение для этой цены. Увеличь шаг.")
    if not MIN <= after <= MAX or after == a:
        raise Issue("Введи иную положительную цену до миллиарда.")
    return after


def local_day(ts, offset):
    return datetime.fromtimestamp(ts, timezone(timedelta(minutes=offset))).date()


def candles(initial, created, events, now, offset):
    """One day per slot. Each event is a (UTC seconds, new price) pair, ordered."""
    end = local_day(now, offset)
    start = end - timedelta(days=29)
    birth = local_day(created, offset)
    days = {}
    last = D(initial)
    for ts, price in events:
        if ts > now:
            break
        day = local_day(ts, offset)
        if day < start:
            last = D(price)
        else:
            days.setdefault(day, []).append(D(price))
    result = []
    for i in range(30):
        d = start + timedelta(days=i)
        if d < birth:
            result.append(None)
            continue
        prices = [last] + days.get(d, [])
        result.append((last, max(prices), min(prices), prices[-1]))
        last = prices[-1]
    return result


def units(text):
    return len(text.encode("utf-16-le")) // 2


def replace_line(text, entities, old, new, url):
    """Replace only the exact standalone line. Reject ambiguous overlapping entities."""
    matches = list(re.finditer("^" + re.escape(old) + "$", text, re.MULTILINE))
    if len(matches) != 1:
        raise Issue("В закрепе нужна одна отдельная строка {coin}. Проверь привязку.")
    match = matches[0]
    start = units(text[: match.start()])
    end = start + units(old)
    diff = units(new) - units(old)
    result = []
    for item in entities:
        e = dict(item)
        pos = e["offset"]
        stop = pos + e["length"]
        if pos >= end:
            e["offset"] += diff
        elif stop <= start:
            pass
        elif pos == start and stop == end and e["type"] == "text_link":
            continue
        elif (
            pos <= start
            and stop >= end
            and e["type"]
            in (
                "bold",
                "italic",
                "underline",
                "strikethrough",
                "spoiler",
                "blockquote",
                "expandable_blockquote",
            )
        ):
            e["length"] += diff
        else:
            raise Issue(
                "Убери форматирование внутри строки {coin}. Остальные строки можно оформить."
            )
        result.append(e)
    result.append(
        {"type": "text_link", "offset": start, "length": units(new), "url": url}
    )
    updated = text[: match.start()] + new + text[match.end() :]
    if units(updated) > 4096:
        raise Issue("Сократи текст закрепа, чтобы в нём поместилась цена.")
    return updated, sorted(result, key=lambda e: (e["offset"], -e["length"]))
