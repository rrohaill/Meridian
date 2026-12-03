# Publishing Meridian on Google Play

Everything the Play Console asks for, in the order it asks for it.

| What | Where |
| --- | --- |
| Signed app bundle, version 1.0.0 (1) | `release/meridian-1.0.0.aab` |
| App name, short and full description, release notes | `listing/en-US/` |
| App icon, 512 x 512, the face itself as Google requires | `graphics/icon-512.png` |
| Feature graphic, 1024 x 500 | `graphics/feature-graphic.png` |
| Phone screenshots, 1080 x 1920, eight captioned pictures | `graphics/phone-screenshots/` |
| Wear OS screenshots, 454 x 454, eight plain captures | `graphics/wear-os-screenshots/` |
| Spare plain captures, to swap in | `graphics/wear-os-screenshots/more/` |
| Privacy policy text | `privacy-policy.md` |

## Privacy policy address

Google Play wants a public web page. The policy is published with this repository:

<https://github.com/rrohaill/Meridian/blob/main/play-store/privacy-policy.md>

Paste that address into the console under App content, Privacy policy. The contact email
in the policy also goes into the console under Store settings.

## Before the first upload

- A Google Play developer account (one-off 25 USD). A personal account created after
  13 November 2023 must run a closed test with at least 12 testers for 14 days before it
  can publish to production. An organisation account does not have that step.
- **Back up the upload key.** `keystore/meridian-upload.jks` and `keystore.properties`
  (its passwords) sit in the project root and are ignored by git. Copy both to a password
  manager or another safe place. With Play App Signing a lost upload key can be reset
  through Play support, but it takes days.
- Decide whether the face is free or paid. A free app can never be made paid later.

## Console steps

### 1. Create the app

All apps, Create app:

| Field | Answer |
| --- | --- |
| App name | `Meridian: Sun & Weather Face` |
| Default language | English (United States) |
| App or game | App |
| Free or paid | your choice |

When the console offers automatic protection, turn it off. Google's guide for watch faces
says it does not apply, because a watch face has no code.

### 2. Add Wear OS as a form factor

Test and release, Advanced settings, Form factors, Add new form factor, Wear OS. The
console then asks for a Wear OS screenshot and a bundle on a test track (step 6). After
that, back on Advanced settings, choose Manage on Wear OS and opt in to distribution and
the terms. Meridian is a watch-only app, so every release goes on a **Wear OS only**
track: on the testing and production pages pick it in the form factor drop-down at the
top right.

### 3. App content

| Section | Answer |
| --- | --- |
| Privacy policy | the address from step 3 above |
| App access | All functionality is available without special access |
| Ads | No, my app does not contain ads |
| Content rating | Category: Utility, productivity, communication or other. Answer No to every question. Result: Everyone / PEGI 3 |
| Target audience | 13 and over (13 to 15, 16 to 17, 18 and over). Not designed for children |
| News app | No |
| Data safety | Does your app collect or share any of the required user data types? No |
| Advertising ID | No, my app does not use an advertising ID |
| Government app | No |
| Financial features | My app does not provide any financial features |
| Health | My app does not have any health features |

Why Data safety is No: the watch face has no code, requests no permissions and cannot
reach the network. The weather, the sunrise and sunset time and the complications are
handed to it by the system and only drawn.

### 4. Store settings

| Field | Answer |
| --- | --- |
| App category | Personalization |
| Tags | Watch face |
| Email | your contact email |
| Website | optional |

### 5. Main store listing

Grow users, Store presence, Main store listing:

| Field | Source |
| --- | --- |
| App name | `listing/en-US/title.txt` (28 of 30 characters) |
| Short description | `listing/en-US/short-description.txt` (78 of 80) |
| Full description | `listing/en-US/full-description.txt` (about 3,000 of 4,000) |
| App icon | `graphics/icon-512.png` |
| Feature graphic | `graphics/feature-graphic.png` |
| Phone screenshots | all eight files in `graphics/phone-screenshots/`, in name order |
| Wear OS screenshots | all eight files in `graphics/wear-os-screenshots/`, in name order |

The two sets are different on purpose.

- **Wear OS screenshots** must follow Google's rule for watch faces (WO-G6 below): only
  the face, 1:1, no device frame, no added text or background, and more than one look if
  the face can be customised. The eight captures are untouched and include the Muted and
  Mono styles. Never put a captioned picture in a Wear OS slot.
