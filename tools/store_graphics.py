#!/usr/bin/env python3
"""Draws the Play Store graphics for Meridian from the real res/raw/watchface.xml.

    python3 tools/store_graphics.py              everything
    python3 tools/store_graphics.py 03 feature   only the outputs whose name contains a word

Writes into play-store/graphics/:
    phone-screenshots/01..08-*.png   1080 x 1920, captioned, for the phone screenshot slots
    feature-graphic.png              1024 x 500
    icon-512.png                     512 x 512, cut from the first Wear OS screenshot

The faces in the phone screenshots and the feature graphic are drawn by
tools/wff_preview.py, which evaluates the real WFF expressions, so they show what the
face shows; fonts and anti-aliasing are the desktop's. The Wear OS screenshots in
play-store/graphics/wear-os-screenshots are real captures from the Wear OS emulator and
are not made here.

Needs Google Chrome (rasteriser). Roboto is taken from the Android SDK when found.
"""
import base64
import math
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wff_preview as wp  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "play-store" / "graphics"
AUTUMN, WINTER = "2026-09-23", "2026-12-20"   # a 12 hour day, and a short one for the snow

wp.ICONS.update({   # stand-ins for provider icons, drawn in a 24 x 24 box
    "heart": '<path d="M12 21.2s-8-4.9-10-9.9C.6 7.6 2.9 4 6.6 4c2.1 0 3.8 1.1 5.4 3.2C13.6 5.1 15.3 4 17.4 4 '
             '21.1 4 23.4 7.6 22 11.3c-2 5-10 9.9-10 9.9z"/>',
    "sun": '<circle cx="12" cy="12" r="5"/>' + "".join(
        f'<rect x="11" y="0.8" width="2" height="4" rx="1" transform="rotate({a} 12 12)"/>' for a in range(0, 360, 45)),
    "cloud": '<path d="M6.5 19.5a5 5 0 0 1-.7-9.95A6.7 6.7 0 0 1 18.7 9.8 4.9 4.9 0 0 1 18.3 19.5z"/>',
    "rain": '<path d="M6.5 15a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 17.5 6.3 4.4 4.4 0 0 1 17.2 15z"/>'
            '<rect x="7" y="17" width="2" height="5" rx="1" transform="rotate(18 8 19.5)"/>'
            '<rect x="11.5" y="17" width="2" height="5" rx="1" transform="rotate(18 12.5 19.5)"/>'
            '<rect x="16" y="17" width="2" height="5" rx="1" transform="rotate(18 17 19.5)"/>',
    "snow": '<path d="M6.5 15a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 17.5 6.3 4.4 4.4 0 0 1 17.2 15z"/>'
            '<circle cx="7.5" cy="19" r="1.5"/><circle cx="12.5" cy="20.5" r="1.5"/><circle cx="17" cy="19" r="1.5"/>',
    "bolt": '<path d="M6.5 14a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 17.5 5.3 4.4 4.4 0 0 1 17.2 14z"/>'
            '<path d="M12.5 13l-4 6h3l-1.5 4.5 5-7h-3l1.5-3.5z"/>',
    "moon": '<path d="M20.5 14.8A9 9 0 0 1 9.2 3.5 9 9 0 1 0 20.5 14.8z"/>',
})


# --------------------------------------------------------------------------
# Faces
# --------------------------------------------------------------------------
WF = None
_uid = 0


def face(time, date=AUTUMN, weather=8, top=("21°", "sun"), second=3.0, ambient=False, **settings):
    """SVG fragment of the face at that moment, 450 x 450 units, and its data sources."""
    global WF, _uid
    if WF is None:
        assert "DEMO BUILD" not in wp.XML_PATH.read_text(encoding="utf-8")[:6000], (
            "watchface.xml is a --demo-weather build; run tools/generate_watchface.py again without the flag")
        WF = wp.use_face(ET.parse(wp.XML_PATH).getroot())
    _uid += 1
    common = dict(weather=weather, **settings)
    env = wp.make_env(date=date, time=time, second=second, memory=wp.warm_memory(date, time, **common), **common)
    text, icon = top
    env["_slots"]["0"] = {"type": "SHORT_TEXT", "TEXT": text, "TITLE": None, "MONOCHROMATIC_IMAGE": icon}
    env["_slots"]["2"]["MONOCHROMATIC_IMAGE"] = None
    fragment, _ = wp.render_frame(WF, env, ambient=ambient, uid=f"g{_uid}")
    return fragment, env


