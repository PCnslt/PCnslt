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


def svg(w, h, title, body, t, style="", panel=True):
    """An image with a see-through background, on a faint glass panel if asked."""
    css = f"<style>{style}@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}</style>" if style else ""
    glass = (f'<defs><linearGradient id="glass" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{t["low"]}" stop-opacity=".26"/>'
             f'<stop offset=".55" stop-color="{t["low"]}" stop-opacity=".07"/><stop offset="1" stop-color="{t["high"]}" stop-opacity=".12"/></linearGradient></defs>'
             f'<rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="16" fill="url(#glass)" stroke="{t["low"]}" stroke-opacity=".35"/>') if panel else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img">'
            f'<title>{title}</title>{css}{glass}{body}</svg>\n')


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
            out.append(text(day.strftime("%b"), x, y + 5, 16, t["mute"], anchor="middle"))
    out.append(text(f'{data["total"]:,}', cx, cy + 5, inner * 0.34, t["ink"], "Display", "middle"))
    out.append(text("contributions", cx, cy + 29, 16, t["mute"], anchor="middle"))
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


def backdrop(t, w, h, cx, cy, size):
    """The turning squares and hexagon from the profile picture, with drifting stars."""
    out = []
    for i in range(70):
        x, y = (i * 0.61803 % 1) * w, (i * 0.75488 % 1) * h
        if (y < 150 if w == 600 else x < 520 and 130 < y < 430):
            continue  # keep stars off the text
        out.append(f'<circle class="star" style="animation-delay:{-(i * 0.37 % 5):.2f}s" cx="{x:.0f}" cy="{y:.0f}" r="{1 + i % 3 * 0.6:.1f}" fill="{t["high"]}"/>')
    spin = f'style="transform-origin:{cx}px {cy}px"'

    def polygon(sides, r, offset):
        return "L".join("{:.1f} {:.1f}".format(*polar(cx, cy, r, offset + i / sides)) for i in range(sides))

    line = f'fill="none" stroke="{t["high"]}" stroke-width="1.4"'
    out.append(f'<g class="slow" {spin}><path {line} stroke-opacity=".34" d="M{polygon(4, size, 0.125)}Z"/>'
               f'<path {line} stroke-opacity=".22" d="M{polygon(4, size * 0.86, 0)}Z"/></g>')
    nodes = "".join('<circle cx="{:.1f}" cy="{:.1f}" r="5" fill="{}"/>'.format(*polar(cx, cy, size * 0.96, i / 6), t["high"]) for i in range(6))
    out.append(f'<g class="back" {spin}><path {line} stroke-opacity=".3" d="M{polygon(6, size * 0.96, 0)}Z"/>'
               f'<path {line} stroke-opacity=".14" d="M{polygon(3, size * 0.96, 0)}ZM{polygon(3, size * 0.96, 0.5)}Z"/><g opacity=".7">{nodes}</g></g>')
    return "".join(out)


def wave(t, w, y, height, name="flow"):
    """See-through waves that slide sideways without a visible join."""
    out = []
    for i, (length, colour, opacity) in enumerate(((w / 2, t["low"], 0.28), (w / 3, t["high"], 0.16), (w / 4, t["high"], 0.10))):
        points = "L".join(f"{x} {y + i * 12 + (height / 2 - i * 5) * math.sin(2 * math.pi * x / length + i * 2):.1f}" for x in range(0, 2 * w + 1, 12))
        out.append(f'<path class="{name}" style="animation-duration:{11 + i * 5}s" fill="{colour}" fill-opacity="{opacity}" d="M{points}V{y + height + 60}H0Z"/>')
    return "".join(out)


FLOW = ".flow{animation:v 12s linear infinite}@keyframes v{to{transform:translateX(-50%)}}.flow{transform-box:fill-box}"
SPACE = (".slow{animation:t 60s linear infinite}.back{animation:t 80s linear infinite reverse}"
         ".star{animation:y 5s ease-in-out infinite alternate}@keyframes y{from{opacity:.1}to{opacity:.75}}")


