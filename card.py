"""VMT share card. Only price data enters the renderer."""

from decimal import Decimal as D
from html import escape
from pathlib import Path

import resvg_py

import wide
from domain import fmt, pct
from series import two_day_bars

FONTS = [str(p) for p in (Path(__file__).parent / "assets").glob("*.ttf")]


def label(x, y, s, size, col, weight=500, anchor="start", limit=None):
    if limit:
        em = sum(0.31 if c in ".," else 0.94 if c in "MW%Ш" else 0.68 for c in s)
        size = min(size, int(limit / em))
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="Geist" font-weight="{weight}" letter-spacing="{-size * 0.03:.1f}" font-size="{size}" fill="{col}">{escape(s)}</text>'


def stroke(x, y, x2, y2, c, w=2, dash=""):
    return f'<path d="M{x} {y}L{x2} {y2}" stroke="{c}" stroke-width="{w}" {dash}/>'


def new_art(index, sign):
    from math import cos, sin, tau

    color = "#ff768a" if sign < 0 else "#45efbc"
    transform = "translate(0 346) scale(1 -1)" if sign < 0 else "translate(0 0)"
    parts = [
        f'<g transform="{transform}" clip-path="url(#bounds)" fill="none" stroke="{color}" stroke-width="2.4" stroke-linecap="round">'
    ]

    def points(coords):
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)

    if index == 7:
        # Saturn in fine latitudes.
        parts.append('<g transform="translate(986 161) rotate(-17)">')
        for i in range(-14, 15):
            yy = 8.5 * i
            r = (126**2 - yy**2) ** 0.5
            parts.append(
                f'<path d="M{-r} {yy} H{r}" stroke-width="{4 - i * 0.19}" opacity="{0.73 - i * 0.017}"/>'
            )
        for i in range(5):
            r = 225 + 16 * i
            parts.append(
                f'<ellipse rx="{r}" ry="{35 + i * 4}" stroke-width="{1.5 + i * 0.39}" opacity="{0.32 + i * 0.15}"/>'
            )
        parts.append(f'<circle cx="181" cy="31" r="11" fill="{color}"/></g>')
    elif index == 8:
        # Twisting triangular tunnel.
        for i in range(33):
            t = i / 32
            r = 218 - 185 * t
            x, y = 917 + 197 * t, 179 - 70 * t
            parts.append(
                f'<polygon points="{points([(x + r * 1.17 * cos(k * tau / 3 - 0.17 - 1.6 * t), y + r * 0.83 * sin(k * tau / 3 - 0.17 - 1.6 * t)) for k in range(3)])}" opacity="{0.23 + 0.72 * t}" stroke-width="{3 - t}" stroke-linejoin="round"/>'
            )
    elif index == 9:
        # Cut crystal. Each plane has its own etched facets.
        a, b, c, d, e, f, g = (
            (984, 12),
            (809, 124),
            (904, 148),
            (1102, 145),
            (1165, 100),
            (997, 307),
            (1015, 90),
        )
        faces = [
            (a, b, g, 0.41),
            (a, g, e, 0.94),
            (g, c, b, 0.65),
            (g, d, c, 0.35),
            (d, g, e, 0.75),
            (b, c, f, 0.93),
            (c, d, f, 0.54),
            (d, e, f, 0.3),
        ]
        for p, q, r, opacity in faces:
            parts.append(
                f'<polygon points="{points([p, q, r])}" fill="{color}" fill-opacity="{opacity * 0.32}" stroke-opacity=".65"/>'
            )
            for i in range(1, 17):
                t = i / 17
                v = tuple((1 - t) * x + t * y for x, y in zip(p, q))
                parts.append(
                    f'<path d="M{points([r, v])}" opacity="{opacity}" stroke-width="1.85"/>'
                )
    elif index == 10:
        # Endless intertwined paths.
        for i in range(24):
            t = i / 23
            curve = []
            for j in range(151):
                k = tau * j / 150
                x = 977 + 231 * cos(k) + 40 * cos(3 * k + t * 2)
                y = 162 + 88 * sin(2 * k + t * 0.86) - 45 * cos(k) + 31 * sin(k + t * 2)
                curve.append((x, y))
            parts.append(
                f'<polyline points="{points(curve)}" stroke="url(#wire)" stroke-width="2.6"/>'
            )
    else:
        # Topographic contour map.
        for i in range(27):
            t = i / 26
            curve = []
            for j in range(101):
                k = tau * j / 100
                r = (0.18 + 1.14 * t) * (
                    1
                    + 0.17 * sin(3 * k + 3 * t)
                    + 0.12 * cos(5 * k)
                    - 0.06 * cos(2 * k)
                )
                x = 986 + 212 * r * cos(k) + 61 * t
                y = 148 + 135 * r * sin(k) - 68 * r * cos(k)
                curve.append((x, y))
            parts.append(
                f'<polygon points="{points(curve)}" opacity="{1 - 0.72 * t}" stroke-width="{3.3 if i % 5 == 0 else 1.65}"/>'
            )
    parts.append("</g>")
    return "".join(parts)


