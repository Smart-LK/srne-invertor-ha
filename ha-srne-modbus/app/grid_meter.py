"""Virtual import on the inverter's AC input, since commissioning (not for billing).

Count changes in load supplied by AC and battery charge supplied by AC, not
all-source consumption, energy exported, or apparent power (V × A).
"""

import hashlib
import json
import logging
import math
import time
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path

from meter_math import VoltageInterval, observed_vbat, plausible_delta, save_index
from protocol_revision import MODERN_MAPS
from rtc import valid_day_key

_LOGGER = logging.getLogger(__name__)


def counter32(words, offset=0):
    if words is None or len(words) < offset + 2 or words[offset + 1] in (0xFFFF, 0x7FFF):
        return None  # unavailable high word; the LOW word can legitimately reach 0xffff
    return words[offset] | words[offset + 1] << 16


def lifetime_counts(words):
    counts = counter32(words), counter32(words, 2)  # Ah, 0.1 kWh
    return None if None in counts else counts


def plausible_step(old, new, elapsed):
    # Generous sanity envelope (200 Ah/h and 20 kW on this 24 V/3.6 kW model,
    # plus two counter ticks of rounding). NOT a write limit or an estimate of use.
    # A momentary zero followed by a lifetime total must not add years of energy.
    return all(plausible_delta(o, n, seconds) for o, n, seconds in zip(old, new, elapsed))


@dataclass(frozen=True)
class Index:
    source: str
    since: str
    vref: float
    day: str
    last_ah: int
    last_load: int
    # Host epoch of each component's last change. Firmware can batch the two
    # counters independently; a new Ah tick must not shorten the kWh interval.
    ah_at: float
    load_at: float
    sum_ah: int
    sum_load: int
    charge_wh: float
    used_v: float
    method: str

    def __post_init__(self):
        if self.source not in ("total", "daily") or not 15 <= self.vref <= 40:
            raise ValueError("referință nevalidă")
        if any(not math.isfinite(t) or t < 0 for t in (self.ah_at, self.load_at)):
            raise ValueError("moment de citire nevalid")
        if any(
            type(n) is not int or not 0 <= n < 2**53
            for n in (self.sum_ah, self.sum_load, self.last_ah, self.last_load)
        ):
            raise ValueError("index nevalid")
        if (
            not math.isfinite(self.charge_wh)
            or self.charge_wh < 0
            or not 15 <= self.used_v <= 40
            or not isinstance(self.method, str)
        ):
            raise ValueError("conversie Ah/kWh nevalidă")
        datetime.fromisoformat(self.since)
        if self.source == "daily" and not valid_day_key(self.day):
            raise ValueError("zi RTC brută nevalidă")


