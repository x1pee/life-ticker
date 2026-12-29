"""Square, shareable VMT results from the owner's actual closed position."""

import hashlib
import hmac
import json
import re
from decimal import ROUND_HALF_UP
from itertools import pairwise

import resvg_py

from api import TelegramError
from domain import D, Issue, fmt
from wide import FONTS, PALETTES, brand, fit, label, signature

THEMES = {0: "Лайм", 5: "Золото", 7: "Закат", 8: "Неон"}
WHITE = "#fafaf8"


def compact(value, signed=False):
    x = D(value)
    shown = abs(x).quantize(D(".01"), rounding=ROUND_HALF_UP)
    if signed and x and abs(x) < D("0.00000001"):
        return "<+0,00000001" if x > 0 else ">−0,00000001"
    if shown > 0 and shown < D("1000000000"):
        body = fmt(shown)
    else:
        body = fmt(abs(x))
    return ("+" if x > 0 and signed else "−" if x < 0 else "") + body


def artwork(theme, accent):
    if theme == 7:
        bands = "".join(
            f'<path d="M470 {y}h650" stroke="#1b0b20" stroke-width="{2 + (y - 130) / 37:.2f}"/>'
            for y in range(130, 660, 22)
        )
        return f"""<linearGradient id="sun" x1="0" x2="0" y1="0" y2="1">
        <stop stop-color="#ffab46"/><stop offset=".48" stop-color="#f73938"/><stop offset="1" stop-color="#d60072" stop-opacity="0"/></linearGradient>
        <clipPath id="disc"><circle cx="887" cy="403" r="248"/></clipPath>
        <g clip-path="url(#disc)" opacity=".72"><circle cx="887" cy="403" r="248" fill="url(#sun)"/>{bands}</g>"""
    if theme == 5:
        return '<path d="M560 639L843 148H947L664 639ZM754 639L1037 148H1141L858 639Z" fill="url(#rays)" opacity=".52"/>'
    if theme == 8:
        return "".join(
            f'<ellipse cx="{906 + i * 6}" cy="{371 + i * 4}" rx="{270 - i * 4}" ry="{108 + i * 2}" transform="rotate({-38 + i} 906 371)" stroke="{accent}" stroke-opacity=".16" stroke-width="2" fill="none"/>'
            for i in range(27)
        )
    return ""


def entry_marker(points, index):
    """Keep the flag inside the chart and away from the quote and exit halo."""
    x, y = points[index]
    center = max(144, min(883, x))
    nearby = [h for px, h in points if abs(px - center) < 90]
    # Follow the local price envelope, including segments spanning the flag.
    for (x1, y1), (x2, y2) in pairwise(points):
        for edge in (center - 80, center + 80):
            if x1 < edge < x2:
                nearby.append(y1 + (y2 - y1) * (edge - x1) / (x2 - x1))
    above = min(nearby) - 66
    below = max(nearby) + 66
    if above >= 524 and (y > 685 or below > 840):
        cy = above
    elif below <= 840:
        cy = below
    else:
        cy = max(524, above) if y > 685 else min(840, below)
    return f"""
    <g data-entry="true">
      <path d="M{x} {y}L{x} {(y + cy) / 2}L{center} {cy}" stroke="{WHITE}" stroke-width="3" stroke-linejoin="round" fill="none"/>
      <circle cx="{x}" cy="{y}" r="22" fill="#080a0c"/>
      <circle cx="{x}" cy="{y}" r="15" fill="#080a0c" stroke="{WHITE}" stroke-width="7"/>
      <circle cx="{x}" cy="{y}" r="5" fill="{WHITE}"/>
      <rect x="{center - 72}" y="{cy - 24}" width="144" height="48" rx="12" fill="{WHITE}"/>
      {label(center, cy + 12, "ENTRY", 33, "#0c0d0e", 700, "middle")}
    </g>"""