def art(index, sign):
    if index >= 7:
        return new_art(index, sign)
    invert = "translate(0 346) scale(1 -1)" if sign < 0 else "translate(0 0)"
    color = "#ff768a" if sign < 0 else "#45efbc"
    paths = [
        f'<g transform="{invert}" clip-path="url(#bounds)" fill="none" stroke="{color}" stroke-linejoin="round" stroke-linecap="round">'
    ]
    for i in range(32):
        t = i / 31
        if index == 0:
            # S-shaped ribbon.
            d = f"M550 {301 + 25 * t} C805 {315 - 198 * t} 790 {-85 + 510 * t} 1010 {114 + 72 * t} S1220 {-172 + 451 * t} 1390 {-75 - 70 * t}"
        elif index == 1:
            # Folded ascending peaks.
            d = f"M571 {317 - 50 * t} L{805 + 70 * t} {144 + 90 * t} L{908 + 105 * t} {229 + 55 * t} L{1122 + 85 * t} {12 + 68 * t} L{1338 + 60 * t} {188 + 27 * t}"
        elif index == 2:
            # Orbital gyroscope.
            paths.append(
                f'<ellipse cx="{1037 + 62 * t}" cy="{174 - 39 * t}" rx="{237 - 50 * t}" ry="{17 + 115 * t}" transform="rotate({-56 + 66 * t} 1052 168)" opacity="{0.22 + 0.56 * t}" stroke-width="2.1"/>'
            )
            continue
        elif index == 3:
            # Three arrowheads.
            for j in range(3):
                x = 760 + j * 141 + 2.7 * i
                y = 212 - j * 59 - 1.6 * i
                if i % 2 == 0:
                    paths.append(
                        f'<path d="M{x - 50} {y - 31}L{x + 79} {y - 5}L{x + 40} {y + 115}" opacity="{0.14 + 0.26 * j + 0.2 * t}" stroke-width="3"/>'
                    )
            continue
        elif index == 4:
            # Stream curling into a loop.
            d = f"M597 {256 + 55 * t} C777 354 1120 {324 - 78 * t} {1123 - 75 * t} {122 - 91 * t} C{1124 - 32 * t} {-55 + 60 * t} {778 - 15 * t} {24 + 70 * t} {889 + 101 * t} {158 + 59 * t} S{1210 + 80 * t} 247 1360 {-104 + 186 * t}"
        elif index == 5:
            # Stacked sheets in perspective.
            x = 960 + 5 * i
            y = 205 - 5 * i
            paths.append(
                f'<path d="M{x - 173} {y + 25} l178 -65 156 45 -177 77Z" fill="{color}" fill-opacity=".034" stroke-width="2" opacity="{0.18 + 0.63 * t}"/>'
            )
            continue
        else:
            # Price pulse.
            d = f"M545 {270 + 28 * t} H{782 + 18 * t} L{886 + 10 * t} {140 - 58 * t} L{947 + 13 * t} {286 - 103 * t} L{1086 + 57 * t} {27 + 4 * t} L{1152 + 76 * t} {174 - 53 * t} L1390 {-49 - 128 * t}"
        paths.append(
            f'<path d="{d}" stroke="url(#wire)" stroke-width="2.35" opacity=".92"/>'
        )
    paths.append("</g>")
    return "".join(paths)


