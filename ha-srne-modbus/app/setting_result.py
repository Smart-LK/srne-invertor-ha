"""Serial owner's receipt for one setting. An exception, an ACK and a readback are different evidence."""
from dataclasses import dataclass


@dataclass(frozen=True)
class SettingResult:
    status: str
    message: str
    before: int | None = None
    after: int | None = None
    ack: bool | None = None
    exception: int | None = None

    def event(self, setting, request):
        return {
            "source": request.source, "menu": setting.number, "register": f"0x{setting.register:04X}",
            "status": self.status, "unit": setting.unit,
            "requested": setting.physical(request.value), "before": setting.physical(self.before),
            "readback": setting.physical(self.after),
            "requested_raw": request.value, "before_raw": self.before, "readback_raw": self.after,
            "ack": self.ack, "exception": f"0x{self.exception:02X}" if self.exception is not None else None,
        }
