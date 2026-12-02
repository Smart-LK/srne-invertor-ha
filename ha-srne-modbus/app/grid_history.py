"""AC-in history is seven *completed inverter days*, newest first, plus a separate today.

Counts here are always (whole charging Ah, tenths of load kWh). No F046, PV,
all-source energy, host calendar dates or conversion at instantaneous voltage.
"""

from dataclasses import dataclass
from datetime import date

from rtc import YEAR_BASES, known_base, valid_day_key

WEEK_DAYS = ("yesterday", "2d_ago", "3d_ago", "4d_ago", "5d_ago", "6d_ago", "7d_ago")
Counts = tuple[int, int]


def valid_offset(kwh):
    return type(kwh) in (int, float) and 0 <= kwh <= 1_000_000_000  # also excludes NaN and infinity


# Same generous envelope as plausible_delta over 24 hours. Reject filler and
# implausible words before seeding a persistent statistic.
MAX_DAY_TICKS = 4802


class HistoryNotReady(ValueError):
    """A fresh slow poll may supply a missing or still shifting relative slot."""


def components(data, slot):
    ah, kwh = data.get(f"grid_charge_{slot}_ah"), data.get(f"grid_load_{slot}_kwh")
    if type(ah) is not int or not 0 <= ah <= MAX_DAY_TICKS:
        ah = None
    ticks = None
    if type(kwh) in (int, float) and 0 <= kwh <= MAX_DAY_TICKS / 10:
        raw = round(kwh * 10)
        if kwh == raw / 10:
            ticks = raw
    return ah, ticks


def day_distance(previous, day, base):
    # Raw YY is enough except where the two possible calendars disagree on a
    # leap day. Never pick an epoch from the host date or the firmware build.
    distances = set()
    for epoch in (base,) if known_base(base) else (b for b in YEAR_BASES.values() if b is not None):
        try:
            dates = [date(epoch + int(d[:2]), int(d[3:5]), int(d[6:])) for d in (previous, day)]
        except ValueError:  # e.g. a Feb 29 not representable with this base
            continue
        distances.add((dates[1] - dates[0]).days)
    if len(distances) != 1:
        raise ValueError("Distanță RTC ambiguă; verifică baza anului după LCD 39.")
    return distances.pop()


@dataclass(frozen=True)
class GridWindow:
    days: tuple[Counts | None, ...]
    charge_today: int | None
    load_today: int | None  # tenths of kWh

    @property
    def today(self) -> Counts | None:
        if self.charge_today is None or self.load_today is None:
            return None
        return self.charge_today, self.load_today

    @classmethod
    def from_poll(cls, data, history_day):
        # The slow poll runs after the live sample. Only use its relative
        # slots after the next fast RTC read confirms they still belong to it.
        same_day = valid_day_key(history_day) and history_day == data.get("rtc_day")
        days = []
        for key in WEEK_DAYS:
            pair = components(data, key) if same_day else (None, None)
            days.append(pair if None not in pair else None)
        return cls(tuple(days), *components(data, "today"))

    @property
    def coverage(self):
        return sum(pair is not None for pair in self.days)

    def sum_with_today(self, n=7) -> Counts:
        slots = self.days[:n]
        if self.today is None:
            raise ValueError("Contoarele de azi F03C/F03D sunt necitite sau nevalide.")
        if len(slots) != n or None in slots:
            raise HistoryNotReady(
                f"Istoric AC-in: {sum(pair is not None for pair in slots)}/{n} zile complete pentru ziua RTC curentă."
            )
        ah, load = self.today
        for day_ah, day_load in slots:
            ah += day_ah
            load += day_load
        return ah, load

    def uncounted(self, gap, last: Counts) -> Counts:
        """Finish the checkpoint day, add intervening days and start the new today once."""
        ah, load = self.sum_with_today(min(gap, 7))
        if gap > 7:
            return ah, load  # strictly disjoint; the unseen part of the gap is not estimated
        end = self.days[gap - 1]
        if any(final < counted for final, counted in zip(end, last)):
            raise HistoryNotReady("Istoricul zilei încheiate a coborât sub valorile deja contorizate.")
        return ah - last[0], load - last[1]
