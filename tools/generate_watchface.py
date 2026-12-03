#!/usr/bin/env python3
"""Generates watchface/src/main/res/raw/watchface.xml for the Meridian watch face.

The face is Watch Face Format (WFF) version 4. Its sun maths is written here once, as
Python strings holding WFF expressions. Slow values, such as the time zone tables and
the times of sunrise and sunset, become Reference elements that are computed once.
Values that follow the clock are expanded into each Transform and Condition that
uses them.

Standard library only. Usage:

    python3 tools/generate_watchface.py            # writes the XML
    python3 tools/generate_watchface.py --stdout   # prints it instead

For testing the weather motion on an emulator, which has no weather of its own:

    python3 tools/generate_watchface.py --demo-weather

writes a face that ignores the real weather and shows condition [MINUTE] % 16, so
setting the clock to minute 0..15 picks one. --demo-weather=6 pins condition 6. Both
treat 08:00 to 16:00 as day. Never ship that file: run the generator again without
the flag.
"""
import math
import random
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "watchface/src/main/res/raw/watchface.xml"
# "--demo-weather" cycles through the conditions; "--demo-weather=6" pins one.
_DEMO = [a for a in sys.argv if a.startswith("--demo-weather")]
DEMO_WEATHER = bool(_DEMO)
DEMO_CONDITION = _DEMO[0].partition("=")[2] if DEMO_WEATHER else ""
SIZE = 450
C = SIZE // 2  # centre of the dial

# --------------------------------------------------------------------------
# Sun model, as WFF expression text
# --------------------------------------------------------------------------
# Every binary operation is wrapped in parentheses and nested ternaries are
# always parenthesised, so the result never depends on operator precedence.

# Latitude setting. "auto" takes the reference city of the device time zone.
LAT_AUTO = "auto"
MANUAL_LATITUDES = [  # (option id, degrees, string resource), north to south
    ("60", 60, "latitude_nordic"),
    ("55", 55, "latitude_northern"),
    ("45", 45, "latitude_mid"),
    ("25", 25, "latitude_subtropical"),
    ("0", 0, "latitude_equator"),
    ("S25", -25, "latitude_south_subtropical"),
    ("S40", -40, "latitude_south_mid"),
]

# Solar noon setting. "0" works it out from the time zone city, the others pin
# solar noon to a fixed clock time.
NOON_AUTO, NOON_MINUS, NOON_ZERO, NOON_PLUS = "0", "1", "2", "3"

STYLE_VIVID, STYLE_MUTED, STYLE_MONO = "0", "1", "2"

REFRACTION = 0.0236   # added to cos(hour angle); stands in for the -0.833 degree horizon


def tern(cond, a, b):
    return f"({cond} ? {a} : {b})"


def num(value, digits=4):
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") or "0"


def balanced(parts, op):
    """Joins parts pairwise, so 400 terms nest 9 deep instead of 400 deep."""
    parts = list(parts)
    while len(parts) > 1:
        parts = [f"({parts[i]}{op}{parts[i + 1]})" if i + 1 < len(parts) else parts[i]
                 for i in range(0, len(parts), 2)]
    return parts[0]


def load_zones():
    rows = []
    for line in (Path(__file__).resolve().parent / "timezones.tsv").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            zone, lat, lon, offset, dst, _ = line.split("\t")
            rows.append((zone, float(lat), float(lon), float(offset), float(dst)))
    return rows


ZONES = load_zones()


def zone_is(zone):
    return f'([TIMEZONE_ID]=="{zone}")'


def zone_lookup(value_of):
    """Sum of (zone matches ? value : 0) terms; zones sharing a value share a term.

    Written without spaces because it is repeated in every expression that
    needs the location. An unknown zone leaves the sum at 0.
    """
    groups = {}
    for zone, lat, lon, offset, _ in ZONES:
        groups.setdefault(value_of(lat, lon, offset), []).append(zone)
    terms = [f"({balanced([zone_is(z) for z in zones], '||')}?{value}:0)"
             for value, zones in sorted(groups.items()) if float(value) != 0]
    return balanced(terms, "+")


def zone_tan_lat(lat, lon, offset):
    """tan(latitude), with the latitude rounded to half a degree."""
    return num(math.tan(math.radians(max(-85, min(85, round(lat * 2) / 2)))))


def zone_noon_shift(lat, lon, offset):
    """Hours by which mean solar noon is later than 12:00 standard time, in 1.2 minute steps.

    Wrapped to -12..12: Chatham and Kiritimati sit more than 12 h ahead of their own meridian.
    """
    shift = (offset - lon / 15 + 12) % 24 - 12
    return num(round(shift / 0.02) * 0.02, 2)


TZ_TAN_LAT = zone_lookup(zone_tan_lat)
TZ_NOON_SHIFT = zone_lookup(zone_noon_shift)
TZ_IS_SOUTH = balanced([zone_is(z) for z, lat, _, _, _ in ZONES if round(lat) < 0], "||")


def _dst_shift():
    """Hours added while [IS_DAYLIGHT_SAVING_TIME] is true: 1, except in a few zones."""
    odd = {}
    for zone, _, _, _, dst in ZONES:
        if dst not in (0, 1):
            odd.setdefault(num(dst), []).append(zone)
    expr = "1"
    for shift, zones in sorted(odd.items()):
        expr = tern(balanced([zone_is(z) for z in zones], "||"), shift, expr)
    return tern("[IS_DAYLIGHT_SAVING_TIME]", expr, 0)


TZ_DST_SHIFT = _dst_shift()

T = "[HOUR_0_23_MINUTE]"  # local clock time in hours, changes once a minute
_AUTO_LAT = f'([CONFIGURATION.latitude] == "{LAT_AUTO}")'
_AUTO_NOON = f'([CONFIGURATION.solarNoon] == "{NOON_AUTO}")'


def _manual_tan_lat():
    expr = "0"
    for option, degrees, _ in reversed(MANUAL_LATITUDES):
        if degrees:
            expr = tern(f'([CONFIGURATION.latitude] == "{option}")',
                        num(math.tan(math.radians(degrees)), 6), expr)
    return expr


def _series(constant, terms):
    """constant +/- coefficient * fn(k * day angle), as nested parenthesised sums."""
    expr = constant
    for sign, coefficient, fn, k in terms:
        angle = _DAY_ANGLE if k == 1 else f"({k} * {_DAY_ANGLE})"
        expr = f"({expr} {sign} ({coefficient} * {fn}({angle})))"
    return expr


# Spencer (1971) Fourier series over the day angle 2 pi (N - 1) / 365.
_DAY_ANGLE = "(0.0172142 * ([DAY_OF_YEAR] - 1))"
# Solar declination in radians.
DECL = _series("0.006918", [("-", "0.399912", "cos", 1), ("+", "0.070257", "sin", 1),
                            ("-", "0.006758", "cos", 2), ("+", "0.000907", "sin", 2),
                            ("-", "0.002697", "cos", 3), ("+", "0.00148", "sin", 3)])
# Equation of time in hours: how far the real sun runs ahead of the mean sun.
EOT = _series("0.000286", [("+", "0.007135", "cos", 1), ("-", "0.122524", "sin", 1),
                           ("-", "0.055825", "cos", 2), ("-", "0.156031", "sin", 2)])

# --------------------------------------------------------------------------
# References: the variables of WFF version 4
# --------------------------------------------------------------------------
# A Reference publishes a transformed attribute of an element as a data source,
# [REFERENCE.name]. Each value below is computed by a Transform on a hidden holder
# Group and read wherever it is needed, so the zone tables appear once each instead
# of once per expression.
#
# On the Wear OS runtime tested (API 37) a Reference is read one drawn frame after it is written,
# and a still face is drawn once a minute. So every level of a chain of References
# costs a frame of delay. The chain is four levels deep: level 0 reads data sources,
# level 1 reads level 0, and so on, and the scene reads them all. The first three
# levels change twice a day at most; only the last follows the clock.
REFERENCES = []   # (name, expression, default value) of the holders written into the scene


def define(name, expression, default):
    """Declares a value computed once and returns the data source that reads it."""
    REFERENCES.append((name, expression, default))
    return f"[REFERENCE.{name}]"


def wrap_hours(expression):
    """Wraps a difference of clock hours into -12..12."""
    return f"(((({expression}) + 36) % 24) - 12)"


_LATITUDE = tern(_AUTO_LAT, TZ_TAN_LAT, _manual_tan_lat())
# Level 0. Zone city, or the manual settings.
TAN_LAT = define("tanLat", _LATITUDE, 0)
# Clock time of solar noon there.
NOON_MODEL = define("noonModel",
                    tern(_AUTO_NOON,
                         f"(((12 + {TZ_NOON_SHIFT}) + {TZ_DST_SHIFT}) - {EOT})",
                         tern(f'([CONFIGURATION.solarNoon] == "{NOON_MINUS}")', 11,
                              tern(f'([CONFIGURATION.solarNoon] == "{NOON_PLUS}")', 13, 12))), 12)
# Half the day length in hours: H = 12 - (12/pi) * acos(tan(lat) * tan(decl) + refraction).
# 0 during polar night, 12 under the midnight sun. It carries its own copy of the latitude
# table so that it stays on level 0.
HALF_DAY_MODEL = define(
    "halfDayModel",
    f"(12 - (3.819719 * acos(clamp((({_LATITUDE} * tan({DECL})) + {REFRACTION}), -1, 1))))", 6)
_MANUAL_SOUTH = " || ".join(f'([CONFIGURATION.latitude] == "{option}")'
                           for option, degrees, _ in MANUAL_LATITUDES if degrees < 0)
SOUTH = define("south", tern(_AUTO_LAT, tern(TZ_IS_SOUTH, 1, 0), tern(f"({_MANUAL_SOUTH})", 1, 0)), 0)

if DEMO_WEATHER:
    W_OK = "(1 == 1)"
    W_CONDITION = str(int(DEMO_CONDITION)) if DEMO_CONDITION else "([MINUTE] % 16)"
    W_CHANCE = "100"
    NOW_DAY = "(abs(([HOUR_0_23_MINUTE] - 12)) < 4)"
    REAL_ON = "(1 == 0)"
else:
    W_OK = "([WEATHER.IS_AVAILABLE] && !([WEATHER.IS_ERROR]))"
    W_CONDITION = "[WEATHER.CONDITION]"
    W_CHANCE = "[WEATHER.CHANCE_OF_PRECIPITATION]"
    NOW_DAY = "[WEATHER.IS_DAY]"   # the provider's own day/night flag
    REAL_ON = '([CONFIGURATION.realSun] == "TRUE")'


def w_in(*conditions):
    """True when weather is usable and [WEATHER.CONDITION] is one of the values."""
    return f"({W_OK} && (" + " || ".join(f"({W_CONDITION} == {c})" for c in conditions) + "))"


# Every value of the WEATHER.CONDITION enumeration is assigned to one class:
#   0 UNKNOWN_VALUE, 1 CLEAR, 8 SUNNY, 15 WINDY   -> clear: sky left untouched
#   14 PARTLY_CLOUDY                                -> partly: light grey veil
#   2 CLOUDY, 3 FOG, 13 MIST                        -> overcast: desaturate to grey
#   6 RAIN, 12 LIGHT_RAIN, 10 SLEET                 -> rain: darker and cooler
#   4 HEAVY_RAIN, 9 THUNDERSTORM                    -> storm: darker still
#   5 HEAVY_SNOW, 7 SNOW, 11 LIGHT_SNOW             -> snow: pale cool white
W_STORM = w_in(4, 9)
W_RAIN = w_in(6, 10, 12)
W_SNOW = w_in(5, 7, 11)
W_OVERCAST = w_in(2, 3, 13)
W_PARTLY = w_in(14)
W_WET = w_in(4, 6, 9, 10, 12)                      # storm or rain
W_VEILED = w_in(2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13)  # anything that hides stars