def chart(series, accent, high_color, entry_at=0):
    """Plot quoted prices at one stroke width, with distinct entry and exit marks."""
    values = list(map(D, series))
    lo, hi = min(values), max(values)

    def y(v):
        return 820 - 269 * float((v - lo) / (hi - lo)) if hi != lo else 690

    points = [(70 + i * 933 / (len(values) - 1), y(v)) for i, v in enumerate(values)]
    a, b = points[entry_at], points[-1]

    def segment(seq):
        return "M" + " L".join(f"{x:.2f} {h:.2f}" for x, h in seq)

    path = segment(points)
    if len(points) == 2:
        path = f"M70 {a[1]} C535 {a[1]} 535 {b[1]} 1003 {b[1]}"
    return f"""
    <path d="M70 {a[1]}H1004" stroke="{WHITE}" stroke-width="2" opacity=".27" stroke-dasharray="6 10"/>
    <path d="{path} V872 H70 Z" fill="url(#under)"/>
    <path data-price="true" d="{path}" fill="none" stroke="{accent}" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="1003" cy="{b[1]}" r="39" fill="{accent}" opacity=".13"/>
    <circle cx="1003" cy="{b[1]}" r="25" fill="{accent}" opacity=".3"/>
    <circle cx="1003" cy="{b[1]}" r="14" fill="{high_color}"/>
    {entry_marker(points, entry_at)}
    """


def text_shadow(x, y, text, size, bg):
    """Trace the exact glyphs so the artwork stays visible between and below lines."""
    return (
        f'<g filter="url(#digit-shadow)" opacity=".74" stroke="{bg}" '
        f'stroke-width="{min(10, size * 0.08):.1f}" stroke-linejoin="round">'
        f"{label(x, y, text, size, bg, 700)}</g>"
    )