def sun_xy(env):
    """Where the sun sits on the arc, in face units."""
    angle = math.radians(wp.evaluate(wp.find_transform(WF, "sun_disc", "angle"), env))
    return 225 + 204 * math.sin(angle), 225 - 204 * math.cos(angle)


def watch(fragment, cx, cy, d):
    """A plain round watch around the face: strap, case, crown, glass. d is the screen diameter."""
    global _uid
    _uid += 1
    u, s = f"w{_uid}", d / 450
    left, top, width, height = -300, -400, 610, 800
    return f'''<svg class="shadow" style="position:absolute;left:{cx + left * s:.1f}px;top:{cy + top * s:.1f}px"
 width="{width * s:.1f}" height="{height * s:.1f}" viewBox="{left} {top} {width} {height}">
<defs>
 <linearGradient id="{u}strap" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#14161a"/>
  <stop offset="0.18" stop-color="#2c3038"/><stop offset="0.82" stop-color="#2c3038"/><stop offset="1" stop-color="#14161a"/></linearGradient>
 <linearGradient id="{u}fade" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/>
  <stop offset="0.16" stop-color="#fff"/><stop offset="0.84" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
 <mask id="{u}mask"><rect x="{left}" y="{top}" width="{width}" height="{height}" fill="url(#{u}fade)"/></mask>
 <linearGradient id="{u}case" x1="0.15" x2="0.85" y1="0" y2="1"><stop offset="0" stop-color="#7d838f"/>
  <stop offset="0.35" stop-color="#3a3e47"/><stop offset="1" stop-color="#121317"/></linearGradient>
 <linearGradient id="{u}glass" x1="0.1" x2="0.6" y1="0.05" y2="0.7"><stop offset="0" stop-color="#fff" stop-opacity="0.16"/>
  <stop offset="0.45" stop-color="#fff" stop-opacity="0.03"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
</defs>
<g mask="url(#{u}mask)"><rect x="-132" y="{top}" width="264" height="{height}" fill="url(#{u}strap)"/>
 <rect x="-132" y="{top}" width="264" height="{height}" fill="none" stroke="#000" stroke-opacity="0.35" stroke-width="3"/></g>
<rect x="258" y="-36" width="34" height="72" rx="11" fill="url(#{u}case)" stroke="#000" stroke-opacity="0.5"/>
<circle r="268" fill="url(#{u}case)"/><circle r="268" fill="none" stroke="#fff" stroke-opacity="0.10" stroke-width="2"/>
<circle r="250" fill="#0a0b0d"/><circle r="250" fill="none" stroke="#000" stroke-opacity="0.6" stroke-width="3"/>
<g transform="translate(-225,-225)">{fragment}</g>
<circle r="225" fill="url(#{u}glass)"/>
</svg>'''


def ring(fragment, cx, cy, d, view="0 0 450 450"):
    """The face alone inside a thin dark rim. `view` crops it, for a close-up."""
    rim = d * 0.03
    return (f'<div class="ring shadow" style="left:{cx - d / 2 - rim:.1f}px;top:{cy - d / 2 - rim:.1f}px;'
            f'width:{d}px;height:{d}px;border-width:{rim:.1f}px">'
            f'<svg width="{d}" height="{d}" viewBox="{view}">{fragment}</svg></div>')


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
def fonts():
    """@font-face rules for Roboto from the Android SDK, embedded so that Chrome needs no file access."""
    props = ROOT / "local.properties"
    sdk = next((line.split("=", 1)[1].strip() for line in props.read_text().splitlines()
                if line.startswith("sdk.dir=")), "") if props.exists() else ""
    rules = []
    for weight, name in ((300, "Light"), (400, "Regular"), (500, "Medium"), (700, "Bold"), (900, "Black")):
        found = sorted(Path(sdk).glob(f"platforms/*/data/fonts/Roboto-{name}.ttf")) if sdk else []
        if found:
            data = base64.b64encode(found[-1].read_bytes()).decode()
            rules.append(f"@font-face{{font-family:Roboto;font-weight:{weight};"
                         f"src:url(data:font/ttf;base64,{data}) format('truetype')}}")
    return "".join(rules)