# --------------------------------------------------------------------------
# The real sunrise and sunset
# --------------------------------------------------------------------------
# No version of WFF has a sunrise, sunset or location data source. What Wear OS does
# have is the system Sunrise/Sunset complication, which knows the watch's position
# and shows the time of the next sunrise or sunset as text, such as "15:32" or
# "3:32PM". The face keeps a hidden, fixed complication slot on that provider and
# reads the digits back one character at a time, because an expression cannot turn
# text into a number but can compare it with "0" to "9".
FEED_SLOT = "9"
FEED_TEXT = "[COMPLICATION.TEXT]"
NOT_A_DIGIT = -1000   # large enough that a missing digit makes the whole time negative


def _feed_digit(index):
    char = f"subText({FEED_TEXT}, {index}, {index + 1})"
    expr = str(NOT_A_DIGIT)
    for digit in range(9, -1, -1):
        expr = f'(({char} == "{digit}") ? {digit} : {expr})'
    return expr


def _feed_has(letters):
    """Whether one of the letters stands right after the minutes: "8:30AM", "08:30 PM"."""
    tests = [f'(subText({FEED_TEXT}, {i}, {i + 1}) == "{letter}")' for i in (4, 5, 6) for letter in letters]
    return balanced(tests, "||")


def _feed_minutes():
    """Minutes after midnight shown by the complication; negative when it is not a time."""
    two = f"({_feed_digit(1)} >= 0)"                      # "15:32" rather than "3:32PM"
    hour = tern(two, f"((10 * {_feed_digit(0)}) + {_feed_digit(1)})", _feed_digit(0))
    minute = tern(two, f"((10 * {_feed_digit(3)}) + {_feed_digit(4)})",
                  f"((10 * {_feed_digit(2)}) + {_feed_digit(3)})")
    half_day = tern(_feed_has("Pp"), tern(f"({hour} < 12)", 12, 0),
                    tern(_feed_has("Aa"), tern(f"({hour} == 12)", -12, 0), 0))
    return f"clamp(((({hour} + {half_day}) * 60) + {minute}), -1, 1440)"


FEED_MINUTES = _feed_minutes()            # written inside the feed slot, where the text is visible
EVENT = "[REFERENCE.event]"               # minutes after midnight, -1 or 1440 when unknown
EVENT_KNOWN = f"(({EVENT} >= 0) && ({EVENT} < 1440))"
EVENT_HOURS = f"({EVENT} / 60)"
# The complication does not say which of the two it is showing. A sunset is later than
# solar noon and a sunrise is earlier, so the time itself tells.
EVENT_IS_SUNSET = f"({wrap_hours(f'{EVENT_HOURS} - {NOON_MODEL}')} > 0)"
_SUNRISE_MODEL = f"({NOON_MODEL} - {HALF_DAY_MODEL})"
_SUNSET_MODEL = f"({NOON_MODEL} + {HALF_DAY_MODEL})"
# How far the real event is from the zone city's. Anything beyond 4 hours is not believed.
_SUNSET_OFF = wrap_hours(f"{EVENT_HOURS} - {_SUNSET_MODEL}")
_SUNRISE_OFF = wrap_hours(f"{EVENT_HOURS} - {_SUNRISE_MODEL}")
MAX_OFF = 4
# Only the next event is known. The other one is estimated from it. Being east or west
# of the zone city moves sunrise and sunset the same way; being north or south moves
# them opposite ways. For a displacement with no preferred direction the best estimate
# of the other event's offset is k times the known one, with
#   r = |tan(decl)| * sec(lat) / sqrt(1 - tan(lat)^2 tan(decl)^2),  k = (1 - r^2) / (1 + r^2)
# which is 1 at the equinoxes and falls towards 0, or below, near the solstices.
_TAN_DECL_2 = f"(tan({DECL}) * tan({DECL}))"
_TAN_LAT_2 = f"({TAN_LAT} * {TAN_LAT})"
_RATIO_2 = f"(({_TAN_DECL_2} * (1 + {_TAN_LAT_2})) / clamp((1 - ({_TAN_LAT_2} * {_TAN_DECL_2})), 0.02, 1))"
OTHER_SHARE = f"((1 - {_RATIO_2}) / (1 + {_RATIO_2}))"
_USE_EVENT = f"({REAL_ON} && {EVENT_KNOWN})"
_SEES_SUNSET = f"(({_USE_EVENT} && {EVENT_IS_SUNSET}) && (abs({_SUNSET_OFF}) < {MAX_OFF}))"
_SEES_SUNRISE = f"(({_USE_EVENT} && !({EVENT_IS_SUNSET})) && (abs({_SUNRISE_OFF}) < {MAX_OFF}))"
_SUNSET_SHOWN = f"({_SUNSET_MODEL} + {_SUNSET_OFF})"     # the complication's time, near the model's
_SUNRISE_SHOWN = f"({_SUNRISE_MODEL} + {_SUNRISE_OFF})"


def remember(name, while_true, value, default):
    """A value that follows `value` while the condition holds and keeps its last value after.

    The holder reads its own Reference. On the runtime tested (API 37) that returns the value of
    the frame before, which makes a sample-and-hold. The WFF documentation warns that a
    circular reference may be updated only once, so nothing relies on this blindly: see
    MEMORY_WORKS.
    """
    return define(name, tern(while_true, value, f"[REFERENCE.{name}]"), default)


# Which times may be remembered. The watch draws the face a second time, out of sight,
# for the settings screen and the face picker, and gives that copy the complication's
# sample text, "18:32", in place of the real time. On the runtime tested (API 37) both
# copies write the same References, so a sample must never reach a memory. Three things
# keep it out:
#   1. The picture is drawn with the clock at PREVIEW_TIME. Nothing is remembered then.
#   2. A time is remembered only once the complication has shown it for half an hour.
#      The hidden copy is first worked out with the real clock, so its sample starts
#      that wait from the real time, and the wait starts again whenever the text changes.
#   3. The wait has to be over in two frames running. The real face sees the hidden
#      copy's last values for exactly one frame after it comes back.
PREVIEW_CLOCK = "(([HOUR_0_23] == 10) && ([MINUTE] == 8))"   # PREVIEW_TIME below, without the seconds
SETTLE_MINUTES = 30
_STAMP = f"(([DAY_OF_YEAR] * 1440) + round(({T} * 60)))"     # minutes into the year
# The time on show and the minute it was first seen, in one number: time + 1440 * minute.
_WATCH = "[REFERENCE.feedWatch]"
_WATCH_SAME = f"(({_WATCH} >= 0) && (({_WATCH} % 1440) == {EVENT}))"
define("feedWatch", tern(f"({EVENT_KNOWN} && !({PREVIEW_CLOCK}))",
                         tern(_WATCH_SAME, _WATCH, f"({EVENT} + (1440 * {_STAMP}))"), _WATCH), -1)
_WATCHED_FOR = f"({_STAMP} - floor(({_WATCH} / 1440)))"
_SETTLED = (f"(({EVENT_KNOWN} && {_WATCH_SAME}) && "
            f"(({_WATCHED_FOR} >= {SETTLE_MINUTES}) && ({_WATCHED_FOR} <= 2880)))")
_STEADY = define("feedSteady", tern(_SETTLED, 1, 0), 0)
FEED_TRUSTED = f"((({_STEADY} == 1) && {_SETTLED}) && !({PREVIEW_CLOCK}))"

# Level 1. The complication shows one event at a time, so each is remembered while the
# other is on show: this morning's sunrise through the day, this evening's sunset
# through the night. The day of year of the last sighting says how old the memory is.
SUNRISE_SEEN = remember("sunriseKept", f"({_SEES_SUNRISE} && {FEED_TRUSTED})", _SUNRISE_SHOWN, -99)
SUNRISE_SEEN_ON = remember("sunriseKeptOn", f"({_SEES_SUNRISE} && {FEED_TRUSTED})", "[DAY_OF_YEAR]", -99)
SUNSET_SEEN = remember("sunsetKept", f"({_SEES_SUNSET} && {FEED_TRUSTED})", _SUNSET_SHOWN, -99)
SUNSET_SEEN_ON = remember("sunsetKeptOn", f"({_SEES_SUNSET} && {FEED_TRUSTED})", "[DAY_OF_YEAR]", -99)
# A memory of the same kind that is rewritten every minute. If it ever falls behind the
# clock, this runtime does not keep circular references up to date and the memories
# above cannot be trusted either.
_HEARTBEAT = remember("heartbeat", "([DAY_OF_YEAR] > 0)", _STAMP, -99999)
_MEMORY_WORKS = define("memoryWorks", tern(f"(abs(({_STAMP} - {_HEARTBEAT})) <= 5)", 1, 0), 0)
MEMORY_WORKS = f"({_MEMORY_WORKS} == 1)"


def _remembered(seen, seen_on):
    """Whether the memory is usable: the mechanism works and the sighting is at most 2 days old."""
    recent = f"(((([DAY_OF_YEAR] - {seen_on}) + 732) % 366) <= 2)"
    return f"(({MEMORY_WORKS} && ({seen} > -50)) && {recent})"


# A remembered time also has to make a day about as long as the model's. It bounds the
# harm if a wrong time is ever remembered all the same.
DAY_LENGTH_SLACK = 2


def _fits(rise, sset):
    return f"(abs((({sset} - {rise}) - (2 * {HALF_DAY_MODEL}))) < {DAY_LENGTH_SLACK})"


_SUNRISE_KEPT = f"({_remembered(SUNRISE_SEEN, SUNRISE_SEEN_ON)} && {_fits(SUNRISE_SEEN, _SUNSET_SHOWN)})"
_SUNSET_KEPT = f"({_remembered(SUNSET_SEEN, SUNSET_SEEN_ON)} && {_fits(_SUNRISE_SHOWN, SUNSET_SEEN)})"


def _guess(model, other_offset):
    """The event that is not on show and not remembered: model + k * the other event's offset."""
    return tern(f"(abs({other_offset}) < {MAX_OFF})", f"({model} + ({OTHER_SHARE} * {other_offset}))", model)


def _shown(model, own_offset):
    return tern(f"(abs({own_offset}) < {MAX_OFF})", f"({model} + {own_offset})", model)


# Level 2. Clock hours of sunrise and sunset, as good as the face can know them: the
# complication's own time for the next event; for the other one the remembered time,
# or an estimate until it has been seen once.
SUNRISE = define("sunrise", tern(
    _USE_EVENT,
    tern(EVENT_IS_SUNSET,
         tern(_SUNRISE_KEPT, SUNRISE_SEEN, _guess(_SUNRISE_MODEL, _SUNSET_OFF)),
         _shown(_SUNRISE_MODEL, _SUNRISE_OFF)),
    _SUNRISE_MODEL), 6)
SUNSET = define("sunset", tern(
    _USE_EVENT,
    tern(EVENT_IS_SUNSET,
         _shown(_SUNSET_MODEL, _SUNSET_OFF),
         tern(_SUNSET_KEPT, SUNSET_SEEN, _guess(_SUNSET_MODEL, _SUNRISE_OFF))),
    _SUNSET_MODEL), 18)
# Whether the event that is not on show is the remembered one (1) or an estimate (0).
# The label of an estimate is marked with a tilde.
OTHER_IS_EXACT = define("otherExact", tern(
    _USE_EVENT,
    tern(EVENT_IS_SUNSET, tern(_SUNRISE_KEPT, 1, 0), tern(_SUNSET_KEPT, 1, 0)),
    0), 0)
# Whether it is day right now: 1 day, 0 night, -1 unknown. The complication shows the
# next event, so with a sunset on show it is day and with a sunrise on show it is
# night, however many hours ahead that event is. The one exception: the complication
# can go on showing an event for a while after it has passed (seen on the emulator),
# so an event that is less than EVENT_LAG hours behind the clock has happened.
# Failing the complication, the weather provider's IS_DAY flag. This reads the clock,
# so it is written out where it is used.
EVENT_LAG = 2
_JUST_PASSED = f"(((({T} - {EVENT_HOURS}) + 48) % 24) < {EVENT_LAG})"
DAY = tern(_USE_EVENT,
           tern(EVENT_IS_SUNSET, tern(_JUST_PASSED, 0, 1), tern(_JUST_PASSED, 1, 0)),
           tern(W_OK, tern(NOW_DAY, 1, 0), -1))
