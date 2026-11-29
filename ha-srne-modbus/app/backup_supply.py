"""Observed backup at AC-IN of the 230 V HF profile; not a transfer test."""

import math
import time
from datetime import datetime, timedelta

from panel import BY_COMMAND, supported_profile


def input_status(data):
    """Return (missing, reason); None is deliberately distinct from loss and return."""
    v, hz = data.get("grid_voltage"), data.get("grid_frequency")
    if not all(isinstance(n, (float, int)) and math.isfinite(n) for n in (v, hz)) or not (
        0 <= v <= 400 and 0 <= hz <= 100
    ):
        return None, "AC-in necitit sau măsurători nevalide"
    if v < 10:
        return True, "Lipsă tensiune la AC-in"
    if 12 in (data.get("fault_codes_raw") or []):
        return True, "Invertorul semnalează lipsă rețea (alarmă activă 12)"
    # HF family monitoring windows, not the inverter's protection/trip settings.
    if not (47 <= hz <= 55 or 57 <= hz <= 65):
        return True, "Frecvență AC-in în afara ferestrei monitorizate"
    if not 90 <= v <= 280:
        return True, "Tensiune AC-in în afara ferestrei monitorizate"
    if v < 170:
        ranges = BY_COMMAND["input_range"].options
        mode = data.get("panel", {}).get("03")
        if mode == ranges[1]:
            return True, "Tensiune AC-in prea mică pentru modul UPS"
        if mode != ranges[0]:
            return None, "Tensiune AC-in prezentă; intervalul APL/UPS nu este citit"
    return False, "Rezervă AC-in disponibilă (tensiune și frecvență în interval)"


class BackupSupply:
    """Debounce both edges. Never count an unobserved interval as downtime."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.serial = self.last = self.stable = self.pending = None
        self.start = self.since = self.last_absent = None

    def apply(self, data, max_gap, *, sampled_at=None, now=None, wall=None):
        now = time.monotonic() if now is None else now
        at = now if sampled_at is None else sampled_at
        sn = data.get("serial_number")
        if self.serial != sn or (self.last is not None and not 0 < at - self.last <= max_gap):
            self.reset()
        if not 0 <= now - at <= max_gap:
            missing, reason = None, "Citirea AC-in nu mai este recentă"
        elif not supported_profile(data):
            missing, reason = None, "Profil AC-in neconfirmat"
        else:
            missing, reason = input_status(data)
        data.pop("backup_outage_since", None)
        if missing is None:
            self.reset()
            data.update(backup_missing=None, backup_status=reason, backup_outage_s=None)
            return
        self.serial, self.last = sn, at
        if missing:
            self.last_absent = at
        if missing == self.stable:
            self.pending = None
        elif self.pending is not None and self.pending[0] == missing:
            _, first, timestamp = self.pending
            self.stable, self.pending = missing, None
            self.start, self.since = (first, timestamp) if missing else (None, None)
        else:
            when = (wall or datetime.now().astimezone()) - timedelta(seconds=now - at)
            self.pending = missing, at, when.isoformat(timespec="seconds")
        status = reason if self.pending is None else f"În curs de confirmare: {reason} · aștept a doua citire"
        duration = 0 if self.stable is False else None
        if self.stable is True:
            duration = int(self.last_absent - self.start)  # stop counting on a possible return
            data["backup_outage_since"] = self.since
        data.update(backup_missing=self.stable, backup_status=status, backup_outage_s=duration)