def hero(data, t, narrow):
    title = f'Shawn R. {data["total"]:,} contributions in the past year, drawn as one ray for each day.'
    style = HERO_STYLE + SPACE
    if narrow:
        body = (backdrop(t, 600, 760, 300, 440, 292) + text("Shawn R.", 36, 74, 54, t["ink"], "Display")
                + text("I build", 38, 118, 25, t["mute"]) + words(118, 118, 27, t["high"])
                + year_ring(data, t, 300, 440, 112, 118) + text(updated(data), 300, 744, 19, t["mute"], anchor="middle"))
        return svg(600, 760, title, body, t, style, panel=False)
    body = (backdrop(t, 1200, 560, 880, 280, 272) + text("Shawn R.", 40, 214, 68, t["ink"], "Display")
            + text("I build", 44, 268, 27, t["mute"]) + words(130, 268, 29, t["high"]) + wrap(INTRO, 44, 318, 19, t["mute"], 440, 28)
            + text(updated(data), 44, 410, 16, t["mute"]) + year_ring(data, t, 880, 280, 104, 116))
    return svg(1200, 560, title, body, t, style, panel=False)


# ---------- stack-radar: every release of the past 30 days as a blip ----------

def radar(data, t, narrow):
    r = data["radar"]
    today = dt.datetime.fromisoformat(data["updated"]).date()
    week = sum(1 for d, *_ in r["releases"] if (today - dt.date.fromisoformat(d)).days <= 7)
    figures = [(week, "releases in the past 7 days"), (r["watched"], "tools watched"),
               (r["summaries"], "releases summarized by AI"), (r["commits"], "commits so far")]
    title = "stack-radar: " + "; ".join(f"{n} {label}" for n, label in figures) + "."
    w, h = (600, 970) if narrow else (1200, 536)
    cx, cy, R = (300, 262, 196) if narrow else (320, 268, 206)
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
        out.append(text(short.get(topic, topic), x, y + 6, 17, t["mute"], anchor=side))
        mine = [d for d, name, *_ in r["releases"] if name == topic]
        for k, date in enumerate(mine):
            age = max(0, (today - dt.date.fromisoformat(date)).days)
            turn = (i + 0.12 + 0.76 * ((k * 0.618) % 1)) * sector
            x, y = polar(cx, cy, 16 + (R - 24) * min(age, 30) / 30, turn)
            colour = t["peak"] if age <= 7 else t["high"]
            out.append(f'<circle class="blip" style="animation-delay:{9 * turn - 9:.2f}s" cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{colour}"/>')
    left, top = (40, 558) if narrow else (690, 96)
    step = 270 if narrow else 250
    for i, (number, label) in enumerate(figures):
        x, y = left + step * (i % 2), top + 92 * (i // 2)
        out.append(text(f"{number:,}", x, y, 38, t["ink"], "Bold") + text(label, x + 1, y + 27, 17, t["mute"]))
    top += 204
    out.append(text("Latest releases", left, top, 19, t["ink"], "Bold"))
    for i, (date, _, name, version) in enumerate(r["releases"][:5]):
        y = top + 38 + i * 34
        day = dt.date.fromisoformat(date)
        out.append(f'<g class="row" style="animation-delay:{i * 1.2}s">' + text(name, left, y, 17, t["ink"])
                   + text(version, w - (130 if narrow else 146), y, 17, t["mute"], anchor="end") + text(f"{day:%b} {day.day}", w - (40 if narrow else 56), y, 17, t["mute"], anchor="end") + "</g>")
    style = (TURN + ".blip{transform-box:fill-box;transform-origin:center;animation:l 9s linear infinite}"
             "@keyframes l{0%{opacity:1;transform:scale(1.9)}22%{opacity:.8;transform:none}100%{opacity:.38;transform:none}}"
             ".row{animation:r 6s ease-in-out infinite}@keyframes r{0%,24%,100%{opacity:1}12%{opacity:.35}}")
    return svg(w, h, title, "".join(out), t, style)


# ---------- the year as a skyline, one tower for each day ----------

def skyline(data, t, narrow):
    days = data["days"]
    peak_date, peak = max(days, key=lambda d: d[1])
    busiest = dt.date.fromisoformat(peak_date)
    figures = [(str(sum(1 for _, n in days if n)), "days with a contribution"),
               (f"{sum(n for _, n in days[-7:]):,}", "in the past 7 days"),
               (f"{peak:,}", f"on the busiest day, {busiest:%b} {busiest.day}"), (str(data["repos"]), "public repositories")]
    ranked = sorted(data["languages"].items(), key=lambda kv: (-kv[1], kv[0]))[:6]
    title = ("Past year: " + "; ".join(f"{a} {b}" for a, b in figures)
             + ". Repositories by main language: " + ", ".join(f"{k} {v}" for k, v in ranked) + ".")
    if narrow:
        days = days[-26 * 7:]
    w, h = (600, 900) if narrow else (1200, 640)
    a, b, x0, y0, tall = (17, 8, 130, 300, 110) if narrow else (18.4, 6.6, 150, 150, 130)
    first = dt.date.fromisoformat(days[0][0])
    shift = (first.weekday() + 1) % 7
    weeks, months = {}, []
    for i, (date, n) in enumerate(days):
        week, row = divmod(i + shift, 7)
        share = math.log1p(n) / math.log1p(peak)
        x, y, up = x0 + (week - row) * a, y0 + (week + row) * b, 2 + tall * share
        ga, gb = a * 0.86, b * 0.86
        top = t["peak"] if date == peak_date else mix(t["low"], t["high"], share) if n else t["low"]
        faces = ((0.95, f"M{x:.1f} {y - gb - up:.1f}l{ga:.1f} {gb:.1f}l{-ga:.1f} {gb:.1f}l{-ga:.1f} {-gb:.1f}Z"),
                 (0.5, f"M{x - ga:.1f} {y - up:.1f}l{ga:.1f} {gb:.1f}v{up:.1f}l{-ga:.1f} {-gb:.1f}Z"),
                 (0.3, f"M{x + ga:.1f} {y - up:.1f}l{-ga:.1f} {gb:.1f}v{up:.1f}l{ga:.1f} {-gb:.1f}Z"))
        weeks.setdefault(week, []).append("".join(
            f'<path fill="{top}" fill-opacity="{o if n else o * 0.28:.2f}" d="{d}"/>' for o, d in (faces if n else faces[:1])))
        if date.endswith("-15"):
            months.append(text(f"{dt.date.fromisoformat(date):%b}", x0 + (week - 7.6) * a, y0 + (week + 7.6) * b + 12, 15, t["mute"], anchor="end"))
    out = [f'<g class="rise" style="animation-delay:{week * 0.09:.2f}s">{"".join(towers)}</g>' for week, towers in weeks.items()] + months
    for i, (number, label) in enumerate(figures):
        x, y = (36 + 280 * (i % 2), 62 + 84 * (i // 2)) if narrow else (640 + 270 * (i % 2), 62 + 84 * (i // 2))
        out.append(text(number, x, y, 36, t["ink"], "Bold") + text(label, x + 1, y + 26, 17, t["mute"]))
    left, top, longest = (36, 716, 330) if narrow else (44, 456, 190)
    out.append(text("Repositories by main language", left, top - 16, 17, t["ink"], "Bold"))
    for i, (name, count) in enumerate(ranked):
        y = top + 12 + i * 27
        length = longest * count / ranked[0][1]
        out.append(text(name, left, y + 5, 16, t["mute"]))
        out.append(f'<rect class="bar" style="animation-delay:{i * 0.25}s" x="{left + 150}" y="{y - 5}" width="{length:.1f}" height="10" rx="3" '
                   f'fill="{t["high"]}" fill-opacity=".7"/>' + text(str(count), left + 160 + length, y + 5, 16, t["ink"], "Bold"))
    style = (".rise{animation:q 5s ease-in-out infinite}@keyframes q{0%,26%,100%{transform:none}13%{transform:translateY(-13px)}}"
             ".bar{transform-box:fill-box;transform-origin:left;animation:b 7s cubic-bezier(.2,.7,.2,1) infinite backwards}"
             "@keyframes b{0%{transform:scaleX(.02)}16%,94%{transform:none}100%{transform:scaleX(.02)}}")
    return svg(w, h, title, "".join(out), t, style)


def footer(_, t, narrow):
    w = 600 if narrow else 1200
    return svg(w, 110, "Waves", f'<defs><linearGradient id="f" x1="0" x2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".2" stop-color="#fff"/>'
               f'<stop offset=".8" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient><mask id="fade"><rect width="{w}" height="110" fill="url(#f)"/></mask></defs>'
               f'<g mask="url(#fade)">{wave(t, w, 40, 50)}</g>', t, FLOW, panel=False)


# ---------- tools ----------

TOOLS = [("openjdk", "Java"), ("springboot", "Spring Boot"), ("python", "Python"), ("pandas", "Pandas"),
         ("typescript", "TypeScript"), ("angular", "Angular"), ("docker", "Docker"), ("githubactions", "GitHub Actions")]


def tools(_, t, narrow):
    per_row, w = (4, 600) if narrow else (8, 1200)
    step = (w - 40) / per_row
    out = []
    for i, (slug, label) in enumerate(TOOLS):
        x, y = 20 + step * (i % per_row + 0.5), 24 + 116 * (i // per_row)
        d = re.search(r' d="([^"]+)"', (ASSETS / "icons" / f"{slug}.svg").read_text()).group(1)
        out.append(f'<g class="hop" style="animation-delay:{i * 0.22:.2f}s"><path transform="translate({x - 20:.1f} {y})scale(1.66)" fill="{t["high"]}" fill-opacity=".85" d="{d}"/></g>')
        out.append(text(label, x, y + 68, 16, t["mute"], anchor="middle"))
    return svg(w, 232 if narrow else 112, "Tools: " + ", ".join(l for _, l in TOOLS), "".join(out), t,
               ".hop{animation:h 4s ease-in-out infinite}@keyframes h{0%,24%,100%{transform:none}12%{transform:translateY(-10px)}}", panel=False)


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
        out.append(text(label, x, 140, 13, t["ink"], "Bold", "middle"))
    out.append(text("UTC", 30, 140, 13, t["mute"]))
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
        out.append(text(name, 28, y + 5, 13, t["mute"]))
        out.append(f'<path fill="none" stroke="{mix(t["low"], t["high"], i / 3)}" stroke-width="3" d="M98 {y}H150C220 {y} 220 82 288 82"/>'
                   f'<path class="pulse" style="animation-delay:{-i * 0.7:.1f}s" fill="none" stroke="{t["ink"]}" stroke-width="4" stroke-linecap="round" '
                   f'pathLength="100" stroke-dasharray="8 92" d="M98 {y}H150C220 {y} 220 82 288 82"/>')
    return "".join(out) + (f'<path stroke="{t["peak"]}" stroke-width="3" d="M288 82H392"/>'
                           f'<path class="pulse" stroke="{t["ink"]}" stroke-width="4" stroke-linecap="round" pathLength="100" stroke-dasharray="14 86" d="M328 82H392"/>'
                           f'<rect x="272" y="54" width="56" height="56" rx="10" fill="{t["raised"]}" stroke="{t["high"]}" stroke-width="3"/>'
                           + text("Engine", 300, 132, 13, t["ink"], "Bold", "middle"))


def art_layers(t):
    """The layers of the Spring Boot service."""
    out = []
    for i, name in enumerate(("Repositories", "Services", "Controllers")):
        y = 112 - i * 34
        fill = mix(t["raised"], t["high"], (0.12, 0.42, 0.85)[i])
        out.append(f'<path class="lift" style="animation-delay:{(2 - i) * 0.45:.2f}s" fill="{fill}" fill-opacity=".62" stroke="{t["high"]}" stroke-opacity=".6" stroke-width="1.5" stroke-linejoin="round" d="M140 {y - 32}L240 {y}L140 {y + 32}L40 {y}Z"/>')
        out.append(f'<path stroke="{t["line"]}" stroke-width="2" d="M244 {y}H276"/>' + text(name, 286, y + 5, 13, t["ink"]))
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
            + text(title, 24, 186, 16.5, t["ink"], "Bold") + wrap(line, 24, 208, 13.5, t["mute"], 340, 18))
    return svg(420, 244, f"{title}: {line}", body, t, CARD_STYLE.get(name, ""))


def main():
    if "--fetch" in sys.argv:
        DATA.write_text(json.dumps(fetch()) + "\n")
    data = json.loads(DATA.read_text())
    BUILD.mkdir(exist_ok=True)
    for mode, t in THEMES.items():
        for name, draw in (("hero", hero), ("radar", radar), ("skyline", skyline), ("tools", tools), ("footer", footer)):
            (BUILD / f"{name}-{mode}.svg").write_text(draw(data, t, False))
            (BUILD / f"{name}-narrow-{mode}.svg").write_text(draw(data, t, True))
        for name in CARDS:
            (BUILD / f"card-{name}-{mode}.svg").write_text(card(name, t))


if __name__ == "__main__":
    main()