if DEMO_WEATHER:
    DAY = "-1"   # no day/night flag to go by: the model alone, so the sun shows at any hour

NOON = f"(({SUNRISE} + {SUNSET}) / 2)"                       # clock time of solar noon
H = f"clamp((({SUNSET} - {SUNRISE}) / 2), 0, 12)"            # half the day length
U = wrap_hours(f"{T} - {NOON}")                              # hours since solar noon, -12..12
GATE_DAY = tern(f"({DAY} == 0)", 0, 1)     # 1 unless it is known to be night
GATE_NIGHT = tern(f"({DAY} == 1)", 0, 1)   # 1 unless it is known to be day

# --------------------------------------------------------------------------
# Day and night as a correction
# --------------------------------------------------------------------------
# Knowing that it is day pins "hours since sunrise" at or above zero, whatever the
# estimate says; knowing that it is night after noon does the same for sunset. When
# the complication has no time to give, the weather forecast stands in: it says
# whether it is day now and at each of the next eight full hours, which puts the next
# sunrise or sunset inside a window of at most one hour.
FORECAST_HOURS = 8
FORECAST_SLACK = 0.1     # hours of tolerance either side of a window
TRUTH_ON = f"({REAL_ON} && ({DAY} >= 0))"
IS_DAY_NOW = f"({DAY} == 1)"
WINDOW_ON = f"({TRUTH_ON} && !({EVENT_KNOWN}))"   # the forecast windows, only without the complication
MORNING = f"({T} < 12)"
_INTO_HOUR = f"fract({T})"   # hours since the last full hour


def _first_hour(day):
    """1..8: the first forecast hour that is day (or night); 0 if none or data missing."""
    expr = "0"
    for k in range(FORECAST_HOURS, 0, -1):
        is_day = f"[WEATHER.HOURS.{k}.IS_DAY]"
        expr = tern(f"[WEATHER.HOURS.{k}.IS_AVAILABLE]",
                    tern(is_day, k, expr) if day else tern(is_day, expr, k), 0)
    return expr


FIRST_DAY_HOUR = _first_hour(True)      # read at night: sunrise falls in the hour before it
FIRST_NIGHT_HOUR = _first_hour(False)   # read by day: sunset falls in the hour before it


def _window(first_hour):
    """Bounds on 'hours since the event' for an event in the hour before forecast hour k.

    Forecast hour k is k - fract(now) hours away. The event is still ahead, so the
    value is negative: between -(k - fract) and -(k - 1 - fract), and never above 0.
    """
    lower = f"(({_INTO_HOUR} - {first_hour}) - {FORECAST_SLACK})"
    upper = f"clamp(((({_INTO_HOUR} - {first_hour}) + 1) + {FORECAST_SLACK}), -99, 0)"
    return lower, upper


_RISE_LO, _RISE_HI = _window(FIRST_DAY_HOUR)
_SET_LO, _SET_HI = _window(FIRST_NIGHT_HOUR)
# Hours since sunrise. By day the sun has risen, so not below 0. In the small hours
# of a night, sunrise is held inside its forecast window.
P_LOWER = tern(TRUTH_ON,
               tern(IS_DAY_NOW, 0,
                    tern(f"(({WINDOW_ON} && {MORNING}) && ({FIRST_DAY_HOUR} > 0))", _RISE_LO, -99)), -99)
P_UPPER = tern(f"(({WINDOW_ON} && !({IS_DAY_NOW})) && ({MORNING} && ({FIRST_DAY_HOUR} > 0)))",
               _RISE_HI, 99)
# Hours since sunset. By day, sunset is held inside its forecast window. On a night
# after noon the sun has set, so not below 0.
Q_LOWER = tern(TRUTH_ON,
               tern(IS_DAY_NOW, tern(f"({WINDOW_ON} && ({FIRST_NIGHT_HOUR} > 0))", _SET_LO, -99),
                    tern(MORNING, -99, 0)),
               -99)
Q_UPPER = tern(f"(({WINDOW_ON} && {IS_DAY_NOW}) && ({FIRST_NIGHT_HOUR} > 0))", _SET_HI, 99)

# Level 3. Hours since sunrise and since sunset, negative before them. These two do
# read the clock, and as References they reach the sky one drawn frame late: at most a
# minute on a still face, which no sky colour shows. In return the fourteen places that
# use them each evaluate one short expression a minute instead of a 6 KB one.
P = define("sinceSunrise", f"clamp(({U} + {H}), {P_LOWER}, {P_UPPER})", 6)
Q = define("sinceSunset", f"clamp(({U} - {H}), {Q_LOWER}, {Q_UPPER})", -6)
# Where a layer depends on both sunrise and sunset it is split into two nested groups,
# whose alphas multiply.


def ramp(x, start, end):
    """Alpha 0 at x = start, 255 at x = end; start may be above end for a falling ramp."""
    span = abs(end - start)
    if end < start:                      # falling: (start - x) / span
        inner = f"(({num(start)} - {x}) / {num(span)})"
    elif start == 0:
        inner = f"({x} / {num(span)})"
    elif start > 0:
        inner = f"(({x} - {num(start)}) / {num(span)})"
    else:
        inner = f"(({x} + {num(-start)}) / {num(span)})"
    return f"clamp({inner}, 0, 1)"


def alpha_of(*factors):
    """round(255 * product of factors), fully parenthesised."""
    expr = "255"
    for factor in factors:
        expr = f"({expr} * {factor})"
    return f"round({expr})"


def trapezoid(x, rise_from, full_from, full_until):
    """Alpha that ramps 0..255 over rise_from..full_from, holds, then ramps down as steeply.

    Uses x once. The falling ramp is always hidden behind the next layer up.
    """
    centre = (full_from + full_until) / 2
    half_width = (full_until - full_from) / 2 + (full_from - rise_from)
    slope = 1 / (full_from - rise_from)
    shifted = f"({x} - {num(centre)})" if centre >= 0 else f"({x} + {num(-centre)})"
    return f"round((255 * clamp(({num(slope)} * ({num(half_width)} - abs({shifted}))), 0, 1)))"


# Sky keyframes in hours. Night is the opaque base layer and needs no expression.
ALPHA = {
    "predawn": trapezoid(P, -1.5, -0.75, 0.25),   # until the sunrise layer is opaque
    "sunrise": trapezoid(P, -0.75, 0, 0.55),      # until the day layer is opaque
    # Day fades in from 12 minutes before sunrise to 33 minutes after, and out over the
    # same span around sunset, where the golden and dusk layers are already covering it.
    "day": alpha_of(ramp(P, -0.2, 0.55)),
    "day_until_sunset": alpha_of(ramp(Q, 0.2, -0.55)),
    "golden": trapezoid(Q, -1.5, -1, 0.1),        # until the dusk layer is opaque
    "dusk": trapezoid(Q, -0.5, 0.1, 0.6),         # then fades into the night
}
# Stars and moon fade out from 66 to 12 minutes before sunrise, and in from 12 to 66
# minutes after sunset. Only one of the two is ever above zero.
NIGHT_BEFORE_SUNRISE = alpha_of(ramp(P, -0.2, -1.1), GATE_NIGHT)
NIGHT_AFTER_SUNSET = alpha_of(ramp(Q, 0.2, 1.1), GATE_NIGHT)
STARS_DIM = tern(W_VEILED, 77, 255)               # 30% under cloud, rain or snow
# The sun is hidden at and below the horizon and fully shown 7.5 minutes inside it.
SUN_AFTER_SUNRISE = alpha_of(ramp(P, 0, 0.125))
SUN_BEFORE_SUNSET = alpha_of(ramp(Q, 0, -0.125), GATE_DAY)
SUN_ANGLE = f"(360 + (15 * {U}))"        # 15 degrees per hour, solar noon at 12 o'clock
SUNRISE_ANGLE = f"(360 - (15 * {H}))"
SUNSET_ANGLE = f"(15 * {H})"
ARC_SWEEP = f"(30 * {H})"
# Clock times of sunrise and sunset, for the two labels beside the top slot. They are
# the same two values that place the ticks. With the real sunrise and sunset in use, the
# label of the next event repeats the system complication to the minute.
_IS_24H = "[IS_24_HOUR_MODE]"


def _two_digits(value):
    """Zero-padded text: 5 becomes "105", of which characters 1 and 2 are kept."""
    return f'subText(numberFormat("#", ({value} + 100)), 1, 3)'


def clock_label(clock_hours):
    """(hours, minutes) expressions for a clock time; hours follow the 12/24 h setting."""
    minutes = f"((round(({clock_hours} * 60)) + 2880) % 1440)"   # 0..1439 after midnight
    hour = (f"(((floor(({minutes} / 60)) + {tern(_IS_24H, 0, 11)}) % {tern(_IS_24H, 24, 12)})"
            f" + {tern(_IS_24H, 0, 1)})")
    return _two_digits(hour), _two_digits(f"({minutes} % 60)")


SUNRISE_LABEL = clock_label(SUNRISE)
SUNSET_LABEL = clock_label(SUNSET)
# The label of the event that is neither on show in the complication nor remembered is
# an estimate, and is drawn at 55% to say so.
ESTIMATE_ALPHA = 140
SUNRISE_LABEL_ALPHA = tern(f"(({_USE_EVENT} && {EVENT_IS_SUNSET}) && ({OTHER_IS_EXACT} == 0))",
                           ESTIMATE_ALPHA, 255)
SUNSET_LABEL_ALPHA = tern(f"(({_USE_EVENT} && !({EVENT_IS_SUNSET})) && ({OTHER_IS_EXACT} == 0))",
                          ESTIMATE_ALPHA, 255)
# The moon is drawn for the northern hemisphere and turned upside down south of the equator.
MOON_ANGLE = tern(f"({SOUTH} == 1)", 180, 0)
# Dark text is used while the day or golden layer dominates and it is not raining.
# The switch sits where light and dark text read equally well against the sky, which
# tools/wff_preview.py measured per style (Muted is paler) and for the snow veil.
# (hours after sunrise from which the text is dark, hours relative to sunset until which it is)
TEXT_SWITCH = {
    STYLE_VIVID: {"clear": (0.27, -0.19), "overcast": (0.16, -0.17), "snow": (0, -0.07)},
    STYLE_MUTED: {"clear": (0.04, -0.11), "overcast": (0.03, -0.11), "snow": (-0.1, -0.01)},
    STYLE_MONO: {"clear": (0.22, -0.24), "overcast": (0.16, -0.21), "snow": (0.03, -0.11)},
}


def _text_switch(side):
    def by_weather(style):
        t = TEXT_SWITCH[style]
        return tern(W_SNOW, t["snow"][side], tern(W_OVERCAST, t["overcast"][side], t["clear"][side]))
    return tern(f'([CONFIGURATION.style] == "{STYLE_MUTED}")', by_weather(STYLE_MUTED),
                tern(f'([CONFIGURATION.style] == "{STYLE_MONO}")', by_weather(STYLE_MONO),
                     by_weather(STYLE_VIVID)))


BRIGHT_AFTER_SUNRISE = f"(({P} > {_text_switch(0)}) && !({W_WET}))"
BRIGHT_BEFORE_SUNSET = f"({Q} < {_text_switch(1)})"