def bar_shape(x, yo, yh, yl, yc, last, width=24):
    """SVG y grows down. Wicks stop at the recorded extrema."""
    color = (
        ("#51ffbf" if last else "#1acd9a")
        if yc < yo
        else ("#ff758d" if last else "#fa536c")
        if yc > yo
        else "#95a7ba"
    )
    top, bottom = min(yo, yc), max(yo, yc)
    pieces = []
    wick = min(7, max(3.45, width * 0.058))
    if yh < top:
        pieces.append(stroke(x, yh, x, top, color, wick, 'data-wick="upper"'))
    if yl > bottom:
        pieces.append(stroke(x, bottom, x, yl, color, wick, 'data-wick="lower"'))
    if bottom - top < 3.5:
        if yc > yo or yo == yc and yc == yl and yh < yc:
            top = yc - 3.5
        elif yo == yc and yh == yl:
            top = yc - 1.75
    if last:
        glow = ".47" if bottom - top < 24 else ".65"
        pieces.append('<g data-last-candle="true">')
        pieces.append(
            f'<rect x="{x - width / 2 - 5}" y="{top - 4}" width="{width + 10}" height="{max(3.5, bottom - top) + 8}" fill="{color}" opacity="{glow}" filter="url(#edgeLight)"/>'
        )
    fill = (
        "url(#lastUp)"
        if last and yc < yo
        else "url(#lastDown)"
        if last and yc > yo
        else color
    )
    pieces.append(
        f'<rect data-body="true" x="{x - width / 2}" y="{top}" width="{width}" height="{max(3.5, bottom - top)}" rx="1.7" fill="{fill}"/>'
    )
    if last:
        height = max(3.5, bottom - top)
        if height > 7:
            pieces.append(
                f'<rect x="{x - width / 2 + 1}" y="{top + 1}" width="{width - 2}" height="{height - 2}" fill="none" stroke="#f3fffb" stroke-opacity=".84" stroke-width="2"/>'
            )
        edge = top + 1.25 if yc <= yo else top + height - 1.25
        pieces.append(stroke(x - width / 2, edge, x + width / 2, edge, "#fff", 2.5))
        pieces.append("</g>")
    return "".join(pieces)


def token_mark(initial):
    return f"""<defs>
    <linearGradient id="gold" x2=".95" y2=".48"><stop stop-color="#ae5e08"/><stop offset=".35" stop-color="#ffce56"/><stop offset=".55" stop-color="#ffeda0"/><stop offset=".72" stop-color="#f8ac26"/><stop offset="1" stop-color="#a44c00"/></linearGradient>
    <linearGradient id="coinface" x1="0" x2=".82" y1="0" y2="1"><stop stop-color="#f6ad1b"/><stop offset=".35" stop-color="#ffdb6c"/><stop offset=".8" stop-color="#d17508"/><stop offset="1" stop-color="#ffdb72"/></linearGradient></defs>
    <g transform="translate(1031 166) rotate(-17) scale(.86 1)">
    <circle cx="26" r="151" fill="url(#gold)"/>
    {"".join(stroke(19, y, 19 + (151**2 - y**2) ** 0.5, y, "#7f4404", 1.3) for y in range(-143, 145, 5))}
    <circle r="149" fill="url(#gold)" stroke="#ffedaf" stroke-width="5"/>
    <circle r="134" fill="url(#coinface)" stroke="#fff1bc" stroke-width="4" stroke-dasharray="4 10"/>
    <circle r="119" fill="none" stroke="#dc810c" stroke-width="3"/>
    {label(8, 78, initial, 206, "#9b4c00", 700, "middle")}
    {label(0, 68, initial, 206, "#fff0b5", 700, "middle")}</g>"""


