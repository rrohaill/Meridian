#!/usr/bin/env python3
"""Approximate desktop renderer and checker for res/raw/watchface.xml.

It reads the real XML, evaluates the real WFF expressions with its own small
interpreter and draws the result as SVG (rasterised with headless Chrome). It
is not the Wear OS renderer: fonts, text metrics and anti-aliasing differ. It
exists to produce the preview image and to check the sun maths, the sky
cross-fades, text contrast and ambient lit pixels without a device.

    python3 tools/wff_preview.py render --tz Asia/Tokyo --date 2026-06-21 --time 18:40 --out /tmp/face.png
    python3 tools/wff_preview.py sheet  --date 2026-11-30 --out /tmp/day.png
    python3 tools/wff_preview.py motion --weather 5 --time 21:00 --out /tmp/snow.png
    python3 tools/wff_preview.py check

The device time zone is mocked with --tz; daylight saving time follows from it.

Needs Google Chrome (rasteriser) and ImageMagick's `magick` (pixel reads).
"""
import argparse
import datetime
import math
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
XML_PATH = ROOT / "watchface/src/main/res/raw/watchface.xml"
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
FONT = "Roboto, 'Google Sans', 'SF Pro Display', 'Helvetica Neue', Arial, sans-serif"
WEIGHTS = {"THIN": 100, "ULTRA_LIGHT": 200, "EXTRA_LIGHT": 200, "LIGHT": 300, "NORMAL": 400,
           "MEDIUM": 500, "SEMI_BOLD": 600, "BOLD": 700, "ULTRA_BOLD": 800, "EXTRA_BOLD": 800,
           "BLACK": 900, "EXTRA_BLACK": 900}

# --------------------------------------------------------------------------
# WFF expression interpreter
# --------------------------------------------------------------------------
TOKEN = re.compile(r'\s*(?:(\d*\.\d+|\d+)|"([^"]*)"|\[([A-Za-z0-9_.]+)\]|([A-Za-z_][A-Za-z0-9_]*)'
                   r'|(<=|>=|==|!=|&&|\|\||[-+*/%!<>?:(),]))')
FUNCS = {
    "round": lambda v: int(math.floor(v + 0.5)), "floor": math.floor, "ceil": math.ceil,
    "fract": lambda v: v - math.floor(v), "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan, "abs": abs, "sqrt": math.sqrt,
    "clamp": lambda v, lo, hi: max(lo, min(hi, v)), "pow": math.pow,
    "deg": math.degrees, "rad": math.radians,
    "div": lambda a, b: 0 if b == 0 else a / b,   # WFF defines x / 0 as 0
    "mod": math.fmod,
    # Only the whole-number pattern "#" is used by the face.
    "numberFormat": lambda pattern, v: str(int(math.floor(v + 0.5))),
    "subText": lambda text, start, end: str(text)[int(start):int(end)],
}


