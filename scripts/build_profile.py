"""Draws every graphic on the profile page.

    python scripts/build_profile.py            redraw from data/profile.json
    python scripts/build_profile.py --fetch    refresh that file from GitHub first

--fetch needs GITHUB_TOKEN. The graphics go to build/, which the workflow
publishes on the graphics branch so that main keeps a short history. Text is converted to outlines because GitHub shows
these files as images, and images cannot load web fonts.
"""
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import uharfbuzz as hb

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
BUILD = ROOT / "build"
DATA = ROOT / "data" / "profile.json"
LOGIN = "PCnslt"
EASTERN = ZoneInfo("America/New_York")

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
        updated=dt.datetime.now(EASTERN).isoformat(timespec="minutes"),
        radar=fetch_radar(),
        total=calendar["totalContributions"],
        days=[[d["date"], d["contributionCount"]] for w in calendar["weeks"] for d in w["contributionDays"]],
        repos=user["repositories"]["totalCount"],
        languages=dict(sorted(languages.items(), key=lambda kv: (-kv[1], kv[0]))))


def fetch_radar():
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["git", "clone", "-q", f"https://github.com/{LOGIN}/stack-radar", folder], check=True)
        return read_radar(Path(folder))


def read_radar(folder):
    """Count what stack-radar has recorded, and list the past 30 days of releases."""
    projects = [json.loads(f.read_text()) for f in sorted(folder.glob("data/*/*.json"))]
    since = str(dt.datetime.now(EASTERN).date() - dt.timedelta(days=30))
    commits = subprocess.run(["git", "-C", str(folder), "rev-list", "--count", "HEAD"],
                             check=True, capture_output=True, text=True).stdout
    return dict(
        watched=len(projects), commits=int(commits),
        summaries=len(list(folder.glob("notes/*/*.md"))),
        topics=sorted({p["topic"] for p in projects}),
        releases=sorted(([r["date"], p["topic"], p["name"], r["version"]]
                         for p in projects for r in p["releases"] if r["date"] >= since), reverse=True))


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

def beam(cx, cy, r, mask):
    """A mask shaped like a radar beam that keeps turning."""
    slices = []
    for i in range(16):
        x1, y1 = polar(cx, cy, r, -(i + 1) / 100)
        x2, y2 = polar(cx, cy, r, -i / 100 + 0.0008)
        slices.append(f'<path fill="#fff" fill-opacity="{(1 - i / 16) ** 1.4:.2f}" d="M{cx} {cy}L{x1:.1f} {y1:.1f}A{r} {r} 0 0 1 {x2:.1f} {y2:.1f}Z"/>')
    return (f'<mask id="{mask}" maskUnits="userSpaceOnUse" x="{cx - r}" y="{cy - r}" width="{2 * r}" height="{2 * r}">'
            f'<g class="turn" style="transform-origin:{cx}px {cy}px">{"".join(slices)}</g></mask>')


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
           f'<circle class="glow" style="transform-origin:{cx}px {cy}px" cx="{cx}" cy="{cy}" r="{inner + 20}" fill="url(#g)"/>']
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
    lit = "".join("M{:.1f} {:.1f}L{:.1f} {:.1f}".format(
        *polar(cx, cy, inner, (i + 0.5) / n_days),
        *polar(cx, cy, inner + max(3, reach * math.log1p(n) / full), (i + 0.5) / n_days)) for i, (_, n) in enumerate(days))
    out.append(beam(cx, cy, inner + reach + 8, "b") + f'<path mask="url(#b)" stroke="{t["ink"]}" stroke-width="2.6" stroke-linecap="round" d="{lit}"/>')
    x, y = polar(cx, cy, inner + reach, 0)
    out.append(f'<g class="turn" style="transform-origin:{cx}px {cy}px"><path stroke="{t["peak"]}" stroke-width="2" d="M{cx} {cy - inner}V{y:.1f}"/></g>')
    for i, (date, _) in enumerate(days):
        day = dt.date.fromisoformat(date)
        if day.day == 15:
            x, y = polar(cx, cy, inner + reach + 24, (i + 0.5) / n_days)
            out.append(text(day.strftime("%b"), x, y + 6, 18, t["mute"], anchor="middle"))
    out.append(text(f'{data["total"]:,}', cx, cy + 6, inner * 0.46, t["ink"], "Display", "middle"))
    out.append(text("contributions", cx, cy + 32, 18, t["ink"], anchor="middle"))
    return "".join(out)