def aurora(sign):
    c = "#60ffcd" if sign > 0 else "#ff8ba6"
    m = "#0bbe96" if sign > 0 else "#f5436b"
    deep = "#036c71" if sign > 0 else "#992757"
    reverse = "translate(0 316) scale(1 -1)" if sign < 0 else ""
    return f'''<defs>
    <linearGradient id="veilA" x1="0" x2="1" y1=".74" y2=".13">
      <stop stop-color="{deep}" stop-opacity="0"/>
      <stop offset=".39" stop-color="{deep}" stop-opacity=".68"/>
      <stop offset=".65" stop-color="{c}" stop-opacity=".86"/>
      <stop offset=".89" stop-color="{m}"/><stop offset="1" stop-color="{deep}" stop-opacity=".38"/>
    </linearGradient>
    <linearGradient id="veilB" x1="0" x2=".95" y1="0" y2="1">
      <stop stop-color="{c}" stop-opacity=".69"/><stop offset=".52" stop-color="{m}" stop-opacity=".03"/>
      <stop offset="1" stop-color="{deep}" stop-opacity=".04"/>
    </linearGradient>
    <linearGradient id="silk" x1=".37" x2=".51" y1="0" y2="1">
      <stop stop-color="#fff"/><stop offset=".19" stop-color="{c}"/>
      <stop offset=".61" stop-color="{m}" stop-opacity=".75"/><stop offset="1" stop-color="{deep}" stop-opacity=".08"/>
    </linearGradient>
    </defs><g transform="{reverse}" clip-path="url(#bounds)">
    <path d="M629 318 C780 196 778 64 922 82 C1118 108 1186 46 1320 -71 L1318 234 Q1097 379 913 211 Q813 133 629 318" fill="url(#veilB)" opacity=".8"/>
    <path d="M488 268 C805 311 786 31 1073 81 C1220 111 1268 48 1379 -90 Q1308 174 1068 218 C918 264 861 109 721 232 Q643 294 488 268" fill="url(#veilA)" opacity=".65"/>
    <path d="M527 285 C784 288 757 109 1003 139 Q1203 169 1324 -95 Q1289 119 1107 199 C835 322 926 87 682 277Z" fill="url(#silk)"/>
    <path d="M542 296 C834 245 821 64 1006 154 S1286 70 1342 -24 Q1227 367 1029 233 C835 50 838 312 542 296" fill="url(#veilB)" opacity=".86"/>
    <path d="M540 284 C784 288 757 109 1003 139 Q1203 169 1324 -95" fill="none" stroke="url(#wire)" stroke-width="4"/>
    </g>'''


def emblem():
    return """<defs>
    <linearGradient id="blade" x1=".17" y1="1" x2=".92" y2="0">
    <stop stop-color="#02ac88"/><stop offset=".66" stop-color="#50f8bb"/><stop offset="1" stop-color="#b6ffdf"/></linearGradient>
    <linearGradient id="metal" x1="0" x2=".35" y1="0" y2="1">
    <stop stop-color="#ffffff"/><stop offset=".52" stop-color="#def0ff"/><stop offset="1" stop-color="#698898"/></linearGradient>
    </defs>
    <path fill="url(#metal)" d="M3 19H31L44 56L30 76Z M32 19H43L52 44L45 53Z"/>
    <path fill="url(#blade)" d="M30 76L72 15L104 8L51 84Z"/>
    <path fill="#068e73" d="M30 76L51 84L45 93L34 93Z"/>
    <path fill="url(#metal)" d="M80 53L96 32L110 30L81 69L64 74Z"/>
    """


def artwork(variant, sign, initial):
    if variant == 9:
        return aurora(sign)
    if variant == 13:
        return '<g transform="translate(560 0) scale(.60 .89)">' + art(0, sign) + "</g>"
    return (
        '<g transform="translate(140 0) scale(.89 .83)" opacity=".77">'
        + art(0 if variant == 12 else variant, sign)
        + (token_mark(initial) if variant == 12 else "")
        + "</g>"
    )


