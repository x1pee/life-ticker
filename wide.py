"""Wide price cards for Telegram. Input contains prices only."""

from decimal import Decimal as D
from html import escape
from pathlib import Path

import resvg_py

from domain import fmt, pct
from series import HOURS, TimedBar

FONTS = [str(p) for p in (Path(__file__).parent / "assets").glob("*.ttf")]
WIDTH, HEIGHT = 1856, 858
LEFT, RIGHT, TOP, BOTTOM = 70, WIDTH - 277, 197, 645
UP, DOWN, FLAT = "#c0ff32", "#ff687d", "#c5cbd2"


# Demos only. The publishing path always uses palette 0.
PALETTES = {
    # background, positive, negative, past positive/negative, latest positive/negative
    0: ("#060705", UP, DOWN, "#a3d638", "#e05c71", "#d9ff29", "#ff3954"),
    5: ("#101116", "#ffb640", "#ff6962", "#e7ae56", "#db535b", "#fff09a", "#ff5252"),
    7: ("#190f1e", "#ffe367", "#ff8056", "#edc755", "#e77861", "#fff9a4", "#ff544f"),
    8: ("#0b0815", "#efb4ff", "#ff6d9d", "#bf8af9", "#dd587e", "#ffdcff", "#ff427b"),
}


def backdrop(theme):
    if not theme:
        return ""
    if theme == 7:
        stripes = "".join(
            f'<path d="M670 {y}h820" stroke="#1b0b20" stroke-width="{2 + (y - 55) / 53:.1f}"/>'
            for y in range(55, 660, 21)
        )
        return f"""<linearGradient id="sun" x1="0" x2="0" y1="0" y2="1">
        <stop stop-color="#ffab46"/><stop offset=".48" stop-color="#f73938"/><stop offset="1" stop-color="#d60072" stop-opacity="0"/></linearGradient>
        <clipPath id="disc"><circle cx="1065" cy="350" r="310"/></clipPath>
        <g clip-path="url(#disc)" opacity=".55"><circle cx="1065" cy="350" r="310" fill="url(#sun)"/>{stripes}</g>"""
    tint = "#f99628" if theme == 5 else "#b544fa"
    beams = ""
    if theme == 5:
        beams = '<path d="M846 720L1260 0H1390L976 720ZM1040 720L1454 0H1584L1170 720Z" fill="#ffb751" opacity=".06"/>'
    return f"""<radialGradient id="wash" cx=".72" cy=".58" r=".49">
        <stop stop-color="{tint}" stop-opacity="{0.13 if theme == 5 else 0.28}"/><stop offset="1" stop-color="{tint}" stop-opacity="0"/></radialGradient>
        <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#wash)"/>{beams}"""


def label(x, y, text, size, color, weight=500, anchor="start"):
    tracking = (
        0.022 if any(c.isdigit() for c in text) and not text.startswith("$") else -0.035
    )
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="Geist" font-weight="{weight}" letter-spacing="{size * tracking:.1f}" font-size="{size}" fill="{color}">{escape(text)}</text>'


def fit(value, size, width):
    em = sum(0.31 if c in ".," else 0.95 if c in "MW%" else 0.68 for c in value)
    return min(size, int(width / em))


def brand(ticker, accent):
    icon = f'<circle cx="119" cy="106" r="44" fill="{accent}"/>'
    if ticker == "VMT":
        icon += """<g transform="translate(85 74) scale(.62)" fill="#080a07">
        <path d="M3 19H31L44 56L30 76Z M32 19H43L52 44L45 53Z M30 76L72 15L104 8L45 93H34Z M80 53L96 32L110 30L81 69L64 74Z"/>
        </g>"""
    else:
        icon += label(119, 126, ticker[0], 56, "#090a07", 700, "middle")
    return icon + label(
        187, 130, "$" + ticker, fit("$" + ticker, 71, 642), "#fafafa", 700
    )


DROP_STEPS = {1: (), 2: (D(".14"), D(".45")), 3: (D(".50"), D(".38"))}


def display_bars(bars):
    """Split a steep price step for display only. Preserve each close and both extrema."""
    result = []
    for bar in bars[-18:]:
        o, high, low, c = map(D, bar)
        if isinstance(bar, TimedBar):
            result.append((bar, False))
            continue
        if o <= 0 or c > o * D(".85") or high != o or low != c:
            result.append((bar, False))
            continue
        loss = o - c
        start = o
        steps = DROP_STEPS[getattr(bar, "drop_style", 3)]
        for i, fraction in enumerate((*steps, D(1))):
            end = o - loss * fraction if fraction < 1 else c
            upper = min(o, max(start, end) + loss * D(".042"))
            lower = max(
                c, min(start, end) - loss * (D(".080") if i == 0 else D(".035"))
            )
            result.append(((start, upper, lower, end), True))
            start = end
    return result[-18:]