TURN = ".turn{animation:t 9s linear infinite}@keyframes t{to{transform:rotate(360deg)}}"
WORDS = ("web apps", "AI agents", "data pipelines", "test automation", "live trackers")
CYCLE = 3 * len(WORDS)
HERO_STYLE = (
    TURN + ".sweep{animation:s 2.2s cubic-bezier(.3,0,.2,1)}@keyframes s{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}"
    ".glow{animation:g 4.5s ease-in-out infinite alternate}@keyframes g{from{transform:scale(.86)}to{transform:scale(1.1)}}"
    f".word{{animation:w {CYCLE}s ease-out infinite backwards}}.later{{opacity:0}}"
    "@keyframes w{0%{opacity:0;transform:translateY(16px)}3%{opacity:1;transform:none}17%{opacity:1;transform:none}"
    "20%{opacity:0;transform:translateY(-12px)}100%{opacity:0}}")
INTRO = "Started in software testing, now going deep on Java and trying a bit of everything."


def words(x, y, size, fill):
    return "".join(f'<g class="word{" later" if i else ""}" style="animation-delay:{3 * i}s">{text(w, x, y, size, fill, "Display")}</g>'
                   for i, w in enumerate(WORDS))


def updated(data):
    when = dt.datetime.fromisoformat(data["updated"])
    return f"Updated {when:%B} {when.day}, {when:%I:%M %p} Eastern".replace(" 0", " ")


def hero(data, t, narrow):
    title = f'Shawn R. {data["total"]:,} contributions in the past year, drawn as one ray for each day.'
    if narrow:
        body = (text("Shawn R.", 38, 108, 88, t["ink"], "Display") + text("I build", 42, 172, 30, t["ink"])
                + words(41, 218, 42, t["high"]) + year_ring(data, t, 300, 510, 118, 128)
                + text(updated(data), 300, 822, 20, t["mute"], anchor="middle"))
        return svg(600, 850, title, body, t["bg"], 22, HERO_STYLE)
    body = (text("Shawn R.", 54, 178, 104, t["ink"], "Display") + text("I build", 60, 250, 32, t["ink"])
            + words(58, 304, 48, t["high"]) + wrap(INTRO, 60, 372, 22, t["mute"], 470, 31)
            + text(updated(data), 60, 500, 18, t["mute"]) + year_ring(data, t, 910, 280, 112, 122))
    return svg(1200, 560, title, body, t["bg"], 24, HERO_STYLE)


# ---------- stack-radar: every release of the past 30 days as a blip ----------