# --------------------------------------------------------------------------
# Weather motion
# --------------------------------------------------------------------------
# Everything that moves is driven by [SECOND_MILLISECOND]: the seconds within the
# minute, with the milliseconds as the fraction. Every motion repeats after a period
# that divides 60 s, so nothing jumps when the source wraps at the minute.
#
# The runtime re-evaluates and redraws these 10 times a second (measured on API 37),
# so they are kept tiny and never share an expression with the sun maths. A sheet of
# rain is one Group with one Transform; the drops inside it are static. Speeds are
# chosen for 10 frames a second: a drop moves about its own length per frame.
#
#   0 UNKNOWN_VALUE                      -> nothing moves
#   1 CLEAR, 8 SUNNY                     -> by day the sun's rays turn; at night stars twinkle
#   14 PARTLY_CLOUDY                     -> a few clouds drift (and stars twinkle at night)
#   2 CLOUDY                             -> two layers of cloud drift at different speeds
#   3 FOG, 13 MIST                       -> fog banks slide in opposite directions
#   15 WINDY                             -> streaks race across (and stars twinkle at night)
#   12 LIGHT_RAIN, 6 RAIN, 4 HEAVY_RAIN  -> slanted rain: about 12, 38 or 70 drops on the screen
#   9 THUNDERSTORM                       -> heavy rain, dark cloud and lightning
#   10 SLEET                             -> light rain mixed with a few snowflakes
#   11 LIGHT_SNOW, 7 SNOW, 5 HEAVY_SNOW  -> swaying snow: about 12, 40 or 60 flakes
TICK = "[SECOND_MILLISECOND]"


def cycle(period):
    """Sawtooth 0..1 that repeats every `period` seconds."""
    assert abs(60 / period - round(60 / period)) < 1e-9, f"{period} s does not divide a minute"
    return f"fract(({TICK} / {num(period)}))"


def wave(period, phase=0.0):
    """sin() that completes one swing every `period` seconds."""
    assert abs(60 / period - round(60 / period)) < 1e-9, f"{period} s does not divide a minute"
    angle = f"({TICK} * {num(2 * math.pi / period, 6)})"
    return f"sin(({angle} + {num(phase, 2)}))" if phase else f"sin({angle})"


def pulse(low, high, period, phase=0.0):
    """Alpha that swings between low and high."""
    return f"round(({num((low + high) / 2)} + ({num((high - low) / 2)} * {wave(period, phase)})))"


W_CLOUD_FAR = w_in(2, 14)
W_CLOUD_NEAR = w_in(2)
W_STORM_CLOUD = w_in(4, 9)
W_FOG = w_in(3, 13)
W_WIND = w_in(15)
W_LIGHTNING = w_in(9)
W_RAINING = w_in(4, 6, 9, 10, 12)
W_SNOWING = w_in(5, 7, 10, 11)
# WFF has no rainfall amount. The condition picks how many sheets fall, and the chance
# of precipitation, the only other number there is, sets how strongly they are drawn:
# 45% opacity at a chance of 0, full at 100.
# It is a Reference so that the weather source is read by a part of the face that is
# always there; see weather_keep_alive().
PRECIPITATION_ALPHA = define("precipitation",
                             f"round((255 * clamp((0.45 + (0.0055 * {W_CHANCE})), 0.45, 1)))", 255)
W_TWINKLE = f"({w_in(1, 8, 14, 15)} && !({NOW_DAY}))"
W_SUN_RAYS = f"({w_in(1, 8)} && {NOW_DAY})"
DAY_NIGHT_ALPHA = tern(NOW_DAY, 255, 120)   # clouds and fog are fainter at night

FALL_TILE = 480    # height of one sheet of rain or snow; it is drawn twice so it wraps
RAIN_SLANT = 12    # degrees
RAIN_COLOR = "E8EEF5"
# (name, conditions, seconds per tile, drops per tile, shortest, longest, thickness, alpha)
# A tile is 450 x 480 px and the round screen shows about three quarters of it, so light
# rain puts about 12 drops on the screen, rain about 38 and heavy rain about 70.
RAIN_SHEETS = [
    ("rain_light", (10, 12), 2.4, 16, 12, 18, 1.5, 0x66),          # 200 px/s
    ("rain_far", (4, 6, 9), 2, 36, 16, 24, 1.8, 0x70),             # 240 px/s
    ("rain_near", (4, 6, 9), 1.5, 16, 28, 40, 2, 0x80),            # 320 px/s
    ("rain_heavy", (4, 9), 1.2, 42, 36, 50, 2.5, 0x8C),            # 400 px/s
]
# (name, conditions, seconds per tile, flakes per tile, smallest, largest radius, alpha,
#  sway in px, seconds per sway, phase)
# Light snow and sleet put about 12 flakes on the screen, snow about 40, heavy snow about 60.
SNOW_SHEETS = [
    ("snow_light", (10, 11), 12, 16, 1.8, 2.8, 0xCC, 7, 10, 1.0),  # 40 px/s
    ("snow_far", (5, 7), 15, 34, 1.6, 2.3, 0xB3, 5, 10, 0),        # 32 px/s
    ("snow_mid", (5, 7), 10, 20, 2.4, 3.2, 0xD9, 9, 6, 2.1),       # 48 px/s
    ("snow_near", (5,), 6, 26, 3.2, 4.5, 0xF2, 13, 5, 4.2),        # 80 px/s
]
SNOW_RIM = "#73465366"   # thin dark rim, so flakes still read against a pale daytime sky
# Rain and snow cross the time and date. A mask thins them to this share inside the
# text plate, so that a flake behind a digit cannot take the contrast below 4.5:1.
RAIN_BEHIND_TEXT, SNOW_BEHIND_TEXT = 0x73, 0x2E   # 45% and 18%
FLASH_BEHIND_TEXT = 0x66                          # lightning: 40%
FALL_MASK_R, FALL_MASK_BOX = 230, 372   # mask ellipse 460 x 285, on a 744 px square part

# Clouds, fog and wind move sideways and stay in two bands, above and below the text.
BAND_TOP_END, BAND_BOTTOM_START = 136, 316
CLOUD_PUFFS = [(-36, 6, 22), (-13, -5, 30), (16, -9, 34), (43, 4, 24)]   # (dx, dy, radius)
CLOUD_LIGHT = "#B3FFFFFF #70FFFFFF #00FFFFFF"
CLOUD_DARK = "#A610161F #6610161F #0010161F"
FOG_COLORS = "#99E4E8EC #66E4E8EC #00E4E8EC"
WIND_COLOR = "FFFFFF"
# Lightning: a strike every 12 s and another every 20 s, 7 s out of step, so the
# minute holds eight strikes at uneven gaps. Each is one flash and a weaker flicker.
STRIKES = [f"({TICK} % 12)", f"(({TICK} + 13) % 20)"]


def strike_alpha(since, peak):
    """Flash that decays over 0.4 s, then a flicker of 60% of it around 0.65 s."""
    flash = f"clamp((1 - ({since} * 2.5)), 0, 1)"
    flicker = f"(0.6 * clamp((1 - (abs(({since} - 0.65)) * 6)), 0, 1))"
    return f"({peak} * ({flash} + {flicker}))"


SKY_FLASH = f"round(({strike_alpha(STRIKES[0], 105)} + {strike_alpha(STRIKES[1], 105)}))"

# --------------------------------------------------------------------------
# Palette
# --------------------------------------------------------------------------
LAYERS = ["night", "predawn", "sunrise", "day", "golden", "dusk"]  # bottom to top
LAYER_CLASS = {"night": "dark", "predawn": "dark", "sunrise": "mid", "dusk": "mid",
               "day": "bright", "golden": "bright"}

# Top-to-bottom gradient stops (colour, position); the horizon is the bottom edge.
SKY = {
    STYLE_VIVID: {
        "night": [("#02030A", 0), ("#070D26", 0.55), ("#111C47", 1)],
        "predawn": [("#0D1040", 0), ("#2A1E69", 0.55), ("#5A3A8C", 1)],
        "sunrise": [("#28225F", 0), ("#5C3276", 0.48), ("#D86A84", 0.8), ("#FFB45C", 1)],
        "day": [("#3A86D6", 0), ("#6BAEE8", 0.55), ("#B5DCF7", 1)],
        "golden": [("#6C9ACB", 0), ("#E8C88C", 0.45), ("#F4BC58", 0.78), ("#FFD98C", 1)],
        "dusk": [("#22124B", 0), ("#552670", 0.52), ("#C8553F", 0.83), ("#FF9A3D", 1)],
    },
    STYLE_MUTED: {
        "night": [("#161A2E", 0), ("#222844", 0.55), ("#343C60", 1)],
        "predawn": [("#262A50", 0), ("#3F3D6C", 0.55), ("#6F6494", 1)],
        "sunrise": [("#3C3A66", 0), ("#6A5480", 0.48), ("#D49CA6", 0.8), ("#F4CFA2", 1)],
        "day": [("#8DB6DC", 0), ("#AECDE6", 0.55), ("#DAE9F3", 1)],
        "golden": [("#A3BDD6", 0), ("#EAD7B0", 0.45), ("#EFCB94", 0.78), ("#F8E6C4", 1)],
        "dusk": [("#3A3260", 0), ("#64497A", 0.52), ("#CB8C7C", 0.83), ("#F2BE90", 1)],
    },
    STYLE_MONO: {
        "night": [("#050505", 0), ("#0E0E0F", 0.55), ("#1B1B1D", 1)],
        "predawn": [("#111113", 0), ("#222225", 0.55), ("#3B3B3F", 1)],
        "sunrise": [("#1D1D20", 0), ("#39393D", 0.48), ("#7F7F83", 0.8), ("#B6B6B9", 1)],
        "day": [("#8F9296", 0), ("#B4B7BB", 0.55), ("#DCDEE1", 1)],
        "golden": [("#8C8C8C", 0), ("#B8B8B8", 0.45), ("#C9C9C9", 0.78), ("#DCDCDC", 1)],
        "dusk": [("#1B1B1E", 0), ("#36363A", 0.52), ("#6F6F73", 0.83), ("#A2A2A6", 1)],
    },
}

# Weather veils as #AARRGGBB, per layer brightness class. "colour" is used by
# Vivid and Muted, "mono" keeps the Mono style strictly neutral.
TINT = {
    "colour": {
        "dark": {"storm": "#99020409", "rain": "#73050A16", "snow": "#33B4C0CE",
                 "overcast": "#73454B55", "partly": "#38454B55"},
        "mid": {"storm": "#A6050B16", "rain": "#850B1626", "snow": "#2EDCE5EE",
                "overcast": "#8C5E646D", "partly": "#475E646D"},
        "bright": {"storm": "#BF0A1424", "rain": "#A6122036", "snow": "#8CF2F6FA",
                   "overcast": "#99A3ABB5", "partly": "#4DA3ABB5"},
    },
    "mono": {
        "dark": {"storm": "#8C000000", "rain": "#66000000", "snow": "#2EC8C8C8",
                 "overcast": "#733C3C3E", "partly": "#383C3C3E"},
        "mid": {"storm": "#A6050505", "rain": "#850A0A0A", "snow": "#2EE0E0E0",
                "overcast": "#8C5F5F61", "partly": "#475F5F61"},
        "bright": {"storm": "#BF0C0C0C", "rain": "#A6161616", "snow": "#8CF5F5F5",
                   "overcast": "#99A8A8AA", "partly": "#4DA8A8AA"},
    },
}
WEATHER_CLASSES = [("storm", W_STORM), ("rain", W_RAIN), ("snow", W_SNOW),
                   ("overcast", W_OVERCAST), ("partly", W_PARTLY)]

TEXT_LIGHT = "#FFFFFFFF"
TEXT_DARK = "#FF0C1118"
SUN_ACCENT = "#FFFFB300"   # the one colour that survives in the Mono style
AMBIENT_GREY = "#FF8C8C8C"
AMBIENT_GLYPH_ALPHA = 120   # sun and moon at 47% in ambient mode
AMBIENT_OUTLINE = "#FFDCDCDC"

