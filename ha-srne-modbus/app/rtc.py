"""Packed binary clock shared by LCD 39 and P10. A year byte is not a calendar year."""

from dataclasses import dataclass
from datetime import datetime

# The PC display and the older add-on disagree. The operator can compare the
# *current* raw word with LCD 39; never infer a base from the host date or P10.
YEAR_BASES = {"unconfirmed": None, "base_2002": 2002, "base_2000": 2000}
BASE_REQUIRED = "An RTC neconfirmat: compară YY brut cu LCD 39 și alege rtc_year_mode. Nu am scris."


def known_base(base):
    return type(base) is int and base in YEAR_BASES.values()


@dataclass(frozen=True)
class ClockReading:
    day_key: str  # fixed-width YY-MM-DD, suitable for ordering raw days, NOT an ISO date
    raw_label: str
    when: datetime | None


def decode_clock(words, base=None) -> ClockReading | None:
    if not words or len(words) != 3 or any(type(w) is not int or not 0 <= w <= 0xFFFF for w in words):
        return None
    (yy, month), (day, hour), (minute, second) = (divmod(w, 256) for w in words)
    if yy > 99 or (base is not None and not known_base(base)):
        return None
    # With no epoch, validate month/day against a leap calendar so Feb 29
    # stays representable. Never return that placeholder year to a caller.
    try:
        dt = datetime(2000 if base is None else base + yy, month, day, hour, minute, second)
    except ValueError:
        return None
    return ClockReading(
        f"{yy:02}-{month:02}-{day:02}",
        f"{day:02}.{month:02}. {hour:02}:{minute:02}:{second:02} · YY brut {yy:02}",
        dt if base is not None else None,
    )


def valid_day_key(key):
    if not isinstance(key, str) or len(key) != 8:
        return False
    try:
        yy, month, day = map(int, key.split("-"))
    except ValueError:
        return False
    stamp = decode_clock([yy << 8 | month, day << 8, 0])
    return stamp is not None and stamp.day_key == key


def encode_clock(dt, base):
    if not known_base(base):
        raise ValueError(BASE_REQUIRED)
    yy = dt.year - base
    if not 0 <= yy <= 99:
        raise ValueError(f"Anul nu poate fi reprezentat în RTC ({base}–{base + 99}).")
    return [yy << 8 | dt.month, dt.day << 8 | dt.hour, dt.minute << 8 | dt.second]