def render(p, exit_price, pnl, series, theme=0, *, entry_at=0):
    bg, accent, *_ = PALETTES[theme]
    highlight = PALETTES[theme][5]
    muted = {0: "#b6bca9", 5: "#cbc0ad", 7: "#d0afc4", 8: "#c6bad8"}[theme]
    side = "LONG" if p["side"] == 1 else "SHORT"
    entry, closing = D(p["entry"]), D(exit_price)
    roi = (closing - entry) * p["side"] * p["lev"] * 100 / entry
    gain = compact(roi, True) + "%"
    income = compact(pnl, True) + " PXP"
    fill = {0: "#93d500", 5: "#e5860b", 7: "#ff154a", 8: "#982fff"}[theme]
    left, right = compact(entry), compact(closing)
    if left == right:
        left, right = fmt(entry), fmt(closing)
    size = fit(gain, 158, 938)
    income_size = fit(income, 58, 900)
    direction = "#39ea91" if p["side"] == 1 else "#ff4267"
    divider = 210 if p["side"] == 1 else 235
    dots = "".join(
        f'<circle cx="{x}" cy="{y}" r="1.8" fill="{accent}" opacity=".15"/>'
        for x in range(70, 1016, 37)
        for y in range(562, 820, 37)
    )
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1080">
    <defs>
      <filter id="digit-shadow" x="-35%" y="-100%" width="170%" height="300%" color-interpolation-filters="sRGB">
        <feGaussianBlur stdDeviation="6"/>
      </filter>
      <linearGradient id="under" x1="0" x2="0" y1="0" y2="1">
        <stop stop-color="{accent}" stop-opacity=".23"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/>
      </linearGradient>
      <linearGradient id="rays" x1="0" x2="0" y1="0" y2="1">
        <stop stop-color="{accent}" stop-opacity=".85"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/>
      </linearGradient>
      <linearGradient id="foot" x1="0" x2=".26" y1=".45" y2="1">
        <stop stop-color="{fill}" stop-opacity="0"/><stop offset="1" stop-color="{fill}" stop-opacity=".17"/>
      </linearGradient>
      <radialGradient id="wash" cx=".9" cy=".35" r=".42">
        <stop stop-color="{fill}" stop-opacity="{".11" if theme == 0 else ".22"}"/><stop offset="1" stop-color="{fill}" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <rect width="1080" height="1080" fill="{bg}"/>
    <rect width="1080" height="1080" fill="url(#foot)"/>
    <rect width="1080" height="1080" fill="url(#wash)"/>
    {artwork(theme, accent)}
    <g transform="translate(6 10) scale(.8)">{brand("VMT", accent)}</g>
    <g transform="translate( -345 8) scale(.76)">{signature(accent)}</g>
    {label(68, 225, side, 44, direction, 700)}
    <path d="M{divider} 192v33" stroke="{muted}" opacity=".48" stroke-width="2"/>
    {label(divider + 25, 225, "×" + str(p["lev"]), 44, WHITE, 700)}
    {text_shadow(61, 395, gain, size, bg)}
    {text_shadow(71, 478, income, income_size, bg)}
    {label(61, 395, gain, size, accent, 700)}
    {label(71, 478, income, income_size, WHITE, 700)}
    {dots}{chart(series, accent, highlight, entry_at)}
    <path d="M70 878H1010" stroke="{WHITE}" opacity=".2" stroke-width="2"/>
    <circle cx="82" cy="925" r="10" fill="none" stroke="{WHITE}" stroke-width="4"/>
    {label(107, 937, "ENTRY", 32, muted, 500)}
    <circle cx="911" cy="925" r="11" fill="{highlight}"/>
    {label(1008, 937, "EXIT", 32, muted, 500, "end")}
    {label(68, 1007, left, fit(left, 56, 440), WHITE, 700)}
    {label(1008, 1007, right, fit(right, 56, 440), WHITE, 700, "end")}
    </svg>"""
    return resvg_py.svg_to_bytes(
        svg_string=svg, skip_system_fonts=True, font_files=FONTS
    )


def receipt(db, player, number=None):
    query = "SELECT * FROM trades WHERE player=? AND kind IN ('close','liquidated')"
    args = [player]
    if number is not None:
        query += " AND id=?"
        args.append(number)
    row = db.one(query + " ORDER BY id DESC LIMIT 1", *args)
    if not row or row["kind"] != "close" or D(row["pnl"]) <= 0:
        return None
    return row


def path(db, player, row):
    """Price history up to the exit. Never invert shorts or reuse decorative wicks."""
    p = json.loads(row["snapshot"])
    limits = db.one(
        """SELECT a.id AS first,b.id AS last FROM trades t
        JOIN moves a ON a.nonce=t.source
        JOIN moves b ON b.nonce=? AND b.uid=a.uid
        WHERE t.player=? AND t.id<? AND t.kind='open' AND a.uid=?
        ORDER BY t.id DESC LIMIT 1""",
        row["source"],
        player,
        row["id"],
        p["owner"],
    )
    if not limits:
        raise Issue("История этой сделки уже недоступна.")
    first, last = limits["first"], limits["last"]
    count = db.one(
        "SELECT count(*) AS n FROM moves WHERE uid=? AND id BETWEEN ? AND ? AND url IS NOT NULL AND state IN ('done','pin')",
        p["owner"],
        first,
        last,
    )["n"]
    stride = max(1, (count + 299) // 300)
    # Keep extrema within each interval on long holds, in their original order.
    if count < 2:
        raise Issue("История этой сделки уже недоступна.")
    result = []
    low = high = (first, D(p["entry"]))
    for idx, event in enumerate(
        db.q(
            "SELECT id,after FROM moves WHERE uid=? AND id BETWEEN ? AND ? AND url IS NOT NULL AND state IN ('done','pin') ORDER BY id",
            (p["owner"], first, last),
        )
    ):
        i = event[0]
        point = (i, D(event[1]))
        if idx == count - 2:
            result.append(point)
        if idx % stride == 0:
            if idx:
                result.extend(sorted({low, high}))
            low = high = point
        else:
            low = min(low, point, key=lambda v: v[1])
            high = max(high, point, key=lambda v: v[1])
    result.extend(sorted({low, high}))
    values = [
        v
        for _, v in sorted(
            set(result + [(first, D(p["entry"])), (last, D(row["price"]))])
        )
    ]
    prefix = []
    if len(values) < 18:
        # Show prior actual quotes before the entry marker for a single-step win.
        past = db.q(
            "SELECT after FROM moves WHERE uid=? AND id<? AND url IS NOT NULL AND state IN ('done','pin') ORDER BY id DESC LIMIT ?",
            (p["owner"], first, 18 - len(values)),
        )
        prefix = [D(b[0]) for b in past][::-1]
        if len(prefix) + len(values) < 18:
            imported = db.q(
                "SELECT closing FROM high_history WHERE uid=? ORDER BY seq DESC LIMIT ?",
                (p["owner"], 18 - len(values) - len(prefix)),
            )
            prefix = [D(b[0]) for b in imported][::-1] + prefix
    return prefix + values, len(prefix)


def stamp(db, row):
    secret = db.q("SELECT k FROM game_secret WHERE id=1").fetchone()[0]
    return hmac.digest(
        secret, f"{row['player']}:{row['source']}:{row['id']}".encode(), hashlib.sha256
    ).hex()[:14]


def show(bot, u, db, player, row, theme, *, demo, message=None):
    p = json.loads(row["snapshot"])
    series, entry_at = path(db, player, row)
    image = render(p, row["price"], row["pnl"], series, theme, entry_at=entry_at)
    tag = f"win:{int(demo)}:{row['id']}:{stamp(db, row)}:"
    options = [
        {"text": ("✓ " if k == theme else "") + label, "callback_data": tag + str(k)}
        for k, label in THEMES.items()
    ]
    buttons = {
        "inline_keyboard": [
            options,
            [
                {
                    "text": "К тесту" if demo else "К сделкам",
                    "callback_data": "lab:menu" if demo else "game:play",
                }
            ],
        ]
    }
    if message:
        return bot.api(
            "editMessageMedia",
            chat_id=u,
            message_id=message,
            media={"type": "photo", "media": "attach://card"},
            reply_markup=buttons,
            _files={"card": ("win.png", "image/png", image)},
        )
    return bot.api("sendPhoto", chat_id=u, photo=image, reply_markup=buttons)


def preference(bot, u, theme=None):
    import trading

    player = trading.identity(bot.db, u)
    key = "result_theme_" + player
    if theme is not None:
        with bot.db.conn:
            bot.db.q("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, theme))
    return (bot.db.one("SELECT value FROM meta WHERE key=?", key) or {"value": 0})[
        "value"
    ]


def won(bot, u, db, *, demo, manual=False):
    import trading

    player = trading.identity(db, u)
    row = receipt(db, player)
    if not row:
        if manual:
            return bot.say(u, "Карточка появится после закрытия сделки в плюс.")
        return
    try:
        return show(bot, u, db, player, row, preference(bot, u), demo=demo)
    except (TelegramError, Issue, ValueError, RuntimeError, ArithmeticError):
        # The trade is already closed and cannot be submitted again.
        bot.api(
            "sendMessage",
            chat_id=u,
            text="Сделка закрыта. Карточку можно получить через /result.",
        )


def change(bot, u, data, message):
    import trading

    m = re.fullmatch(r"win:([01]):([0-9]{1,18}):([0-9a-f]{14}):([0578])", data)
    if not m:
        raise Issue("Эта карточка недоступна.")
    demo = m[1] == "1"
    if demo and (u != bot.admin or not bot.lab):
        raise Issue("Тест уже завершён. Открыть новый — /test.")
    db = bot.lab.db if demo else bot.db
    player = trading.identity(db, u)
    row = receipt(db, player, int(m[2]))
    if not row or not hmac.compare_digest(stamp(db, row), m[3]):
        raise Issue("Карточка устарела. Закрой новую сделку в плюс.")
    theme = int(m[4])
    try:
        show(bot, u, db, player, row, theme, demo=demo, message=message)
    except TelegramError as exc:
        if not exc.unchanged:
            raise
    preference(bot, u, theme)