def price_ticks(low, high):
    """Use a round interval on the value scale, including for very small moves."""
    raw = (high - low) / D("4.6")
    order = D(1).scaleb(raw.adjusted())
    step = min(
        (order * D(k) for k in ("1", "2", "2.5", "5", "10")),
        key=lambda value: abs(value - raw),
    )
    first = (low // step + 1) * step
    digits = max(0, -step.normalize().as_tuple().exponent)
    while first < high:
        yield first, f"{first:.{digits}f}".replace(".", ",")
        first += step


def render(
    ticker,
    before,
    after,
    bars,
    now,
    offset,
    variant=0,
    *,
    limit=5,
    style="classic",
    theme=0,
    currency="PXP",
):
    if style != "classic":
        return wide.render(
            ticker,
            before,
            after,
            bars,
            style="candles" if style == "album" else style,
            theme=theme,
            currency=currency,
        )
    white, muted = "#f4f7fc", "#99a8bd"
    accent, deep = (
        ("#37edb0", "#093d35")
        if after > before
        else ("#ff647c", "#501c2b")
        if after < before
        else (muted, "#263947")
    )
    sky = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="1024">
    <defs><radialGradient id="sky" cx="92%" cy="1%" r="52%">
    <stop stop-color="{deep}"/><stop offset="1" stop-color="#0a101a"/></radialGradient>
    <linearGradient id="wire"><stop stop-color="{accent}" stop-opacity="0"/>
    <stop offset=".35" stop-color="{accent}" stop-opacity=".38"/>
    <stop offset=".83" stop-color="{accent}" stop-opacity=".94"/>
    <stop offset="1" stop-color="{accent}" stop-opacity=".49"/></linearGradient>
    <clipPath id="bounds"><rect width="1280" height="346"/></clipPath>
    <linearGradient id="clearText">
    <stop stop-color="#0a101a" stop-opacity=".99"/><stop offset="0.54" stop-color="#0a101a" stop-opacity=".84"/>
    <stop offset=".74" stop-color="#0a101a" stop-opacity="0"/></linearGradient>
    <linearGradient id="shade" x1="0" x2="0" y1="0" y2="1">
    <stop stop-color="#0a101a" stop-opacity="0"/><stop offset="1" stop-color="#0a101a"/></linearGradient>
    <linearGradient id="lastUp" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#adffe1"/><stop offset=".25" stop-color="#4cffbf"/><stop offset="1" stop-color="#20e2a1"/></linearGradient>
    <linearGradient id="lastDown" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#ff4967"/><stop offset=".75" stop-color="#ff637e"/><stop offset="1" stop-color="#ffb5be"/></linearGradient>
    <filter id="edgeLight" x="-80%" y="-300%" width="260%" height="700%" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="12"/></filter>
    </defs><rect width="1280" height="1024" fill="url(#sky)"/>'''
    shown = two_day_bars(bars, limit)
    count = len(shown)
    new = fmt(after)
    delta = D(after) - D(before)
    amount = ("+" if delta > 0 else "−" if delta < 0 else "") + fmt(abs(delta))
    change = pct(before, after)
    amount_width = sum(0.27 if c == "," else 0.61 for c in amount)
    amount_size = min(58, int(413 / amount_width))
    brand = (
        '<g transform="translate(48 37) scale(.80)">' + emblem() + "</g>"
        if ticker == "VMT"
        else f'<circle cx="87" cy="76" r="32" fill="{white}"/>'
        + label(87, 92, ticker[0], 43, "#0a111b", 700, "middle")
    )
    wordmark_end = min(405, 148 + 34 * (len(ticker) + 1) + 22)
    s = [
        sky,
        artwork(variant, 1 if after > before else -1, ticker[0])
        if before != after
        else "",
        '<rect width="1280" height="351" fill="url(#clearText)"/>'
        if variant != 13
        else '<rect width="1280" height="351" transform="translate(255 0)" fill="url(#clearText)"/>',
        '<rect y="214" width="1280" height="137" fill="url(#shade)"/>',
        '<rect y="351" width="1280" height="673" fill="#0a101a"/>',
        '<g transform="translate(264 0)">' if variant == 13 else "<g>",
        brand,
        label(148, 95, "$" + ticker, 56, white, 700, limit=wordmark_end - 150),
        label(44, 222, change, 117, accent, 700, limit=592),
        label(53, 314, amount, amount_size, white, 700),
        "</g>",
    ]
    low = min(b[2] for b in shown)
    high = max(b[1] for b in shown)
    margin = (high - low) * D(".068") or low * D(".03")
    low, high = max(D(0), low - margin), high + margin

    def y(v):
        return round(987 - 645 * float((D(v) - low) / (high - low)), 2)

    def x(i):
        return round(551 + (i - (count - 1) * 0.5) * min(235, 1012 / count), 2)

    body = min(148, round(751 / count))
    latest = x(count - 1)
    yy = y(after)
    for val, value in price_ticks(low, high):
        line_y = y(val)
        if abs(line_y - yy) < 52:
            continue
        s.append(stroke(49, line_y, 1072, line_y, "#202a37", 1.65))
        s.append(label(1226, line_y + 10, value, 30, "#8d9eb4", 500, "end", 144))
    s.append(
        stroke(49, yy, latest, yy, accent, 1.9, 'opacity=".68" stroke-dasharray="7 7"')
    )
    s.append(stroke(latest, yy, 1087, yy, accent, 2.4))
    for i, (o, h, l, c) in enumerate(shown):
        last = i == count - 1
        s.append(
            bar_shape(
                x(i), y(o), y(h), y(l), y(c), last, round(body * 1.12) if last else body
            )
        )
    s += [
        f'<rect x="1083" y="{yy - 29}" width="164" height="58" rx="6" fill="{accent}"/>',
        label(1165, yy + 12, new, 34, "#07131a", 700, "middle", 152),
        "</svg>",
    ]
    return resvg_py.svg_to_bytes(
        svg_string="".join(s), skip_system_fonts=True, font_files=FONTS
    )
