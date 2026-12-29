"""Display-only starter rhythm. Historical dates and prices stay in high_history."""

from datetime import date
from decimal import Decimal as D
from math import pi, sin

from domain import local_day

HOURS = 40
INTERVAL = HOURS * 3600
VISIBLE = 18


def slot_start(ts, offset, created):
    """Fixed boundaries, anchored at local midnight on the token's first day."""
    anchor = (created + 60 * offset) // 86400 * 86400 - 60 * offset
    return anchor + (ts - anchor) // INTERVAL * INTERVAL


class TimedBar(tuple):
    """A fixed time slot. It can never expand into extra candles on a crash."""

    def __new__(cls, values, start, end, offset, drop_style=1, *, recorded=False):
        bar = super().__new__(cls, values)
        bar.start = local_day(start, offset)
        bar.end = local_day(end, offset)
        bar.drop_style = drop_style
        bar.recorded = recorded
        return bar


def interval_bars(start, now, offset, opening, events):
    """Aggregate before/after prices in order. Never let a gap alter real OHLC."""
    by_slot = {}
    for ts, before, after, style in events:
        if not start <= ts <= now:
            continue
        index = (ts - start) // INTERVAL
        o, h, l, _, look = by_slot.get(index, (before, before, before, before, 1))
        by_slot[index] = (
            o,
            max(h, before, after),
            min(l, before, after),
            after,
            style if after <= before * D(".85") else look,
        )
    bars = []
    price = opening
    total = (now - start) // INTERVAL + 1
    prev = price
    for i in range(total):
        left = start + i * INTERVAL
        end = min(left + INTERVAL - 1, now)
        if i in by_slot:
            o, h, l, price, style = by_slot[i]
            bars.append(
                TimedBar((o, h, l, price), left, end, offset, style, recorded=True)
            )
            prev = price
        else:
            # Empty slots use a stable, date-based rhythm. End at the recorded
            # price before an actual event, or at the current quote on /chart.
            if i + 1 >= total - 1 or i + 1 in by_slot:
                close = price
            else:
                t = (left + offset * 60) / INTERVAL
                wave = (
                    0.036 * sin(0.83 * t)
                    + 0.018 * sin(1.71 * t)
                    + 0.012 * sin(0.31 * t)
                )
                close = price * D(str(1 + wave))
            wick = (
                price * D(str(0.006 + 0.007 * abs(sin(left / INTERVAL))))
                if i + 1 < total
                else D(0)
            )
            bars.append(
                TimedBar(
                    (
                        prev,
                        max(prev, close) + wick,
                        min(prev, close) - wick * D(".78"),
                        close,
                    ),
                    left,
                    end,
                    offset,
                )
            )
            prev = close
    return bars


def bridge(price, length, phase):
    """Visual candles always return to the last recorded price."""
    prev = price
    for i in range(1, length + 1):
        frac = i / length
        move = sin(pi * frac) * (
            0.047 * sin(5.5 * frac + phase) + 0.013 * sin(i * 2.7 + phase)
        )
        close = price if i == length else price * D(str(1 + move))
        wick = price * D(str(0.004 + 0.008 * abs(sin(i + phase))))
        yield (
            prev,
            max(prev, close) + wick,
            min(prev, close) - wick * D("0.78"),
            close,
        )
        prev = close


def combine(high, bars, now, offset):
    real = [b for b in bars if b is not None]
    if not high or not real or len(real) == 30:
        return bars
    days = {}
    last = None
    for e in high:
        day = date.fromisoformat(e["day"])
        a, b = D(e["opening"]), D(e["closing"])
        if last is not None and last != a:
            return bars
        days.setdefault(day, [a]).append(b)
        last = b
    if not days or last != real[0][0] or max(days) >= local_day(now, offset):
        return bars
    history = []
    previous = None
    for i, (day, values) in enumerate(days.items()):
        if previous is not None:
            gap = (day - previous).days - 1
            if gap < 0:
                return bars
            history.extend(bridge(values[0], min(7, gap), i * 1.35))
        wick = values[0] * D(str(0.006 + 0.006 * abs(sin(i + 1))))
        history.append(
            (values[0], max(values) + wick, min(values) - wick * D(".72"), values[-1])
        )
        previous = day
    # Close the starter curve before the two-day candle containing the first
    # real entry. A decorative price must not replace its opening value.
    history.extend(bridge(real[0][0], max(0, 28 - len(history)), 2.8))
    history.append((real[0][0],) * 4)
    return (history + real)[-30:]


def two_day_bars(daily, limit=5):
    """Pair from the latest day backwards. Never invent a missing first day."""
    if limit not in (5, 15):
        raise ValueError("Expected five or fifteen two-day candles")
    days = daily[-2 * limit :]
    paired = []
    for stop in range(len(days), 0, -2):
        group = [b for b in days[max(0, stop - 2) : stop] if b is not None]
        if group:
            paired.append(
                (
                    group[0][0],
                    max(b[1] for b in group),
                    min(b[2] for b in group),
                    group[-1][3],
                )
            )
    return paired[::-1]