CSS = """
body{margin:0}
.page{position:relative;overflow:hidden;font-family:Roboto,'Helvetica Neue',Arial,sans-serif;color:#fff}
.words{position:absolute;left:84px;right:84px;top:116px}
.head{font-weight:700;font-size:94px;line-height:1.04;letter-spacing:-1.8px}
.sub{font-weight:400;font-size:42px;line-height:1.3;margin-top:30px;color:rgba(255,255,255,.84)}
.shadow{filter:drop-shadow(0 28px 44px rgba(0,0,0,.45))}
.ring{position:absolute;border-radius:50%;border-style:solid;border-color:#0c0d10;background:#000;overflow:hidden;
      box-shadow:0 0 0 2px rgba(255,255,255,.16)}
.ring svg{display:block;border-radius:50%}
.tag{position:absolute;transform:translateX(-50%);text-align:center;white-space:nowrap;font-weight:500;font-size:34px}
.tag small{display:block;font-weight:400;font-size:27px;color:rgba(255,255,255,.72);margin-top:4px}
.chip{position:absolute;transform:translate(-50%,-50%);padding:16px 28px;border-radius:40px;white-space:nowrap;
      background:rgba(16,20,36,.62);border:2px solid rgba(255,255,255,.42);font-weight:500;font-size:34px;
      text-align:center;line-height:1.2}
.chip small{display:block;font-weight:400;font-size:26px;color:rgba(255,255,255,.78)}
.glow{position:absolute;border-radius:50%;transform:translate(-50%,-50%)}
.foot{position:absolute;left:0;right:0;bottom:64px;text-align:center;font-weight:500;font-size:30px;
      letter-spacing:5px;color:rgba(255,255,255,.62)}
.note{position:absolute;left:84px;right:84px;text-align:center;font-size:36px;line-height:1.35;color:rgba(255,255,255,.86)}
"""


def shoot(name, width, height, background, body):
    out = OUT / name
    out.parent.mkdir(parents=True, exist_ok=True)
    html = (f'<!doctype html><html><head><meta charset="utf-8"><style>{fonts()}{CSS}</style></head><body>'
            f'<div class="page" style="width:{width}px;height:{height}px;background:{background}">{body}</div>'
            f'</body></html>')
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run([wp.CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=1", "--virtual-time-budget=4000",
                        f"--window-size={width},{height}", f"--screenshot={out}", page.as_uri()],
                       check=True, capture_output=True)
    # Play rejects screenshots with an alpha channel.
    subprocess.run(["magick", str(out), "-background", "black", "-alpha", "remove", "-alpha", "off",
                    f"PNG24:{out}"], check=True)
    print(f"wrote {out.relative_to(ROOT)}")


def words(head, sub):
    return f'<div class="words"><div class="head">{head}</div><div class="sub">{sub}</div></div>'


def glow(cx, cy, d, colour="255,255,255", strength=0.20):
    return (f'<div class="glow" style="left:{cx}px;top:{cy}px;width:{d}px;height:{d}px;background:'
            f'radial-gradient(closest-side,rgba({colour},{strength}),rgba({colour},0))"></div>')


def tag(cx, y, text, small=""):
    return f'<div class="tag" style="left:{cx}px;top:{y}px">{text}{f"<small>{small}</small>" if small else ""}</div>'


def chip(cx, cy, text, small=""):
    return f'<div class="chip" style="left:{cx}px;top:{cy}px">{text}{f"<small>{small}</small>" if small else ""}</div>'


def lines(width, height, segments):
    """Thin leader lines with a dot at the far end: (x1, y1, x2, y2)."""
    body = "".join(f'<line x1="{a:.1f}" y1="{b:.1f}" x2="{c:.1f}" y2="{d:.1f}"/><circle cx="{c:.1f}" cy="{d:.1f}" r="7"/>'
                   for a, b, c, d in segments)
    return (f'<svg style="position:absolute;left:0;top:0" width="{width}" height="{height}" fill="#fff" '
            f'stroke="#fff" stroke-width="3" stroke-opacity="0.85">{body}</svg>')


FOOT = '<div class="foot">MERIDIAN &nbsp;·&nbsp; WATCH FACE FOR WEAR OS</div>'
W, H = 1080, 1920


def phone(name, background, body):
    shoot(f"phone-screenshots/{name}.png", W, H, background, body + FOOT)


def p01_hero():
    fragment, _ = face("10:08")
    phone("01-a-sky-that-follows-the-sun", "linear-gradient(180deg,#0f3f86 0%,#2f7fd6 45%,#9fd0f5 100%)",
          words("A sky that<br>follows the sun", "Meridian paints the sky as it is outside, from first light to starlight.")
          + glow(540, 1190, 1500) + watch(fragment, 540, 1190, 760))


