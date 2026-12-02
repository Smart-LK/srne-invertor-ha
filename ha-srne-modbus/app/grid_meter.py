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

from grid_history import MAX_DAY_TICKS, GridWindow, HistoryNotReady, day_distance, valid_offset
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


def charge_input_wh(amp_hours, volts, efficiency_pct):
    """AC drawn by the charger; its Ah counter measures the DC delivered to the battery."""
    return amp_hours * volts / (efficiency_pct / 100)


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
    charge_wh: float  # already booked AC input Wh; never rescale this balance on load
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

    @property
    def value_kwh(self):
        return self.sum_load / 10 + self.charge_wh / 1000


@dataclass(frozen=True)
class RebuiltIndex(Index):
    offset_kwh: float  # before the oldest seeded day; never assigned to either energy component
    gap_omitted: bool

    def __post_init__(self):
        super().__post_init__()
        if (
            self.source != "daily"
            or not valid_offset(self.offset_kwh)
            or type(self.gap_omitted) is not bool
            or self.last_ah > min(MAX_DAY_TICKS, self.sum_ah)
            or self.last_load > min(MAX_DAY_TICKS, self.sum_load)
        ):
            raise ValueError("index reconstruit nevalid")

    @property
    def value_kwh(self):
        return self.offset_kwh + super().value_kwh

    @classmethod
    def seed(cls, window, day, timestamp, now, ref, offset_kwh, efficiency_pct):
        sum_ah, sum_load = window.sum_with_today()
        return cls(
            source="daily",
            since=timestamp,
            vref=ref,
            day=day,
            last_ah=window.charge_today,
            last_load=window.load_today,
            ah_at=now,
            load_at=now,
            sum_ah=sum_ah,
            sum_load=sum_load,
            charge_wh=charge_input_wh(sum_ah, ref, efficiency_pct),
            used_v=ref,
            method="Istoric 7 zile + azi la Vref",
            offset_kwh=offset_kwh,
            gap_omitted=False,
        )

    def next_day(self, window, day, base, now, efficiency_pct):
        gap = day_distance(self.day, day, base)
        # The RTC may have been set forward rather than actually passing days.
        # Host elapsed time is only a sanity bound; never use it to date a slot.
        if gap < 1 or now - max(self.ah_at, self.load_at) < (gap - 1) * 86400 - 7200:
            raise ValueError("Avans RTC incompatibil cu timpul scurs.")
        ah, load = window.uncounted(gap, (self.last_ah, self.last_load))
        if not plausible_step((0, 0), (ah, load), (now - self.ah_at, now - self.load_at)):
            raise ValueError("Salt AC-in neplauzibil la schimbarea zilei.")
        return replace(
            self,
            day=day,
            last_ah=window.charge_today,
            last_load=window.load_today,
            ah_at=now,
            load_at=now,
            sum_ah=self.sum_ah + ah,
            sum_load=self.sum_load + load,
            charge_wh=self.charge_wh + charge_input_wh(ah, self.vref, efficiency_pct),
            used_v=self.vref if ah else self.used_v,
            method="Interval între zile la Vref" if ah else self.method,
            gap_omitted=self.gap_omitted or gap > 7,
        )