def body(
    x,
    yo,
    yh,
    yl,
    yc,
    last,
    width,
    palette,
    flat=False,
    crash=False,
    split=False,
    recorded=False,
):
    up, down = palette[5:7] if last else palette[3:5]
    color = up if yc < yo else down if yc > yo else FLAT
    w = round(width * 1.06) if last else width
    top, bottom = min(yo, yc), max(yo, yc)
    # Expand only the painted body. Trading, tick labels and closing prices
    # always use the source data. Keep the final close exactly on its level.
    h = bottom - top
    if recorded:
        # Keep recorded highs/lows visible, including a reversal in the active bar.
        h = max(6, h)
        top = yc - h if yc > yo else yc if yc < yo else yc - 3
    elif split:
        if crash and not last and yc > yo:
            color = "#f14858"
        h = max(4, h)
        top = yc - h if yc > yo else yc
    elif flat:
        h = 7
        top = max(TOP, min(BOTTOM - h, (yo + yc - h) / 2))
    elif yo != yc:
        minimum = min(27, width * 0.44) if not last else 30
        h = max(h, minimum + min(h, minimum * 1.5) * 0.39)
        if last:
            top = yc if yc < yo else yc - h
        else:
            top = max(TOP, min(BOTTOM - h, (yo + yc - h) / 2))
    else:
        h = 6
        top = yc - 3
    bottom = top + h
    out = []
    wick = min(5, max(3.5, width * 0.078))
    if (
        not recorded
        and not last
        and not split
        and yh == min(yo, yc)
        and yl == max(yo, yc)
        and yo != yc
    ):
        yh = max(TOP, top - 8 - (int(x) % 12))
        yl = min(BOTTOM, bottom + 7 + (int(x) % 13))
    if yh < top:
        out.append(
            f'<path d="M{x} {yh}V{top}" stroke="{color}" stroke-width="{wick}"/>'
        )
    if yl > bottom:
        out.append(
            f'<path d="M{x} {bottom}V{yl}" stroke="{color}" stroke-width="{wick}"/>'
        )
    if crash and last:
        out.append(
            f'<path d="M{x} {top}V{bottom}" stroke="{color}" stroke-width="{w * 1.3}" opacity=".16" filter="url(#glow)"/>'
        )
    if last:
        out.append(
            f'<rect x="{x - w / 2}" y="{top}" width="{w}" height="{h}" rx="3" fill="{color}" filter="url(#glow)" opacity=".26"/>'
        )
    out.append(
        f'<rect data-body="true" x="{x - w / 2}" y="{top}" width="{w}" height="{h}" rx="2.7" fill="{color}"/>'
    )
    if last and h > 13:
        out.append(
            f'<path d="M{x - w / 2 + 2} {yc}h{w - 4}" stroke="#fff" opacity=".58" stroke-width="3"/>'
        )
    elif last and yo != yc:
        out.append(
            f'<circle cx="{x}" cy="{yc}" r="12" fill="{color}" stroke="#060705" stroke-width="3"/>'
        )
    return "".join(out)


def spark(values, accent, y, highlight):
    step = (RIGHT - LEFT) / (len(values) - 1)
    points = " ".join(f"{LEFT + i * step:.1f},{y(v)}" for i, v in enumerate(values))
    last = y(values[-1])
    return f"""
    <linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop stop-color="{accent}" stop-opacity=".12"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/></linearGradient>
    <polygon points="{points} {RIGHT},{BOTTOM + 26} {LEFT},{BOTTOM + 26}" fill="url(#area)"/>
    <polyline points="{points}" fill="none" stroke="{accent}" stroke-width="9.0" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M{RIGHT - step} {y(values[-2])}L{RIGHT} {last}" stroke="{highlight}" stroke-width="11" stroke-linecap="round"/>
    <circle cx="{RIGHT}" cy="{last}" r="30" fill="{highlight}" fill-opacity=".14"/>
    <circle cx="{RIGHT}" cy="{last}" r="14" fill="{highlight}"/>"""


