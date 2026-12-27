"""Draws every graphic on the profile page.

    python scripts/build_profile.py            redraw from data/profile.json
    python scripts/build_profile.py --fetch    refresh that file from GitHub first

--fetch needs GITHUB_TOKEN. Text is converted to outlines because GitHub shows
these files as images, and images cannot load web fonts.
"""
import datetime as dt
import json
import math
import os
import re
import sys
import urllib.request
from collections import Counter
from functools import lru_cache
from pathlib import Path

import uharfbuzz as hb

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
DATA = ROOT / "data" / "profile.json"
LOGIN = "PCnslt"

THEMES = {
    "dark": dict(bg="#0c1236", raised="#141c4a", ink="#f1f4ff", mute="#a7b3e2", line="#2c3873",
                 low="#3b5bd6", high="#7cecff", peak="#ffb74a", glow="#29c5e6", glow_a=0.42),
    "light": dict(bg="#e8edfd", raised="#d8e0fa", ink="#101a4d", mute="#475488", line="#b6c3ee",
                  low="#7f9bef", high="#1a35b8", peak="#c25a00", glow="#ffffff", glow_a=0.95),
}


# ---------- data ----------

def fetch():
    query = """query($login:String!){user(login:$login){
      contributionsCollection{contributionCalendar{totalContributions
        weeks{contributionDays{date contributionCount}}}}
      repositories(first:100,ownerAffiliations:OWNER,privacy:PUBLIC,isFork:false){
        totalCount nodes{primaryLanguage{name}}}}}"""
    request = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": {"login": LOGIN}}).encode(),
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "User-Agent": "profile-page"})
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.load(response)
    if body.get("errors"):
        sys.exit(f"GitHub returned errors: {body['errors']}")
    user = body["data"]["user"]
    calendar = user["contributionsCollection"]["contributionCalendar"]
    languages = Counter(n["primaryLanguage"]["name"] for n in user["repositories"]["nodes"] if n["primaryLanguage"])
    return dict(
        total=calendar["totalContributions"],
        days=[[d["date"], d["contributionCount"]] for w in calendar["weeks"] for d in w["contributionDays"]],
        repos=user["repositories"]["totalCount"],
        languages=dict(sorted(languages.items(), key=lambda kv: (-kv[1], kv[0]))))


# ---------- drawing helpers ----------

@lru_cache
def font(name):
    face = hb.Face(hb.Blob.from_file_path(str(ASSETS / "fonts" / f"MonaSans-{name}.ttf")))
    return hb.Font(face), face.upem


def shape(text, name, size):
    f, upem = font(name)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(f, buf)
    scale = size / upem
    glyphs, pen = [], 0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        glyphs.append((info.codepoint, pen + pos.x_offset * scale))
        pen += pos.x_advance * scale
    return glyphs, pen, scale


def text(s, x, y, size, fill, name="Text", anchor="start"):
    glyphs, width, k = shape(s, name, size)
    x -= {"start": 0, "middle": width / 2, "end": width}[anchor]
    f, _ = font(name)
    out = []

    def put(command, ox, *pts):
        out.append(command + " ".join(f"{ox + px * k:.1f} {y - py * k:.1f}" for px, py in pts))

    funcs = hb.DrawFuncs()
    funcs.set_move_to_func(lambda px, py, ox: put("M", ox, (px, py)))
    funcs.set_line_to_func(lambda px, py, ox: put("L", ox, (px, py)))
    funcs.set_quadratic_to_func(lambda a, b, px, py, ox: put("Q", ox, (a, b), (px, py)))
    funcs.set_cubic_to_func(lambda a, b, c, d, px, py, ox: put("C", ox, (a, b), (c, d), (px, py)))
    funcs.set_close_path_func(lambda ox: out.append("Z"))
    for glyph, gx in glyphs:
        f.draw_glyph(glyph, funcs, x + gx)
    return f'<path fill="{fill}" d="{"".join(out)}"/>'


def break_lines(s, size, width, name):
    lines, line = [], ""
    for word in s.split():
        trial = f"{line} {word}".strip()
        if line and shape(trial, name, size)[1] > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return lines + [line]


