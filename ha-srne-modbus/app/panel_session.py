"""Transient R/W window shared with opted-in MQTT and tab-authenticated Ingress CSV plans."""

import math
import secrets
import time
from threading import RLock

from settings_csv import preview_csv

EDIT_SECONDS = 300
PREVIEW_SECONDS = 600


class PanelSession:
    def __init__(self):
        self.lock = RLock()
        self.revoke()

    def revoke(self):
        with self.lock:
            self.lease, self.until, self.plan = None, 0, None

    def active_lease(self):
        with self.lock:
            return self.lease if self.until > time.monotonic() else None

    def seconds(self, token):
        with self.lock:
            if (
                self.lease
                and isinstance(token, str)
                and token.isascii()
                and secrets.compare_digest(self.lease, token)
            ):
                return max(0, math.ceil(self.until - time.monotonic()))
            return 0

    def set_mode(self, write, allowed):
        with self.lock:
            if write:
                if not allowed():
                    raise RuntimeError(
                        "R/W blocat: verifică blocarea strictă, profilul și legăturile USB/MQTT."
                    )
                self.lease = secrets.token_urlsafe(32)
                self.until = time.monotonic() + EDIT_SECONDS
                return {"token": self.lease, "message": "R/W activ pentru cel mult 5 minute."}
            self.lease, self.until = None, 0  # an explicit OFF always disarms (including MQTT)
            return {"message": "Panou în modul citire."}

    @staticmethod
    def device(data, generation):
        return (
            generation,
            data.get("serial_number"),
            data.get("model_code"),
            data.get("fw_app_version"),
            data.get("fw_boot_version"),
        )

    def preview(self, text, data, cfg, generation):
        preview, changes = preview_csv(text, data, cfg)
        with self.lock:
            token = secrets.token_urlsafe(24)
            self.plan = (token, time.monotonic() + PREVIEW_SECONDS, self.device(data, generation), changes)
        return {**preview, "preview": token}

    def apply_row(self, bridge, lease, plan_id, number):
        with self.lock:
            if (
                not self.plan
                or self.plan[0] != plan_id
                or self.plan[1] <= time.monotonic()
                or self.plan[2] != self.device(bridge.fresh_sample(), bridge.generation)
            ):
                raise RuntimeError(
                    "Previzualizare expirată, înlocuită sau invertor schimbat. Reîncarcă fișierul."
                )
            changes = self.plan[3]
            if not isinstance(number, str) or number not in changes:
                raise ValueError("Rândul nu este aplicabil sau a fost deja trimis.")
            change = changes[number]
            bridge.submit_panel(change.command, change.payload, lease, expected=change.expected)
            del changes[number]  # only consume after successful queue admission