class GridImportMeter:
    def __init__(self, directory=Path("/data")):
        self.directory = directory
        self.serial = self.index = self.candidate = self.error = None
        self.waiting_history = False

    def load(self, sn, path):
        self.serial, self.index, self.candidate, self.error = sn, None, None, None
        self.voltage = VoltageInterval()
        self.upgrade_daily = False
        # Adoption is explicit. A separate atomic checkpoint leaves the legacy
        # file byte-for-byte intact. A damaged rebuilt checkpoint must NOT fall
        # back to that older file or authorize another seed.
        self.history_path = path.with_suffix(".history.json")
        try:
            try:
                record = json.loads(self.history_path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                pass
            else:
                if (
                    not isinstance(record, dict)
                    or type(record.get("version")) is not int
                    or record.pop("version") != 1
                ):
                    raise ValueError("format de reconstrucție AC-in necunoscut")
                self.index = RebuiltIndex(**record)
                return
            saved = json.loads(path.read_text(encoding="utf-8"))
            # Migrate ONLY a complete v3.3 file. Price its historical Ah exactly
            # once with its saved Vref and original implicit 100% efficiency.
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

    def apply(
        self,
        data,
        read_totals,
        *,
        now=None,
        mode="interval",
        max_gap=65,
        rebuild=False,
        offset_kwh=0.0,
        efficiency_pct=100.0,
        history_day=None,
    ):
        """Read/write local index only; read_totals is FC03 on the existing serial owner."""
        self.waiting_history = False
        sn = data.get("serial_number")
        if not sn:
            return
        path = self.directory / f"ac-in-meter-{hashlib.sha256(sn.encode()).hexdigest()[:24]}.json"
        if sn != self.serial:
            self.load(sn, path)
        current = self.index
        ref = current.vref if current else data.get("battery_v_ref_v")
        if type(ref) not in (float, int) or not 15 <= ref <= 40:
            ref = None
        rebuilt = isinstance(current, RebuiltIndex)
        building = rebuild and not rebuilt
        data["ac_charger_efficiency_pct"] = efficiency_pct  # configured, not measured or inferred
        window = GridWindow.from_poll(data, history_day)
        if rebuilt:
            data["neighbor_meter_offset_kwh"] = current.offset_kwh
        elif not self.error:
            data["neighbor_history_days"] = window.coverage
            data["neighbor_rebuild_offset_kwh"] = offset_kwh
            if current:
                data["neighbor_saved_index_kwh"] = round(current.value_kwh, 3)
            if window.coverage == 7 and window.today is not None:
                hist_ah, hist_load = window.sum_with_today()
                data.update(neighbor_rebuild_charge_ah=hist_ah, neighbor_rebuild_load_kwh=hist_load / 10)
                if ref is not None:
                    data["neighbor_rebuild_preview_kwh"] = round(
                        offset_kwh + (hist_load / 10 + charge_input_wh(hist_ah, ref, efficiency_pct) / 1000),
                        3,
                    )
        if current:
            data.update(neighbor_meter_since=current.since, neighbor_meter_vref_v=current.vref)
        # A separate view of the inverter's day, even when the HA index is
        # suspended. This rounded display value is never an index increment.
        if window.charge_today is not None and ref is not None:
            charge_kwh = charge_input_wh(window.charge_today, ref, efficiency_pct) / 1000
            data["grid_charge_today_est_kwh"] = round(charge_kwh, 3)
            if window.load_today is not None:
                data["grid_import_today_est_kwh"] = round(window.load_today / 10 + charge_kwh, 3)
        if self.error:
            data["neighbor_meter_status"] = self.error
            return
        if ref is None:
            data["neighbor_meter_status"] = (
                "Inițializare: Vref indisponibilă. Verifică pragurile 24 V (E009/E00D) și jurnalul add-on-ului."
            )
            return
        now = time.time() if now is None else now
        day = data.get("rtc_day")
        if not valid_day_key(day):
            day = None
        # July 4 V1.7 says F046 is 0.1 kWh; a later revision under the SAME
        # version says Ah. F03C/F03D agree in both editions. Don't feed an
        # ambiguous lifetime word into a persistent Ah index, even on upgrade.
        qualified_totals = data.get("protocol_version_raw") in MODERN_MAPS
        if not building and current and current.source == "total" and not qualified_totals:
            self.candidate, self.voltage = None, VoltageInterval()
            data["neighbor_meter_status"] = (
                "Index cumulativ păstrat, dar suspendat: 001C nu confirmă unitatea Ah la F046."
            )
            return
        daily = window.today
        source = current.source if current else ("total" if qualified_totals else "daily")
        if building:
            source = "daily"  # an explicit rebuild never probes F046, even when currently qualified
        dated_counts = daily if day else None
        counts = lifetime_counts(read_totals()) if source == "total" else dated_counts
        problem = "Totaluri cumulative AC-in (F046–F049) necitite"
        if (
            source == "total"
            and daily is not None
            and counts is not None
            and any(t < d for t, d in zip(counts, daily))
        ):
            counts = None
            problem = "Total cumulativ AC-in mai mic decât componenta sa de azi"
        if current is None and (counts is None or counts == (0, 0)):
            counts, source = dated_counts, "daily"  # choose once: no source switch on a transient timeout
        if counts is None:
            self.voltage = VoltageInterval()
            if source == "daily" and data.get("grid_day_uncertain"):
                problem = "Sondaj la miezul nopții; aștept F03C/F03D din aceeași zi RTC"
            elif source == "daily":
                inputs = (
                    ("ziua RTC (020C–020E)", day),
                    ("încărcarea din rețea (F03C)", window.charge_today),
                    ("sarcina din rețea (F03D)", window.load_today),
                )
                missing = [label for label, value in inputs if value is None]
                problem = "Citiri zilnice lipsă sau nevalide: " + ", ".join(missing)
            data["neighbor_meter_status"] = problem + "; index nemodificat."
            return

        ah, load = counts
        self.voltage.sample(now, observed_vbat(data), max_gap)
        status = (
            "Contoare cumulative AC-in" if source == "total" else "Diferențe din contoarele zilnice AC-in"
        )
        if building:
            if current and current.source == "daily" and day < current.day:
                data["neighbor_meter_status"] = "Data RTC a revenit în trecut; reconstrucție amânată."
                return
            try:
                new = RebuiltIndex.seed(window, day, data["timestamp"], now, ref, offset_kwh, efficiency_pct)
            except ValueError as exc:
                self.waiting_history = isinstance(exc, HistoryNotReady)
                data["neighbor_meter_status"] = f"Reconstrucție în așteptare: {exc} Index nemodificat."
                return
            if current and round(new.value_kwh, 3) < round(current.value_kwh, 3):
                data["neighbor_meter_status"] = (
                    "Reconstrucție neaplicată: indexul propus e sub cel salvat. Verifică offsetul; nu am resetat contorul."
                )
                return
        elif current is None:
            new = Index(
                source,
                data["timestamp"],
                ref,
                day if source == "daily" else "",
                ah,
                load,
                now,
                now,
                0,
                0,
                0.0,
                ref,
                "Fără increment",
            )
        elif source == "daily" and day < current.day:
            self.voltage = VoltageInterval()
            data["neighbor_meter_status"] = "Data RTC a revenit în trecut; contor suspendat."
            return
        elif rebuilt and day > current.day:
            try:
                new = current.next_day(window, day, data.get("rtc_year_base"), now, efficiency_pct)
            except ValueError as exc:
                self.waiting_history = isinstance(exc, HistoryNotReady)
                self.voltage = VoltageInterval()
                data["neighbor_meter_status"] = f"{exc} Index reconstruit nemodificat."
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
                charge_wh=current.charge_wh + charge_input_wh(delta, used, efficiency_pct),
                used_v=used,
                method=method,
                last_ah=ah,
                last_load=load,
                ah_at=now if ah != current.last_ah else current.ah_at,
                load_at=now if load != current.last_load else current.load_at,
                sum_ah=current.sum_ah + ah - current.last_ah,
                sum_load=current.sum_load + load - current.last_load,
            )
        elif rebuilt:
            # Keep the day checkpoint: rebasing it to a transient zero could
            # charge the same day's history twice at the next rollover.
            self.voltage = VoltageInterval()
            data["neighbor_meter_status"] = "Salt sau regres în ziua RTC; index reconstruit nemodificat."
            return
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
                if isinstance(new, RebuiltIndex):
                    save_index(self.history_path, {"version": 1, **asdict(new)})
                else:
                    save_index(path, {"version": 4 if new.source == "daily" else 2, **asdict(new)})
            except OSError as exc:
                self.voltage = VoltageInterval()
                data["neighbor_meter_status"] = "Index nesalvat; verifică spațiul din /data."
                _LOGGER.error("Contor AC-in: %s", exc)
                return
            if building:
                _LOGGER.info(
                    "Index AC-in reconstruit o dată: %.3f kWh, inclusiv offset %.3f kWh; randament AC→DC %g%%.",
                    new.value_kwh,
                    offset_kwh,
                    efficiency_pct,
                )
            elif current is None:
                _LOGGER.info("Contor AC-in inițializat la 0 kWh (%s, Vref %.2f V).", status, new.vref)
            self.index = new
            self.upgrade_daily = False
        if building or current is None or current.last_ah != ah or current.day != new.day or self.candidate:
            self.voltage.boundary()
        self.candidate = None
        if isinstance(new, RebuiltIndex):
            data["neighbor_meter_offset_kwh"] = new.offset_kwh
            status = "Index reconstruit din 7 zile + azi; în continuare, diferențe zilnice AC-in."
            if new.gap_omitted:
                status += " Interval în afara memoriei de 7 zile omis."
            if rebuild and offset_kwh != new.offset_kwh:
                status += " Offsetul din configurare diferă; rămâne aplicat cel salvat."
        else:
            data["neighbor_saved_index_kwh"] = round(new.value_kwh, 3)
        data.update(
            neighbor_import_total_kwh=round(new.value_kwh, 3),
            neighbor_load_kwh=new.sum_load / 10,
            neighbor_charge_ah=new.sum_ah,
            neighbor_meter_since=new.since,
            neighbor_meter_vref_v=new.vref,
            neighbor_charge_kwh=round(new.charge_wh / 1000, 3),
            neighbor_conversion=new.method,
            neighbor_conversion_v=round(new.used_v, 2) if new.sum_ah else None,
            neighbor_meter_status=status,
        )
