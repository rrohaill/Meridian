# Meridian

A Wear OS watch face whose background is a sky that follows the sun and moves with the
current weather: clouds drift, rain and snow fall, fog slides, lightning strikes. It is
written in the Watch Face Format (WFF) version 4: declarative XML only, no Kotlin or Java
(`android:hasCode="false"`). Version 4 needs Wear OS 6 (API 36) or later.

![Preview](watchface/src/main/res/drawable/preview.png)

The face lives in `watchface/src/main/res`: `raw/watchface.xml`, `xml/watch_face_info.xml`,
`drawable/preview.png` and `values/strings.xml`, plus a vector app icon in `mipmap-anydpi`
and `drawable`. `watchface.xml` is generated, see [Tools](#tools). Earlier screenshots are in `docs/screenshots`. Everything for the Google
Play listing, the signed bundle and the upload steps are in [`play-store`](play-store/README.md).

## Settings

| Setting | Options (default first) |
| --- | --- |
| Real sunrise and sunset | on, off (see [Sunrise and sunset](#sunrise-and-sunset)) |
| Latitude | Auto (time zone city), 60° N, 55° N, 45° N, 25° N, Equator, 25° S, 40° S |
| Solar noon | Auto (time zone city), 11:00, 12:00, 13:00 |
| Style | Vivid, Muted (pastel), Mono (grey sky, amber sun as the only colour) |
| Sun arc | on, off (hides the arc and its ticks; the sun stays) |
| Weather motion | on, off (see [Weather motion](#weather-motion)) |
| Top slot | Unread notifications |
| Bottom left slot | Steps |
| Bottom right slot | Battery |

Every slot accepts `SHORT_TEXT` or `RANGED_VALUE`, or can be left empty.

Style is a `ListConfiguration`. WFF `Flavors` presets are not used, because each would
wrap a single option.

## Sunrise and sunset

No version of WFF, up to version 5, has a sunrise, sunset or location data source, and a
watch face cannot read the weather app's data. The weather sources it does have are the
condition, temperatures, chance of precipitation, UV index and a day/night flag.

What Wear OS does have is the **system Sunrise/Sunset complication**. It knows where the
watch is and shows the time of the next sunrise or sunset. Meridian keeps a hidden slot
that is fixed to that complication and reads the time out of it.

### How the time is read

- **The slot.** It is 2 px in the corner of the canvas, outside the round screen, cannot
  be changed by the wearer and draws nothing.
- **Digits by comparison.** A complication hands the face text, such as `15:32` or
  `3:32PM`, and a WFF expression cannot turn text into a number. It can compare one
  character with `"0"` to `"9"`, so each digit is found that way. An `A` or `P` after the
  minutes selects the half of the day. Anything that is not a time is ignored.
- **Out of the slot.** A complication's data is only visible inside its slot. A version 4
  `Reference` publishes the result as `[REFERENCE.event]` for the rest of the face.
- **Which event it is.** The complication does not say. A sunset is later than solar noon
  and a sunrise earlier, so the time itself tells.

### What the face knows, and when

| | Source | Accuracy |
| --- | --- | --- |
| Next sunrise or sunset | the complication | the same minute as the system |
| The other one, once it has been on show for half an hour | remembered from when it was | the same minute; before dawn it is yesterday's sunset, up to 3 minutes from today's |
| The other one, until then | estimated, label drawn at 55% | see the table below |
| Without the complication | time zone city, see [The model](#the-model) | see [Accuracy](#accuracy) |

- **Both labels and both ticks use these times**, and so do the sky, the arc and the sun.
- **Remembering.** The complication shows one event at a time. Once a sunrise has been on
  show for half an hour the face keeps copying it into a `Reference` that reads itself;
  when the complication moves on, that `Reference` keeps the last value. So this
  morning's sunrise stays known all day, and this evening's sunset all night.
- **The first day.** After the face is installed, restarted or the watch rebooted, nothing
  is remembered yet. Until the other event has been on show for half an hour, which takes
  at most a day, it is estimated from the one that is, and its label is dimmed to say so.
- **Day and night.** The complication shows the next event. With a sunset on show it is
  day and the sun is drawn; with a sunrise on show it is night and the stars and moon
  are, however many hours ahead that sunrise is.
- **A late complication.** On the emulator the complication went on showing a sunset for
  minutes after it had passed. The face reads the clock as well: a time on show that is
  less than two hours behind the clock has happened.

One day on the Wear OS emulator, placed in Gothenburg with the zone on `Europe/Stockholm`.
The face was installed during the night, so until sunrise the sunset label is the dimmed
estimate, 14:54. From sunrise on both labels are the system's times, 08:30 and 15:32.

![A day in Gothenburg](docs/day-in-gothenburg.jpg)

The first-day estimate, for watches away from their zone's city, and the worst error once
the face has run for a day. Every 2 minutes of 5 days, in minutes:

| Watch is in | Zone city | Next event | Other event, after a day | Other event, first day: median | worst |
| --- | --- | --- | --- | --- | --- |
| Gothenburg | Stockholm | exact | 3 | 16 | 43 |
| Malmö | Stockholm | exact | 2 | 6 | 50 |
| Boston | New York | exact | 2 | 6 | 16 |
| Miami | New York | exact | 1 | 40 | 72 |
| Delhi | Kolkata | exact | 1 | 5 | 40 |
| Ürümqi on Beijing time | Shanghai | exact | 2 | 3 | 118 |
| Stockholm itself | Stockholm | exact | 3 | 3 | 7 |

These come from the desktop model in `tools/wff_preview.py`, where the complication is
simulated. What was seen on a real runtime is under
[What has and has not been verified](#what-has-and-has-not-been-verified).

**How the estimate works.** Being east or west of the zone city moves sunrise and sunset
the same way. Being north or south moves them opposite ways. Only one offset is known, so
the other is taken as `k` times it, where `k` is the best guess for a displacement with no
preferred direction:

```
r = |tan(decl)| * sec(lat) / sqrt(1 - tan(lat)^2 * tan(decl)^2)
k = (1 - r^2) / (1 + r^2)
```

`k` is 1 at the equinoxes and falls to 0, or just below, near the solstices at high
latitudes.

### Four things this rests on

- **The sample time must never be remembered.** For the settings screen and the face
  picker the watch draws a second, hidden copy of the face and gives it the
  complication's sample text, `18:32`, in place of the real time. On the runtime that
  was tested both copies write the same `Reference` values, and the first version of
  this face remembered 18:32 as the sunset. Three things now keep it out. The hidden copy
  is drawn with the clock at the face's preview time, 10:08, and nothing is remembered at
  that time. A time is remembered only after the complication has shown it for half an
  hour without a change. And that wait has to be over in two frames running, because the
  real face sees the hidden copy's values for one frame when it comes back. A remembered
  time must also make a day within two hours of the model's length. What is left: a
  settings screen kept open for more than half an hour.

- **Remembering is not promised by the format.** The WFF reference warns that a
  `Reference` that reads itself may be "updated only once". On the runtime that was
  tested, API 37, it is worked out again whenever something else it reads changes, such
  as the clock or the complication, and keeps its value in between, which is what the
  face needs. A second memory of the same kind is rewritten every minute as a check. If
  it ever falls behind the clock the face stops trusting what it remembers and uses the
  estimate.
- **The text has to look like a time.** `15:32`, `3:32PM`, `3:32 PM` and `3:32 p.m.` are
  read. A language that puts the half-day marker before the digits is not, and the face
  falls back to the model.
- **The provider needs location access.** If the system complication shows nothing, the
  face uses the model, helped by the weather forecast's day/night flags.

With **Real sunrise and sunset** off, none of this is used and the times are the model's.

### Without the complication

The fallback is a model for the reference city of the device time zone. `[TIMEZONE_ID]`,
for example `Europe/Stockholm`, is the nearest thing to a location that a face can read.
The IANA time zone database records the coordinates of every zone's city, and the face
carries that table. The Latitude and Solar noon settings replace the table's values.
A zone id that is not in the table, such as `Etc/UTC`, falls back to the equator with
solar noon near 12:00.

Inside a large zone the city can be an hour from the watch. The weather forecast narrows
that: it is made for the watch's real location, and it says whether it is day now and at
each of the next 8 full hours. Reading along those flags to the first one that differs
puts the next sunrise or sunset inside a window of at most one hour, and the model's time
is clamped into it. Simulated, in minutes, negative is early:

| Watch is in | Zone city | Date | Sunrise, model → with flags | Sunset, model → with flags |
| --- | --- | --- | --- | --- |
| Gothenburg | Stockholm | 21 June | −39 → −17 | −9 → −9 |
| Gothenburg | Stockholm | 21 December | −6 → −6 | −40 → −32 |
| Malmö | Stockholm | 21 June | −52 → −30 | +13 → +1 |
| Miami | New York | 21 June | −64 → −36 | +17 → +1 |
| Lahore | Karachi | 21 June | +44 → +2 | +15 → +1 |
| Delhi | Kolkata | 21 December | −59 → −15 | −31 → −31 |
| Ürümqi | Shanghai | 21 June | −97 → −33 | −173 → −61 |

This fallback assumes that forecast hour `n` is the full clock hour `n` hours after the
current one, which is how Google's weather sample labels it. That was not checked on a
device.

## The model

This is what the face computes for the zone city, or for the manual settings.

### The formula

All values are hours of local clock time; angles are radians. `N` is `[DAY_OF_YEAR]`.

```
g    = 0.0172142 * (N - 1)                                        day angle
decl = 0.006918 - 0.399912 cos g + 0.070257 sin g - 0.006758 cos 2g
       + 0.000907 sin 2g - 0.002697 cos 3g + 0.00148 sin 3g        solar declination
eot  = 0.000286 + 0.007135 cos g - 0.122524 sin g
       - 0.055825 cos 2g - 0.156031 sin 2g                         equation of time
noon = 12 + (utc_offset - longitude / 15) + (1 if daylight saving) - eot
H    = 12 - (12 / pi) * acos(tan(latitude) * tan(decl) + 0.0236)   half the day length
sunrise = noon - H
sunset  = noon + H
```

- `decl` and `eot` are Spencer's 1971 series. `decl` replaces the single sine that the
  first version used.
- `tan(latitude)` and `utc_offset - longitude / 15` are the two values looked up per zone.
- `0.0236` stands in for refraction and the sun's radius, the −0.833° horizon.
- `H` is 0 during polar night and 12 under the midnight sun.

### Worked example: 21 June in Stockholm

| Step | Value |
| --- | --- |
| `N`, `g` | 172, 2.9436 |
| `decl` | 0.4093 rad (23.45°) |
| `eot` | −0.0221 h (−1.3 min) |
| Zone table for `Europe/Stockholm` | `tan(59.5°)` = 1.6977, noon shift = −0.20 h |
| `noon = 12 − 0.20 + 1 + 0.0221` | 12.8221, which is 12:49 |
| `1.6977 * tan(decl) + 0.0236` | 0.7601 |
| `H = 12 − 3.819719 * acos(0.7601)` | 9.2982 h |
| Sunrise and sunset | **03:31** and **22:07** |

The NOAA solar calculator and a public sunrise service both give 03:31 and 22:08.

### Accuracy

Auto settings, compared with the NOAA solar calculator for the zone city, 489 zone ids on
25 dates. The error is the larger of the sunrise and sunset errors, in minutes.

| Latitude of the zone city | Median | 95% of cases | Worst |
| --- | --- | --- | --- |
| below 45° | 2.1 | 3.2 | 4.4 |
| 45° to 62° | 2.3 | 4.5 | 9.1 |
| 62° and above | 5.4 | 17.9 | 59.8 |

Above 62° the constant refraction term is too small, and close to the polar day and
polar night boundaries a small error in the angle becomes a large error in time. Days
shorter than 2.5 hours or longer than 21.5 hours are left out of the table.

## How the sky uses the times

`P` is hours since sunrise and `Q` is hours since sunset, from the best sunrise and sunset
the face has. Night is the opaque base. Five full-screen gradients are cross-faded over it
with `Transform target="alpha"`, driven by `[HOUR_0_23_MINUTE]`, which changes once a
minute.

| Layer | Fades in | Stays until |
| --- | --- | --- |
| Pre-dawn | `P` −1.5 to −0.75 | sunrise layer is opaque |
| Sunrise | `P` −0.75 to 0 | day layer is opaque |
| Day | `P` −0.2 to 0.55 | golden layer is opaque; fades out `Q` −0.55 to 0.2 beneath it |
| Golden hour | `Q` −1.5 to −1 | dusk layer is opaque |
| Dusk | `Q` −0.5 to 0.1 | fades out `Q` 0.6 to 1.2 |

- **Sun arc.** The dial is a 24-hour ring with solar noon at 12 o'clock and 15° per hour.
  The arc runs from the sunrise tick to the sunset tick, so its length is the day length.
- **Sun.** It rides the arc. It is hidden at and below the horizon and fully shown 7.5
  minutes inside it.
- **Stars and moon.** They fade in from 12 to 66 minutes after sunset. The moon is drawn
  from `[MOON_PHASE_TYPE]` and turned upside down for southern locations.
- **Text.** A `Condition` switches time and date between white and near-black where the
  two read equally well. For Vivid that is 16 minutes after sunrise and 11 minutes before
  sunset; the other styles, overcast and snow each have their own values.
- **Ambient mode.** Black background, the time as a thin outline and a dim date. The sun
  on its arc, or the moon, stays at 47% as the day or night glyph. Sky, stars, arc and
  complications are hidden.
- **White nights.** When the night is shorter than about 3 hours, the dusk colours jump
  to the dawn colours at solar midnight.

## Weather

Used only when `[WEATHER.IS_AVAILABLE]` is true and `[WEATHER.IS_ERROR]` is false.
Otherwise the sky is untinted and nothing moves.

| `[WEATHER.CONDITION]` | Effect |
| --- | --- |
| 0 `UNKNOWN_VALUE`, 1 `CLEAR`, 8 `SUNNY`, 15 `WINDY`, any future value | none |
| 14 `PARTLY_CLOUDY` | light grey veil |
| 2 `CLOUDY`, 3 `FOG`, 13 `MIST` | desaturated towards grey |
| 6 `RAIN`, 12 `LIGHT_RAIN`, 10 `SLEET` | darker and cooler, light text all day |
| 4 `HEAVY_RAIN`, 9 `THUNDERSTORM` | darker still, light text all day |
| 5 `HEAVY_SNOW`, 7 `SNOW`, 11 `LIGHT_SNOW` | pale cool white |

`[WEATHER.IS_DAY]` confirms day or night whenever the Sunrise/Sunset complication is not
in use: the sun shows only while both the model and the provider say day, and the stars
and moon only while both say night. Stars dim to 30% under cloud, rain or snow.

### Weather motion

On top of the tint, the current condition is animated. Every value of the enumeration is
handled; `UNKNOWN_VALUE` and any future value stay still.

| `[WEATHER.CONDITION]` | What moves |
| --- | --- |
| 1 `CLEAR`, 8 `SUNNY` | by day eight rays turn around the sun; at night nine stars twinkle |
| 14 `PARTLY_CLOUDY` | a few clouds drift; stars twinkle at night |
| 2 `CLOUDY` | two layers of cloud drift at different speeds |
| 3 `FOG`, 13 `MIST` | fog banks slide in opposite directions, above and below the text |
| 15 `WINDY` | streaks race across; stars twinkle at night |
| 12 `LIGHT_RAIN` | a thin sheet of slow rain, about 12 drops on the screen |
| 6 `RAIN` | two faster sheets, about 38 drops |
| 4 `HEAVY_RAIN` | three sheets, about 70 drops |
| 9 `THUNDERSTORM` | heavy rain, dark cloud, and lightning eight times a minute |
| 10 `SLEET` | light rain mixed with a few snowflakes |
| 11 `LIGHT_SNOW`, 7 `SNOW`, 5 `HEAVY_SNOW` | swaying snow: about 12, 40 or 60 flakes on the screen |

**How heavy it looks.** WFF has no rainfall amount, only the condition and the chance of
precipitation. The condition picks how many drops or flakes fall, as in the table. The
chance sets how strongly they are drawn: 45% opacity at a chance of 0, rising to full at
100. So light rain at a 40% chance is a few faint drops, and heavy rain at 100% fills
the screen.

Screenshots from the Wear OS emulator, API 37. The minute shown is the condition
number, so 12:04 is `HEAVY_RAIN`.

![All 16 conditions at midday](docs/weather-motion-day.jpg)
![All 16 conditions at night](docs/weather-motion-night.jpg)
![A lightning strike, before, at its peak and fading](docs/weather-motion-lightning.jpg)

How it is built:

- **One expression per sheet.** A sheet of rain is one `Group` holding static drops, drawn
  twice one above the other, with a single `Transform` on its `y`. The whole face has 30
  moving expressions and the longest is 308 characters. None of them touches the sun maths.
- **Driven by `[SECOND_MILLISECOND]`.** Every motion repeats after a period that divides
  60 seconds, so nothing jumps when the source wraps at the minute.
- **10 frames a second.** That is the rate at which the Wear OS runtime re-evaluates
  this source, measured on the emulator and on a Pixel Watch 5. Speeds are chosen for it:
  a raindrop moves about its own length per frame.
- **Clouds, fog and wind stay out of the text.** They move sideways in two bands, above
  row 136 and below row 316 of the 450 px canvas.
- **Rain and snow cross the text, thinned.** A `renderMode="MASK"` part shaped like the
  text plate lets 45% of the rain and 18% of the snow through behind the time and date.
  That keeps the contrast of the text above 5:1 even with a flake behind a digit.
- **Lightning** is a white flash over the sky at up to 41% opacity that fades in 0.4 s,
  followed by one weaker flicker. Behind the time and date the same mask holds it to 40%
  of that. Strikes come eight times a minute and are at least a second apart.
- **Ambient mode and the setting.** Nothing moves in ambient mode, without usable weather
  data, or with **Weather motion** off. In those cases the face is redrawn once a minute.

What it costs, measured on a Pixel Watch 5 with the screen awake, on the version 2 face
of 1 December 2026. The moving shapes have not changed since, apart from fewer drops:

| State | Frames per second | CPU, share of one core |
| --- | --- | --- |
| Nothing moving | 1.4 | 6% |
| Clear day, only the sun's rays | 10.8 | 20% |
| Cloudy | 10.7 | 24% |
| Rain, the real weather, two runs | 10.2 to 10.6 | 23% to 28% |

Almost all of the cost is the runtime redrawing the whole face ten times a second, not
the moving shapes. Turn the setting off to get the first row back.

## Build and validate

```shell
./gradlew :watchface:assembleDebug        # watchface/build/outputs/apk/debug/watchface-debug.apk
./gradlew :watchface:bundleRelease        # watchface/build/outputs/bundle/release/watchface-release.aab
```

The release build is signed when `keystore.properties` exists in the project root, with
`storeFile`, `storePassword`, `keyAlias` and `keyPassword`. That file and the keystore are
not in the repository. Without them the release build is left unsigned. Publishing is
described in [`play-store/README.md`](play-store/README.md).

The validators come from <https://github.com/google/watchface>. Build them once:

```shell
git clone https://github.com/google/watchface.git
(cd watchface/third_party/wff && ./gradlew :specification:validator:executable-jar)
(cd watchface/play-validations && ./gradlew :memory-footprint:executable-jar)
```

Then, from this project:

```shell
java -jar <...>/specification/validator/build/libs/wff-validator.jar 4 \
    watchface/src/main/res/raw/watchface.xml

java -jar <...>/memory-footprint/build/libs/memory-footprint.jar \
    --watch-face watchface/build/outputs/apk/debug/watchface-debug.apk \
    --schema-version 4 --ambient-limit-mb 10 --active-limit-mb 100 \
    --apply-v1-offload-limitations --estimate-optimization
```

Both pass. The face uses no bitmaps except the preview, so the footprint is the system
font.

## Test on the emulator

1. In Device Manager create a round Wear OS virtual device with a **Wear OS 6 (API 36)
   or later** system image. Small Round is 192 dp and Large Round is 227 dp.
2. Run the `watchface` configuration from Android Studio. It installs the face and makes
   it the active one. From a shell:

   ```shell
   ./gradlew :watchface:installDebug
   adb shell am broadcast -a com.google.android.wearable.app.DEBUG_SURFACE \
       --es operation set-watchface --es watchFaceId dev.rrohaill.meridian
   ```

3. Give the emulator a location. The Sunrise/Sunset complication and the weather both need
   one, and the emulator has none. This works without root:

   ```shell
   adb shell appops set com.android.shell android:mock_location allow
   adb shell cmd location set-location-enabled true
   adb shell cmd location providers add-test-provider gps
   adb shell cmd location providers set-test-provider-enabled gps true
   adb shell cmd location providers set-test-provider-location gps --location 57.7089,11.9746
   ```

   That is Gothenburg, which is in the `Europe/Stockholm` zone but 40 minutes of sun away
   from Stockholm. Within a minute the two labels should show Gothenburg's times, and the
   real weather for the place follows.
4. Jump through the day by setting the clock, in milliseconds since 1970:

   ```shell
   adb shell settings put global auto_time 0
   adb shell cmd alarm set-time 1796107800000   # 1 December 2026, 07:50:00 in Stockholm
   adb shell cmd alarm set-time 1796109600000   # a few seconds later: 08:20:00
   ```

   The two steps matter. A time is remembered only after it has been on show for half an
   hour, and a jump of the clock counts as time passed. On that morning the sunrise label
   reads 08:30 and the sun appears at the sunrise tick at 08:30. After it, the sunset label
   reads 15:32 and the sunrise label keeps 08:30. With a single jump to 08:20 the sunrise
   label turns into the dimmed estimate instead. An image with root can use
   `adb shell date`.
5. To see every weather condition move without waiting for the real forecast, build a
   demo face. It ignores the real weather, shows condition `[MINUTE] % 16`, and turns the
   real sunrise and sunset off, so day and night follow the model for the zone city. Set
   the clock to a minute whose remainder by 16 is the condition you want:

   ```shell
   python3 tools/generate_watchface.py --demo-weather      # or --demo-weather=9 to pin one
   ./gradlew :watchface:installDebug
   python3 tools/generate_watchface.py                     # put the real face back afterwards
   ```

   `tools/wff_preview.py` refuses to run on a demo face, so one cannot be checked or
   shipped by accident.
6. Ambient mode: turn on Always-on screen in Settings, then press the palm button in the
   emulator toolbar, or:

   ```shell
   adb shell input keyevent KEYCODE_SLEEP
   adb shell input keyevent KEYCODE_WAKEUP
   ```

7. Errors from the WFF runtime show up in logcat. A face that fails to parse is replaced
   by the system's default face without any other sign:

   ```shell
   adb logcat --pid=$(adb shell pidof -s com.google.wear.watchface.runtime)
   ```

## Tools

The scripts use only the Python standard library. `wff_preview.py` and `store_graphics.py`
also call Google Chrome and ImageMagick to draw pictures.

```shell
python3 tools/generate_watchface.py     # rewrites res/raw/watchface.xml
python3 tools/wff_preview.py check      # all seven groups of checks; takes about five minutes
python3 tools/wff_preview.py check --only real          # one group: sun, layers, real, forecast, motion, contrast, ambient
python3 tools/wff_preview.py render --tz Asia/Tokyo --date 2026-06-21 --time 18:40 --weather 6 --out /tmp/face.png
python3 tools/wff_preview.py render --place 57.71,11.97 --date 2026-12-01 --time 12:00 --out /tmp/gothenburg.png
python3 tools/wff_preview.py motion --weather 5 --time 21:00 --frames 12 --interval 0.25 --out /tmp/snow.png
python3 tools/wff_preview.py sheet  --date 2026-11-30 --out /tmp/day.png    # one frame per hour
python3 tools/store_graphics.py         # Play Store pictures, into play-store/graphics
python3 tools/update_timezones.py <tzdata>/zone.tab <tzdata>/backward        # rebuilds tools/timezones.tsv
```

- **Edit the generator, not the XML.** Colours, keyframes, speeds and layout are constants
  at the top of the script. `watchface.xml` is about 410 KB: 165 KB of weather motion, three
  copies of the 20 KB time zone table, and the rest scene.
- **`Reference`s are one frame late per level.** The runtime reads a `Reference` one drawn
  frame after it is written, and a still face is drawn once a minute. The face has 20,
  six levels deep: the complication's time and the zone tables; how long that time has
  been on show; whether that is long enough; the remembered sunrise and sunset; the two
  times in use; and the hours since each. The sky's own path is short. The times in use
  read the complication's time directly, so a new sunrise or sunset reaches the labels one
  frame later and the sky two. The longer path only delays remembering by a few frames.
  The hours since sunrise and sunset follow the clock, so the sky of a still face is at
  most a minute behind, and the sun's position on the arc, which reads the clock itself,
  is not behind at all.
- **Every weather source is read by a part that is always there.** The Wear OS runtime,
  as of API 37, adds a weather source to a `HashMap` the first time an expression asks for
  it, removes it when the last one lets go, and walks that map on every frame. A part inside a
  `Condition` or a setting is built only when it is needed. If it is the first to ask for
  a source, the map can change while it is being walked, and the runtime stops with a
  `ConcurrentModificationException`. The generator therefore adds one hidden holder that
  reads all 21 weather sources, and `check --only motion` fails if one is missing from it.
- **The order of the slots in the file is part of what a watch remembers.** A Pixel Watch
  keeps the wearer's choice of data per slot by position, not by `slotId`. Putting a new
  slot in front of the others hands each existing choice to the next slot. The hidden
  sunrise slot is first on purpose: it takes the place the top slot had, and with it the
  Sunrise/Sunset data an older install already holds there.
- **A gradient needs an opaque `Fill` colour.** The runtime multiplies a gradient by the
  alpha of the `Fill` it sits in, so `<Fill color="#00000000">` with a gradient inside
  draws nothing. The generator's `gradient_base()` takes care of it.
- **`tools/timezones.tsv`** holds 418 zones and 71 older spellings such as
  `Asia/Calcutta`, built from IANA tzdata 2026f, which is in the public domain. Refresh it
  from <https://data.iana.org/time-zones/tzdata-latest.tar.gz> when zones change.
- **`wff_preview.py` is an approximation.** It reads the real XML and evaluates the real
  expressions with its own interpreter, then draws SVG through headless Chrome. Fonts and
  text metrics differ from a watch. The Sunrise/Sunset complication is simulated from the
  NOAA solar calculator for `--place`, or for the zone city without it. `--fresh` shows a
  face that has just been installed, `--no-feed` one whose complication has no data. It
  also needs ImageMagick's `magick`.
- **`preview.png` comes from that renderer**, for Stockholm on 30 November at 08:24.
  The slot contents in it are stand-ins.
- **`docs/screenshots`** holds the emulator screenshots of all 16 weather conditions by
  day and at night, the lightning strike, a day in Gothenburg, ambient mode and three from
  the Pixel Watch.

## What has and has not been verified

Verified on the desktop, with `tools/wff_preview.py`, where the complication and the
weather are simulated:

- `watchface.xml` is valid against the WFF version 4 schema, and Android Studio's own
  inspection reports nothing.
- Debug and release APKs pass the memory footprint evaluator and contain no dex files.
- **Real sunrise and sunset.** 17 complication texts parse as expected. For 12 positions
  on 5 dates, every 2 minutes: the label of the next event always equals the complication;
  once the face has run for a day the other label is within 3 minutes; the sky reaches
  sunrise and sunset within 1 minute; and the same holds with a complication that moves
  on 25 minutes late. A memory that has stopped updating is never trusted. Well inside
  the night there are stars and no sun, and well inside the day a sun and no stars, in
  June as in December. In 3,264 moments after the hidden copy had shown the sample time
  18:32 for up to 20 minutes, both labels were unchanged.
- **The model.** Sunrise and sunset match the NOAA solar calculator as in the accuracy
  table, and are within 2.7 minutes of a public sunrise service (sunrise-sunset.org) for
  8 cities on 2 dates.
- Over 56,160 sampled states from 78° N to 72° S every alpha stays in 0..255 and the sun
  and stars never show together. On days with 3.4 to 20.6 hours of light only neighbouring
  sky layers ever blend.
- **Weather motion.** Every condition except `UNKNOWN_VALUE` moves, by day and at night.
  Nothing moves without weather data, with the setting off, or in ambient mode. The wrap at
  the minute changes under 0.01% of the pixels, and clouds, fog and wind never enter the
  rows of the time and date.
- Rendered text contrast against the sky is at least 5.0:1 for time, date and
  complications, across the three styles, seven weather cases and three dates in
  Stockholm, and for a watch in Malmö. The weather is moving in every sampled frame.
- Ambient mode lights under 4% of the pixels, in a thunderstorm and in heavy snow too.

Seen on the Wear OS emulator (API 37, 454 px round) on 1 December 2026 with this
version 4 face, the time zone `Europe/Stockholm` and a mock location in Gothenburg:

- The face loads and its `Reference` values are in place within 1.5 seconds, with and
  without weather motion.
- The labels read **08:30** and **15:32**, Gothenburg's times. The Stockholm model alone
  gives 08:20 and 14:55. The Pixel Watch 5 that the face was first tried on showed 15:32
  in its own Sunrise/Sunset complication that day.
- With the clock running through sunrise and the weather motion off, the sun came up at
  the sunrise tick at 08:30 to 08:31. The complication was still showing 08:30 four
  minutes later, so that was the clock rule at work.
- After sunrise the sunset label took 15:32 from the complication and the sunrise label
  kept 08:30. After a reinstall the sunrise label showed the estimate, 08:18, dimmed.
- Ambient mode: outline time, dim date, dim sun glyph in the right place, one frame at
  the minute.
- The settings screen shows **Real sunrise and sunset** and **Weather motion** as switches.
- The real weather for Gothenburg was light rain at a 40% chance: about a dozen faint
  drops.
- **Load and minute.** The runtime logs its own load time: 83 ms for the version 2 face
  and 25 to 42 ms for this one. Around a minute boundary with nothing moving it used 40
  to 43 ms of CPU with the version 2 face and 13 to 17 ms with this one, against 9 to
  13 ms in any quiet 6 seconds. The emulator's processor is far faster than a watch's, so
  this shows the direction, not what a watch will do.
- **A crash of the runtime, found and fixed.** While it rained, the system's watch face
  runtime stopped with a `ConcurrentModificationException` just after the settings editor
  closed, and restarted by itself. The switch that had just been changed was lost. The
  cause, read from the runtime's code, is described under [Tools](#tools): the chance of
  precipitation was read only by the rain layer. It is now read by a part that is always
  there. In the rain, a build without the fix crashed on its first trip through the
  editor; the fixed build made eight trips without a crash.
- A `--demo-weather` build of this face showed all 16 weather conditions by day and at
  night, the lightning, and the masks that thin rain, snow and the flash behind the text.
  Those are the screenshots in `docs/screenshots/conditions`.

Seen on the same emulator on 3 December 2026, after the sample time fix:

- A probe face showed what the hidden copy does: it reads `18:32` (`6:32PM`), its clock
  stands at 10:08:32 on day 362 of the year, and the values it writes are the ones the
  real face reads next.
- With the clock moved from 10:21 to 11:05 and then to 16:30, an hour after sunset, the
  face showed the night sky with stars and moon, sunrise 08:35 from the complication and
  sunset **15:30** remembered. Before the fix the same evening showed a day sky.
- Two trips through the settings screen, in which the hidden copy was given `6:32PM`
  both times, left both labels as they were. Before the fix one trip turned the sunset
  label into 18:32.
- The signed release build, installed in place of the debug one at midday: load time
  58 ms, sunset 15:30 from the complication, sunrise 08:21 dimmed, as it should be on a
  fresh install.

Seen on a Pixel Watch 5 (API 37) on 1 December 2026 with this version 4 face, at 15:36,
four minutes after sunset:

- The face draws: dusk sky under a rain tint, a few faint drops falling, the arc and both
  labels.
- The hidden slot is fed by the Pixel Weather app's own Solar complication. The sunrise
  label read **08:31**, the next sunrise, taken from it. The sunset label read 14:54
  dimmed: the face was installed after sunset, so that one was still the estimate.
- The runtime logged a load time of 371 to 450 ms and no skipped frames. The version 2
  face skipped 201 frames, about 3.3 seconds, on its first show that morning, and about
  0.6 seconds at each minute.
- No crash and no expression error in the log.
- Ambient mode, at 15:40: black, the time as an outline and the dim date. No sun or moon
  glyph, which is right eight minutes after sunset.
- After the slots were put in their final order, the watch locked, so their contents were
  read from the log instead of the screen: Fitbit steps bottom left, battery bottom right,
  as before. The top slot was left holding battery by the earlier install.

- At 16:02 the same day the watch showed sunset **18:32**, undimmed, and a day sky with
  the sun on the arc, half an hour after sunset. That was the complication's sample time,
  remembered, and a second fault that took a sunrise more than 12 hours ahead for one
  that had passed. Both are fixed; see above.

Seen on the same watch that morning with the version 2 face: real rain falling at 10
frames a second, and the costs in the table under [Weather motion](#weather-motion).

Not verified:

- **The sample time fix on the watch.** It was checked on the desktop and on the
  emulator. The watch was not reachable afterwards, so the fixed face has not run there.
- **A day on the watch.** The version 4 face was seen there twice, at dusk and half an
  hour later, both before the fix. The pause at the minute and the sunset label turning
  exact the next day were not watched there.
- **Wear OS 6 itself.** The format version asks for API 36. Everything here was seen on
  API 37.
- **A whole day of remembering.** The memory was seen to hold across clock jumps, two
  five-minute runs and ambient mode, not across a real day and night.
- **Other watches and languages.** The text of the Sunrise/Sunset complication was seen on
  one emulator image, in 24-hour and 12-hour English. A different format falls back to the
  model.
- **How late the complication can be.** On the emulator it was still showing a sunset six
  minutes after it. The face does not depend on it being on time.
- **Battery.** The weather motion redraws the face ten times a second whenever the screen
  is awake and the weather is known. The effect on a day of battery life was not measured.
- **The forecast fallback** on a device, and how promptly `[WEATHER.IS_DAY]` flips.
- A restart of the face, or of the watch, forgets the remembered event until it has been
  on show again.