def radar(data, t, narrow):
    r = data["radar"]
    today = dt.datetime.fromisoformat(data["updated"]).date()
    week = sum(1 for d, *_ in r["releases"] if (today - dt.date.fromisoformat(d)).days <= 7)
    figures = [(week, "releases in the past 7 days"), (r["watched"], "tools watched"),
               (r["summaries"], "releases summarized by AI"), (r["commits"], "commits so far")]
    title = "stack-radar: " + "; ".join(f"{n} {label}" for n, label in figures) + "."
    w, h = (600, 1190) if narrow else (1200, 600)
    cx, cy, R = (300, 330, 200) if narrow else (330, 300, 208)
    out = [beam(cx, cy, R, "b"), f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="{t["high"]}" fill-opacity=".38" mask="url(#b)"/>']
    for days_ago in (10, 20, 30):
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{R * days_ago / 30:.0f}" fill="none" stroke="{t["line"]}" stroke-width="1.5"/>')
    sector = 1 / len(r["topics"])
    short = {"AWS & infrastructure": "AWS", "AI & LLMs": "AI", "Data & trading": "Data", "Java & Spring": "Java", "Robotics & drones": "Robotics"}
    for i, topic in enumerate(r["topics"]):
        x, y = polar(cx, cy, R, i * sector)
        out.append(f'<path stroke="{t["line"]}" stroke-width="1.5" d="M{cx} {cy}L{x:.1f} {y:.1f}"/>')
        x, y = polar(cx, cy, R + 22, (i + 0.5) * sector)
        side = "middle" if abs(x - cx) < 60 else "start" if x > cx else "end"
        out.append(text(short.get(topic, topic), x, y + 6, 19, t["ink"], anchor=side))
        mine = [d for d, name, *_ in r["releases"] if name == topic]
        for k, date in enumerate(mine):
            age = max(0, (today - dt.date.fromisoformat(date)).days)
            turn = (i + 0.12 + 0.76 * ((k * 0.618) % 1)) * sector
            x, y = polar(cx, cy, 16 + (R - 24) * min(age, 30) / 30, turn)
            colour = t["peak"] if age <= 7 else t["high"]
            out.append(f'<circle class="blip" style="animation-delay:{9 * turn - 9:.2f}s" cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{colour}"/>')
    left, top = (40, 640) if narrow else (680, 108)
    step = 270 if narrow else 250
    for i, (number, label) in enumerate(figures):
        x, y = left + step * (i % 2), top + 128 * (i // 2)
        out.append(text(f"{number:,}", x, y, 58, t["ink"], "Display") + wrap(label, x + 2, y + 32, 20, t["mute"], 215, 25))
    top += 272
    out.append(text("Latest releases", left, top, 24, t["ink"], "Bold"))
    for i, (date, _, name, version) in enumerate(r["releases"][:5]):
        y = top + 42 + i * 36
        day = dt.date.fromisoformat(date)
        out.append(f'<g class="row" style="animation-delay:{i * 1.2}s">' + text(name, left, y, 20, t["ink"])
                   + text(version, w - (130 if narrow else 146), y, 20, t["mute"], anchor="end") + text(f"{day:%b} {day.day}", w - (40 if narrow else 56), y, 20, t["mute"], anchor="end") + "</g>")
    style = (TURN + ".blip{transform-box:fill-box;transform-origin:center;animation:l 9s linear infinite}"
             "@keyframes l{0%{opacity:1;transform:scale(1.9)}22%{opacity:.8;transform:none}100%{opacity:.38;transform:none}}"
             ".row{animation:r 6s ease-in-out infinite}@keyframes r{0%,24%,100%{opacity:1}12%{opacity:.35}}")
    return svg(w, h, title, "".join(out), t["bg"], 24, style)


# ---------- the numbers ----------

BARS = (".bar{transform-box:fill-box;transform-origin:left;animation:b 7s cubic-bezier(.2,.7,.2,1) infinite backwards}"
        "@keyframes b{0%{transform:scaleX(.02)}16%,94%{transform:none}100%{transform:scaleX(.02)}}")


def stats(data, t, narrow):
    days = data["days"]
    peak_date, peak = max(days, key=lambda d: d[1])
    busiest = dt.date.fromisoformat(peak_date)
    figures = [
        (str(sum(1 for _, n in days if n)), "days with a contribution"),
        (f"{peak:,}", f"on the busiest day, {busiest:%B} {busiest.day}"),
        (f"{sum(n for _, n in days[-7:]):,}", "in the past 7 days"),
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
        out.append(f'<path class="bar" style="animation-delay:{i * 0.25}s" fill="{t["low"] if t is THEMES["dark"] else t["high"]}" '
                   f'd="M{bar_x} {y - 9}h{length - 4:.1f}a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H{bar_x}z"/>')
        out.append(text(str(count), bar_x + length + 12, y + 7, 20, t["ink"], "Bold"))
    return svg(w, h, title, "".join(out), t["bg"], 24, BARS)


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
        out.append(f'<g class="hop" style="animation-delay:{i * 0.22:.2f}s"><path transform="translate({x - 24:.1f} {y})scale(2)" fill="{t["high"]}" d="{d}"/></g>')
        out.append(text(label, x, y + 82, 18, t["ink"], anchor="middle"))
    return svg(w, 300 if narrow else 160, "Tools: " + ", ".join(l for _, l in TOOLS), "".join(out), t["bg"], 24,
               ".hop{animation:h 4s ease-in-out infinite}@keyframes h{0%,24%,100%{transform:none}12%{transform:translateY(-12px)}}")


# ---------- project cards: each picture shows how that project works ----------

def art_iss(t):
    """Three passes of a 51.6 degree orbit over a latitude and longitude grid."""
    out = [f'<path stroke="{t["line"]}" d="M{x} 0V158"/>' for x in range(35, 420, 35)]
    out += [f'<path stroke="{t["line"]}" d="M0 {y}H420"/>' for y in (26, 52, 78, 104, 130)]
    tilt, tracks, route = math.radians(51.6), [], ""
    for k in range(3):
        d, last = "", None
        for step in range(0, 361, 4):
            u = math.radians(step - 180)
            lat = math.degrees(math.asin(math.sin(tilt) * math.sin(u)))
            lon = math.degrees(math.atan2(math.cos(tilt) * math.sin(u), math.cos(u))) - step / 16 - 22.5 * k + 34
            x, y = ((lon + 180) % 360) / 360 * 420, 78 - lat * 1.12
            d += f'{"M" if last is None or abs(x - last) > 200 else "L"}{x:.1f} {y:.1f}'
            last = x
        route = route or d
        tracks.append(f'<path fill="none" stroke="{mix(t["high"], t["bg"], k * 0.34)}" stroke-width="{2.6 - k * 0.6}" d="{d}"/>')
    return "".join(out + tracks[::-1]) + (
        f'<g class="fly" style="offset-path:path(\'{route}\')"><circle class="ping" r="16" fill="none" stroke="{t["peak"]}" stroke-width="2"/>'
        f'<circle r="7" fill="{t["peak"]}"/></g>')


def art_market_data(t):
    """The weekday schedule on a 24 hour line."""
    def at(hour):
        return 30 + hour * 15

    out = [f'<path stroke="{t["line"]}" stroke-width="2" d="M30 112H390"/>']
    out += [f'<path stroke="{t["line"]}" stroke-width="2" d="M{at(h)} 106v12"/>' for h in range(25)]
    for hour, label, height in ((8, "08:17", 46), (13, "13:17", 60), (21, "21:17", 74)):
        x = at(hour + 17 / 60)
        out.append(f'<path stroke="{t["high"]}" stroke-width="4" stroke-linecap="round" d="M{x:.1f} 112V{112 - height + 9}"/>'
                   f'<circle class="hit" style="animation-delay:{hour / 3 - 8:.2f}s" cx="{x:.1f}" cy="{112 - height}" r="7" fill="{t["peak"]}"/>')
        out.append(text(label, x, 140, 15, t["ink"], "Bold", "middle"))
    out.append(text("UTC", 30, 140, 15, t["mute"]))
    out.append(f'<g class="day"><path stroke="{t["ink"]}" stroke-width="2" d="M30 22V112"/><circle cx="30" cy="112" r="5" fill="{t["ink"]}"/></g>')
    return "".join(out)


def art_translate(t):
    """A document going in and coming back in another language."""
    def page(x, colour, widths):
        lines = "".join(f'<path class="write" style="animation-delay:{i * 0.3 + (2 if x > 200 else 0):.1f}s" stroke="{colour}" stroke-width="5" '
                        f'stroke-linecap="round" d="M{x + 16} {48 + i * 17}h{w}"/>' for i, w in enumerate(widths))
        return f'<rect x="{x}" y="24" width="92" height="112" rx="8" fill="{t["raised"]}" stroke="{t["line"]}" stroke-width="2"/>{lines}'

    return (page(54, t["mute"], (58, 40, 54, 30, 48)) + page(274, t["high"], (44, 58, 34, 52, 26))
            + f'<path class="dash" fill="none" stroke="{t["peak"]}" stroke-width="3" stroke-linecap="round" stroke-dasharray="2 10" d="M160 80H262"/>'
            + f'<path fill="none" stroke="{t["peak"]}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" d="M252 70L263 80L252 90"/>')


def art_bowling(t):
    """A strike, over and over."""
    pins = []
    for row in range(4):
        for k in range(row + 1):
            x, y = 290 + row * 24, 80 + (k - row / 2) * 27
            pins.append(f'<g class="pin" style="--dx:{30 + row * 10}px;--dy:{(k - row / 2) * 34:.0f}px"><circle cx="{x}" cy="{y}" r="9" fill="{t["ink"]}"/>'
                        f'<circle cx="{x}" cy="{y}" r="4" fill="{t["peak"]}"/></g>')
    return (f'<path stroke="{t["line"]}" stroke-width="2" d="M0 24H420M0 136H420"/>'
            + "".join(f'<path fill="{t["line"]}" d="M{150 + 16 * abs(i)} {80 + 20 * i - 5}l14 5l-14 5z"/>' for i in (-2, -1, 0, 1, 2))
            + "".join(pins) + f'<g class="ball"><circle cx="60" cy="80" r="19" fill="{t["high"]}"/>'
            f'<circle cx="65" cy="74" r="2.5" fill="{t["bg"]}"/><circle cx="58" cy="72" r="2.5" fill="{t["bg"]}"/><circle cx="62" cy="81" r="2.5" fill="{t["bg"]}"/></g>')


def art_markets(t):
    """Four markets feeding one engine."""
    out = []
    for i, name in enumerate(("Futures", "Stocks", "Options", "Crypto")):
        y = 34 + i * 32
        out.append(text(name, 28, y + 5, 15, t["mute"]))
        out.append(f'<path fill="none" stroke="{mix(t["low"], t["high"], i / 3)}" stroke-width="3" d="M98 {y}H150C220 {y} 220 82 288 82"/>'
                   f'<path class="pulse" style="animation-delay:{-i * 0.7:.1f}s" fill="none" stroke="{t["ink"]}" stroke-width="4" stroke-linecap="round" '
                   f'pathLength="100" stroke-dasharray="8 92" d="M98 {y}H150C220 {y} 220 82 288 82"/>')
    return "".join(out) + (f'<path stroke="{t["peak"]}" stroke-width="3" d="M288 82H392"/>'
                           f'<path class="pulse" stroke="{t["ink"]}" stroke-width="4" stroke-linecap="round" pathLength="100" stroke-dasharray="14 86" d="M328 82H392"/>'
                           f'<rect x="272" y="54" width="56" height="56" rx="10" fill="{t["raised"]}" stroke="{t["high"]}" stroke-width="3"/>'
                           + text("Engine", 300, 132, 15, t["ink"], "Bold", "middle"))


def art_layers(t):
    """The layers of the Spring Boot service."""
    out = []
    for i, name in enumerate(("Repositories", "Services", "Controllers")):
        y = 112 - i * 34
        fill = mix(t["raised"], t["high"], (0.12, 0.42, 0.85)[i])
        out.append(f'<path class="lift" style="animation-delay:{(2 - i) * 0.45:.2f}s" fill="{fill}" stroke="{t["bg"]}" stroke-width="3" stroke-linejoin="round" d="M140 {y - 32}L240 {y}L140 {y + 32}L40 {y}Z"/>')
        out.append(f'<path stroke="{t["line"]}" stroke-width="2" d="M244 {y}H276"/>' + text(name, 286, y + 5, 15, t["ink"]))
    return "".join(out)


CARDS = {
    "iss-tracker": ("ISS live tracker", "Live map of the space station, refreshed every 2 seconds", art_iss),
    "stock-market-data": ("stock-market-data", "Collects market data three times each weekday with GitHub Actions", art_market_data),
    "document-translator": ("document-translator", "Java and Angular app that translates uploaded documents", art_translate),
    "cloud-gear": ("cloud-gear-be", "Spring Boot backend for a cloud services platform", art_layers),
    "bowling": ("bowling-game-scorer", "Python scoring library with an arcade page you can play", art_bowling),
    "trading-system": ("trading-system", "One automated engine being built for four markets", art_markets),
}
CARD_STYLE = {
    "iss-tracker": ".fly{offset-rotate:0deg;offset-distance:64%;animation:o 14s linear infinite}@keyframes o{from{offset-distance:0%}to{offset-distance:100%}}"
                   ".ping{animation:p 1.6s ease-out infinite}@keyframes p{from{transform:scale(.4);opacity:1}to{transform:scale(1.7);opacity:0}}",
    "stock-market-data": ".day{animation:d 8s linear infinite}@keyframes d{to{transform:translateX(360px)}}"
                         ".hit{transform-box:fill-box;transform-origin:center;animation:i 8s ease-out infinite}"
                         "@keyframes i{0%{transform:scale(2)}14%,100%{transform:none}}",
    "document-translator": ".dash{animation:a 1s linear infinite}@keyframes a{to{stroke-dashoffset:-12}}"
                           ".write{transform-box:fill-box;transform-origin:left;animation:e 6s ease-out infinite backwards}"
                           "@keyframes e{0%{transform:scaleX(0);opacity:0}8%,90%{transform:none;opacity:1}100%{transform:none;opacity:0}}",
    "cloud-gear": ".lift{animation:u 3.6s ease-in-out infinite}@keyframes u{0%,40%,100%{transform:none}20%{transform:translateY(-9px)}}",
    "bowling": ".ball{animation:k 4s ease-in infinite}@keyframes k{0%{transform:translateX(-90px)}40%{transform:translateX(212px)}55%,100%{transform:translateX(400px)}}"
               ".pin{animation:n 4s ease-out infinite}@keyframes n{0%,38%{transform:none;opacity:1}56%,90%{transform:translate(var(--dx),var(--dy));opacity:0}100%{transform:none;opacity:1}}",
    "trading-system": ".pulse{animation:f 2.8s linear infinite}@keyframes f{from{stroke-dashoffset:8}to{stroke-dashoffset:-92}}",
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
    BUILD.mkdir(exist_ok=True)
    for mode, t in THEMES.items():
        for name, draw in (("hero", hero), ("radar", radar), ("stats", stats), ("tools", tools)):
            (BUILD / f"{name}-{mode}.svg").write_text(draw(data, t, False))
            (BUILD / f"{name}-narrow-{mode}.svg").write_text(draw(data, t, True))
        for name in CARDS:
            (BUILD / f"card-{name}-{mode}.svg").write_text(card(name, t))


if __name__ == "__main__":
    main()