def signature(accent):
    return f"""<g transform="translate({WIDTH - 318} 81)">
    <path d="M0 47L26 1H43L17 47ZM26 47L52 1H69L43 47Z" fill="{accent}"/>
    {label(81, 43, "PMXP", 54, "#f7f9f2", 700)}
    </g>"""


def scale_levels(low, high, before):
    low, high, before = D(low), D(high), D(before)
    if low == high:
        return [low]
    mid = (low + high) / 2
    if abs(before - mid) <= (high - low) * D(".15"):
        mid = before
    else:
        mid = mid.quantize(D("0.01") if high - low >= D(".05") else D("0.00000001"))
    return sorted({low, mid, high}, reverse=True)


def scale(low, high, before, after, accent, y, crash=False):
    # A price that falls between ticks is identified by the end marker and
    # footer. Avoid another floating label where it could cover a scale tick.
    rows = []
    for level in scale_levels(low, high, before):
        pos = y(level)
        active = level == after
        color = accent if active else "#e1e4dc"
        value = fmt(level)
        if not active and high - low >= D(".05") and level >= D(".01"):
            value = fmt(D(level).quantize(D(".01")))
        size = fit(value, 49 if active else 44, 195)
        line = (
            f'stroke="{accent}" stroke-opacity=".54" stroke-width="2.6" stroke-dasharray="9 10"'
            if active
            else 'stroke="#e1e4dc" stroke-opacity=".17" stroke-width="2"'
        )
        rows.append(
            f'<path data-level="{value}" d="M{LEFT} {pos}H{RIGHT + 8}" {line}/>'
        )
        tag = active and crash
        if tag:
            color = "#ffffff"
            size = fit(value, 49, 184)
            rows.append(
                f'<rect x="{RIGHT + 12}" y="{pos - 36}" width="226" height="72" rx="8" fill="#e52b43"/>'
            )
        rows.append(
            label(
                WIDTH - 70 if tag else WIDTH - 58,
                pos + size * 0.35,
                value,
                size,
                color,
                700 if active else 500,
                "end",
            )
        )
    return "".join(rows)


def quote_row(
    price, amount, percent, accent, crash=False, currency="PXP", baseline=777
):
    # Geist advances in em, with tracking. Reserve explicit gutters for the unit and deltas.
    advances = dict(
        zip(
            "0123456789−+,%()<>PX",
            (
                0.693,
                0.449,
                0.653,
                0.650,
                0.656,
                0.671,
                0.627,
                0.544,
                0.664,
                0.631,
                0.544,
                0.570,
                0.236,
                0.825,
                0.323,
                0.323,
                0.55,
                0.55,
                0.672,
                0.688,
            ),
        )
    )
    fields = [
        (price, 99, "#fafbf7", 700, 24),
        (currency, 48, "#d5d9cd", 700, 66),
        (amount, 82 if crash else 70, accent, 700, 30),
        ("(" + percent + ")", 82 if crash else 70, accent, 700, 0),
    ]
    widths = [
        sum(advances.get(c, 1.04) + 0.023 for c in text) * size
        for text, size, *_ in fields
    ]
    factor = min(1, (WIDTH - 155 - sum(r[-1] for r in fields)) / sum(widths))
    out = []
    x = 73.0
    for (text, size, color, weight, gap), width in zip(fields, widths):
        out.append(label(round(x), baseline, text, int(size * factor), color, weight))
        x += width * factor + gap
    return "".join(out)


def time_axis(first, last, n, step):
    month = [
        "янв",
        "фев",
        "мар",
        "апр",
        "май",
        "июн",
        "июл",
        "авг",
        "сен",
        "окт",
        "ноя",
        "дек",
    ]

    def day(d):
        suffix = f" {d.year}" if first.year != last.year else ""
        return f"{d.day} {month[d.month - 1]}{suffix}"

    muted = "#c0c5ba"
    center = (LEFT + RIGHT) / 2
    duration = label(center, 722, f"{HOURS} ч", 43, muted, 500, "middle")
    if first == last:
        return label(LEFT, 722, f"{HOURS} ч", 43, muted) + label(
            RIGHT, 722, day(last), 46, muted, 500, "end"
        )
    ticks = "".join(
        f'<path d="M{x:.1f} 684v{18 if i % 3 == 0 else 10}" stroke="{muted}" stroke-width="3" opacity=".32"/>'
        for i in range(1, n)
        if 110 < abs((x := center + (i - n / 2) * step) - center) < center - LEFT - 330
    )
    return (
        label(LEFT, 722, day(first), 46, muted, 500)
        + ticks
        + duration
        + label(RIGHT, 722, day(last), 46, muted, 500, "end")
    )