def wrap(s, x, y, size, fill, width, leading, name="Text"):
    """Break text into as few lines as fit, then even the lines out."""
    lines = break_lines(s, size, width, name)
    while width > 40:
        width -= 6
        tighter = break_lines(s, size, width, name)
        if len(tighter) > len(lines) or max(shape(l, name, size)[1] for l in tighter) > width:
            break
        lines = tighter
    return "".join(text(l, x, y + i * leading, size, fill, name) for i, l in enumerate(lines))


def mix(a, b, t):
    pa, pb = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(p + (q - p) * t):02x}" for p, q in zip(pa, pb))


def polar(cx, cy, r, turn):
    angle = 2 * math.pi * turn - math.pi / 2
    return cx + r * math.cos(angle), cy + r * math.sin(angle)


def svg(w, h, title, body, bg, radius=18, style=""):
    css = f"<style>{style}@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}</style>" if style else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img">'
            f'<title>{title}</title>{css}<rect width="{w}" height="{h}" rx="{radius}" fill="{bg}"/>{body}</svg>\n')


# ---------- hero: one ray for each day of the past year ----------

def year_ring(data, t, cx, cy, inner, reach):
    days = data["days"]
    peak = max(n for _, n in days) or 1
    full = math.log1p(peak)
    n_days = len(days)
    out = [f'<defs><radialGradient id="g"><stop offset="0" stop-color="{t["glow"]}" stop-opacity="{t["glow_a"]}"/>'
           f'<stop offset="1" stop-color="{t["glow"]}" stop-opacity="0"/></radialGradient>'
           f'<mask id="m" maskUnits="userSpaceOnUse" x="{cx - 400}" y="{cy - 400}" width="800" height="800">'
           f'<circle class="sweep" cx="{cx}" cy="{cy}" r="{inner + reach / 2}" fill="none" stroke="#fff" '
           f'stroke-width="{reach + 24}" pathLength="1" stroke-dasharray="1 1" transform="rotate(-90 {cx} {cy})"/></mask></defs>',
           f'<circle cx="{cx}" cy="{cy}" r="{inner + 20}" fill="url(#g)"/>']
    for value in (10, 100):
        if value < peak:
            r = inner + reach * math.log1p(value) / full
            out.append(f'<circle cx="{cx}" cy="{cy}" r="{r:.1f}" fill="none" stroke="{t["line"]}"/>')
    out.append('<g mask="url(#m)" stroke-linecap="round">')
    for i, (_, n) in enumerate(days):
        turn = (i + 0.5) / n_days
        share = math.log1p(n) / full
        x1, y1 = polar(cx, cy, inner, turn)
        x2, y2 = polar(cx, cy, inner + max(0.5, reach * share), turn)
        colour = t["line"] if n == 0 else t["peak"] if n == peak else mix(t["low"], t["high"], share)
        out.append(f'<path stroke="{colour}" stroke-width="{2.4 if n else 2}" d="M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}"/>')
    out.append("</g>")
    for i, (date, _) in enumerate(days):
        day = dt.date.fromisoformat(date)
        if day.day == 15:
            x, y = polar(cx, cy, inner + reach + 24, (i + 0.5) / n_days)
            out.append(text(day.strftime("%b"), x, y + 6, 18, t["mute"], anchor="middle"))
    out.append(text(f'{data["total"]:,}', cx, cy + 6, inner * 0.46, t["ink"], "Display", "middle"))
    out.append(text("contributions", cx, cy + 32, 18, t["ink"], anchor="middle"))
    return "".join(out)


SWEEP = ".sweep{animation:s 2.6s cubic-bezier(.3,0,.2,1)}@keyframes s{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}"
INTRO = "I build trading systems, data pipelines and automation."
INTRO2 = "Started in software testing, now going deep on Java and Spring Boot."