# Layout (450 x 450 canvas). Everything stays inside a 215 px radius.
ARC_RADIUS = 204
TIME_Y, TIME_H, TIME_SIZE = 146, 120, 118
DATE_Y, DATE_H, DATE_SIZE = 268, 40, 31
SLOT = 92   # about 39 dp on a 192 dp screen and 46 dp on a 227 dp screen
SLOT_TOP_Y, SLOT_BOTTOM_Y, SLOT_BOTTOM_DX = 42, 312, 54
# (slot id, name, string resource, centre x, top y, default system provider, default type)
SLOTS = [
    # The top slot used to default to Sunrise/Sunset. The two labels beside it now show
    # those times, so it starts on something else.
    ("0", "top", "slot_top", C, SLOT_TOP_Y, "UNREAD_NOTIFICATION_COUNT", "SHORT_TEXT"),
    ("1", "bottom_left", "slot_bottom_left", C - SLOT_BOTTOM_DX, SLOT_BOTTOM_Y, "STEP_COUNT", "SHORT_TEXT"),
    ("2", "bottom_right", "slot_bottom_right", C + SLOT_BOTTOM_DX, SLOT_BOTTOM_Y, "WATCH_BATTERY",
     "RANGED_VALUE"),
]
MOON_X, MOON_Y, MOON_BOX, MOON_R = 67, 100, 56, 17
# Sunrise and sunset labels: two pills either side of the top slot.
LABEL_W, LABEL_H = 82, 30
LABEL_Y = SLOT_TOP_Y + SLOT // 2 - LABEL_H // 2
LABEL_LEFT_X = C - SLOT // 2 - 5 - LABEL_W
LABEL_RIGHT_X = C + SLOT // 2 + 5
SCRIM_R, SCRIM_CY, SCRIM_SQUASH = 196, 229, 0.62   # text plate: 392 x 243 ellipse


# --------------------------------------------------------------------------
# Tiny XML writer
# --------------------------------------------------------------------------
def esc(value):
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def attr(key, value):
    """Double-quoted unless the value holds string literals, which then stay readable."""
    text = esc(value)
    if '"' in text and "'" not in text:
        return f" {key}='{text}'"
    return f' {key}="{text.replace(chr(34), "&quot;")}"'


class Xml:
    def __init__(self):
        self.lines = []
        self.depth = 0

    def _attrs(self, attrs):
        return "".join(attr(k, v) for k, v in attrs.items() if v is not None)

    def raw(self, text):
        self.lines.append("  " * self.depth + text)

    def comment(self, text):
        self.raw(f"<!-- {text} -->")

    def leaf(self, tag, **attrs):
        self.raw(f"<{tag}{self._attrs(attrs)}/>")

    def open(self, tag, **attrs):
        self.raw(f"<{tag}{self._attrs(attrs)}>")
        self.depth += 1

    def close(self, tag):
        self.depth -= 1
        self.raw(f"</{tag}>")

    def node(self, tag, **attrs):
        return _Node(self, tag, attrs)

    def text(self):
        return "\n".join(self.lines) + "\n"


class _Node:
    def __init__(self, xml, tag, attrs):
        self.xml, self.tag, self.attrs = xml, tag, attrs

    def __enter__(self):
        self.xml.open(self.tag, **self.attrs)

    def __exit__(self, *exc):
        self.xml.close(self.tag)


FULL = dict(x=0, y=0, width=SIZE, height=SIZE)


def group(x, name, **attrs):
    return x.node("Group", name=name, **{**FULL, **attrs})


def transform(x, target, value):
    x.leaf("Transform", target=target, value=value)


def in_ambient(x, alpha):
    x.leaf("Variant", mode="AMBIENT", target="alpha", value=alpha)


def hide_in_ambient(x):
    in_ambient(x, 0)


def fnum(v):
    return f"{v:.2f}".rstrip("0").rstrip(".")


def ellipse(x, cx, cy, r, fill=None, stroke=None, thickness=None, rx=None):
    rx = r if rx is None else rx
    with x.node("Ellipse", x=fnum(cx - rx), y=fnum(cy - r), width=fnum(2 * rx), height=fnum(2 * r)):
        if fill:
            x.leaf("Fill", color=fill)
        if stroke:
            x.leaf("Stroke", color=stroke, thickness=thickness)


def gradient_base(colors):
    """Fill colour to put under a gradient: the last stop's colour, fully opaque.

    The runtime multiplies a gradient by the alpha of the Fill it sits in, so a
    transparent Fill colour draws nothing at all. Seen on the API 37 runtime with a
    small test face: a half-transparent Fill gave a gradient at half strength.
    """
    return "#FF" + colors.split()[-1][-6:]


def condition(x, cases, default=None):
    """cases: [(name, expression, body_fn)]; default: body_fn or None."""
    with x.node("Condition"):
        with x.node("Expressions"):
            for name, expr, _ in cases:
                x.raw(f'<Expression name="{name}"><![CDATA[{expr}]]></Expression>')
        for name, _, body in cases:
            with x.node("Compare", expression=name):
                body()
        if default:
            with x.node("Default"):
                default()


# --------------------------------------------------------------------------
# Scene parts
# --------------------------------------------------------------------------
def user_configurations(x):
    with x.node("UserConfigurations"):
        with x.node("ListConfiguration", id="latitude", displayName="config_latitude",
                    screenReaderText="config_latitude", defaultValue=LAT_AUTO):
            x.leaf("ListOption", id=LAT_AUTO, displayName="latitude_auto", screenReaderText="latitude_auto")
            for option, _, label in MANUAL_LATITUDES:
                x.leaf("ListOption", id=option, displayName=label, screenReaderText=label)
        with x.node("ListConfiguration", id="solarNoon", displayName="config_solar_noon",
                    screenReaderText="config_solar_noon", defaultValue=NOON_AUTO):
            for oid, label in [(NOON_AUTO, "solar_noon_auto"), (NOON_MINUS, "solar_noon_minus"),
                               (NOON_ZERO, "solar_noon_zero"), (NOON_PLUS, "solar_noon_plus")]:
                x.leaf("ListOption", id=oid, displayName=label, screenReaderText=label)
        with x.node("ListConfiguration", id="style", displayName="config_style",
                    screenReaderText="config_style", defaultValue=STYLE_VIVID):
            for oid, label in [(STYLE_VIVID, "style_vivid"), (STYLE_MUTED, "style_muted"),
                               (STYLE_MONO, "style_mono")]:
                x.leaf("ListOption", id=oid, displayName=label, screenReaderText=label)
        x.leaf("BooleanConfiguration", id="showArc", displayName="config_show_arc",
               screenReaderText="config_show_arc", defaultValue="TRUE")
        x.leaf("BooleanConfiguration", id="realSun", displayName="config_real_sun",
               screenReaderText="config_real_sun", defaultValue="TRUE")
        x.leaf("BooleanConfiguration", id="weatherMotion", displayName="config_weather_motion",
               screenReaderText="config_weather_motion", defaultValue="TRUE")


def full_rect(x, fill, gradient=None):
    with x.node("PartDraw", **FULL):
        with x.node("Rectangle", x=0, y=0, width=SIZE, height=SIZE):
            if gradient:
                with x.node("Fill", color=fill):
                    x.leaf("LinearGradient", startX=0, startY=0, endX=0, endY=SIZE,
                           colors=" ".join(c for c, _ in gradient),
                           positions=" ".join(fnum(p) for _, p in gradient))
            else:
                x.leaf("Fill", color=fill)


def sky(x):
    x.comment("Sky: night as the base, five gradients cross-faded over it by hours "
              "since sunrise / sunset")
    with group(x, "sky"):
        hide_in_ambient(x)
        for layer in LAYERS:
            def styles(layer=layer):
                with x.node("ListConfiguration", id="style"):
                    for style, style_name in [(STYLE_VIVID, "vivid"), (STYLE_MUTED, "muted"),
                                              (STYLE_MONO, "mono")]:
                        stops = SKY[style][layer]
                        tints = TINT["mono" if style == STYLE_MONO else "colour"][LAYER_CLASS[layer]]
                        with x.node("ListOption", id=style):
                            with group(x, f"sky_{layer}_{style_name}"):
                                full_rect(x, stops[0][0], stops)
                                condition(x, [
                                    (wclass, expr, (lambda c=tints[wclass]: full_rect(x, c)))
                                    for wclass, expr in WEATHER_CLASSES])

            with group(x, f"sky_{layer}", alpha=255 if layer == "night" else 0):
                if layer != "night":
                    transform(x, "alpha", ALPHA[layer])
                if layer == "day":
                    # Nested groups multiply: faded in after sunrise, faded out before sunset.
                    with group(x, "sky_day_until_sunset", alpha=0):
                        transform(x, "alpha", ALPHA["day_until_sunset"])
                        styles()
                else:
                    styles()


def star_field():
    """Deterministic star positions that avoid the text, the slots and the moon."""
    rng = random.Random(60)
    out = []
    while len(out) < 54:
        px, py = rng.uniform(12, SIZE - 12), rng.uniform(12, SIZE - 12)
        if math.hypot(px - C, py - C) > 192:      # keep clear of the sun arc
            continue
        if 40 < px < SIZE - 40 and TIME_Y - 6 < py < DATE_Y + DATE_H + 6:
            continue                               # time and date block
        if any(math.hypot(px - slot[3], py - (slot[4] + SLOT / 2)) < SLOT / 2 + 8 for slot in SLOTS):
            continue                               # complication slots
        if math.hypot(px - (MOON_X + MOON_BOX / 2), py - (MOON_Y + MOON_BOX / 2)) < MOON_BOX / 2 + 4:
            continue
        if LABEL_Y - 6 < py < LABEL_Y + LABEL_H + 6 and any(
                left - 6 < px < left + LABEL_W + 6 for left in (LABEL_LEFT_X, LABEL_RIGHT_X)):
            continue                               # sunrise and sunset labels
        if py > 300 and rng.random() < 0.55:       # thin out towards the horizon
            continue
        radius = rng.choice([0.9, 1.0, 1.0, 1.2, 1.2, 1.5, 1.5, 1.9, 2.4])
        alpha = rng.choice([0x40, 0x59, 0x73, 0x8C, 0xA6, 0xCC, 0xF2])
        out.append((round(px, 1), round(py, 1), radius, alpha))
    return out


def sparkles(x):
    """Twinkle: a brighter dot over the nine largest stars, in three groups out of step."""
    brightest = sorted(star_field(), key=lambda s: -s[2] * s[3])[:9]
    for k, (period, phase) in enumerate(((3, 0), (4, 1.3), (5, 2.9))):
        with x.node("PartDraw", name=f"sparkle_{k}", alpha=0, **FULL):
            transform(x, "alpha", pulse(0, 220, period, phase))
            for px, py, radius, _ in brightest[k::3]:
                ellipse(x, px, py, radius + 0.9, fill="#FFFFFFFF")


def night_sky(x):
    x.comment("Night: stars and moon, drawn twice. One copy fades out before sunrise, the "
              "other fades in after sunset, and only one is ever visible. In ambient mode "
              "the stars go and the moon stays, dimmed, as the night glyph")
    for name, fade in (("night_before_sunrise", NIGHT_BEFORE_SUNRISE),
                       ("night_after_sunset", NIGHT_AFTER_SUNSET)):
        with group(x, name, alpha=0):
            transform(x, "alpha", fade)
            with group(x, "stars_active"):
                hide_in_ambient(x)
                with group(x, "stars"):
                    transform(x, "alpha", STARS_DIM)
                    with x.node("PartDraw", **FULL):
                        for px, py, radius, opacity in star_field():
                            ellipse(x, px, py, radius, fill=f"#{opacity:02X}FFFFFF")
                    with_motion(x, lambda: when(x, "twinkle", W_TWINKLE, lambda: sparkles(x)))
            moon(x)