- **Phone screenshots** are what people see first when they browse on a phone. The eight
  captioned pictures are made for those slots. Captioned pictures there are common for
  watch faces, but the wording of WO-G6 does not say that it stops at the Wear OS slots,
  so a reviewer could object. If that happens, upload the plain captures from
  `graphics/wear-os-screenshots/` in the phone slots instead: square pictures are
  accepted there.
- **The icon** must be the face itself, round and touching the edges, with nothing added
  (WO-G4, in force since mid 2026). `graphics/icon-512.png` is the first Wear OS capture
  with transparent corners.

### 6. Release

1. Test and release, Testing, Internal testing, with the form factor set to Wear OS only.
   Create a release and upload `release/meridian-1.0.0.aab`. Under Choose signing key,
   take Use Google-generated key.
2. Release notes: `listing/en-US/release-notes.txt`.
3. Add your own Google account as a tester, open the opt-in link, and install the face on
   your watch from Google Play. Check the list under "Check on the watch" below.
4. A personal account now runs its closed test (12 testers, 14 days) and then applies for
   production access. An organisation account goes straight on.
5. Production, Wear OS only: promote the release, choose countries, send for review.
   A first review usually takes a few days.

## Check on the watch before production

- The face appears in the watch's face picker with its preview and applies.
- Both labels show the watch's own sunrise and sunset. On the first evening the sunset is
  dimmed, an estimate, until the next day's sunset has been on show for half an hour.
- Open and close the settings screen in the evening: the sunset label must not change.
  The first build showed 18:32 after that; this build was fixed and checked on the
  emulator, but has not yet run on a watch.
- Night shows stars and the moon, day shows the sun on the arc.
- The three complications take what you pick, and ambient mode shows the outline time.

## What Google checks for a watch face

From the [Wear OS app quality](https://developer.android.com/docs/quality-guidelines/wear-app-quality)
list, the items that apply to a watch face:

| Rule | Meridian |
| --- | --- |
| Built with the Watch Face Format, no code | yes, `hasCode="false"`, no dex in the bundle |
| WO-V12: the time is shown clearly | yes, contrast at least 5:1 in every sky and weather |
| WO-P3: installs, applies and can be personalised without a crash | on the emulator; see the list above for the watch |
| WO-P7: always-on mode lights at most 15% of the pixels | under 4% |
| WO-P8: at most 10 MB in ambient and 100 MB in interactive mode | passes Google's memory footprint check |
| WO-P10: at most 8 complication slots | 4, one of them hidden |
| WO-G11: the XML is under 10 MB | 0.4 MB |
| WO-G2: the description lists the features and mentions complications | yes |
| WO-G4: the icon is the round face, nothing added | yes |
| WO-G6: screenshots show only the face, 1:1, more than one look | yes, in the Wear OS slots |
| WO-G9: tag the listing as a watch face | Store settings, Tags |
| Valid against the format's schema | passes Google's validator for version 4 |
| Permissions | none |
| Target API level | 37 |

Only watches on Wear OS 6 or later see the listing. Older watches do not, because the
face needs format version 4.

## Rebuilding

```sh
python3 tools/generate_watchface.py            # writes res/raw/watchface.xml
python3 tools/wff_preview.py check             # all checks, about ten minutes
./gradlew :watchface:bundleRelease             # signed with keystore.properties
cp watchface/build/outputs/bundle/release/watchface-release.aab play-store/release/meridian-<version>.aab
python3 tools/store_graphics.py                # phone screenshots, feature graphic, icon
```

For an update, raise `versionCode` (and `versionName`) in `watchface/build.gradle.kts`
first: Google Play refuses a bundle whose version code it has seen before.

The Wear OS screenshots are captures from the Wear OS emulator running a
`--demo-weather` build, in which the minute of the hour picks the weather. That build
must never be uploaded; `tools/wff_preview.py` refuses to check one.

## How the pictures were made

- **Phone screenshots and feature graphic:** drawn by `tools/store_graphics.py`. The
  faces in them come from the real `watchface.xml`, evaluated by the project's own
  renderer, so they show what the face shows. The lettering is Roboto, as on the emulator.
  The watch around the face is a plain drawing, not a photo of any product.
- **Wear OS screenshots:** the Wear OS emulator (API 37, 454 px round), untouched. The
  top slot holds the emulator's heart rate sample, the weather is the demo build's.
- **Icon:** the first Wear OS screenshot, scaled to 512 px, corners made transparent.