class Expr:
    """Recursive-descent parser for the subset of WFF expressions used here.

    The expression is translated once into a Python expression over `env`
    (the data sources) and `F` (the functions above), then cached.
    """

    def __init__(self, text):
        self.toks, pos = [], 0
        text = text.strip()
        while pos < len(text):
            m = TOKEN.match(text, pos)
            if not m:
                raise ValueError(f"bad token at {pos}: {text[pos:pos + 20]!r}")
            pos = m.end()
            num, string, source, word, op = m.groups()
            if num is not None:
                self.toks.append(("num", num))
            elif string is not None:
                self.toks.append(("str", string))
            elif source is not None:
                self.toks.append(("src", source))
            elif word is not None:
                self.toks.append(("word", word))
            else:
                self.toks.append(("op", op))
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else ("eof", None)

    def take(self, op=None):
        tok = self.peek()
        if op is not None and tok != ("op", op):
            raise ValueError(f"expected {op!r}, got {tok}")
        self.i += 1
        return tok

    def accept(self, *ops):
        tok = self.peek()
        if tok[0] == "op" and tok[1] in ops:
            self.i += 1
            return tok[1]
        return None

    def python(self):
        result = self.ternary()
        if self.peek()[0] != "eof":
            raise ValueError(f"trailing tokens from {self.peek()}")
        return result

    def ternary(self):
        cond = self.binary(0)
        if self.accept("?"):
            a = self.ternary()
            self.take(":")
            b = self.ternary()
            return f"({a} if {cond} else {b})"
        return cond

    LEVELS = [("||",), ("&&",), ("==", "!="), ("<", "<=", ">", ">="), ("+", "-"), ("*", "/", "%")]

    def binary(self, level):
        if level == len(self.LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        while True:
            op = self.accept(*self.LEVELS[level])
            if not op:
                return left
            right = self.binary(level + 1)
            if op == "||":
                left = f"(bool({left}) or bool({right}))"
            elif op == "&&":
                left = f"(bool({left}) and bool({right}))"
            elif op == "/":
                left = f'F["div"]({left}, {right})'
            elif op == "%":
                left = f'F["mod"]({left}, {right})'
            else:
                left = f"({left} {op} {right})"

    def unary(self):
        if self.accept("-"):
            return f"(-{self.unary()})"
        if self.accept("+"):
            return self.unary()
        if self.accept("!"):
            return f"(not {self.unary()})"
        return self.atom()

    def atom(self):
        kind, val = self.take()
        if kind == "num":
            return val
        if kind == "str":
            return repr(val)
        if kind == "src":
            return f"env[{val!r}]"   # KeyError on a misspelt data source
        if kind == "word":
            if val in ("null", "true", "false", "TRUE", "FALSE"):
                return {"null": "None", "true": "True", "TRUE": "True"}.get(val, "False")
            if val not in FUNCS:
                raise ValueError(f"unknown function {val}()")
            self.take("(")
            args = []
            if self.peek() != ("op", ")"):
                args.append(self.ternary())
                while self.accept(","):
                    args.append(self.ternary())
            self.take(")")
            return f'F[{val!r}]({", ".join(args)})'
        if (kind, val) == ("op", "("):
            inner = self.ternary()
            self.take(")")
            return f"({inner})"
        raise ValueError(f"unexpected token {kind} {val}")


_COMPILED = {}


def evaluate(text, env):
    code = _COMPILED.get(text)
    if code is None:
        code = _COMPILED[text] = compile(Expr(text).python(), "<wff>", "eval")
    return eval(code, {"F": FUNCS, "env": env})


SLOT_FIELDS = ("TEXT", "TITLE", "MONOCHROMATIC_IMAGE", "RANGED_VALUE_VALUE", "RANGED_VALUE_MIN",
               "RANGED_VALUE_MAX")


class Env(dict):
    """Data sources of one moment. [REFERENCE.name] is worked out on first use.

    A Reference publishes a transformed attribute of an element. The runtime reads it one
    drawn frame after it is written; this model reads the settled value.

    A Reference that reads itself is a memory: it sees the value it had a frame ago, which
    here is `_memory[name]`, what an earlier moment left behind (see `remembered`). With
    `_memory_works` false the memories stay at their defaults, as on a runtime that does
    not keep circular references up to date.
    """
    references = {}   # name -> (expression, default, slot id or None, complication type or None)
    memories = ()     # names of the References that read themselves

    def __missing__(self, key):
        if not key.startswith("REFERENCE."):
            raise KeyError(key)   # a misspelt data source
        name = key[len("REFERENCE."):]
        expression, default, slot, kind = self.references[name]
        if name in self.memories:
            if not self["_memory_works"]:
                self[key] = default
                return default
            self[key] = self["_memory"].get(name, default)   # the value of the frame before
        scope = self
        if slot is not None:
            data = self["_slots"].get(slot)
            scope = self.in_slot(data) if data and data["type"] == kind else None
        value = default if scope is None else evaluate(expression, scope)
        self[key] = value
        return value

    def in_slot(self, data):
        """These data sources plus the [COMPLICATION.*] ones of one slot."""
        scope = Env(self)
        for field in SLOT_FIELDS:
            scope[f"COMPLICATION.{field}"] = data.get(field)
        return scope


def use_face(wf):
    """Registers the face's Reference elements, so that [REFERENCE.*] can be evaluated."""
    table = {}

    def walk(el, slot, kind):
        if el.tag == "ComplicationSlot":
            slot = el.get("slotId")
        elif el.tag == "Complication":
            kind = el.get("type")
        transforms = {t.get("target"): t.get("value") for t in el.findall("Transform")}
        for reference in el.findall("Reference"):
            source = reference.get("source")
            default = float(reference.get("defaultValue", 0))
            expression = transforms.get(source, el.get(source, str(default)))
            assert reference.get("name") not in table, f"Reference {reference.get('name')} declared twice"
            table[reference.get("name")] = (expression, default, slot, kind)
        for child in el:
            walk(child, slot, kind)

    walk(wf, None, None)
    Env.references = table
    Env.memories = tuple(name for name, entry in table.items() if f"[REFERENCE.{name}]" in entry[0])
    return wf


def remembered(env):
    """What the face's memories hold after this moment, to hand to the next one."""
    return {name: env[f"REFERENCE.{name}"] for name in Env.memories}


def warm_memory(date, time, **settings):
    """What the face remembers at that moment once it has run for a day.

    Replays the 24 hours before in 20 minute steps, which is enough because the
    complication shows the same time from one event to the next.
    """
    moment = datetime.datetime.fromisoformat(f"{date}T{time}")
    memory = {}
    for back in range(72, 0, -1):
        then = moment - datetime.timedelta(minutes=20 * back)
        memory = remembered(make_env(date=then.date().isoformat(), time=then.strftime("%H:%M"),
                                     memory=memory, **settings))
    return memory


def day_run(date, step, warm=True, **settings):
    """Yields (minute, env) through one day in order, carrying the face's memories along.

    warm=True starts from a face that has already run for a day; warm=False starts from one
    that was installed at midnight.
    """
    memory = warm_memory(date, "00:00", **settings) if warm else {}
    for minute in range(0, 1440, step):
        env = make_env(date=date, time=f"{minute // 60:02d}:{minute % 60:02d}", memory=memory, **settings)
        memory = remembered(env)
        yield minute, env


# --------------------------------------------------------------------------
# Mock device state
# --------------------------------------------------------------------------
def load_zones():
    """tools/timezones.tsv as {zone id: (latitude, longitude, standard UTC offset)}."""
    zones = {}
    for line in (ROOT / "tools/timezones.tsv").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            zone, lat, lon, offset, _, _ = line.split("\t")
            zones[zone] = (float(lat), float(lon), float(offset))
    return zones


ZONES = load_zones()
MANUAL_LATITUDE = {"60": 60, "55": 55, "45": 45, "25": 25, "0": 0, "S25": -25, "S40": -40}
FIXED_NOON = {"1": 11, "2": 12, "3": 13}


def noaa_sun(lat, lon, utc_offset, date):
    """Independent reference: the NOAA solar calculator, with a -0.833 degree horizon.

    Returns (sunrise, sunset, solar noon) in local clock hours. Sunrise and sunset
    are None when the sun does not cross the horizon that day.
    """
    def at(hours):
        jd = date.toordinal() + 1721424.5 + (hours - utc_offset) / 24
        t = (jd - 2451545) / 36525
        mean_long = (280.46646 + t * (36000.76983 + 0.0003032 * t)) % 360
        anomaly = math.radians(357.52911 + t * (35999.05029 - 0.0001537 * t))
        ecc = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
        centre = (math.sin(anomaly) * (1.914602 - t * (0.004817 + 0.000014 * t))
                  + math.sin(2 * anomaly) * (0.019993 - 0.000101 * t) + math.sin(3 * anomaly) * 0.000289)
        omega = math.radians(125.04 - 1934.136 * t)
        app_long = math.radians(mean_long + centre - 0.00569 - 0.00478 * math.sin(omega))
        obliquity = math.radians(23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
                                 + 0.00256 * math.cos(omega))
        decl = math.asin(math.sin(obliquity) * math.sin(app_long))
        y = math.tan(obliquity / 2) ** 2
        ml = math.radians(mean_long)
        eot = 4 * math.degrees(y * math.sin(2 * ml) - 2 * ecc * math.sin(anomaly)
                               + 4 * ecc * y * math.sin(anomaly) * math.cos(2 * ml)
                               - 0.5 * y * y * math.sin(4 * ml) - 1.25 * ecc * ecc * math.sin(2 * anomaly))
        noon = (720 - 4 * lon - eot + utc_offset * 60) / 60
        cos_ha = (math.cos(math.radians(90.833)) / (math.cos(math.radians(lat)) * math.cos(decl))
                  - math.tan(math.radians(lat)) * math.tan(decl))
        return noon, (None if abs(cos_ha) > 1 else math.degrees(math.acos(cos_ha)) / 15)

    noon, half = at(12)
    # A few Pacific zones run more than 12 h ahead of their own meridian.
    wrap = 24 * math.floor(noon / 24)
    if half is None:
        return None, None, noon - wrap
    (noon_am, half_am), (noon_pm, half_pm) = at(noon - wrap - half), at(noon - wrap + half)
    if half_am is None or half_pm is None:
        return None, None, noon - wrap
    return noon_am - wrap - half_am, noon_pm - wrap + half_pm, noon - wrap


def zone_clock(tz, date):
    """(UTC offset in hours at local noon, whether that is daylight saving time)."""
    local_noon = datetime.datetime(date.year, date.month, date.day, 12, tzinfo=ZoneInfo(tz))
    offset = local_noon.utcoffset().total_seconds() / 3600
    standard = ZONES[tz][2] if tz in ZONES else offset
    return offset, offset > standard


def settings_sun(env):
    """Where the face's settings say the sun is: (sunrise, sunset) or (None, None).

    With the Auto settings that is the zone city, not the wearer.
    """
    tz, date = env["TIMEZONE_ID"], env["_date"]
    offset, _ = zone_clock(tz, date)
    lat_setting, noon_setting = env["CONFIGURATION.latitude"], env["CONFIGURATION.solarNoon"]
    # An unknown zone falls back to the equator on the zone's own meridian.
    zone_lat, lon, _ = ZONES.get(tz, (0.0, 15 * offset, offset))
    lat = zone_lat if lat_setting == "auto" else MANUAL_LATITUDE[lat_setting]
    rise, sset, _ = noaa_sun(lat, lon, offset, date)
    if rise is None or noon_setting == "0":
        return rise, sset
    half = (sset - rise) / 2
    return FIXED_NOON[noon_setting] - half, FIXED_NOON[noon_setting] + half


def real_sun(env):
    """Sunrise and sunset where the watch really is, which only the system knows.

    env["_place"] is that (latitude, longitude). Without one the wearer is taken to be
    exactly where the settings say.
    """
    if env["_place"] is None:
        return settings_sun(env)
    lat, lon = env["_place"]
    rise, sset, _ = noaa_sun(lat, lon, zone_clock(env["TIMEZONE_ID"], env["_date"])[0], env["_date"])
    return rise, sset


def real_is_day(env, clock_hours):
    """Whether the sun is up at the real location at that clock time (may run past 24)."""
    rise, sset = real_sun(env)
    if rise is None:   # polar day or polar night: go by the season
        lat = env["_place"][0] if env["_place"] else ZONES.get(env["TIMEZONE_ID"], (0,))[0]
        return (lat > 0) == (3 < env["_date"].month < 10)
    return rise < clock_hours % 24 < sset


FORECAST_HOURS = 8


def event_text(hours, h24):
    """A clock time as the system Sunrise/Sunset complication writes it: "15:32" or "3:32PM"."""
    if hours is None:
        return "--"
    minutes = round(hours * 60) % 1440
    if h24:
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    return f"{(minutes // 60 - 1) % 12 + 1}:{minutes % 60:02d}{'AM' if minutes < 720 else 'PM'}"


def make_env(date="2026-06-21", time="12:00", tz="Europe/Stockholm", lat="auto", style="0", noon="0",
             weather=None, weather_is_day=None, weather_error=False, moon=3, h24=True,
             show_arc=True, slots=True, place=None, real=True, feed=True, feed_text=None,
             forecast_hours=FORECAST_HOURS, second=0.0, motion=True, chance=100, memory=None,
             memory_works=True, feed_lag=0):
    """Mock data sources.

    `place` is the real (latitude, longitude) when it differs from the zone city; it drives
    the hidden Sunrise/Sunset slot and the weather day/night flags. `real` is the 'Real
    sunrise and sunset' setting. `feed` says whether that slot has data, and `feed_text`
    overrides what it shows. `second` is [SECOND_MILLISECOND], the phase of the weather
    motion, and `chance` is the chance of precipitation in percent. `memory` is what the
    face remembers from earlier (see `remembered`); None is a face that has just loaded.
    `feed_lag` is how many minutes the complication is late in moving on to the next event.
    """
    d = datetime.date.fromisoformat(date)
    hh, mm = (int(p) for p in time.split(":"))
    t = hh + mm / 60
    env = Env({
        "SECOND_MILLISECOND": second, "MINUTE": mm,
        "CONFIGURATION.weatherMotion": "TRUE" if motion else "FALSE",
        "HOUR_0_23_MINUTE": t, "HOUR_0_23": hh, "DAY_OF_YEAR": d.timetuple().tm_yday,
        "HOUR_0_23_Z": f"{hh:02d}", "HOUR_1_12_Z": f"{(hh - 1) % 12 + 1:02d}", "MINUTE_Z": f"{mm:02d}",
        "DAY": d.day, "DAY_OF_WEEK_S": d.strftime("%a"), "MONTH_S": d.strftime("%b"),
        "TIMEZONE_ID": tz, "IS_DAYLIGHT_SAVING_TIME": zone_clock(tz, d)[1],
        "IS_24_HOUR_MODE": h24, "MOON_PHASE_TYPE": moon,
        "CONFIGURATION.latitude": str(lat), "CONFIGURATION.style": str(style),
        "CONFIGURATION.solarNoon": str(noon), "CONFIGURATION.showArc": "TRUE" if show_arc else "FALSE",
        "CONFIGURATION.realSun": "TRUE" if real else "FALSE",
        "WEATHER.IS_AVAILABLE": weather is not None, "WEATHER.IS_ERROR": weather_error,
        "WEATHER.CONDITION": weather if weather is not None else 0, "WEATHER.IS_DAY": False,
        "WEATHER.CHANCE_OF_PRECIPITATION": chance if weather is not None else 0,
        "_date": d, "_place": place, "_memory": memory or {}, "_memory_works": memory_works,
    })
    # Forecast hour k is the full clock hour k hours after the current one.
    for k in range(1, FORECAST_HOURS + 1):
        env[f"WEATHER.HOURS.{k}.IS_AVAILABLE"] = weather is not None and k <= forecast_hours
        env[f"WEATHER.HOURS.{k}.IS_DAY"] = real_is_day(env, math.floor(t) + k)
    if weather is not None:
        env["WEATHER.IS_DAY"] = real_is_day(env, t) if weather_is_day is None else weather_is_day
    env["_slots"] = {
        "0": {"type": "SHORT_TEXT", "TEXT": "2", "TITLE": None, "MONOCHROMATIC_IMAGE": "bell"},
        "1": {"type": "SHORT_TEXT", "TEXT": "6,482", "TITLE": None, "MONOCHROMATIC_IMAGE": "steps"},
        "2": {"type": "RANGED_VALUE", "TEXT": "78%", "TITLE": None, "MONOCHROMATIC_IMAGE": None,
              "RANGED_VALUE_VALUE": 78, "RANGED_VALUE_MIN": 0, "RANGED_VALUE_MAX": 100},
    } if slots else {}
    # Hidden slot: stand-in for the system Sunrise/Sunset complication, which shows the time
    # of the next sunrise or sunset at the watch's real position.
    if feed:
        if feed_text is None:
            rise, sset = real_sun(env)
            seen_at = t - feed_lag / 60
            feed_text = event_text(None if rise is None else sset if rise <= seen_at < sset else rise, h24)
        env["_slots"]["9"] = {"type": "SHORT_TEXT", "TEXT": feed_text, "TITLE": None,
                              "MONOCHROMATIC_IMAGE": None}
    return env


# --------------------------------------------------------------------------
# Scene to SVG
# --------------------------------------------------------------------------
def rgba(color):
    c = color.lstrip("#")
    a = 255
    if len(c) == 8:
        a, c = int(c[:2], 16), c[2:]
    return f"#{c}", a / 255


def paint(prefix, color):
    rgb, a = rgba(color)
    return f'{prefix}="{rgb}"' + (f' {prefix}-opacity="{a:.3f}"' if a < 1 else "")


ICONS = {  # stand-ins for provider icons, drawn in a 24 x 24 box
    "sunrise": '<path d="M5 18a7 7 0 0 1 14 0z"/><rect x="2" y="19.5" width="20" height="2" rx="1"/>'
               '<path d="M12 2l4 4.5h-3V10h-2V6.5H8z"/>',
    "sunset": '<path d="M5 18a7 7 0 0 1 14 0z"/><rect x="2" y="19.5" width="20" height="2" rx="1"/>'
              '<path d="M12 10l4-4.5h-3V2h-2v3.5H8z"/>',
    "steps": '<ellipse cx="8" cy="9" rx="3.6" ry="6.4"/><ellipse cx="17" cy="13" rx="3.4" ry="6"/>',
    "bell": '<path d="M12 2a6.5 6.5 0 0 0-6.5 6.5V14L3.5 17v1.5h17V17l-2-3V8.5A6.5 6.5 0 0 0 12 2z"/>'
            '<circle cx="12" cy="21" r="2"/>',
    "battery": '<rect x="6" y="5" width="12" height="17" rx="2"/><rect x="9.5" y="2" width="5" height="3"/>',
}


class Renderer:
    def __init__(self, env, ambient=False, glyphs=True, uid="f"):
        self.env, self.ambient, self.glyphs, self.uid = env, ambient, glyphs, uid
        self.defs, self.out, self.n = [], [], 0
        self.offset = [(0.0, 0.0)]
        self.texts = []   # (cx, cy, est_width, size, colour, string) in canvas coordinates
        self.alphas = {}  # element name -> resolved alpha, for the checks

    # ---- attribute resolution ------------------------------------------
    def resolved(self, el, env):
        attrs = dict(el.attrib)
        for child in el:
            if child.tag == "Transform":
                attrs[child.get("target")] = evaluate(child.get("value"), env)
            elif child.tag == "Variant" and self.ambient and child.get("mode") == "AMBIENT":
                attrs[child.get("target")] = evaluate(child.get("value"), env)
        return attrs

    def open_part(self, el, env):
        a = self.resolved(el, env)
        x, y = float(a.get("x", 0)), float(a.get("y", 0))
        w, h = float(a.get("width", 0)), float(a.get("height", 0))
        alpha = float(a.get("alpha", 255))
        if el.get("name"):
            self.alphas[el.get("name")] = alpha
        tf = [f"translate({x:g},{y:g})"]
        px, py = float(a.get("pivotX", 0.5)) * w, float(a.get("pivotY", 0.5)) * h
        if float(a.get("angle", 0)):
            tf.append(f"rotate({float(a['angle']):.4f},{px:g},{py:g})")
        sx, sy = float(a.get("scaleX", 1)), float(a.get("scaleY", 1))
        if sx != 1 or sy != 1:
            tf.append(f"translate({px:g},{py:g}) scale({sx:g},{sy:g}) translate({-px:g},{-py:g})")
        opacity = f' opacity="{alpha / 255:.4f}"' if alpha < 255 else ""
        self.out.append(f'<g transform="{" ".join(tf)}"{opacity}>')
        ox, oy = self.offset[-1]
        self.offset.append((ox + x, oy + y))
        return a, alpha

    def close_part(self):
        self.out.append("</g>")
        self.offset.pop()

    # ---- containers ----------------------------------------------------
    def children(self, el, env):
        for child in el:
            self.element(child, env)

    def masked(self, el, masks, env):
        """renderMode="MASK": the other children of the Group show only through the mask parts."""
        self.n += 1
        mask_id = f"{self.uid}m{self.n}"
        body, self.out = self.out, []
        for mask in masks:
            self.element(mask, env)
        self.defs.append(f'<mask id="{mask_id}" maskUnits="userSpaceOnUse" x="0" y="0" width="450" '
                         f'height="450" style="mask-type:alpha">{"".join(self.out)}</mask>')
        self.out = body
        self.out.append(f'<g mask="url(#{mask_id})">')
        for child in el:
            if child not in masks:
                self.element(child, env)
        self.out.append("</g>")

    def element(self, el, env):
        tag = el.tag
        if tag in ("Transform", "Variant", "Localization", "DefaultProviderPolicy", "BoundingOval",
                   "BoundingBox", "Expressions", "ScreenReader", "Reference"):
            return
        if tag == "Group":
            _, alpha = self.open_part(el, env)
            if alpha > 0:
                masks = [c for c in el if c.get("renderMode") == "MASK"]
                if masks:
                    self.masked(el, masks, env)
                else:
                    self.children(el, env)
            self.close_part()
        elif tag in ("ListConfiguration", "BooleanConfiguration"):
            chosen = env[f"CONFIGURATION.{el.get('id')}"]
            for option in el:
                if option.get("id") == chosen:
                    self.children(option, env)
        elif tag == "Condition":
            names = {e.get("name"): e.text for e in el.find("Expressions")}
            for compare in el.findall("Compare"):
                if evaluate(names[compare.get("expression")], env):
                    return self.children(compare, env)
            if el.find("Default") is not None:
                self.children(el.find("Default"), env)
        elif tag == "ComplicationSlot":
            data = env["_slots"].get(el.get("slotId"))
            if not data:
                return
            slot_env = env.in_slot(data)
            _, alpha = self.open_part(el, env)
            if alpha > 0:
                for comp in el.findall("Complication"):
                    if comp.get("type") == data["type"]:
                        self.children(comp, slot_env)
            self.close_part()
        elif tag == "PartDraw":
            _, alpha = self.open_part(el, env)
            if alpha > 0:
                for shape in el:
                    if shape.tag not in ("Transform", "Variant"):
                        self.shape(shape, env)
            self.close_part()
        elif tag == "PartText":
            a, alpha = self.open_part(el, env)
            if alpha > 0:
                self.part_text(el, a, env)
            self.close_part()
        elif tag == "PartImage":
            a, _ = self.open_part(el, env)
            name = env.get(el.find("Image").get("resource").strip("[]"))
            if name in ICONS:
                scale = float(a["width"]) / 24
                self.out.append(f'<g transform="scale({scale:g})" {paint("fill", a.get("tintColor", "#FFFFFF"))}>'
                                f"{ICONS[name]}</g>")
            self.close_part()
        elif tag == "DigitalClock":
            self.open_part(el, env)
            for tt in el.findall("TimeText"):
                a, _ = self.open_part(tt, env)
                hh = env["HOUR_0_23_Z"] if env["IS_24_HOUR_MODE"] else env["HOUR_1_12_Z"]
                assert tt.get("format") == "hh:mm", "only hh:mm is modelled"
                self.text(f"{hh}:{env['MINUTE_Z']}", a, tt.find("Font"), None)
                self.close_part()
            self.close_part()
        else:
            raise ValueError(f"unhandled element <{tag}>")

    # ---- text ----------------------------------------------------------
    def part_text(self, el, a, env):
        font = el.find("Text/Font")
        outline = font.find("Outline")
        template = (outline if outline is not None else font).find("Template")
        values = []
        for p in template.findall("Parameter"):
            v = evaluate(p.get("expression"), env)
            values.append("" if v is None else str(int(v)) if isinstance(v, float) and v == int(v) else str(v))
        fmt = (template.text or "").strip()
        self.text(fmt % tuple(values), a, font, outline)

    def text(self, string, box, font, outline):
        w, h, size = float(box["width"]), float(box["height"]), float(font.get("size"))
        color = font.get("color", "#FFFFFF")
        ox, oy = self.offset[-1]
        seen = outline.get("color") if outline is not None else color
        self.texts.append((ox + w / 2, oy + h / 2, 0.56 * size * len(string), size, seen, string))
        if not self.glyphs:
            return
        stroke = ""
        if outline is not None:
            stroke = (f' {paint("stroke", outline.get("color"))} stroke-width="{outline.get("width", 1)}"'
                      ' stroke-linejoin="round" paint-order="stroke fill"')
        self.out.append(
            f'<text x="{w / 2:g}" y="{h / 2:g}" text-anchor="middle" dominant-baseline="central" '
            f'font-family="{FONT}" font-size="{size:g}" font-weight="{WEIGHTS[font.get("weight", "NORMAL")]}" '
            f'{paint("fill", color)}{stroke}>{string}</text>')

    # ---- shapes --------------------------------------------------------
    def style(self, shape):
        parts = []
        fill, stroke = shape.find("Fill"), shape.find("Stroke")
        if fill is None:
            parts.append('fill="none"')
        else:
            parts.append(self.gradient(fill, "fill") or paint("fill", fill.get("color")))
        if stroke is not None:
            parts.append(self.gradient(stroke, "stroke") or paint("stroke", stroke.get("color")))
            parts.append(f'stroke-width="{stroke.get("thickness")}"')
            parts.append(f'stroke-linecap="{ {"ROUND": "round", "SQUARE": "square"}.get(stroke.get("cap"), "butt") }"')
        return " ".join(parts)

    def gradient(self, holder, prefix):
        lin, rad = holder.find("LinearGradient"), holder.find("RadialGradient")
        g = lin if lin is not None else rad
        if g is None:
            return None
        self.n += 1
        gid = f"{self.uid}g{self.n}"
        # The runtime multiplies the gradient by the alpha of the Fill or Stroke colour it
        # sits in: a transparent base colour makes the whole gradient invisible.
        base = rgba(holder.get("color", "#FFFFFFFF"))[1]
        stops = "".join(
            f'<stop offset="{p}" stop-color="{rgba(c)[0]}" stop-opacity="{rgba(c)[1] * base:.3f}"/>'
            for c, p in zip(g.get("colors").split(), g.get("positions").split()))
        if lin is not None:
            self.defs.append(f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="{g.get("startX")}" '
                             f'y1="{g.get("startY")}" x2="{g.get("endX")}" y2="{g.get("endY")}">{stops}</linearGradient>')
        else:
            self.defs.append(f'<radialGradient id="{gid}" gradientUnits="userSpaceOnUse" cx="{g.get("centerX")}" '
                             f'cy="{g.get("centerY")}" r="{g.get("radius")}">{stops}</radialGradient>')
        return f'{prefix}="url(#{gid})"'

    def shape(self, shape, env):
        a = self.resolved(shape, env)
        st = self.style(shape)
        tag = shape.tag
        if tag in ("Rectangle", "RoundRectangle"):
            rx = f' rx="{a["cornerRadiusX"]}" ry="{a["cornerRadiusY"]}"' if tag == "RoundRectangle" else ""
            self.out.append(f'<rect x="{a["x"]}" y="{a["y"]}" width="{a["width"]}" height="{a["height"]}"{rx} {st}/>')
        elif tag == "Ellipse":
            rx, ry = float(a["width"]) / 2, float(a["height"]) / 2
            self.out.append(f'<ellipse cx="{float(a["x"]) + rx:g}" cy="{float(a["y"]) + ry:g}" rx="{rx:g}" ry="{ry:g}" {st}/>')
        elif tag == "Line":
            self.out.append(f'<line x1="{a["startX"]}" y1="{a["startY"]}" x2="{a["endX"]}" y2="{a["endY"]}" {st}/>')
        elif tag == "Arc":
            cx, cy = float(a["centerX"]), float(a["centerY"])
            rx, ry = float(a["width"]) / 2, float(a["height"]) / 2
            start, end = float(a["startAngle"]), float(a["endAngle"])
            sweep = end - start
            if a.get("direction") == "COUNTER_CLOCKWISE":
                start, sweep = end, -sweep
            if sweep <= 0:
                return
            if sweep >= 359.99:
                self.out.append(f'<ellipse cx="{cx:g}" cy="{cy:g}" rx="{rx:g}" ry="{ry:g}" {st}/>')
                return
            # WFF angles: 0 at 12 o'clock, clockwise.
            pt = lambda deg: (cx + rx * math.sin(math.radians(deg)), cy - ry * math.cos(math.radians(deg)))
            (x0, y0), (x1, y1) = pt(start), pt(start + sweep)
            self.out.append(f'<path d="M{x0:.3f},{y0:.3f} A{rx:g},{ry:g} 0 {1 if sweep > 180 else 0} 1 '
                            f'{x1:.3f},{y1:.3f}" {st}/>')
        else:
            raise ValueError(f"unhandled shape <{tag}>")


def render_frame(scene_root, env, ambient=False, glyphs=True, uid="f"):
    """Returns (svg fragment for a 450 x 450 frame, renderer)."""
    wf = scene_root
    size = int(wf.get("width"))
    scene = wf.find("Scene")
    r = Renderer(env, ambient, glyphs, uid)
    r.children(scene, env)
    bg = rgba(scene.get("backgroundColor", "#ff000000"))[0]
    body = (f'<defs><clipPath id="{uid}clip"><circle cx="{size / 2}" cy="{size / 2}" r="{size / 2}"/></clipPath>'
            f'{"".join(r.defs)}</defs><g clip-path="url(#{uid}clip)">'
            f'<rect width="{size}" height="{size}" fill="{bg}"/>{"".join(r.out)}</g>')
    return body, r


def rasterise(svg_body, width, height, out_png):
    html = (f'<!doctype html><html><body style="margin:0;background:transparent">'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">{svg_body}</svg></body></html>')
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "frame.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=1", "--default-background-color=00000000",
                        f"--window-size={width},{height}", f"--screenshot={out_png}", page.as_uri()],
                       check=True, capture_output=True)