class GridImportMeter:
    def __init__(self, directory=Path("/data")):
        self.directory = directory
        self.serial = self.index = self.candidate = self.error = None

    def load(self, sn, path):
        self.serial, self.index, self.candidate, self.error = sn, None, None, None
        self.voltage = VoltageInterval()
        self.upgrade_daily = False
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            # Migrate ONLY a complete v3.3 file. Price its historical Ah exactly
            # once with its own saved Vref; keep the same HA statistic and origin.
            if not isinstance(saved, dict):
                raise ValueError("format index AC-in nevalid")
            version = saved.get("version")
            if "version" in saved:
                if saved.pop("version") not in (2, 3, 4):
                    raise ValueError("versiune index AC-in necunoscută")
            elif set(saved) == set(Index.__dataclass_fields__) - {"charge_wh", "used_v", "method"}:
                if type(saved["sum_ah"]) is not int or not 15 <= saved["vref"] <= 40:
                    raise ValueError("index 3.3 nevalid")
                saved.update(
                    charge_wh=saved["sum_ah"] * saved["vref"],
                    used_v=saved["vref"],
                    method="Istoric 3.3 la Vref",
                )
            else:
                raise ValueError("index AC-in incomplet")
            if saved.get("source") == "daily" and version != 4:
                # Undo the convention used to SAVE this index, not the user's
                # current display preference. Day comparisons need only YY/MM/DD.
                old = date.fromisoformat(saved.get("day", ""))
                yy = old.year - (2000 if version == 3 else 2002)
                saved["day"] = f"{yy:02}-{old.month:02}-{old.day:02}"
                self.upgrade_daily = True
            self.index = Index(**saved)
        except FileNotFoundError:
            pass
        except (OSError, TypeError, ValueError, OverflowError) as exc:
            self.error = "Index local nevalid; restaurează backup-ul add-on-ului."
            _LOGGER.error("Contor AC-in: %s (%s)", self.error, exc)

    def apply(self, data, read_totals, *, now=None, mode="interval", max_gap=65):
        """Read/write local index only; read_totals is FC03 on the existing serial owner."""
        sn = data.get("serial_number")
        if not sn:
            return
        path = self.directory / f"ac-in-meter-{hashlib.sha256(sn.encode()).hexdigest()[:24]}.json"
        if sn != self.serial:
            self.load(sn, path)
        if self.error:
            data["neighbor_meter_status"] = self.error
            return
        now = time.time() if now is None else now
        current = self.index
        if current is None and data.get("battery_v_ref_v") is None:
            data["neighbor_meter_status"] = "Inițializare: aștept Vref pentru componenta de încărcare."
            return
        day = data.get("rtc_day")
        daily = None
        if data.get("grid_charge_today_ah") is not None and data.get("grid_load_today_kwh") is not None:
            daily = data["grid_charge_today_ah"], round(data["grid_load_today_kwh"] * 10)
        # July 4 V1.7 says F046 is 0.1 kWh; a later revision under the SAME
        # version says Ah. F03C/F03D agree in both editions. Don't feed an
        # ambiguous lifetime word into a persistent Ah index, even on upgrade.
        qualified_totals = data.get("protocol_version_raw") in MODERN_MAPS
        if current and current.source == "total" and not qualified_totals:
            self.candidate, self.voltage = None, VoltageInterval()
            data["neighbor_meter_status"] = "Index cumulativ păstrat, dar suspendat: 001C nu confirmă unitatea Ah la F046."
            return
        source = current.source if current else ("total" if qualified_totals else "daily")
        dated_counts = daily if day else None
        counts = lifetime_counts(read_totals()) if source == "total" else dated_counts
        if (
            source == "total"
            and daily is not None
            and counts is not None
            and any(t < d for t, d in zip(counts, daily))
        ):
            counts = None  # a lifetime component smaller than today's is not credible
        if current is None and (counts is None or counts == (0, 0)):
            counts, source = dated_counts, "daily"  # choose once: no source switch on a transient timeout
        if counts is None:
            self.voltage = VoltageInterval()
            data["neighbor_meter_status"] = "Contoare AC-in necitite sau incoerente; index nemodificat."
            return

        ah, load = counts
        self.voltage.sample(now, observed_vbat(data), max_gap)
        status = (
            "Contoare cumulative AC-in" if source == "total" else "Diferențe din contoarele zilnice AC-in"
        )
        if current is None:
            new = Index(
                source,
                data["timestamp"],
                data["battery_v_ref_v"],
                day if source == "daily" else "",
                ah,
                load,
                now,
                now,
                0,
                0,
                0.0,
                data["battery_v_ref_v"],
                "Fără increment",
            )
        elif source == "daily" and day < current.day:
            self.voltage = VoltageInterval()
            data["neighbor_meter_status"] = "Data RTC a revenit în trecut; contor suspendat."
            return
        elif source == "daily" and day > current.day:
            # Skip the interval crossing the reset/missed days; don't invent historical kWh.
            new = replace(current, day=day, last_ah=ah, last_load=load, ah_at=now, load_at=now)
            status += " · bază nouă după schimbarea zilei"
        elif (current.last_ah, current.last_load) == counts:
            new = current  # no flash write on idle polls
        elif plausible_step(
            (current.last_ah, current.last_load), counts, (now - current.ah_at, now - current.load_at)
        ):
            delta = ah - current.last_ah
            used, method = (
                self.voltage.conversion(mode, current.vref) if delta else (current.used_v, current.method)
            )
            new = replace(
                current,
                charge_wh=current.charge_wh + delta * used,
                used_v=used,
                method=method,
                last_ah=ah,
                last_load=load,
                ah_at=now if ah != current.last_ah else current.ah_at,
                load_at=now if load != current.last_load else current.load_at,
                sum_ah=current.sum_ah + ah - current.last_ah,
                sum_load=current.sum_load + load - current.last_load,
            )
        else:
            # A fall, a high-word jump, or intermittent zero is NOT import. Rebase
            # without increment only after observing progression on the new series.
            candidate = self.candidate
            if (
                not candidate
                or counts == candidate[0]
                or not plausible_step(candidate[0], counts, (now - candidate[1],) * 2)
            ):
                if not candidate or counts != candidate[0]:
                    self.candidate = counts, now
                self.voltage = VoltageInterval()
                data["neighbor_meter_status"] = "Salt sau regres AC-in; aștept reconfirmare, fără increment."
                return
            new = replace(current, last_ah=ah, last_load=load, ah_at=now, load_at=now)
            status += " · bază reconfirmată, interval omis"

        if new != current or self.upgrade_daily:
            try:
                save_index(path, {"version": 4 if new.source == "daily" else 2, **asdict(new)})
            except OSError as exc:
                self.voltage = VoltageInterval()
                data["neighbor_meter_status"] = "Index nesalvat; verifică spațiul din /data."
                _LOGGER.error("Contor AC-in: %s", exc)
                return
            if current is None:
                _LOGGER.info("Contor AC-in inițializat la 0 kWh (%s, Vref %.2f V).", status, new.vref)
            self.index = new
            self.upgrade_daily = False
        if current is None or current.last_ah != ah or current.day != new.day or self.candidate:
            self.voltage.boundary()
        self.candidate = None
        data.update(
            neighbor_import_total_kwh=round(new.sum_load / 10 + new.charge_wh / 1000, 3),
            neighbor_load_kwh=new.sum_load / 10,
            neighbor_charge_ah=new.sum_ah,
            neighbor_meter_since=new.since,
            neighbor_meter_vref_v=new.vref,
            neighbor_charge_kwh=round(new.charge_wh / 1000, 3),
            neighbor_conversion=new.method,
            neighbor_conversion_v=round(new.used_v, 2) if new.sum_ah else None,
            neighbor_meter_status=status,
        )