def p02_day():
    big, _ = face("18:05", weather=1, top=("17°", "sun"))
    body = (words("Sunrise to starlight", "Six sky colours fade into each other as the day goes by.")
            + glow(540, 1010, 1300, "255,190,120", 0.22) + watch(big, 540, 1010, 620))
    moments = [("06:36", "Sunrise", 1, ("9°", "sun")), ("10:08", "Day", 8, ("18°", "sun")),
               ("18:05", "Golden hour", 1, ("17°", "sun")), ("18:52", "Dusk", 1, ("15°", "moon")),
               ("22:15", "Night", 1, ("11°", "moon"))]
    for k, (time, label, weather, top) in enumerate(moments):
        fragment, _ = face(time, weather=weather, top=top)
        cx = 124 + k * 208
        body += ring(fragment, cx, 1600, 176) + tag(cx, 1708, label, time)
    phone("02-sunrise-to-starlight", "linear-gradient(180deg,#141a44 0%,#5a3a72 48%,#d4744a 82%,#f1a35c 100%)", body)


def p03_weather():
    body = words("Weather you<br>can see", "Rain, snow, fog, wind, clouds and lightning move across the face.")
    cells = [("14:06", AUTUMN, 6, ("12°", "rain"), 3.0, "Rain", "lighter or heavier with the forecast"),
             ("12:40", WINTER, 7, ("-3°", "snow"), 3.0, "Snow", "three layers drifting down"),
             ("20:25", AUTUMN, 9, ("14°", "bolt"), 24.03, "Thunderstorm", "the sky lights up"),
             ("07:20", AUTUMN, 3, ("8°", "cloud"), 3.0, "Fog", "banks sliding past")]
    for k, (time, date, weather, top, second, label, small) in enumerate(cells):
        fragment, _ = face(time, date=date, weather=weather, top=top, second=second)
        cx, cy = 290 + (k % 2) * 500, 760 + (k // 2) * 590
        body += ring(fragment, cx, cy, 430) + tag(cx, cy + 244, label, small)
    phone("03-weather-you-can-see", "linear-gradient(180deg,#101826 0%,#263447 55%,#4a6076 100%)", body)


def p04_sun_times():
    fragment, env = face("11:20", top=("19°", "sun"))
    cx, cy, d = 540, 1250, 760
    s = d / 450
    sx, sy = sun_xy(env)
    at = lambda x, y: (cx + (x - 225) * s, cy + (y - 225) * s)
    rise, sset, sun = at(131, 74), at(319, 74), at(sx, sy - 16)
    body = (words("Your real sunrise<br>and sunset",
                  "Read from your watch, for where you are. The sun climbs the arc between them.")
            + glow(cx, cy, 1450) + watch(fragment, cx, cy, d)
            + lines(W, H, [(170, 690, *rise), (540, 690, *sun), (910, 690, *sset)])
            + chip(170, 650, "Sunrise", "today") + chip(540, 650, "The sun", "where it is now")
            + chip(910, 650, "Sunset", "today"))
    phone("04-real-sunrise-and-sunset", "linear-gradient(180deg,#0b2f6b 0%,#2a74c9 50%,#8cc3ef 100%)", body)


def p05_complications():
    fragment, _ = face("18:20", weather=14, top=("72", "heart"))
    cx, cy, d = 540, 1090, 740
    s = d / 450
    at = lambda x, y: (cx + (x - 225) * s, cy + (y - 225) * s)
    top, left, right = at(225, 44), at(171, 398), at(279, 398)
    body = (words("Three complications,<br>your choice", "Heart rate, steps, weather, battery, next event: pick any your watch offers.")
            + glow(cx, cy, 1450, "255,200,150", 0.2) + watch(fragment, cx, cy, d)
            + lines(W, H, [(540, 640, *top), (250, 1600, *left), (830, 1600, *right)])
            + chip(540, 596, "Heart rate", "top slot") + chip(250, 1648, "Steps", "bottom left")
            + chip(830, 1648, "Battery", "bottom right"))
    phone("05-three-complications", "linear-gradient(180deg,#1a1d4a 0%,#63406f 50%,#cf7a55 100%)", body)


def p06_night():
    fragment, _ = face("22:15", weather=1, top=("11°", "moon"), moon=3)
    body = (words("A night sky with<br>the real moon", "Stars come out after dusk and the moon shows tonight's phase.")
            + glow(540, 1060, 1400, "150,160,255", 0.16) + watch(fragment, 540, 1060, 680))
    for k, (phase, label) in enumerate([(1, "Crescent"), (2, "First quarter"), (4, "Full moon"), (6, "Last quarter")]):
        close, _ = face("22:15", weather=1, top=("11°", "moon"), moon=phase)
        cx = 156 + k * 256
        body += ring(close, cx, 1600, 170, view="66 100 56 56") + tag(cx, 1706, label)
    phone("06-night-sky-and-moon", "linear-gradient(180deg,#05060f 0%,#141838 55%,#33305c 100%)", body)


def p07_ambient():
    active, _ = face("10:08")
    ambient, _ = face("10:08", ambient=True)
    body = (words("Always on,<br>easy on the battery", "A dim outline in ambient mode. No app on your phone, no tracking, no ads.")
            + watch(ambient, 430, 1140, 640)
            + lines(W, H, [(430, 650, 430, 760), (850, 1290, 850, 1356)])
            + chip(430, 610, "Ambient", "under 5% of pixels lit")
            + ring(active, 850, 1520, 300) + chip(850, 1260, "Active"))
    phone("07-always-on", "linear-gradient(180deg,#000 0%,#0a0c12 60%,#161a24 100%)", body)


def p08_styles():
    body = words("Three styles", "Vivid, Muted or Mono. Change it on the watch, along with the sun arc and weather motion.")
    cells = [("0", "Vivid", 540, 800, 540), ("1", "Muted", 285, 1420, 440), ("2", "Mono", 795, 1420, 440)]
    for style, label, cx, cy, d in cells:
        fragment, _ = face("18:05", weather=1, top=("17°", "sun"), style=style)
        body += ring(fragment, cx, cy, d) + tag(cx, cy + d / 2 + 28, label)
    phone("08-three-styles", "linear-gradient(180deg,#14161b 0%,#262a33 60%,#3a3f4b 100%)", body)


def feature():
    night, _ = face("22:15", weather=1, top=("11°", "moon"))
    golden, _ = face("18:05", weather=1, top=("17°", "sun"))
    day, _ = face("10:08")
    body = ('<div style="position:absolute;left:64px;top:150px">'
            '<div style="font-weight:700;font-size:92px;letter-spacing:-2px;line-height:1">Meridian</div>'
            '<div style="font-weight:400;font-size:31px;margin-top:22px;color:rgba(255,255,255,.9)">A sky that follows the sun</div>'
            '<div style="font-weight:500;font-size:21px;margin-top:26px;letter-spacing:3px;color:rgba(255,255,255,.7)">'
            'WATCH FACE FOR WEAR OS</div></div>'
            + glow(744, 250, 700, "255,220,170", 0.22)
            + ring(night, 566, 262, 176) + ring(day, 922, 262, 176) + ring(golden, 744, 250, 216))
    shoot("feature-graphic.png", 1024, 500,
          "linear-gradient(100deg,#0a0e2a 0%,#27306a 34%,#b2603f 68%,#f0a55c 100%)", body)


def icon():
    """The listing icon, cut from the first Wear OS screenshot.

    Google's rule for a single watch face (Wear OS quality guideline WO-G4): the icon is
    the face itself, round, centred and touching the edges, with nothing added. So this
    is the real capture with the corners outside the round screen made transparent.
    """
    source = OUT / "wear-os-screenshots" / "01-day-sunny.png"
    assert source.exists(), f"{source.relative_to(ROOT)} is missing: capture the Wear OS screenshots first"
    out = OUT / "icon-512.png"
    # Scaled a little past 512 and cropped, so that the dark rim of the round screen falls outside.
    subprocess.run(["magick", str(source), "-resize", "520x520", "-gravity", "center", "-crop", "512x512+0+0",
                    "+repage", "-alpha", "set",
                    "(", "-size", "512x512", "xc:black", "-fill", "white", "-draw", "circle 255.5,255.5 255.5,0", ")",
                    "-compose", "CopyOpacity", "-composite", f"PNG32:{out}"], check=True)
    print(f"wrote {out.relative_to(ROOT)}")


OUTPUTS = {"01": p01_hero, "02": p02_day, "03": p03_weather, "04": p04_sun_times, "05": p05_complications,
           "06": p06_night, "07": p07_ambient, "08": p08_styles, "feature": feature, "icon": icon}

if __name__ == "__main__":
    wanted = sys.argv[1:]
    for key, draw in OUTPUTS.items():
        if not wanted or any(word in key for word in wanted):
            draw()
