"""Forward-only estimates for battery Ah counters. Seed legacy history at its fixed Vref."""

import hashlib
import json
import logging
import math
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from meter_math import VoltageInterval, observed_vbat, plausible_delta, save_index

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Channel:
    ah: int
    at: float
    wh: float
    used_v: float
    method: str

    def __post_init__(self):
        if (
            type(self.ah) is not int
            or not 0 <= self.ah < 2**32
            or not math.isfinite(self.wh)
            or self.wh < 0
            or not math.isfinite(self.at)
            or self.at < 0
            or not 15 <= self.used_v <= 40
            or not isinstance(self.method, str)
        ):
            raise ValueError("index acumulator nevalid")


class BatteryEnergy:
    keys = ("charge", "discharge")

    def __init__(self, directory=Path("/data")):
        self.directory = directory
        self.serial = self.reference = None
        self.blocked = False

    @staticmethod
    def validate(values):
        floating, cutoff = values["float_v"], values["cutoff_v"]
        if not 15 <= cutoff < floating <= 40:
            raise ValueError("praguri incompatibile cu profilul de 24 V")
        return round((floating + cutoff) / 2, 2)

    def load(self, serial, digest):
        self.serial, self.reference, self.blocked = serial, None, False
        self.channels, self.candidate = {}, {}
        self.windows = {key: VoltageInterval() for key in self.keys}
        self.path = self.directory / f"battery-energy-{digest}.json"
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        channels = saved.get("channels") if isinstance(saved, dict) else None
        if (
            not isinstance(channels, dict)
            or not channels
            or set(channels) - set(self.keys)
            or saved.get("version") != 1
        ):
            raise ValueError("format index acumulator necunoscut")
        self.channels = {k: Channel(**v) for k, v in channels.items()}

    def apply(self, data, *, now=None, mode="interval", max_gap=65):
        sn = data.get("serial_number")
        if not sn:
            return
        now = time.time() if now is None else now
        digest = hashlib.sha256(sn.encode()).hexdigest()[:24]
        try:
            if sn != self.serial:
                self.load(sn, digest)
            if self.blocked:
                return
            if self.reference is None:
                path = self.directory / f"battery-reference-{digest}.json"
                try:
                    values = json.loads(path.read_text(encoding="utf-8"))
                    reference = self.validate(values)
                except FileNotFoundError:
                    if self.channels:
                        raise ValueError("Vref lipsește din datele persistente ale acestui index") from None
                    # Vref depends on the pack settings, not on F034/F035. The
                    # AC-in day counters can be readable without battery totals.
                    if (
                        data.get("bat_nominal_volt_v") != 24
                        or not data.get("bat_float_chg_volt_v")
                        or not data.get("bat_over_dischg_volt_v")
                    ):
                        return
                    values = {
                        "float_v": data["bat_float_chg_volt_v"],
                        "cutoff_v": data["bat_over_dischg_volt_v"],
                    }
                    try:
                        reference = self.validate(values)
                    except ValueError:
                        return  # unusable live thresholds; wait for a valid pair, don't replace any index
                    save_index(path, values)
                self.reference = reference
                _LOGGER.info(
                    "Estimare energie acumulator: Vref de rezervă %.2f V, conversie %s.", reference, mode
                )
            self.update(data, now, mode, max_gap)
        except (OSError, KeyError, ValueError, TypeError, OverflowError) as exc:
            _LOGGER.error(
                "Estimări kWh acumulator suspendate: %s. Verifică datele/backup-ul și repornește add-on-ul.", exc
            )
            self.blocked = True

    def update(self, data, now, mode, max_gap):
        ref = data["battery_v_ref_v"] = self.reference
        updated = self.channels.copy()
        result = {}
        for key in self.keys:
            prefix = f"battery_{key}_total"
            ah = data.get(prefix + "_ah")
            if ah is None:
                self.windows[key] = VoltageInterval()
                continue
            window = self.windows[key]
            window.sample(now, observed_vbat(data), max_gap)
            old = self.channels.get(key)
            if old is None:
                new = Channel(ah, now, ah * ref, ref, "Istoric inițial la Vref")
            elif ah == old.ah:
                new = old
            elif plausible_delta(old.ah, ah, now - old.at):
                v, method = window.conversion(mode, ref)
                new = Channel(ah, now, old.wh + (ah - old.ah) * v, v, method)
            else:
                # Do not turn a transient zero/reset into a negative index or a replay of history.
                candidate = self.candidate.get(key)
                if (
                    not candidate
                    or ah == candidate[0]
                    or not plausible_delta(candidate[0], ah, now - candidate[1])
                ):
                    if not candidate or ah != candidate[0]:
                        self.candidate[key] = ah, now
                    self.windows[key] = VoltageInterval()
                    continue
                new = replace(old, ah=ah, at=now)
            self.candidate.pop(key, None)
            if old != new:
                window.boundary()
            updated[key] = new
            result.update(
                {
                    prefix + "_kwh": round(new.wh / 1000, 2),
                    f"battery_{key}_conversion": new.method,
                    f"battery_{key}_conversion_v": round(new.used_v, 2),
                }
            )
        if updated != self.channels:
            save_index(self.path, {"version": 1, "channels": {k: asdict(v) for k, v in updated.items()}})
            self.channels = updated
        data.update(result)  # publish only after both accepted indexes have been saved
