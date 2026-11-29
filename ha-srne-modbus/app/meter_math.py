"""Convert only NEW Ah to Wh. Never multiply a lifetime counter by today's Vbat."""

import json
import math
from collections import deque
from itertools import pairwise


def save_index(path, values):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(values, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def plausible_delta(old, new, seconds):
    # Broad sanity envelope on this model: 200 Ah/h (or 200 tenths of kWh/h).
    return 0 <= new - old <= 2 + 200 * max(0, seconds) / 3600


def observed_vbat(data):
    # A known BMS loss can leave a held value. An unreadable optional E215,
    # however, does not invalidate a fresh P01 measurement or prove its source.
    return None if data.get("bms_link") == "lost" else data.get("battery_voltage")


WINDOW_SECONDS = 300


class VoltageInterval:
    """Trapezoidal Vbat since the last accepted Ah tick, at most five minutes.

    Separate windows for charging, discharging and AC charging. Old idle/night
    voltages must not dominate the next increment of a seldom-used AC charger.
    Never interpolate over loss of telemetry. No flash writes for V samples.
    """

    def __init__(self):
        self.points = deque()

    def boundary(self):
        if self.points:
            last = self.points[-1]
            self.points.clear()
            self.points.append(last)

    def sample(self, at, v, max_gap):
        if not isinstance(v, (int, float)) or not math.isfinite(v) or not 15 <= v <= 40:
            self.points.clear()
            return
        if self.points and not 0 < at - self.points[-1][0] <= max_gap:
            self.points.clear()
        self.points.append((at, v))
        start = at - WINDOW_SECONDS
        while len(self.points) >= 2 and self.points[1][0] <= start:
            self.points.popleft()
        t0, v0 = self.points[0]
        if t0 < start:
            t1, v1 = self.points[1]
            self.points[0] = start, v0 + (v1 - v0) * (start - t0) / (t1 - t0)

    def conversion(self, mode, ref):
        if mode == "interval" and len(self.points) >= 2:
            area = sum((v + w) * 0.5 * (b - a) for (a, v), (b, w) in pairwise(self.points))
            return area / (self.points[-1][0] - self.points[0][0]), "Vbat medie pe interval"
        return ref, "Vref fixă" if mode == "fixed" else "Vref de rezervă (interval incomplet)"