def hero(data, t, narrow):
    title = f'Shawn Rahman. {data["total"]:,} contributions in the past year, drawn as one ray for each day.'
    if narrow:
        body = (text("Shawn", 40, 104, 84, t["ink"], "Display") + text("Rahman", 40, 188, 84, t["ink"], "Display")
                + wrap(INTRO, 42, 246, 29, t["ink"], 510, 38)
                + year_ring(data, t, 300, 600, 118, 128))
        return svg(600, 900, title, body, t["bg"], 22, SWEEP)
    body = (text("Shawn", 56, 178, 98, t["ink"], "Display") + text("Rahman", 56, 274, 98, t["ink"], "Display")
            + wrap(INTRO, 60, 338, 27, t["ink"], 480, 36) + wrap(INTRO2, 60, 424, 21, t["mute"], 450, 30)
            + year_ring(data, t, 890, 280, 112, 122))
    return svg(1200, 560, title, body, t["bg"], 24, SWEEP)


# ---------- the numbers ----------

def stats(data, t, narrow):
    days = data["days"]
    peak_date, peak = max(days, key=lambda d: d[1])
    months = Counter()
    for date, n in days:
        months[date[:7]] += n
    top_month, top_count = months.most_common(1)[0]
    busiest = dt.date.fromisoformat(peak_date)
    figures = [
        (str(sum(1 for _, n in days if n)), "days with a contribution"),
        (f"{peak:,}", f"on the busiest day, {busiest:%B} {busiest.day}"),
        (f"{top_count:,}", f"in {dt.date.fromisoformat(top_month + '-01'):%B}, the busiest month"),
        (str(data["repos"]), "public repositories"),
    ]
    ranked = sorted(data["languages"].items(), key=lambda kv: (-kv[1], kv[0]))[:6]
    title = ("Past year: " + "; ".join(f"{a} {b}" for a, b in figures)
             + ". Repositories by main language: " + ", ".join(f"{k} {v}" for k, v in ranked) + ".")
    w, h = (600, 850) if narrow else (1200, 440)
    out = []
    for i, (number, label) in enumerate(figures):
        x, y = (40 + 270 * (i % 2), 90 + 150 * (i // 2)) if narrow else (56 + 280 * (i % 2), 130 + 166 * (i // 2))
        out.append(text(number, x, y, 58 if narrow else 66, t["ink"], "Display"))
        out.append(wrap(label, x + 2, y + 34, 21, t["mute"], 230, 26))
    left, top, right = (40, 400, 560) if narrow else (660, 92, 1144)
    out.append(text("Repositories by main language", left, top, 24, t["ink"], "Bold"))
    bar_x = left + 190
    for i, (name, count) in enumerate(ranked):
        y = top + 48 + i * (62 if narrow else 48)
        length = (right - 40 - bar_x) * count / ranked[0][1]
        out.append(text(name, left, y + 7, 20, t["mute"]))
        out.append(f'<path fill="{t["low"] if t is THEMES["dark"] else t["high"]}" '
                   f'd="M{bar_x} {y - 9}h{length - 4:.1f}a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H{bar_x}z"/>')
        out.append(text(str(count), bar_x + length + 12, y + 7, 20, t["ink"], "Bold"))
    return svg(w, h, title, "".join(out), t["bg"], 24)


# ---------- tools ----------

TOOLS = [("openjdk", "Java"), ("springboot", "Spring Boot"), ("python", "Python"), ("pandas", "Pandas"),
         ("typescript", "TypeScript"), ("angular", "Angular"), ("docker", "Docker"), ("githubactions", "GitHub Actions")]


def tools(_, t, narrow):
    per_row, w = (4, 600) if narrow else (8, 1200)
    step = (w - 40) / per_row
    out = []
    for i, (slug, label) in enumerate(TOOLS):
        x, y = 20 + step * (i % per_row + 0.5), 40 + 140 * (i // per_row)
        d = re.search(r' d="([^"]+)"', (ASSETS / "icons" / f"{slug}.svg").read_text()).group(1)
        out.append(f'<path transform="translate({x - 24:.1f} {y})scale(2)" fill="{t["high"]}" d="{d}"/>')
        out.append(text(label, x, y + 82, 18, t["ink"], anchor="middle"))
    return svg(w, 300 if narrow else 160, "Tools: " + ", ".join(l for _, l in TOOLS), "".join(out), t["bg"], 24)


# ---------- project cards: each picture shows how that project works ----------

def art_iss(t):
    """Three passes of a 51.6 degree orbit over a latitude and longitude grid."""
    out = [f'<path stroke="{t["line"]}" d="M{x} 0V158"/>' for x in range(35, 420, 35)]
    out += [f'<path stroke="{t["line"]}" d="M0 {y}H420"/>' for y in (26, 52, 78, 104, 130)]
    tilt, tracks = math.radians(51.6), []
    for k in range(3):
        d, last = "", None
        for step in range(0, 361, 4):
            u = math.radians(step - 180)
            lat = math.degrees(math.asin(math.sin(tilt) * math.sin(u)))
            lon = math.degrees(math.atan2(math.cos(tilt) * math.sin(u), math.cos(u))) - step / 16 - 22.5 * k + 34
            x, y = ((lon + 180) % 360) / 360 * 420, 78 - lat * 1.12
            d += f'{"M" if last is None or abs(x - last) > 200 else "L"}{x:.1f} {y:.1f}'
            last = x
            if k == 0 and step == 232:
                station = (x, y)
        tracks.append(f'<path fill="none" stroke="{mix(t["high"], t["bg"], k * 0.34)}" stroke-width="{2.6 - k * 0.6}" d="{d}"/>')
    x, y = station
    return "".join(out + tracks[::-1]) + (
        f'<circle class="ping" cx="{x:.1f}" cy="{y:.1f}" r="16" fill="none" stroke="{t["peak"]}" stroke-width="2"/>'
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" fill="{t["peak"]}"/>')


def art_market_data(t):
    """The weekday schedule on a 24 hour line."""
    def at(hour):
        return 30 + hour * 15

    out = [f'<path stroke="{t["line"]}" stroke-width="2" d="M30 112H390"/>']
    out += [f'<path stroke="{t["line"]}" stroke-width="2" d="M{at(h)} 106v12"/>' for h in range(25)]
    for hour, label, height in ((8, "08:17", 46), (13, "13:17", 60), (21, "21:17", 74)):
        x = at(hour + 17 / 60)
        out.append(f'<path stroke="{t["high"]}" stroke-width="4" stroke-linecap="round" d="M{x:.1f} 112V{112 - height + 9}"/>'
                   f'<circle cx="{x:.1f}" cy="{112 - height}" r="7" fill="{t["peak"]}"/>')
        out.append(text(label, x, 140, 15, t["ink"], "Bold", "middle"))
    out.append(text("UTC", 30, 140, 15, t["mute"]))
    return "".join(out)


def art_options(t):
    """Time value of an option running out on its last day."""
    pts = [(28 + 340 * i / 80, 128 - 92 * math.sqrt(1 - i / 80)) for i in range(81)]
    curve = "L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
    bars = "".join(f'<path stroke="{t["low"]}" stroke-width="3" opacity=".55" d="M{x:.1f} {y + 5:.1f}V128"/>'
                   for x, y in pts[::4] if y < 121)
    return (f'{bars}<path stroke="{t["line"]}" stroke-width="2" d="M28 128H392"/>'
            f'<path fill="none" stroke="{t["high"]}" stroke-width="3" d="M{curve}"/>'
            f'<circle cx="368" cy="128" r="6" fill="{t["peak"]}"/>'
            + text("Time value", 150, 40, 15, t["mute"]) + text("Expiry", 368, 150, 15, t["ink"], "Bold", "middle"))


def art_markets(t):
    """Four markets feeding one engine."""
    out = []
    for i, name in enumerate(("Futures", "Stocks", "Options", "Crypto")):
        y = 34 + i * 32
        out.append(text(name, 28, y + 5, 15, t["mute"]))
        out.append(f'<path fill="none" stroke="{mix(t["low"], t["high"], i / 3)}" stroke-width="3" d="M98 {y}H150C220 {y} 220 82 288 82"/>')
    return "".join(out) + (f'<path stroke="{t["peak"]}" stroke-width="3" d="M288 82H392"/>'
                           f'<rect x="272" y="54" width="56" height="56" rx="10" fill="{t["raised"]}" stroke="{t["high"]}" stroke-width="3"/>'
                           + text("Engine", 300, 132, 15, t["ink"], "Bold", "middle"))


def art_layers(t):
    """The layers of the Spring Boot service."""
    out = []
    for i, name in enumerate(("Repositories", "Services", "Controllers")):
        y = 112 - i * 34
        fill = mix(t["raised"], t["high"], (0.12, 0.42, 0.85)[i])
        out.append(f'<path fill="{fill}" stroke="{t["bg"]}" stroke-width="3" stroke-linejoin="round" d="M140 {y - 32}L240 {y}L140 {y + 32}L40 {y}Z"/>')
        out.append(f'<path stroke="{t["line"]}" stroke-width="2" d="M244 {y}H276"/>' + text(name, 286, y + 5, 15, t["ink"]))
    return "".join(out)


def art_loop(t):
    """The learning loop: evaluation feeds the next round."""
    cx, cy, r = 210, 80, 52
    out = [f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{t["low"]}" stroke-width="3"/>',
           f'<circle class="flow" cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{t["high"]}" stroke-width="5" '
           f'stroke-linecap="round" pathLength="100" stroke-dasharray="16 84"/>']
    for turn, name, anchor, dx, dy in ((0.125, "Features", "start", 16, 2), (0.375, "Inference", "start", 16, 10),
                                       (0.625, "Evaluation", "end", -16, 10), (0.875, "Ingestion", "end", -16, 2)):
        x, y = polar(cx, cy, r, turn)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="{t["peak"] if name == "Evaluation" else t["ink"]}"/>')
        out.append(text(name, x + dx, y + dy, 15, t["ink"], anchor=anchor))
    return "".join(out)


CARDS = {
    "iss-tracker": ("ISS live tracker", "Live map of the space station, refreshed every 2 seconds", art_iss),
    "stock-market-data": ("stock-market-data", "Collects market data three times each weekday with GitHub Actions", art_market_data),
    "odte-spy-bot": ("odte-spy-bot", "Backtests and paper-trades same-day SPY options", art_options),
    "trading-system": ("trading-system", "One automated engine being built for four markets", art_markets),
    "trading-system-backend": ("trading-system-backend", "Java and Spring Boot service behind the trading dashboard", art_layers),
    "openclaw": ("openclaw-trading-system", "Ranks likely top gainers, then learns from the result", art_loop),
}
CARD_STYLE = {
    "iss-tracker": ".ping{transform-box:fill-box;transform-origin:center;animation:p 2s ease-out infinite}"
                   "@keyframes p{from{transform:scale(.4);opacity:1}to{transform:scale(1.5);opacity:0}}",
    "openclaw": ".flow{animation:f 6s linear infinite}@keyframes f{to{stroke-dashoffset:-100}}",
}


def card(name, t):
    title, line, art = CARDS[name]
    body = (f'<clipPath id="c"><path d="M0 14A14 14 0 0 1 14 0H406A14 14 0 0 1 420 14V158H0Z"/></clipPath>'
            f'<g clip-path="url(#c)">{art(t)}</g>'
            + text(title, 24, 192, 21, t["ink"], "Bold") + wrap(line, 24, 218, 16, t["mute"], 372, 21))
    return svg(420, 256, f"{title}: {line}", body, t["bg"], 14, CARD_STYLE.get(name, ""))


def main():
    if "--fetch" in sys.argv:
        DATA.write_text(json.dumps(fetch()) + "\n")
    data = json.loads(DATA.read_text())
    for mode, t in THEMES.items():
        for name, draw in (("hero", hero), ("stats", stats), ("tools", tools)):
            (ASSETS / f"{name}-{mode}.svg").write_text(draw(data, t, False))
            (ASSETS / f"{name}-narrow-{mode}.svg").write_text(draw(data, t, True))
        for name in CARDS:
            (ASSETS / f"card-{name}-{mode}.svg").write_text(card(name, t))


if __name__ == "__main__":
    main()