def render(ticker, before, after, bars, *, style, theme=0, currency="PXP"):
    if not bars or style not in ("line", "candles"):
        raise ValueError("Expected a visible price series and a supported style")
    display = (
        display_bars(bars) if style == "candles" else [(b, False) for b in bars[-18:]]
    )
    shown = [b for b, _ in display]
    timed = style == "candles" and isinstance(shown[0], TimedBar)
    height = HEIGHT + 72 if timed else HEIGHT
    change = D(after) - D(before)
    palette = PALETTES[theme]
    accent = palette[1] if change > 0 else palette[2] if change < 0 else FLAT
    highlight = palette[5] if change > 0 else palette[6] if change < 0 else FLAT
    price = fmt(after)
    amount = ("+" if change > 0 else "−" if change < 0 else "") + fmt(abs(change))
    percent = pct(before, after)
    values = [shown[0][0]] + [b[3] for b in shown]
    if style == "line":
        low, high = min(values + [before]), max(values + [before])
    else:
        low = min(r[2] for r in shown)
        high = max(r[1] for r in shown)

    def y(v):
        if high == low:
            return (TOP + BOTTOM) // 2
        return round(BOTTOM - (BOTTOM - TOP) * float((D(v) - low) / (high - low)), 2)

    n = len(shown)
    crash = style == "candles" and change <= -D(before) * D(".15")
    if crash:
        accent = "#ff485e"
        palette = (*palette[:3], "#86965a", "#b75062", palette[5], "#ff293f")
    # Keep a quarter of the most compact moves thin, excluding the current candle.
    quiet = sorted(
        (
            i
            for i in range(n - 1)
            if not display[i][1] and not getattr(shown[i], "recorded", False)
        ),
        key=lambda i: abs(shown[i][3] - shown[i][0]),
    )
    flat = set(quiet[: n // 4])
    step = min(167, (RIGHT - LEFT + 4) / n)
    dates = time_axis(shown[0].start, shown[-1].end, n, step) if timed else ""
    width = min(96, round(step * 0.63))
    last = (
        round((LEFT + RIGHT + (n - 1) * step) * 0.5, 2) if style == "candles" else RIGHT
    )
    if style == "line":
        plot = spark(values, accent, y, highlight)
    else:
        plot = "".join(
            body(
                round(last - (n - 1 - i) * step, 2),
                y(o),
                y(h),
                y(l),
                y(c),
                i == n - 1,
                width,
                palette,
                i in flat and abs(y(c) - y(o)) < 34,
                crash,
                display[i][1],
                getattr(shown[i], "recorded", False),
            )
            for i, (o, h, l, c) in enumerate(shown)
        )
    grid = scale(low, high, before, after, accent, y, crash)
    shock = ""
    if crash:
        radius = {1: 0.45, 2: 0.59, 3: 0.36}[shown[-1].drop_style] if timed else 0.47
        shock = f"""<radialGradient id="red" cx="{last / WIDTH}" cy="{y(after) / height}" r="{radius}">
        <stop stop-color="#ff0019" stop-opacity=".34"/>
        <stop offset=".48" stop-color="#e5001c" stop-opacity=".10"/>
        <stop offset="1" stop-color="#b00018" stop-opacity="0"/></radialGradient>
        <rect width="{WIDTH}" height="{height}" fill="url(#red)"/>"""
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}">
    <defs>
      <linearGradient id="foot" x1=".63" x2=".49" y1="0" y2="1">
        <stop stop-color="{accent}" stop-opacity="0"/>
        <stop offset=".55" stop-color="{accent}" stop-opacity=".072"/>
        <stop offset="1" stop-color="{accent}" stop-opacity=".179"/>
      </linearGradient>
      <filter id="glow" x="-150%" y="-400%" width="400%" height="900%" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="13"/></filter>
    </defs>
    <rect width="{WIDTH}" height="{height}" fill="{palette[0]}"/>
    {backdrop(theme)}
    <rect y="352" width="{WIDTH}" height="{height - 352}" fill="url(#foot)"/>
    {shock}
    {brand(ticker, accent)}
    {signature(accent)}
    {grid}{plot}{dates}
    {quote_row(price, amount, percent, accent, crash, currency, height - 81)}
    </svg>"""
    return resvg_py.svg_to_bytes(
        svg_string=svg, skip_system_fonts=True, font_files=FONTS
    )
