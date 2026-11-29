"""Estimate battery kWh from the inverter's Ah counters, not from a BMS.

A *fixed* reference per inverter prevents changes to a voltage setting or a
missing slow poll from re-pricing the entire counter in HA Energy.
"""
import hashlib
import json
import logging
from pathlib import Path


class BatteryEnergy:
    def __init__(self, directory=Path("/data")):
        self.directory = directory
        self.serial = self.reference = None
        self.blocked = False

    @staticmethod
    def validate(values):
        floating, cutoff = values["float_v"], values["cutoff_v"]
        if not 15 <= cutoff < floating <= 40:  # sanity check for this 24 V profile
            raise ValueError("praguri incompatibile cu profilul de 24 V")
        return round((floating + cutoff) / 2, 2)

    def apply(self, data):
        sn = data.get("serial_number")
        if not sn:
            return
        if sn != self.serial:
            self.serial, self.reference, self.blocked = sn, None, False
        if self.blocked:
            return
        if self.reference is None:
            digest = hashlib.sha256(sn.encode()).hexdigest()[:24]
            path = self.directory / f"battery-reference-{digest}.json"
            try:
                try:
                    values = json.loads(path.read_text(encoding="utf-8"))
                    reference = self.validate(values)
                except FileNotFoundError:
                    if (data.get("bat_nominal_volt_v") != 24 or not data.get("bat_float_chg_volt_v")
                            or not data.get("bat_over_dischg_volt_v") or "battery_charge_total_ah" not in data):
                        return  # no guessed 24 V and no transient alternative Vref
                    values = {"float_v": data["bat_float_chg_volt_v"], "cutoff_v": data["bat_over_dischg_volt_v"]}
                    reference = self.validate(values)
                    temporary = path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(values), encoding="utf-8")
                    temporary.replace(path)
                self.reference = reference
                logging.info("Estimare energie baterie: Vref fixă %.2f V (%s).", reference, values)
            except (OSError, KeyError, ValueError, TypeError) as exc:
                logging.error("Estimări kWh suspendate: %s. Verifică datele/backup-ul, apoi repornește add-on-ul.", exc)
                self.blocked = True  # don't invent a new reference after a corrupt/unreadable file
                return
        data["battery_v_ref_v"] = self.reference
        for key in ("battery_charge_total", "battery_discharge_total"):
            if f"{key}_ah" in data:
                data[f"{key}_kwh"] = round(data[f"{key}_ah"] * self.reference / 1000, 2)