def moon(x):
    lit, dark = "#FFF1EEE4", "#FF34363C"
    c = MOON_BOX / 2
    box = dict(x=0, y=0, width=MOON_BOX, height=MOON_BOX)

    def half(start, end):
        # A stroke as thick as the arc's diameter fills a half disc.
        with x.node("Arc", centerX=fnum(c), centerY=fnum(c), width=MOON_R, height=MOON_R,
                    startAngle=start, endAngle=end):
            x.leaf("Stroke", color=lit, thickness=MOON_R)

    def phase(side, terminator):
        def body():
            with x.node("PartDraw", **box):
                if side == "full":
                    ellipse(x, c, c, MOON_R, fill=lit)
                    return
                half(0, 180) if side == "right" else half(180, 360)
                if terminator:
                    ellipse(x, c, c, MOON_R, rx=MOON_R * 0.55, fill=lit if terminator == "lit" else dark)
        return body

    # Drawn from [MOON_PHASE_TYPE] as seen from the northern hemisphere, then turned
    # upside down for southern locations.
    with x.node("Group", name="moon", x=MOON_X, y=MOON_Y, width=MOON_BOX, height=MOON_BOX,
                pivotX=0.5, pivotY=0.5):
        in_ambient(x, AMBIENT_GLYPH_ALPHA)
        transform(x, "angle", MOON_ANGLE)
        with x.node("PartDraw", **box):
            with x.node("Ellipse", x=0, y=0, width=MOON_BOX, height=MOON_BOX):
                with x.node("Fill", color=gradient_base("#00F1EEE4")):
                    x.leaf("RadialGradient", centerX=fnum(c), centerY=fnum(c), radius=fnum(c),
                           colors="#40F1EEE4 #1AF1EEE4 #00F1EEE4", positions="0.55 0.75 1")
            ellipse(x, c, c, MOON_R, fill=dark, stroke="#33F1EEE4", thickness=1)  # also the new moon
        condition(x, [
            ("evening_crescent", "[MOON_PHASE_TYPE] == 1", phase("right", "dark")),
            ("first_quarter", "[MOON_PHASE_TYPE] == 2", phase("right", None)),
            ("waxing_gibbous", "[MOON_PHASE_TYPE] == 3", phase("right", "lit")),
            ("full_moon", "[MOON_PHASE_TYPE] == 4", phase("full", None)),
            ("waning_gibbous", "[MOON_PHASE_TYPE] == 5", phase("left", "lit")),
            ("last_quarter", "[MOON_PHASE_TYPE] == 6", phase("left", None)),
            ("morning_crescent", "[MOON_PHASE_TYPE] == 7", phase("left", "dark")),
        ])


def sun_arc(x):
    top = C - ARC_RADIUS  # y of the arc at 12 o'clock

    def tick():
        with x.node("Line", startX=C, startY=top - 9, endX=C, endY=top + 9):
            x.leaf("Stroke", color="#E6FFFFFF", thickness=3, cap="ROUND")

    x.comment("Sun arc: sunrise tick, daylight arc, sunset tick (solar noon at 12 o'clock)")
    with x.node("BooleanConfiguration", id="showArc"):
        with x.node("BooleanOption", id="TRUE"):
            with group(x, "sun_arc"):
                hide_in_ambient(x)
                # The arc and the sunrise tick are drawn at 12 o'clock and the part is
                # rotated back to the sunrise point, so only the part angle and the
                # arc's endAngle are transformed.
                with x.node("PartDraw", name="daylight_arc", pivotX=0.5, pivotY=0.5, **FULL):
                    transform(x, "angle", SUNRISE_ANGLE)
                    with x.node("Arc", centerX=C, centerY=C, width=2 * ARC_RADIUS,
                                height=2 * ARC_RADIUS, startAngle=0, endAngle=180):
                        transform(x, "endAngle", ARC_SWEEP)
                        x.leaf("Stroke", color="#73FFFFFF", thickness=3, cap="ROUND")
                    tick()
                with x.node("PartDraw", name="sunset_tick", pivotX=0.5, pivotY=0.5, **FULL):
                    transform(x, "angle", SUNSET_ANGLE)
                    tick()


def sun(x):
    top = C - ARC_RADIUS
    x.comment("Sun: rides the arc at 15 degrees per hour, hidden below the horizon. "
              "In ambient mode it stays, dimmed, as the day glyph")
    with group(x, "sun"):
        in_ambient(x, AMBIENT_GLYPH_ALPHA)
        with group(x, "sun_after_sunrise", alpha=0):
            transform(x, "alpha", SUN_AFTER_SUNRISE)
            # A Group, so that the rays can turn about the sun while the whole thing
            # turns about the dial.
            with x.node("Group", name="sun_disc", pivotX=0.5, pivotY=0.5, alpha=0, **FULL):
                transform(x, "angle", SUN_ANGLE)
                transform(x, "alpha", SUN_BEFORE_SUNSET)
                with_motion(x, lambda: when(x, "sun_rays", W_SUN_RAYS, lambda: sun_rays(x, top)))
                with x.node("PartDraw", **FULL):
                    with x.node("Ellipse", x=C - 19, y=top - 19, width=38, height=38):
                        with x.node("Fill", color=gradient_base("#00FFB300")):
                            x.leaf("RadialGradient", centerX=C, centerY=top, radius=19,
                                   colors="#CCFFC24D #59FFB300 #00FFB300", positions="0.3 0.62 1")
                    with x.node("Ellipse", x=C - 9, y=top - 9, width=18, height=18):
                        with x.node("Fill", color=SUN_ACCENT):
                            x.leaf("RadialGradient", centerX=C, centerY=top, radius=9,
                                   colors=f"#FFFFF6D6 #FFFFD466 {SUN_ACCENT}", positions="0 0.6 1")
                        x.leaf("Stroke", color="#FFE08A00", thickness=1)