def read_rgba(png):
    w, h = (int(v) for v in subprocess.run(["magick", "identify", "-format", "%w %h", str(png)],
                                           check=True, capture_output=True, text=True).stdout.split())
    data = subprocess.run(["magick", str(png), "-depth", "8", "rgba:-"], check=True, capture_output=True).stdout
    return w, h, data


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------
def luminance(r, g, b):
    lin = lambda c: (c / 255) / 12.92 if c / 255 <= 0.03928 else ((c / 255 + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast(l1, l2):
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def hhmm(hours):
    minutes = round(hours * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


_TRANSFORMS = {}


def find_transform(wf, name, target):
    """The expression of <Transform target=...> on the element with that name."""
    key = (id(wf), name, target)
    if key not in _TRANSFORMS:
        _TRANSFORMS[key] = next(t.get("value") for el in wf.iter() if el.get("name") == name
                                for t in el.findall("Transform") if t.get("target") == target)
    return _TRANSFORMS[key]


def face_sun(wf, env):
    """(sunrise, sunset, solar noon) in clock hours, read back from the XML's own expressions."""
    half = evaluate(find_transform(wf, "sunset_tick", "angle"), env) / 15          # 15 * H
    since_noon = (evaluate(find_transform(wf, "sun_disc", "angle"), env) - 360) / 15  # 15 * U
    noon = env["HOUR_0_23_MINUTE"] - since_noon
    return noon - half, noon + half, noon


def label_text(wf, name, env):
    """What the PartText with that name shows, for example the "sunrise_time" label."""
    template = next(el for el in wf.iter("PartText") if el.get("name") == name).find("Text/Font/Template")
    values = tuple(evaluate(p.get("expression"), env) for p in template.findall("Parameter"))
    return (template.text or "").strip() % values


CITIES = ["Europe/Stockholm", "Europe/London", "Europe/Madrid", "America/New_York",
          "America/Los_Angeles", "America/Sao_Paulo", "Africa/Cairo", "Asia/Karachi", "Asia/Kolkata",
          "Asia/Tokyo", "Asia/Singapore", "Australia/Sydney", "Pacific/Auckland", "Atlantic/Reykjavik"]


def model_env(**settings):
    """Mock data sources with 'Real sunrise and sunset' off: the zone-city model alone."""
    return make_env(real=False, **settings)


def check_sun(wf):
    print("== Sun model for the zone city ('Real sunrise and sunset' off) vs the NOAA solar calculator ==")
    dates = [datetime.date(2026, 1, 1) + datetime.timedelta(days=k) for k in range(0, 365, 15)]
    bands = {"below 45": [], "45 to 62": [], "62 and above": []}
    skipped = 0
    for tz, (lat, lon, _) in ZONES.items():
        for d in dates:
            env = model_env(date=d.isoformat(), time="12:00", tz=tz)
            rise, sset, _ = noaa_sun(lat, lon, zone_clock(tz, d)[0], d)
            if rise is None or not 2.5 < sset - rise < 21.5:
                skipped += 1      # polar day, polar night or within about an hour of them
                continue
            face_rise, face_set, _ = face_sun(wf, env)
            error = 60 * max(abs(face_rise - rise), abs(face_set - sset))
            band = "below 45" if abs(lat) < 45 else "45 to 62" if abs(lat) < 62 else "62 and above"
            bands[band].append((error, tz, d))
    print(f"   {len(ZONES)} zone ids x {len(dates)} dates, Auto settings; error in minutes of sunrise or sunset")
    print(f"   {'latitude':14} {'cases':>6} {'median':>7} {'95%':>6} {'max':>6}   worst case")
    for band, errors in bands.items():
        errors.sort()
        worst = errors[-1]
        print(f"   {band:14} {len(errors):6} {errors[len(errors) // 2][0]:7.1f} "
              f"{errors[int(len(errors) * 0.95)][0]:6.1f} {worst[0]:6.1f}   {worst[1]} on {worst[2]}")
    print(f"   ({skipped} cases skipped: polar day, polar night or days shorter than 2.5 h / longer than 21.5 h)")
    assert bands["below 45"][-1][0] < 6 and bands["45 to 62"][-1][0] < 10
    assert bands["45 to 62"][len(bands["45 to 62"]) // 2][0] < 3.5

    print("   sunrise / sunset, face vs NOAA:")
    for tz in CITIES:
        cells = []
        for date in ("2026-06-21", "2026-11-30"):
            d = datetime.date.fromisoformat(date)
            lat, lon, _ = ZONES[tz]
            rise, sset, _ = noaa_sun(lat, lon, zone_clock(tz, d)[0], d)
            face_rise, face_set, _ = face_sun(wf, model_env(date=date, time="12:00", tz=tz))
            cells.append(f"{hhmm(face_rise)}/{hhmm(face_set)} vs {hhmm(rise)}/{hhmm(sset)}")
        print(f"     {tz:22} 21 Jun {cells[0]}   30 Nov {cells[1]}")

    # A zone id that is not in the table falls back to the equator with noon near 12:00.
    for d in dates[::6]:
        env = model_env(date=d.isoformat(), time="12:00", tz="Etc/UTC")
        rise, sset, _ = noaa_sun(0, 0, 0, d)
        face_rise, face_set, _ = face_sun(wf, env)
        assert max(abs(face_rise - rise), abs(face_set - sset)) * 60 < 6, (d, face_rise, rise)
    # Manual latitude with a fixed solar noon: only the day length can be compared.
    worst = 0.0
    for option, lat in MANUAL_LATITUDE.items():
        for d in dates[::3]:
            env = model_env(date=d.isoformat(), time="12:00", lat=option, noon="2")
            rise, sset, _ = noaa_sun(lat, 0, 0, d)
            face_rise, face_set, noon = face_sun(wf, env)
            assert abs(noon - 12) < 1e-6
            worst = max(worst, abs((face_set - face_rise) - (sset - rise)) * 30)
    print(f"   unknown zone falls back to the equator; manual latitudes: half day length within {worst:.1f} min")
    assert worst < 8

    # The two time labels must show exactly the sunrise and sunset the ticks are drawn at.
    labels = 0
    for tz in ZONES:
        for d in dates[::5]:
            env = model_env(date=d.isoformat(), time="12:00", tz=tz)
            for name, hours in zip(("sunrise_time", "sunset_time"), face_sun(wf, env)):
                minutes = round(hours * 60) % 1440
                expected = f"{minutes // 60:02d}:{minutes % 60:02d}"
                assert label_text(wf, name, env) == expected, (tz, d, name, label_text(wf, name, env), expected)
                labels += 1
    env = model_env(date="2026-06-21", time="12:00", h24=False)
    assert (label_text(wf, "sunrise_time", env), label_text(wf, "sunset_time", env)) == ("03:31", "10:07")
    print(f"   {labels} sunrise and sunset labels match the tick positions; 12-hour mode shows 03:31 and 10:07")


LAYERS = ["night", "predawn", "sunrise", "day", "golden", "dusk"]   # bottom to top
# Layer pairs that are meant to be seen blending, plus the one intended triple at sunrise.
BLENDS = [{"night", "predawn"}, {"predawn", "sunrise"}, {"sunrise", "day"}, {"day", "golden"},
          {"golden", "dusk"}, {"dusk", "night"}, {"predawn", "sunrise", "day"}]
LAYER_ZONES = ["Europe/Stockholm", "Atlantic/Reykjavik", "Arctic/Longyearbyen", "Europe/Madrid",
               "Asia/Urumqi", "Africa/Cairo", "Asia/Singapore", "America/Bogota", "Pacific/Honolulu",
               "Australia/Sydney", "America/Punta_Arenas", "Antarctica/Troll", "Pacific/Kiritimati"]


def sky_state(wf, env):
    """Effective opacity (0..1) of each sky layer, the night elements and the sun."""
    def opacity(name):
        value = evaluate(find_transform(wf, name, "alpha"), env)
        assert 0 <= value <= 255, (name, value)
        return value / 255

    state = {name: opacity(f"sky_{name}") for name in ("predawn", "sunrise", "golden", "dusk")}
    state["night"] = 1.0
    # Nested groups multiply; the two night copies are alternatives.
    state["day"] = opacity("sky_day") * opacity("sky_day_until_sunset")
    state["stars"] = max(opacity("night_before_sunrise"), opacity("night_after_sunset"))
    state["sun"] = opacity("sun_after_sunrise") * opacity("sun_disc")
    return state


def visible_layers(state):
    """Sky layers that still reach the eye once the layers above them are composited."""
    visible, cover = set(), 1.0
    for name in reversed(LAYERS):
        if state[name] * cover > 0.02:
            visible.add(name)
        cover *= 1 - state[name]
    return visible


def check_layers(wf):
    print("== Sky layers, stars and sun: every 4 minutes, 13 zones from 78 N to 72 S, 12 dates ==")
    half_expr = find_transform(wf, "sunset_tick", "angle")
    states = ordinary = 0
    for tz in LAYER_ZONES:
        for month in range(1, 13):
            date = f"2026-{month:02d}-15"
            half = evaluate(half_expr, make_env(date=date, tz=tz)) / 15
            for minute in range(0, 1440, 4):
                env = make_env(date=date, time=f"{minute // 60:02d}:{minute % 60:02d}", tz=tz)
                state = sky_state(wf, env)
                assert not (state["sun"] > 0 and state["stars"] > 0), (tz, date, minute)
                states += 1
                if not 1.7 < half < 10.3:
                    continue   # near-polar days deliberately run the twilight colours together
                ordinary += 1
                visible = visible_layers(state)
                assert len(visible) == 1 or visible in BLENDS, (tz, date, minute, visible, state)
    print(f"   {states} states: alphas in 0..255, sun and stars never shown together")
    print(f"   {ordinary} states with 3.4 to 20.6 h of daylight: only neighbouring sky layers ever blend")


# Real positions away from their zone's reference city: (name, zone, latitude, longitude).
PLACES = [("Gothenburg", "Europe/Stockholm", 57.71, 11.97), ("Malmo", "Europe/Stockholm", 55.60, 13.00),
          ("Boston", "America/New_York", 42.36, -71.06),
          ("Miami", "America/New_York", 25.76, -80.19), ("Barcelona", "Europe/Madrid", 41.39, 2.17),
          ("Lahore", "Asia/Karachi", 31.55, 74.34), ("Delhi", "Asia/Kolkata", 28.61, 77.21),
          ("Urumqi", "Asia/Shanghai", 43.83, 87.62)]
AT_ZONE_CITY = [("Stockholm", "Europe/Stockholm"), ("New York", "America/New_York"),
                ("Tokyo", "Asia/Tokyo"), ("Sydney", "Australia/Sydney")]


def sky_events(wf, step=2, **env_args):
    """Clock hours at which the sky reaches its sunrise and its sunset state.

    Sunrise is the first minute the sunrise layer is fully in (P = 0). Sunset is the
    first minute after that at which the dusk layer has reached its value for Q = 0.
    """
    rise_expr, dusk_expr = find_transform(wf, "sky_sunrise", "alpha"), find_transform(wf, "sky_dusk", "alpha")
    rise = sset = None
    for minute in range(0, 1440, step):
        env = make_env(time=f"{minute // 60:02d}:{minute % 60:02d}", **env_args)
        if rise is None:
            if evaluate(rise_expr, env) >= 255:
                rise = minute / 60
        elif evaluate(dusk_expr, env) >= 212:
            sset = minute / 60
            break
    return rise, sset


FEED_TEXTS = [("15:32", 932), ("08:30", 510), ("00:07", 7), ("0:07", 7), ("8:30AM", 510), ("8:30 AM", 510),
              ("3:32PM", 932), ("3:32 pm", 932), ("12:05AM", 5), ("12:30PM", 750), ("11:59 p.m.", 1439),
              ("--", None), ("", None), ("Sunset", None), ("24:10", None), ("9:5", None), ("3 PM", None)]
REAL_DATES = ["2026-03-20", "2026-06-21", "2026-09-23", "2026-12-01", "2026-12-21"]


def minutes_apart(a, b):
    """Signed difference a - b of two clock times in minutes, wrapped to -720..720."""
    return (a - b + 720) % 1440 - 720


def check_real(wf):
    print("== Real sunrise and sunset, read from the hidden Sunrise/Sunset complication ==")
    for text, expected in FEED_TEXTS:
        for h24 in (True, False):
            value = make_env(feed_text=text, h24=h24)["REFERENCE.event"]
            got = value if 0 <= value < 1440 else None
            assert got == expected, (text, got, expected)
    print(f"   {len(FEED_TEXTS)} complication texts parse as expected, such as "
          '"15:32", "3:32PM", "12:05AM" and "--"')

    def shown(env):
        """Minutes after midnight on the two labels, and whether each is drawn as an estimate."""
        out = {}
        for label in ("sunrise_time", "sunset_time"):
            hours, minutes = label_text(wf, label, env).split(":")
            out[label] = (int(hours) * 60 + int(minutes), evaluate(find_transform(wf, label, "alpha"), env) < 255)
        return out

    def coherent(env, where):
        state = sky_state(wf, env)
        visible = visible_layers(state)
        assert not (state["sun"] > 0 and state["stars"] > 0), where
        assert len(visible) == 1 or visible in BLENDS, (where, visible, state)

    def day_and_night(env, hours, rise, sset, where, exact=True):
        """Well inside the night there is no sun, well inside the day there are no stars.

        With both times exact the stars must also be out at night and the sun up by day.
        """
        state = sky_state(wf, env)
        if not rise - 1.3 <= hours < sset + 1.3:
            assert state["sun"] == 0, (where, "sun at night", state)
            assert state["stars"] > 0 or not exact, (where, "no stars at night", state)
        if rise + 0.4 <= hours < sset - 0.4:
            assert state["stars"] == 0, (where, "stars by day", state)
            assert state["sun"] > 0 or not exact, (where, "no sun by day", state)

    cases = [(name, tz, (lat, lon)) for name, tz, lat, lon in PLACES]
    cases += [(name + " itself", tz, None) for name, tz in AT_ZONE_CITY]
    print("   Every 2 minutes of 5 days, real position against the two labels, error in minutes:")
    print(f"   {'real position':17} {'zone city':18} {'next event':>10} {'other, after a day':>19}"
          f" {'other, first day: median':>25} {'max':>5} {'sky at the events':>18}")
    worst_first = worst_sky = worst_kept = 0.0
    for name, tz, place in cases:
        kept, first, sky = [], [], []
        for date in REAL_DATES:
            d = datetime.date.fromisoformat(date)
            lat, lon = place if place else ZONES[tz][:2]
            rise, sset, _ = noaa_sun(lat, lon, zone_clock(tz, d)[0], d)
            truth = {"sunrise_time": round(rise * 60) % 1440, "sunset_time": round(sset * 60) % 1440}

            def sides(minute):
                upcoming = "sunset_time" if rise <= minute / 60 < sset else "sunrise_time"
                return upcoming, "sunrise_time" if upcoming == "sunset_time" else "sunset_time"

            # A face that has run for a day remembers the event that is not on show.
            rise_seen = set_seen = None
            for minute, env in day_run(date, 2, tz=tz, place=place):
                upcoming, other = sides(minute)
                labels = shown(env)
                assert labels[upcoming] == (truth[upcoming], False), (name, date, minute, labels, truth)
                assert not labels[other][1], (name, date, minute, "remembered event drawn as an estimate")
                # Before sunrise the remembered sunset is yesterday's, a few minutes off today's.
                kept.append(abs(minutes_apart(labels[other][0], truth[other])))
                coherent(env, (name, date, minute))
                day_and_night(env, minute / 60, rise, sset, (name, date, minute))
                state = sky_state(wf, env)
                if rise_seen is None and state["sunrise"] >= 1:
                    rise_seen = minute
                if rise_seen is not None and set_seen is None and state["dusk"] >= 212 / 255:
                    set_seen = minute
            sky.append(max(abs(rise_seen - rise * 60), abs(set_seen - sset * 60)))
            # The same with a complication that moves on to the next event 25 minutes late.
            rise_seen = set_seen = None
            for minute, env in day_run(date, 2, tz=tz, place=place, feed_lag=25):
                labels = shown(env)
                for label in truth:
                    assert not labels[label][1], (name, date, minute, label, "drawn as an estimate")
                    kept.append(abs(minutes_apart(labels[label][0], truth[label])))
                coherent(env, (name, date, minute, "late complication"))
                day_and_night(env, minute / 60, rise, sset, (name, date, minute, "late complication"))
                state = sky_state(wf, env)
                assert (state["stars"] > 0) <= (not rise <= minute / 60 < sset), (name, date, minute, "stars by day")
                if rise_seen is None and state["sunrise"] >= 1:
                    rise_seen = minute
                if rise_seen is not None and set_seen is None and state["dusk"] >= 212 / 255:
                    set_seen = minute
            sky.append(max(abs(rise_seen - rise * 60), abs(set_seen - sset * 60)))
            # A face that has just been installed, or a runtime without working memories,
            # has to estimate the other event from the one on show.
            for minute in range(0, 1440, 6):
                time = f"{minute // 60:02d}:{minute % 60:02d}"
                upcoming, other = sides(minute)
                env = make_env(date=date, time=time, tz=tz, place=place)
                labels = shown(env)
                assert labels[upcoming] == (truth[upcoming], False), (name, date, minute, labels, truth)
                assert labels[other][1], (name, date, minute, "estimate not drawn as one")
                first.append(abs(minutes_apart(labels[other][0], truth[other])))
                coherent(env, (name, date, minute, "first day"))
                day_and_night(env, minute / 60, rise, sset, (name, date, minute, "first day"), exact=False)
                frozen = make_env(date=date, time=time, tz=tz, place=place, memory_works=False,
                                  memory={"sunriseKept": 3.0, "sunsetKept": 21.0, "heartbeat": 1.0})
                assert shown(frozen) == labels, (name, date, minute, "a frozen memory was trusted")
        first.sort()
        worst_first, worst_sky, worst_kept = max(worst_first, first[-1]), max(worst_sky, max(sky)), max(worst_kept, max(kept))
        print(f"   {name:17} {tz:18} {'exact':>10} {max(kept):19.0f} {first[len(first) // 2]:25.0f}"
              f" {first[-1]:5.0f} {max(sky):18.0f}")
    print("   The label of the next sunrise or sunset always repeats the complication. After a day the")
    print(f"   other label is the remembered time, within {worst_kept:.0f} min (yesterday's sunset before dawn),")
    print(f"   and the sky reaches sunrise and sunset within {worst_sky:.0f} min. On the first day, or where")
    print(f"   memories do not work, the other label is an estimate drawn dimmed, off by up to {worst_first:.0f} min.")
    assert worst_sky <= 4, worst_sky   # the 2 minute step plus rounding to whole minutes
    assert worst_kept <= 6, worst_kept

    # The watch draws a second, hidden copy of the face for the settings screen and the
    # face picker, with the complication's sample text in place of the real time, and both
    # copies write the same References. The sample is seen with the real clock for up to
    # 20 minutes here, then with the preview clock, and must leave no trace.
    def clock(minute):
        return f"{minute // 60:02d}:{minute % 60:02d}"

    moments = 0
    for name, tz, place in cases[:3]:
        for date in ("2026-12-01", "2026-06-21"):
            for h24, sample in ((True, "18:32"), (False, "6:32PM")):
                common = dict(date=date, tz=tz, place=place, h24=h24)
                before, memory = {}, warm_memory(date, "00:00", tz=tz, place=place, h24=h24)
                for minute in range(0, 1440, 10):
                    before[minute] = memory
                    memory = remembered(make_env(time=clock(minute), memory=memory, **common))
                for minute in range(20, 1440 - 60, 10):
                    memory = before[minute - 20]
                    for at in (minute - 20, minute - 10, minute):
                        memory = remembered(make_env(time=clock(at), memory=memory, feed_text=sample, **common))
                    memory = remembered(make_env(date="2026-12-28", time="10:08", tz=tz, place=place, h24=h24,
                                                 memory=memory, feed_text=sample))
                    for later in range(minute, minute + 70, 10):
                        env = make_env(time=clock(later), memory=memory, **common)
                        memory = remembered(env)
                        if later in (minute, minute + 60):
                            clean = make_env(time=clock(later), memory=before[later], **common)
                            assert shown(env) == shown(clean), (name, date, clock(later), sample,
                                                                shown(env), shown(clean))
                            moments += 1
    print(f"   {moments} moments after the hidden copy showed the sample time 18:32: both labels unchanged")


def check_forecast(wf):
    print("== Fallback without the complication: day/night flags of the forecast, error in minutes ==")
    print("   The forecast is simulated for the real position; flags are for now and 8 full hours ahead.")
    print(f"   {'real position':11} {'zone city':18} {'date':6} {'sunrise off -> on':>20} {'sunset off -> on':>20}")
    worst_on = worst_off = 0.0
    for name, tz, lat, lon in PLACES:
        for date in ("2026-06-21", "2026-12-21"):
            d = datetime.date.fromisoformat(date)
            real_rise, real_set, _ = noaa_sun(lat, lon, zone_clock(tz, d)[0], d)
            off = sky_events(wf, date=date, tz=tz, real=False)
            on = sky_events(wf, date=date, tz=tz, weather=1, place=(lat, lon), feed=False)
            errors = [60 * (off[0] - real_rise), 60 * (on[0] - real_rise),
                      60 * (off[1] - real_set), 60 * (on[1] - real_set)]
            worst_off = max(worst_off, abs(errors[0]), abs(errors[2]))
            worst_on = max(worst_on, abs(errors[1]), abs(errors[3]))
            print(f"   {name:11} {tz:18} {date[5:]:6} {errors[0]:+8.0f} -> {errors[1]:+5.0f}      "
                  f"{errors[2]:+8.0f} -> {errors[3]:+5.0f}")
            # The sky must stay coherent while it is being corrected.
            for minute in range(0, 1440, 4):
                env = make_env(date=date, time=f"{minute // 60:02d}:{minute % 60:02d}", tz=tz,
                               weather=1, place=(lat, lon), feed=False)
                state = sky_state(wf, env)
                visible = visible_layers(state)
                assert not (state["sun"] > 0 and state["stars"] > 0), (name, date, minute)
                assert len(visible) == 1 or visible in BLENDS, (name, date, minute, visible, state)
    print(f"   worst error: {worst_off:.0f} min for the zone city alone, {worst_on:.0f} min with the forecast flags")
    assert worst_on <= 68, worst_on   # one forecast hour plus the tolerance and the 2 minute step
    shift = 0.0
    for name, tz in AT_ZONE_CITY:
        for date in ("2026-03-20", "2026-06-21", "2026-09-23", "2026-12-21"):
            off = sky_events(wf, date=date, tz=tz, real=False)
            on = sky_events(wf, date=date, tz=tz, weather=1, feed=False)
            shift = max(shift, 60 * abs(on[0] - off[0]), 60 * abs(on[1] - off[1]))
    print(f"   at the zone city itself (4 cities, 4 dates) the flags move the sky by at most {shift:.0f} min")
    assert shift <= 6, shift   # no more than the model error plus the 2 minute step


# (label, WEATHER.CONDITION or None for no weather, real position or None for the zone city)
WEATHER_CASES = [("clear", None, None), ("partly cloudy", 14, None), ("overcast", 2, None),
                 ("rain", 6, None), ("storm", 9, None), ("snow", 7, None), ("heavy snow", 5, None),
                 ("clear in Malmo", 1, (55.60, 13.00))]   # real sunrise and sunset at work
CONTRAST_DATES = ["2026-06-21", "2026-09-23", "2026-12-21"]  # long, equal and short days
CONTRAST_ZONE = "Europe/Stockholm"


def check_contrast(wf, step=3, only=None):
    print("== Text contrast over the sky (rendered, sampled behind each glyph box) ==")
    frames_per_row = 16
    times = [m for m in range(0, 1440, step)]
    cell = 150
    scale = cell / 450
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        cases = [(date, style, style_name, wname, wcode, place)
                 for date in CONTRAST_DATES
                 for style, style_name in (("0", "Vivid"), ("1", "Muted"), ("2", "Mono"))
                 for wname, wcode, place in WEATHER_CASES if only in (None, wname)]
        for date, style, style_name, wname, wcode, place in cases:
            body, boxes = [], []
            for i, minute in enumerate(times):
                # The weather motion is on, at a different moment of the minute in every
                # frame, so rain, snow and lightning behind the text are sampled too.
                env = make_env(date=date, time=f"{minute // 60:02d}:{minute % 60:02d}", tz=CONTRAST_ZONE,
                               style=style, weather=wcode, place=place, second=(minute * 7.3) % 60)
                frag, r = render_frame(wf, env, glyphs=False, uid=f"s{i}")
                col, row = i % frames_per_row, i // frames_per_row
                body.append(f'<g transform="translate({col * cell},{row * cell}) scale({scale:g})">{frag}</g>')
                boxes.append((col * cell, row * cell, minute, r.texts))
            rows = math.ceil(len(times) / frames_per_row)
            png = Path(tmp) / "sheet.png"
            rasterise("".join(body), frames_per_row * cell, rows * cell, png)
            w, h, data = read_rgba(png)
            for ox, oy, minute, texts in boxes:
                for cx, cy, tw, size, color, string in texts:
                    kind = "time" if size > 60 else "date" if size > 28 else "slot"
                    rgb = rgba(color)[0]
                    tl = luminance(*(int(rgb[k:k + 2], 16) for k in (1, 3, 5)))
                    worst = 99.0
                    for fx in (-0.45, -0.25, 0, 0.25, 0.45):
                        for fy in (-0.3, 0, 0.3):
                            px = int(ox + (cx + fx * tw) * scale)
                            py = int(oy + (cy + fy * size) * scale)
                            o = 4 * (py * w + px)
                            worst = min(worst, contrast(tl, luminance(*data[o:o + 3])))
                    key = (style_name, wname, kind)
                    if key not in results or worst < results[key][0]:
                        results[key] = (worst, minute)
    print(f"   {CONTRAST_ZONE} on {', '.join(CONTRAST_DATES)}, sampled every {step} min with the weather "
          "moving; minimum contrast ratio (time of minimum)")
    print(f"   {'style':6} {'weather':15} {'time':>13} {'date':>13} {'complications':>15}")
    overall = 99.0
    for style_name in ("Vivid", "Muted", "Mono"):
        for wname, _, _ in WEATHER_CASES:
            if only not in (None, wname):
                continue
            cells = []
            for kind in ("time", "date", "slot"):
                value, minute = results[(style_name, wname, kind)]
                overall = min(overall, value)
                cells.append(f"{value:5.2f} ({minute // 60:02d}:{minute % 60:02d})")
            print(f"   {style_name:6} {wname:15} {cells[0]:>13} {cells[1]:>13} {cells[2]:>15}")
    print(f"   overall minimum: {overall:.2f}:1")
    assert overall >= 4.5
    return overall


CONDITION_NAMES = ["unknown", "clear", "cloudy", "fog", "heavy rain", "heavy snow", "rain", "snow", "sunny",
                   "thunderstorm", "sleet", "light snow", "light rain", "mist", "partly cloudy", "windy"]
MOTION_SOURCE = "SECOND_MILLISECOND"
TEXT_BAND = (136, 316)   # canvas rows that clouds, fog and wind must stay out of


def check_motion(wf):
    print("== Weather motion ==")
    # 1. Per-frame expressions stay small, never touch the sun maths, and repeat every minute.
    moving = [(t.get("target"), t.get("value")) for el in wf.iter() for t in el.findall("Transform")
              if MOTION_SOURCE in t.get("value")]
    conditions = [e.text for e in wf.iter("Expression") if MOTION_SOURCE in e.text]
    assert not conditions, "a Condition must not be re-evaluated on every frame"
    longest = 0
    for target, text in moving:
        longest = max(longest, len(text))
        assert "TIMEZONE_ID" not in text and "HOUR_0_23_MINUTE" not in text, text[:80]
        at_start = evaluate(text, {MOTION_SOURCE: 0.0})
        at_wrap = evaluate(text, {MOTION_SOURCE: 60.0})
        if target == "angle":
            at_wrap %= 360   # a full turn is where it started
        assert abs(at_start - at_wrap) < 0.02, (text, at_start, at_wrap)
    print(f"   {len(moving)} expressions use [{MOTION_SOURCE}]; the longest is {longest} characters, "
          "none contains the sun maths, all repeat after 60 s")
    assert longest < 400   # the zone table expressions are about 20,000 characters

    # The runtime adds a weather source to a HashMap the first time it is asked for, and
    # walks that map on every frame. A source first asked for by a part that is built late
    # (inside a Condition or a setting) can crash it, so each must also be read by a holder
    # that is always there.
    always = " ".join(t.get("value") for g in wf.find("Scene").findall("Group")
                      if g.get("name", "").startswith("value_") for t in g.findall("Transform"))
    sources = set(re.findall(r"\[(WEATHER\.[A-Z0-9_.]+)\]", ET.tostring(wf, encoding="unicode")))
    late = sorted(s for s in sources if f"[{s}]" not in always)
    assert not late, f"weather sources read only by parts that are built late: {late}"
    print(f"   all {len(sources)} weather sources in the face are read by a holder that is always there")

    # 2. Clouds, fog and wind never enter the rows of the time and date.
    shapes = 0
    for drift in (g for g in wf.iter("Group") if g.get("name") == "weather_drift"):
        for part in drift.iter("PartDraw"):
            if part.get("name") == "sky_flash" or part.get("renderMode") == "MASK":
                continue   # lightning lights the whole sky on purpose, thinned by its mask
            for shape in part:
                if shape.tag == "Ellipse":
                    top, bottom = float(shape.get("y")), float(shape.get("y")) + float(shape.get("height"))
                elif shape.tag == "Line":
                    half = float(shape.find("Stroke").get("thickness")) / 2
                    ys = (float(shape.get("startY")), float(shape.get("endY")))
                    top, bottom = min(ys) - half, max(ys) + half
                else:
                    continue
                shapes += 1
                assert bottom <= TEXT_BAND[0] + 0.01 or top >= TEXT_BAND[1] - 0.01, (shape.tag, top, bottom)
    print(f"   {shapes} cloud, fog, wind and lightning shapes all lie outside rows {TEXT_BAND[0]} to {TEXT_BAND[1]}")

    # 3. What must stay still. Compared as drawing instructions, so the test is exact.
    cases = [(code, period, time) for code in [None, *range(16)]
             for period, time in (("day", "12:00"), ("night", "23:30"))]
    hidden = re.compile(r'<g [^>]*opacity="0\.0000"></g>')

    def drawn(code, time, second, motion=True, ambient=False, uid="m"):
        env = make_env(date="2026-09-23", time=time, tz=CONTRAST_ZONE, weather=code, moon=4,
                       second=second, motion=motion)
        # Without glyphs: Chrome does not rasterise the same text identically everywhere.
        frag = render_frame(wf, env, ambient=ambient, glyphs=False, uid=uid)[0]
        while hidden.search(frag):          # fully transparent groups draw nothing
            frag = hidden.sub("", frag)
        return frag

    for code, period, time in cases:
        assert drawn(code, time, 0.0, motion=False) == drawn(code, time, 1.3, motion=False), (code, period)
        assert drawn(code, time, 0.0, ambient=True) == drawn(code, time, 1.3, ambient=True), (code, period)
        assert drawn(code, time, 0.0, ambient=True) == drawn(None, time, 0.0, ambient=True), (code, period)
        if code in (None, 0):
            assert drawn(code, time, 0.0) == drawn(code, time, 1.3), (code, period)

    # 4. What must move, and that the wrap at the minute is seamless. Compared as pixels:
    #    one sheet per moment, with every case in the same cell of each sheet.
    cell, cols = 225, 8
    sheets = {}
    with tempfile.TemporaryDirectory() as tmp:
        for label, second in (("start", 0.0), ("later", 1.3), ("wrap", 59.9999)):
            body = [f'<g transform="translate({(i % cols) * cell},{(i // cols) * cell}) scale({cell / 450:g})">'
                    f'{drawn(code, time, second, uid=f"m{i}")}</g>' for i, (code, _, time) in enumerate(cases)]
            png = Path(tmp) / "motion.png"
            rasterise("".join(body), cols * cell, math.ceil(len(cases) / cols) * cell, png)
            w, _, data = read_rgba(png)
            for i, (code, period, _) in enumerate(cases):
                ox, oy = (i % cols) * cell, (i // cols) * cell
                sheets[(code, period, label)] = b"".join(
                    data[4 * ((oy + y) * w + ox):4 * ((oy + y) * w + ox + cell)] for y in range(cell))

    def changed(a, b):
        """Share of pixels, in percent, whose colour differs by more than 8 levels."""
        differing = sum(1 for o in range(0, len(a), 4)
                        if max(abs(a[o] - b[o]), abs(a[o + 1] - b[o + 1]), abs(a[o + 2] - b[o + 2])) > 8)
        return 100 * differing / (len(a) // 4)

    print(f"   {'condition':16} {'moves by day':>13} {'at night':>9}   pixels changed after 1.3 s, in percent "
          "(half-size frames)")
    worst_seam = 0.0
    for code in range(16):
        moved = {}
        for period in ("day", "night"):
            moved[period] = changed(sheets[(code, period, "start")], sheets[(code, period, "later")])
            # Seamless: the last instant of a minute looks like the first. Lightning is
            # left out, because a strike begins exactly on the minute.
            if code != 9:
                seam = changed(sheets[(code, period, "start")], sheets[(code, period, "wrap")])
                worst_seam = max(worst_seam, seam)
                assert seam < 0.05, (code, period, seam)
        print(f"   {code:2} {CONDITION_NAMES[code]:13} {moved['day']:13.2f} {moved['night']:9.2f}")
        if code == 0:
            assert moved["day"] == 0 and moved["night"] == 0, moved
        else:
            assert moved["day"] > 0.02 and moved["night"] > 0.02, (code, moved)
    print("   nothing moves without weather data, for condition 0, with the setting off, or in ambient mode;")
    print(f"   ambient mode draws the same in every condition; the wrap at the minute changes at most "
          f"{worst_seam:.3f}% of pixels")


def check_ambient(wf):
    print("== Ambient lit pixels ==")
    with tempfile.TemporaryDirectory() as tmp:
        for label, time, weather in (("day, dim sun", "12:00", None), ("night, dim moon", "23:30", None),
                                     ("day, thunderstorm", "12:00", 9), ("night, heavy snow", "23:30", 5)):
            env = make_env(date="2026-09-23", time=time, tz=CONTRAST_ZONE, moon=4, weather=weather, second=0.2)
            frag, _ = render_frame(wf, env, ambient=True)
            png = Path(tmp) / "ambient.png"
            rasterise(frag, 450, 450, png)
            w, h, data = read_rgba(png)
            inside = lit = 0
            energy = 0.0
            for y in range(h):
                for x in range(w):
                    if (x - 224.5) ** 2 + (y - 224.5) ** 2 > 225 ** 2:
                        continue
                    inside += 1
                    o = 4 * (y * w + x)
                    lum = max(data[o:o + 3])
                    if lum > 12:
                        lit += 1
                    energy += lum / 255
            print(f"   {label}: {100 * lit / inside:.1f}% of pixels lit, "
                  f"{100 * energy / inside:.1f}% average brightness")
            assert lit / inside < 0.15


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("render", "sheet", "motion"):
        p = sub.add_parser(name)
        p.add_argument("--date", default="2026-06-21")
        p.add_argument("--time", default="10:08")
        p.add_argument("--tz", default="Europe/Stockholm", help="device time zone id")
        p.add_argument("--lat", default="auto", choices=["auto", *MANUAL_LATITUDE],
                       help="Latitude setting: auto, degrees north, or S25 / S40")
        p.add_argument("--style", default="0", choices=["0", "1", "2"], help="0 Vivid, 1 Muted, 2 Mono")
        p.add_argument("--noon", default="0", choices=["0", "1", "2", "3"], help="0 Auto, 1 11:00, 2 12:00, 3 13:00")
        p.add_argument("--weather", type=int, default=None, help="WEATHER.CONDITION value 0..15")
        p.add_argument("--place", default=None, metavar="LAT,LON",
                       help="real position, if not the zone city; needs --weather to have any effect")
        p.add_argument("--no-real", action="store_true", help="turn 'Real sunrise and sunset' off")
        p.add_argument("--no-feed", action="store_true",
                       help="the Sunrise/Sunset complication has no data, as without location access")
        p.add_argument("--chance", type=int, default=100, help="chance of precipitation, 0..100")
        p.add_argument("--fresh", action="store_true",
                       help="a face that has just been installed and remembers no sunrise or sunset yet")
        p.add_argument("--moon", type=int, default=3, help="MOON_PHASE_TYPE 0..7")
        p.add_argument("--12h", dest="h12", action="store_true")
        p.add_argument("--hide-arc", action="store_true")
        p.add_argument("--ambient", action="store_true")
        p.add_argument("--size", type=int, default=454)
        p.add_argument("--step", type=int, default=60, help="sheet: minutes between frames")
        p.add_argument("--second", type=float, default=0.0,
                       help="[SECOND_MILLISECOND] 0..59.999, the phase of the weather motion")
        p.add_argument("--no-motion", action="store_true", help="turn 'Weather motion' off")
        p.add_argument("--frames", type=int, default=12, help="motion: number of frames")
        p.add_argument("--interval", type=float, default=0.25, help="motion: seconds between frames")
        p.add_argument("--out", required=True)
    check = sub.add_parser("check")
    check.add_argument("--only", choices=["sun", "layers", "real", "forecast", "motion", "contrast", "ambient"],
                       help="run one group of checks instead of all seven")
    check.add_argument("--case", choices=[name for name, _, _ in WEATHER_CASES],
                       help="with --only contrast: one weather case instead of all eight")
    args = ap.parse_args()
    wf = use_face(ET.parse(XML_PATH).getroot())
    assert "DEMO BUILD" not in XML_PATH.read_text(encoding="utf-8")[:6000], (
        "watchface.xml is a --demo-weather build; run tools/generate_watchface.py again without the flag")

    if args.cmd == "check" and args.only == "contrast":
        check_contrast(wf, only=args.case)
        return
    if args.cmd == "check" and args.only:
        {"sun": check_sun, "layers": check_layers, "real": check_real, "forecast": check_forecast,
         "motion": check_motion,
         "contrast": check_contrast, "ambient": check_ambient}[args.only](wf)
        return
    if args.cmd == "check":
        check_sun(wf)
        check_layers(wf)
        check_real(wf)
        check_forecast(wf)
        check_motion(wf)
        check_contrast(wf)
        check_ambient(wf)
        return

    place = tuple(float(v) for v in args.place.split(",")) if args.place else None
    common = dict(tz=args.tz, lat=args.lat, style=args.style, noon=args.noon,
                  weather=args.weather, moon=args.moon, h24=not args.h12, show_arc=not args.hide_arc,
                  place=place, real=not args.no_real, feed=not args.no_feed, chance=args.chance,
                  motion=not args.no_motion)

    def moment(time, second):
        """Data sources of one frame. Unless --fresh, the face has already run for a day."""
        memory = None if args.fresh else warm_memory(args.date, time, **common)
        return make_env(date=args.date, time=time, second=second, memory=memory, **common)

    if args.cmd == "render":
        frag, _ = render_frame(wf, moment(args.time, args.second), ambient=args.ambient)
        s = args.size / 450
        rasterise(f'<g transform="scale({s:g})">{frag}</g>', args.size, args.size, args.out)
    else:
        # sheet: one frame per step through the day. motion: successive moments of one minute.
        if args.cmd == "sheet":
            frames = [(f"{m // 60:02d}:{m % 60:02d}", args.second) for m in range(0, 1440, args.step)]
        else:
            frames = [(args.time, (args.second + k * args.interval) % 60) for k in range(args.frames)]
        cols = 6
        cell = 240
        body = []
        for i, (time, second) in enumerate(frames):
            frag, _ = render_frame(wf, moment(time, second), ambient=args.ambient, uid=f"s{i}")
            body.append(f'<g transform="translate({(i % cols) * cell},{(i // cols) * cell}) '
                        f'scale({cell / 450:g})">{frag}</g>')
        rows = math.ceil(len(frames) / cols)
        rasterise(f'<rect width="{cols * cell}" height="{rows * cell}" fill="#202020"/>' + "".join(body),
                  cols * cell, rows * cell, args.out)
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
