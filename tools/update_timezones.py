#!/usr/bin/env python3
"""Rebuilds tools/timezones.tsv, the table behind the face's "Auto" location.

A Watch Face Format face cannot read the device location. The nearest thing it
can see is [TIMEZONE_ID], for example "Europe/Stockholm", and the IANA time zone
database records the coordinates of every zone's reference city. This script
turns that database into one row per zone id: latitude, longitude, standard
UTC offset and the size of the daylight saving shift.

    curl -LO https://data.iana.org/time-zones/tzdata-latest.tar.gz    # then unpack it
    python3 tools/update_timezones.py <unpacked>/zone.tab <unpacked>/backward

Standard library only. UTC offsets come from Python's zoneinfo, so the machine's
own time zone data should be about as recent as the downloaded files.
"""
import datetime
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

OUT = Path(__file__).resolve().parent / "timezones.tsv"
REGIONS = ("Africa/", "America/", "Antarctica/", "Arctic/", "Asia/", "Atlantic/", "Australia/",
           "Europe/", "Indian/", "Pacific/")
COORD = re.compile(r"^([+-])(\d{2})(\d{2})(\d{2})?([+-])(\d{3})(\d{2})(\d{2})?$")


def coordinates(text):
    """ISO 6709 '+5920+01803' or '+DDMMSS+DDDMMSS' to decimal degrees."""
    m = COORD.match(text)
    if not m:
        raise ValueError(f"bad coordinates {text!r}")
    lat = int(m[2]) + int(m[3]) / 60 + int(m[4] or 0) / 3600
    lon = int(m[6]) + int(m[7]) / 60 + int(m[8] or 0) / 3600
    return (-lat if m[1] == "-" else lat), (-lon if m[5] == "-" else lon)


def offsets(zone_id, year):
    """(standard UTC offset, daylight saving shift) in hours.

    Standard is the smallest offset of the year and daylight saving adds to it.
    Sampling the whole year also handles zones whose clocks go back for a few
    weeks only (Morocco), which is how Android reports them as well.
    """
    tz = ZoneInfo(zone_id)
    day = datetime.datetime(year, 1, 1, 12, tzinfo=datetime.timezone.utc)
    seen = set()
    for _ in range(122):
        seen.add(day.astimezone(tz).utcoffset().total_seconds() / 3600)
        day += datetime.timedelta(days=3)
    return min(seen), max(seen) - min(seen)


def main(zone_tab, backward):
    year = datetime.date.today().year
    rows = {}
    for line in Path(zone_tab).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        _, coords, zone_id = line.split("\t")[:3]
        if not re.fullmatch(r"[A-Za-z0-9_+\-/]+", zone_id):
            raise ValueError(f"unexpected zone id {zone_id!r}")
        lat, lon = coordinates(coords)
        rows[zone_id] = (lat, lon, *offsets(zone_id, year), "zone.tab")

    # Older spellings that a device may still report, e.g. Asia/Calcutta or Europe/Kiev.
    for line in Path(backward).read_text(encoding="utf-8").splitlines():
        parts = line.split("#")[0].split()
        if len(parts) != 3 or parts[0] != "Link":
            continue
        target, alias = parts[1], parts[2]
        if alias in rows or target not in rows or not alias.startswith(REGIONS):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_+\-/]+", alias):
            continue
        rows[alias] = (*rows[target][:4], f"alias of {target}")

    with OUT.open("w", encoding="utf-8") as f:
        f.write("# zone_id\tlatitude\tlongitude\tstandard_utc_offset_hours\tdst_shift_hours\tsource\n")
        f.write(f"# Built by tools/update_timezones.py from IANA tzdata for {year}.\n")
        for zone_id in sorted(rows):
            lat, lon, offset, dst, source = rows[zone_id]
            f.write(f"{zone_id}\t{lat:.2f}\t{lon:.2f}\t{offset:g}\t{dst:g}\t{source}\n")
    aliases = sum(1 for r in rows.values() if r[4] != "zone.tab")
    print(f"wrote {OUT}: {len(rows) - aliases} zones and {aliases} older spellings")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