def sun_rays(x, top):
    """Clear day: eight short rays that turn once a minute and breathe every 6 s."""
    box, inner, outer = 64, 14.5, 21.5
    with x.node("Group", name="sun_rays", x=C - box // 2, y=top - box // 2, width=box, height=box):
        hide_in_ambient(x)
        with x.node("PartDraw", x=0, y=0, width=box, height=box, pivotX=0.5, pivotY=0.5):
            transform(x, "angle", f"({TICK} * 6)")
            transform(x, "alpha", pulse(110, 230, 6))
            for k in range(8):
                dx, dy = math.sin(math.radians(45 * k)), -math.cos(math.radians(45 * k))
                with x.node("Line", startX=fnum(box / 2 + inner * dx), startY=fnum(box / 2 + inner * dy),
                            endX=fnum(box / 2 + outer * dx), endY=fnum(box / 2 + outer * dy)):
                    x.leaf("Stroke", color="#F2FFB300", thickness=2, cap="ROUND")


# --------------------------------------------------------------------------
# Weather motion
# --------------------------------------------------------------------------
def with_motion(x, body):
    """Draws body only while the 'Weather motion' setting is on."""
    with x.node("BooleanConfiguration", id="weatherMotion"):
        with x.node("BooleanOption", id="TRUE"):
            body()


def when(x, name, expression, body):
    condition(x, [(name, expression, body)])


def scatter(seed, count, width, height):
    """count points on a jittered grid: evenly spread, never clumped. Returns (points, rng)."""
    rng = random.Random(seed)
    cols = max(1, round(math.sqrt(count * width / height)))
    rows = math.ceil(count / cols)
    points = [((c + rng.uniform(0.08, 0.92)) * width / cols, (r + rng.uniform(0.08, 0.92)) * height / rows)
              for r in range(rows) for c in range(cols)]
    rng.shuffle(points)
    return sorted(points[:count]), rng


def fall_sheet(x, name, period, shapes, sway=None):
    """A sheet that falls one tile every `period` seconds.

    The tile is drawn twice, one above the other, and the Group slides down by exactly
    one tile before [SECOND_MILLISECOND] takes it back, so the wrap cannot be seen.
    No particle may straddle the tile edge.
    """
    with x.node("Group", name=name, x=0, y=-FALL_TILE, width=SIZE, height=2 * FALL_TILE):
        transform(x, "y", f"(({cycle(period)} * {FALL_TILE}) - {FALL_TILE})")
        if sway:
            transform(x, "x", sway)
        with x.node("PartDraw", x=0, y=0, width=SIZE, height=2 * FALL_TILE):
            for offset in (0, FALL_TILE):
                shapes(offset)


def drift_sheet(x, name, period, tile, shapes, leftward=False, pad=0):
    """A sheet that slides sideways by one tile every `period` seconds, drawn twice.

    `pad` is how far a shape may reach past the tile edge. The window on the sheet
    starts `pad` in, so those overhangs are always inside what is drawn.
    """
    assert tile >= SIZE + 2 * pad
    travel = f"({cycle(period)} * {tile})"
    value = f"(0 - ({travel} + {pad}))" if leftward else f"({travel} - {tile + pad})"
    with x.node("Group", name=name, x=-pad if leftward else -(tile + pad), y=0, width=2 * tile, height=SIZE):
        transform(x, "x", value)
        with x.node("PartDraw", x=0, y=0, width=2 * tile, height=SIZE):
            for offset in (0, tile):
                shapes(offset)


def puff(x, cx, cy, radius, colors, positions="0 0.55 1"):
    """A soft round blob: a circle filled with a radial gradient that fades to nothing."""
    with x.node("Ellipse", x=fnum(cx - radius), y=fnum(cy - radius), width=fnum(2 * radius),
                height=fnum(2 * radius)):
        with x.node("Fill", color=gradient_base(colors)):
            x.leaf("RadialGradient", centerX=fnum(cx), centerY=fnum(cy), radius=fnum(radius),
                   colors=colors, positions=positions)


def cloud_tile(seed, tile, per_band, scale_range):
    """[(cx, cy, scale)]: clouds for the top band then the bottom band, none crossing the tile edge."""
    rng = random.Random(seed)
    left = min(dx - r for dx, _, r in CLOUD_PUFFS)
    right = max(dx + r for dx, _, r in CLOUD_PUFFS)
    up = min(dy - r for _, dy, r in CLOUD_PUFFS)
    down = max(dy + r for _, dy, r in CLOUD_PUFFS)
    clouds = []
    for band, count in enumerate(per_band):
        for i in range(count):
            scale = rng.uniform(*scale_range)
            cx = (i + 0.5 + rng.uniform(-0.18, 0.18) + 0.5 * band) % count * tile / count
            cx = min(max(cx, -left * scale + 1), tile - right * scale - 1)
            if band == 0:
                cy = rng.uniform(46, BAND_TOP_END - down * scale)
            else:
                cy = rng.uniform(BAND_BOTTOM_START - up * scale, 426)
            clouds.append((cx, cy, scale))
    return clouds


def cloud_sheet(x, name, period, tile, seed, per_band, scale_range, colors):
    clouds = cloud_tile(seed, tile, per_band, scale_range)

    def shapes(offset):
        for cx, cy, scale in clouds:
            for dx, dy, radius in CLOUD_PUFFS:
                puff(x, offset + cx + dx * scale, cy + dy * scale, radius * scale, colors)

    drift_sheet(x, name, period, tile, shapes)


def fog_sheet(x, name, period, tile, seed, count, radius_range, top_band, leftward):
    rng = random.Random(seed)
    pad = math.ceil(radius_range[1])
    banks = []
    for i in range(count):
        radius = rng.uniform(*radius_range)
        cx = (i + rng.uniform(0.25, 0.75)) * tile / count
        if top_band:
            cy = rng.uniform(BAND_TOP_END - radius - 55, BAND_TOP_END - radius - 2)
        else:
            cy = rng.uniform(BAND_BOTTOM_START + radius + 4, BAND_BOTTOM_START + radius + 44)
        banks.append((cx, cy, radius))

    def shapes(offset):
        for cx, cy, radius in banks:
            puff(x, offset + cx, cy, radius, FOG_COLORS, "0 0.6 1")

    drift_sheet(x, name, period, tile, shapes, leftward=leftward, pad=pad)


def wind_sheet(x, name, period, tile, seed, per_band, length_range, thickness, alpha):
    rng = random.Random(seed)
    streaks = []
    for y0, y1 in ((26, BAND_TOP_END - 8), (BAND_BOTTOM_START + 8, 424)):
        for i in range(per_band):
            length = rng.uniform(*length_range)
            start = (i + rng.uniform(0.1, 0.9)) * tile / per_band
            start = min(max(start, thickness), tile - length - thickness)
            row = i * 2 % per_band      # neighbours along the sheet sit on different rows
            streaks.append((start, y0 + (row + rng.uniform(0.2, 0.8)) * (y1 - y0) / per_band, length))

    def shapes(offset):
        for start, y, length in streaks:
            with x.node("Line", startX=fnum(offset + start), startY=fnum(y),
                        endX=fnum(offset + start + length), endY=fnum(y)):
                x.leaf("Stroke", color=f"#{alpha:02X}{WIND_COLOR}", thickness=thickness, cap="ROUND")

    drift_sheet(x, name, period, tile, shapes)


def text_mask(x, behind_text):
    """renderMode="MASK" part for a Group: opaque outside the text plate, thin inside it.

    Whatever else the Group draws shows fully around the time and date, and only at
    `behind_text` / 255 behind them. The part is squashed like the text plate; the thick
    stroke fills everything outside the gradient's radius.
    """
    box, r = 2 * FALL_MASK_BOX, FALL_MASK_R
    thin = f"#{behind_text:02X}FFFFFF"
    with x.node("PartDraw", x=C - FALL_MASK_BOX, y=SCRIM_CY - FALL_MASK_BOX, width=box, height=box,
                pivotX=0.5, pivotY=0.5, scaleY=SCRIM_SQUASH, renderMode="MASK"):
        with x.node("Ellipse", x=FALL_MASK_BOX - r, y=FALL_MASK_BOX - r, width=2 * r, height=2 * r):
            with x.node("Fill", color="#FFFFFFFF"):
                x.leaf("RadialGradient", centerX=FALL_MASK_BOX, centerY=FALL_MASK_BOX, radius=r,
                       colors=f"{thin} {thin} #FFFFFFFF", positions="0 0.85 1")
        outer = 1.5 * FALL_MASK_BOX          # past the corners of the square part
        ellipse(x, FALL_MASK_BOX, FALL_MASK_BOX, (r + outer) / 2 - 0.5, stroke="#FFFFFFFF",
                thickness=outer - r + 1)


def lightning(x):
    # The flash lights the sky around the text at full strength and the text plate at 40%.
    with group(x, "sky_flash_masked"):
        text_mask(x, FLASH_BEHIND_TEXT)
        with x.node("PartDraw", name="sky_flash", alpha=0, **FULL):
            transform(x, "alpha", SKY_FLASH)
            with x.node("Rectangle", x=0, y=0, width=SIZE, height=SIZE):
                x.leaf("Fill", color="#FFF4F7FF")
    bolts = [[(118, 18), (134, 52), (121, 57), (141, 94), (129, 98), (145, 130)],
             [(322, 22), (306, 56), (319, 61), (298, 96), (310, 100), (293, 129)]]
    for k, (points, since) in enumerate(zip(bolts, STRIKES)):
        with x.node("PartDraw", name=f"bolt_{k}", alpha=0, **FULL):
            transform(x, "alpha", f"round({strike_alpha(since, 255)})")
            for color, thickness in (("#40DCE6FF", 9), ("#FFFFFFFF", 3)):
                for (x1, y1), (x2, y2) in zip(points, points[1:]):
                    with x.node("Line", startX=x1, startY=y1, endX=x2, endY=y2):
                        x.leaf("Stroke", color=color, thickness=thickness, cap="ROUND")


def weather_drift(x):
    x.comment("Weather motion behind the sun: clouds, fog and wind slide sideways in two bands, "
              "above and below the text. Lightning lights the sky, less so behind the text. "
              "Hidden in ambient mode")

    def faint_at_night(name, body):
        def wrapped():
            with group(x, name):
                transform(x, "alpha", DAY_NIGHT_ALPHA)
                body()
        return wrapped

    def layer():
        with group(x, "weather_drift"):
            hide_in_ambient(x)
            when(x, "cloud_far", W_CLOUD_FAR, faint_at_night("clouds_far", lambda: cloud_sheet(
                x, "cloud_far", 60, 480, 11, (3, 2), (0.7, 0.9), CLOUD_LIGHT)))        # 8 px/s
            when(x, "cloud_near", W_CLOUD_NEAR, faint_at_night("clouds_near", lambda: cloud_sheet(
                x, "cloud_near", 30, 600, 12, (2, 2), (1.1, 1.3), CLOUD_LIGHT)))       # 20 px/s
            when(x, "storm_cloud", W_STORM_CLOUD, lambda: cloud_sheet(
                x, "storm_cloud", 30, 600, 13, (3, 2), (1.0, 1.25), CLOUD_DARK))
            when(x, "fog", W_FOG, faint_at_night("fog", lambda: (
                fog_sheet(x, "fog_high", 60, 600, 21, 6, (52, 70), True, True),        # 10 px/s, leftward
                fog_sheet(x, "fog_low", 60, 720, 22, 8, (78, 96), False, False))))     # 12 px/s
            when(x, "wind", W_WIND, lambda: (
                wind_sheet(x, "wind_slow", 4, 600, 31, 5, (50, 90), 2.5, 0x80),         # 150 px/s
                wind_sheet(x, "wind_fast", 3, 600, 32, 3, (90, 150), 3, 0x99)))         # 200 px/s
            when(x, "lightning", W_LIGHTNING, lambda: lightning(x))

    with_motion(x, layer)


def weather_fall(x):
    x.comment("Weather motion in front of the sun: rain and snow. A mask thins them behind "
              "the time and date. Hidden in ambient mode")

    def rain(name, period, count, shortest, longest, thickness, alpha, seed):
        points, rng = scatter(seed, count, SIZE, FALL_TILE - longest - 4)
        drops = [(px, py + 2, rng.uniform(shortest, longest)) for px, py in points]

        def shapes(offset):
            for px, py, length in drops:
                with x.node("Line", startX=fnum(px), startY=fnum(offset + py), endX=fnum(px),
                            endY=fnum(offset + py + length)):
                    x.leaf("Stroke", color=f"#{alpha:02X}{RAIN_COLOR}", thickness=thickness, cap="ROUND")

        return lambda: fall_sheet(x, name, period, shapes)

    def snow(name, period, count, smallest, largest, alpha, sway, sway_period, phase, seed):
        points, rng = scatter(seed, count, SIZE, FALL_TILE - 2 * largest - 4)
        flakes = [(px, py + largest + 2, rng.uniform(smallest, largest)) for px, py in points]

        def shapes(offset):
            for px, py, radius in flakes:
                ellipse(x, px, offset + py, radius, fill=f"#{alpha:02X}FFFFFF", stroke=SNOW_RIM,
                        thickness=1)

        return lambda: fall_sheet(x, name, period, shapes,
                                  sway=f"({sway} * {wave(sway_period, phase)})")

    def rain_layer():
        with group(x, "rain_masked"):
            hide_in_ambient(x)
            text_mask(x, RAIN_BEHIND_TEXT)
            with group(x, "rain", pivotX=0.5, pivotY=0.5, angle=RAIN_SLANT):
                transform(x, "alpha", PRECIPITATION_ALPHA)
                for k, (name, conditions, *spec) in enumerate(RAIN_SHEETS):
                    when(x, name, w_in(*conditions), rain(name, *spec, seed=41 + k))

    def snow_layer():
        with group(x, "snow_masked"):
            hide_in_ambient(x)
            text_mask(x, SNOW_BEHIND_TEXT)
            with group(x, "snow"):
                transform(x, "alpha", PRECIPITATION_ALPHA)
                for k, (name, conditions, *spec) in enumerate(SNOW_SHEETS):
                    when(x, name, w_in(*conditions), snow(name, *spec, seed=51 + k))

    def layer():   # one Group, because a BooleanOption holds a single child
        with group(x, "weather_fall"):
            when(x, "raining", W_RAINING, rain_layer)
            when(x, "snowing", W_SNOWING, snow_layer)

    with_motion(x, layer)


def text_block(x, name, color, scrim):
    with group(x, name):
        # Soft plate behind the text: a radial gradient squashed into an ellipse.
        with x.node("PartDraw", x=C - SCRIM_R, y=SCRIM_CY - SCRIM_R, width=2 * SCRIM_R,
                    height=2 * SCRIM_R, pivotX=0.5, pivotY=0.5, scaleY=SCRIM_SQUASH):
            with x.node("Ellipse", x=0, y=0, width=2 * SCRIM_R, height=2 * SCRIM_R):
                with x.node("Fill", color=gradient_base(scrim)):
                    x.leaf("RadialGradient", centerX=SCRIM_R, centerY=SCRIM_R, radius=SCRIM_R,
                           colors=scrim, positions="0 0.72 1")
        with x.node("DigitalClock", x=0, y=TIME_Y, width=SIZE, height=TIME_H):
            # hourFormat defaults to SYNC_TO_DEVICE (the system 12/24 h setting) and
            # align defaults to CENTER.
            with x.node("TimeText", format="hh:mm", x=0, y=0, width=SIZE, height=TIME_H):
                x.leaf("Font", family="SYNC_TO_DEVICE", size=TIME_SIZE, color=color)
        date_text(x, color)


def sun_times(x):
    x.comment("Sunrise and sunset times, the same values as the two ticks. "
              "Hidden in ambient mode")
    with group(x, "sun_times"):
        hide_in_ambient(x)
        for name, left, (hours, minutes), alpha, rising in (
                ("sunrise_time", LABEL_LEFT_X, SUNRISE_LABEL, SUNRISE_LABEL_ALPHA, True),
                ("sunset_time", LABEL_RIGHT_X, SUNSET_LABEL, SUNSET_LABEL_ALPHA, False)):
            with x.node("PartDraw", x=left, y=LABEL_Y, width=LABEL_W, height=LABEL_H):
                with x.node("RoundRectangle", x=0.5, y=0.5, width=LABEL_W - 1, height=LABEL_H - 1,
                            cornerRadiusX=LABEL_H / 2, cornerRadiusY=LABEL_H / 2):
                    x.leaf("Fill", color="#99000000")
                    x.leaf("Stroke", color="#33FFFFFF", thickness=1)
                # Icon: half a sun on the horizon with an arrow up for sunrise, down for sunset.
                tip, tail = (7, 13) if rising else (13, 7)
                strokes = [(8, 21, 22, 21), (15, tail, 15, tip), (15, tip, 12, (tip + tail) / 2),
                           (15, tip, 18, (tip + tail) / 2)]
                for x1, y1, x2, y2 in strokes:
                    with x.node("Line", startX=x1, startY=y1, endX=x2, endY=y2):
                        x.leaf("Stroke", color="#FFFFFFFF", thickness=1.5, cap="ROUND")
                with x.node("Arc", centerX=15, centerY=21, width=9, height=9, startAngle=-90, endAngle=90):
                    x.leaf("Stroke", color="#FFFFFFFF", thickness=1.5)
            with x.node("PartText", name=name, x=left + 25, y=LABEL_Y, width=LABEL_W - 29, height=LABEL_H):
                transform(x, "alpha", alpha)
                with x.node("Text"):
                    with x.node("Font", family="SYNC_TO_DEVICE", size=20, weight="MEDIUM", color="#FFFFFFFF"):
                        x.raw(f'<Template>%s:%s<Parameter{attr("expression", hours)}/>'
                              f'<Parameter{attr("expression", minutes)}/></Template>')


def date_text(x, color):
    with x.node("PartText", x=0, y=DATE_Y, width=SIZE, height=DATE_H):
        with x.node("Text"):
            with x.node("Font", family="SYNC_TO_DEVICE", size=DATE_SIZE, weight="MEDIUM", color=color):
                x.raw('<Template>%s %s %s<Parameter expression="[DAY_OF_WEEK_S]"/>'
                      '<Parameter expression="[DAY]"/><Parameter expression="[MONTH_S]"/></Template>')


def active_text(x):
    x.comment("Time and date: dark on a bright sky, light otherwise, each over a soft plate. "
              "TimeText follows the system 12/24 h setting (hourFormat defaults to SYNC_TO_DEVICE)")
    with group(x, "active_text"):
        hide_in_ambient(x)
        def dark():
            text_block(x, "text_dark", TEXT_DARK, "#57FFFFFF #47FFFFFF #00FFFFFF")

        def light():
            text_block(x, "text_light", TEXT_LIGHT, "#5C000000 #4D000000 #00000000")

        # Dark needs both "long enough after sunrise" and "long enough before sunset".
        # Two nested conditions keep each expression to one zone table pair.
        condition(x, [("bright_after_sunrise", BRIGHT_AFTER_SUNRISE, lambda: condition(
            x, [("bright_before_sunset", BRIGHT_BEFORE_SUNSET, dark)], default=light))],
            default=light)


def complication_slot(x, slot_id, name, label, centre_x, y, provider, provider_type):
    s, c = SLOT, SLOT / 2
    white, soft = "#FFFFFFFF", "#D9FFFFFF"

    def chip():
        with x.node("PartDraw", x=0, y=0, width=s, height=s):
            ellipse(x, c, c, c - 1, fill="#99000000", stroke="#33FFFFFF", thickness=1)

    def label_text(expr, ty, th, size, color=white):
        with x.node("PartText", x=8, y=ty, width=s - 16, height=th):
            with x.node("Text", ellipsis="TRUE"):
                with x.node("Font", family="SYNC_TO_DEVICE", size=size, weight="MEDIUM", color=color):
                    x.raw(f'<Template>%s<Parameter expression="{expr}"/></Template>')

    def icon(iy, size):
        with x.node("PartImage", x=round(c - size / 2), y=iy, width=size, height=size, tintColor=white):
            x.leaf("Image", resource="[COMPLICATION.MONOCHROMATIC_IMAGE]")

    def icon_and_text():
        icon(14, 28)
        label_text("[COMPLICATION.TEXT]", 44, 30, 25)

    def title_and_text():
        label_text("[COMPLICATION.TEXT]", 18, 30, 26)
        label_text("[COMPLICATION.TITLE]", 49, 24, 19, soft)

    with x.node("ComplicationSlot", slotId=slot_id, name=name, displayName=label,
                x=centre_x - s // 2, y=y, width=s, height=s,
                supportedTypes="SHORT_TEXT RANGED_VALUE EMPTY", isCustomizable="TRUE"):
        hide_in_ambient(x)
        x.leaf("DefaultProviderPolicy", defaultSystemProvider=provider,
               defaultSystemProviderType=provider_type)
        x.leaf("BoundingOval", x=0, y=0, width=s, height=s)
        with x.node("Complication", type="SHORT_TEXT"):
            chip()
            condition(x, [
                ("has_icon", "[COMPLICATION.MONOCHROMATIC_IMAGE] != null", icon_and_text),
                ("has_title", "[COMPLICATION.TITLE] != null", title_and_text),
            ], default=lambda: label_text("[COMPLICATION.TEXT]", 0, s, 28))
        with x.node("Complication", type="RANGED_VALUE"):
            chip()
            value = ("clamp([COMPLICATION.RANGED_VALUE_VALUE], [COMPLICATION.RANGED_VALUE_MIN], "
                     "[COMPLICATION.RANGED_VALUE_MAX])")
            span = "([COMPLICATION.RANGED_VALUE_MAX] - [COMPLICATION.RANGED_VALUE_MIN])"
            with x.node("PartDraw", x=0, y=0, width=s, height=s):
                for color, progress in (("#40FFFFFF", False), (white, True)):
                    with x.node("Arc", centerX=fnum(c), centerY=fnum(c), width=s - 10, height=s - 10,
                                startAngle=-135, endAngle=135):
                        if progress:
                            transform(x, "endAngle",
                                      f"-135 + ((({value} - [COMPLICATION.RANGED_VALUE_MIN]) / {span}) * 270)")
                        x.leaf("Stroke", color=color, thickness=5, cap="ROUND")
            condition(x, [
                ("has_icon_and_text",
                 "[COMPLICATION.MONOCHROMATIC_IMAGE] != null && [COMPLICATION.TEXT] != null",
                 lambda: (icon(18, 24), label_text("[COMPLICATION.TEXT]", 43, 28, 23))),
                ("has_text", "[COMPLICATION.TEXT] != null",
                 lambda: label_text("[COMPLICATION.TEXT]", 0, s, 25)),
                ("has_icon", "[COMPLICATION.MONOCHROMATIC_IMAGE] != null", lambda: icon(30, 32)),
                ("has_title", "[COMPLICATION.TITLE] != null",
                 lambda: label_text("[COMPLICATION.TITLE]", 0, s, 22)),
            ])


def ambient(x):
    def outline_time(hour_source):
        def body():
            with x.node("PartText", x=0, y=TIME_Y, width=SIZE, height=TIME_H):
                with x.node("Text"):
                    with x.node("Font", family="SYNC_TO_DEVICE", size=TIME_SIZE, color="#FF000000"):
                        with x.node("Outline", color=AMBIENT_OUTLINE, width=2):
                            x.raw(f'<Template>%s:%s<Parameter expression="[{hour_source}]"/>'
                                  '<Parameter expression="[MINUTE_Z]"/></Template>')
        return body

    x.comment("Ambient: black background, outline time and dim date. The dimmed sun or "
              "moon above is the day/night glyph")
    with group(x, "ambient", alpha=0):
        in_ambient(x, 255)
        condition(x, [("is_24_hour", "[IS_24_HOUR_MODE]", outline_time("HOUR_0_23_Z"))],
                  default=outline_time("HOUR_1_12_Z"))
        date_text(x, AMBIENT_GREY)


def holder(x, name, expression, default):
    """A hidden Group whose x is the value; a Reference publishes it as [REFERENCE.name]."""
    with x.node("Group", name=f"value_{name}", x=0, y=0, width=1, height=1, alpha=0):
        transform(x, "x", expression)
        x.leaf("Reference", name=name, source="x", defaultValue=default)


def reference_holders(x):
    x.comment("Values computed once and read below as [REFERENCE.name]. Each is the x of a "
              "hidden Group. The first four hold the time zone tables")
    for name, expression, default in REFERENCES:
        holder(x, name, expression, default)


def sun_feed(x):
    x.comment("Hidden, fixed slot on the system Sunrise/Sunset complication, which knows where "
              "the watch is. It draws nothing: it reads the time of the next sunrise or sunset "
              "out of the complication's text and publishes it as [REFERENCE.event]")
    with x.node("ComplicationSlot", slotId=FEED_SLOT, name="sun_feed", displayName="slot_sun_feed",
                x=0, y=0, width=2, height=2, supportedTypes="SHORT_TEXT EMPTY", isCustomizable="FALSE"):
        x.leaf("DefaultProviderPolicy", defaultSystemProvider="SUNRISE_SUNSET",
               defaultSystemProviderType="SHORT_TEXT")
        x.leaf("BoundingBox", x=0, y=0, width=2, height=2)
        with x.node("Complication", type="SHORT_TEXT"):
            holder(x, "event", FEED_MINUTES, -1)


def build():
    x = Xml()
    x.raw('<?xml version="1.0" encoding="utf-8"?>')
    x.raw("<!--")
    x.raw("  Meridian: a sky that follows the sun. Watch Face Format version 4.")
    x.raw("")
    x.raw("  GENERATED by tools/generate_watchface.py. Change the generator and re-run it")
    x.raw("  rather than editing this file by hand.")
    x.raw("")
    x.raw("  A watch face cannot read the device location, and WFF has no sunrise or sunset")
    x.raw("  data source. Two things stand in for them:")
    x.raw("    1. The system Sunrise/Sunset complication, in a hidden slot. Its text gives the")
    x.raw("       real time of the next sunrise or sunset, read back digit by digit.")
    x.raw("    2. A model for the reference city of the device time zone, looked up from")
    x.raw("       [TIMEZONE_ID] in a table of every IANA zone (tools/timezones.tsv). It supplies")
    x.raw("       the event the complication is not showing, and everything when the")
    x.raw("       complication has nothing to show.")
    x.raw("")
    x.raw("  Model (hours, radians):")
    x.raw("    g    = 0.0172142 * (DAY_OF_YEAR - 1)                    day angle")
    x.raw("    decl = Spencer series in g                               solar declination")
    x.raw("    eot  = Spencer series in g                               equation of time")
    x.raw("    noon = 12 + (utc offset - longitude / 15) + (1 if DST) - eot")
    x.raw(f"    H    = 12 - (12 / pi) * acos(tan(latitude) * tan(decl) + {REFRACTION})   half day length")
    x.raw("    sunrise = noon - H, sunset = noon + H, then corrected by the complication")
    x.raw("    U    = ((clock - (sunrise + sunset) / 2 + 36) % 24) - 12  hours since solar noon")
    x.raw("    P = U + H, Q = U - H                                     hours since sunrise, since sunset")
    x.raw("")
    x.raw("  The 'Real sunrise and sunset' setting turns the correction off. Without a usable")
    x.raw("  complication the day/night flags of the weather forecast take its place.")
    x.raw("")
    x.raw("  Weather motion (the 'Weather motion' setting): clouds, fog, wind, rain, snow and")
    x.raw("  lightning move with [SECOND_MILLISECOND]. Each sheet of particles is one Group with")
    x.raw("  one small Transform, and every period divides 60 s so the motion wraps unseen.")
    if DEMO_WEATHER:
        x.raw("")
        x.raw(f"  DEMO BUILD, NOT FOR RELEASE: the weather is faked as condition {W_CONDITION}.")
    x.raw("-->")
    with x.node("WatchFace", width=SIZE, height=SIZE, clipShape="CIRCLE"):
        x.leaf("Metadata", key="CLOCK_TYPE", value="DIGITAL")
        x.leaf("Metadata", key="PREVIEW_TIME", value="10:08:32")
        user_configurations(x)
        with x.node("Scene", backgroundColor="#ff000000"):
            weather_keep_alive()
            scene(x)
    return x.text()


def scene(x):
    sun_feed(x)
    reference_holders(x)
    sky(x)
    night_sky(x)
    weather_drift(x)
    sun_arc(x)
    sun(x)
    weather_fall(x)
    active_text(x)
    x.comment("Complications: one on top, two below, hidden in ambient mode")
    # The system keeps the wearer's choice of data for each slot by the slot's position in
    # this file, not by its slotId (seen on a Pixel Watch 5). The hidden sunrise slot is
    # first, where the top slot used to be, so it takes over the Sunrise/Sunset data that
    # an existing install already has there. The two bottom slots follow in their old
    # positions and keep their data. The top slot goes last.
    for slot_id in ("1", "2", "0"):
        complication_slot(x, *next(slot for slot in SLOTS if slot[0] == slot_id))
    sun_times(x)
    ambient(x)


def weather_keep_alive():
    """Makes one holder that is always there read every weather source the scene uses.

    The Wear OS runtime (API 37) keeps its weather sources in a HashMap, adds one the first time
    an expression asks for it and walks the map on every frame. Parts inside a Condition
    or a setting are built only when they are needed. If such a part is the first to ask
    for a weather source, it can be added while the map is being walked, and the runtime
    stops with a ConcurrentModificationException. That happened on the emulator when the
    chance of precipitation was read only by the rain. With this holder every source is
    asked for when the face loads and stays in use.
    """
    scratch = Xml()
    scene(scratch)
    names = sorted(set(re.findall(r"\[(WEATHER\.[A-Z0-9_.]+)\]", scratch.text())))
    if not names or any(name == "weatherSources" for name, _, _ in REFERENCES):
        return
    flags = ("IS_AVAILABLE", "IS_ERROR", "IS_DAY")
    terms = [tern(f"[{name}]", 1, 0) if name.endswith(flags) else f"[{name}]" for name in names]
    define("weatherSources", balanced(terms, " + "), 0)


if __name__ == "__main__":
    xml_text = build()
    if "--stdout" in sys.argv:
        sys.stdout.write(xml_text)
    else:
        OUT.write_text(xml_text, encoding="utf-8")
        print(f"wrote {OUT} ({len(xml_text) / 1024:.0f} KB)"
              + ("  DEMO WEATHER BUILD, not for release" if DEMO_WEATHER else ""))
