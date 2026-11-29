"""Typed setting edits for the documented HF 24 V LCD (not a raw register API).

P05 pack voltages are in tenths of a volt on a 12 V base: on THIS 24 V
profile 1 word = 0.2 V. See PANEL.md for the register map and scope.
"""

import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class LCDParameter:
    number: str
    title: str
    field: str
    register: int
    unit: str = ""
    minimum: int | float = 0
    maximum: int | float = 0
    step: int | float = 1
    ticks: int = 1  # counts per physical unit
    options: dict[int, str] | None = None
    read_only: bool = False  # register decoding is not evidence of an LCD write binding

    @property
    def command(self):
        return "lcd_" + self.number

    @property
    def needs_pack(self):
        return self.register < 0xE200 or self.number in EQUALIZATION_MENUS

    @property
    def pack_voltage(self):
        return self.needs_pack and self.unit == "V"

    def request_max(self, chemistry):
        # v1.96 gives 15.5 V per 12 V base; HF documents up to 31.8 V for LF09.
        return min(self.maximum, 31) if self.pack_voltage and chemistry != 9 else self.maximum

    def profile_error(self, nominal, chemistry, target=None):
        if not self.needs_pack:
            return None
        if nominal != 24 or chemistry not in PACK_TYPES:
            return "Profil de acumulator de 24 V necitit sau nesuportat"
        if self.number in EQUALIZATION_MENUS and chemistry not in (1, 2):
            if self.number != "16" or target not in (None, 0):
                return "Egalizare permisă numai pentru SLd / FLd"
        if target is not None and not self.options and target > self.request_max(chemistry) * self.ticks:
            return "Valoare peste limita profilului de acumulator citit"
        return None

    def observed_word(self, value):
        """Recover a numeric FC03 word for compare-and-set (not a new target)."""
        if not isinstance(value, (float, int)) or isinstance(value, bool):
            raise ValueError("Valoare necitită")
        raw = Decimal(str(value)) * self.ticks
        if not raw.is_finite() or not 0 <= raw < 65536 or int(raw) != raw or not self.readable(int(raw)):
            raise ValueError("Valoare citită nevalidă")
        return int(raw)

    def decode(self, payload):
        if self.options:
            for raw, label in self.options.items():
                if payload == label:
                    return raw
        elif isinstance(payload, str) and re.fullmatch(r"\d{1,3}(?:[.,]\d{1,12})?", payload, re.ASCII):
            value = Decimal(payload.replace(",", "."))
            low, high, step = (Decimal(str(n)) for n in (self.minimum, self.maximum, self.step))
            raw = value * self.ticks
            if low <= value <= high and (value - low) % step == 0 and raw == int(raw):
                return int(raw)  # never round a requested threshold
        raise ValueError(f"Meniul {self.number}: valoare sau pas nepermis.")

    def physical(self, raw):
        if not self.readable(raw):
            return None
        return self.options[raw] if self.options else raw / self.ticks

    def display(self, raw):
        if self.options:
            return self.options.get(raw, f"Cod {raw}")
        if self.number == "33":
            return f"Cod {raw:02d}"
        return f"{raw / self.ticks:g} {self.unit}".replace(".", ",").strip()

    def readable(self, raw):
        if raw is None or raw in (0x7FFF, 0xFFFF):
            return False
        if self.options:
            return raw in self.options
        # Firmware variants can have an existing value outside the UI range.
        # A missing/unimplemented voltage word is not a valid zero-volt threshold.
        if self.unit == "V":
            low, high = (18, 33) if self.pack_voltage else (200, 250)
            return low <= raw / self.ticks <= high
        if self.number in ("10", "19"):
            return 5 <= raw <= 900
        return 0 <= raw <= {"": 30, "s": 120, "min": 900, "zile": 255}[self.unit]


PACK_TYPES = {0: "Personalizat (USE)", 1: "Plumb etanș (SLd)", 2: "Plumb deschis (FLd)", 3: "Gel (GEL)",
              7: "LiFePO4 ×7 (LF07)", 8: "LiFePO4 ×8 (LF08)", 9: "LiFePO4 ×9 (LF09)", 10: "Litiu ternar 7S (NCA)"}
ON_OFF = {0: "Dezactivat (DIS)", 1: "Activat (ENA)"}
# Field transcriptions are display-only. A list on a segmented LCD is NOT a
# Modbus enum; in particular 0x7FFF does not select either SLA or 485.
LCD_FIELD_LEGENDS = {
    "32": "SLA / 485. Lista nu indică modul activ.",
    "33": ("WoW / Pyl / Sho / PoL / PAC / rdA / Ao6 / olT / Hwd / d19. "
           "Transcriere aproximativă; poziția în listă nu este codul Modbus."),
}
# Generic wire words, used only if E215 actually supplies a valid value.
BUS_OPTIONS = {0: "Dezactivat (DIS)", 1: "RS485 (485)", 2: "CAN (CAN)"}

# Request envelopes, NOT charging recommendations. The inverter may reject a
# value within them. Never change the chemistry or BMS mode to force an edit.
LCD_PARAMETERS = (
    LCDParameter("04", "Prag de transfer la rețea", "bat_switch_to_line_v", 0xE01B, "V", 18, 31, 0.2, 5),
    LCDParameter("05", "Prag de revenire la invertor", "bat_switch_to_inverter_v", 0xE022, "V", 18, 31, 0.2, 5),
    LCDParameter("08", "Profil acumulator", "bat_type", 0xE004, options=PACK_TYPES),
    LCDParameter("09", "Tensiune de încărcare boost", "bat_improve_chg_volt_v", 0xE008, "V", 18, 31.8, 0.2, 5),
    LCDParameter("10", "Durată de încărcare boost", "bat_improve_chg_time_min", 0xE012, "min", 5, 900, 5),
    LCDParameter("11", "Tensiune de menținere", "bat_float_chg_volt_v", 0xE009, "V", 18, 31.8, 0.2, 5),
    LCDParameter("12", "Prag de oprire la descărcare", "bat_over_dischg_volt_v", 0xE00D, "V", 18, 31, 0.2, 5),
    LCDParameter("13", "Întârziere la oprirea descărcării", "bat_overdischg_delay_s", 0xE010, "s", 5, 55, 5),
    LCDParameter("14", "Prag de avertizare la subtensiune", "bat_under_volt_v", 0xE00C, "V", 18, 31, 0.2, 5),
    LCDParameter("15", "Tensiune minimă la descărcare", "bat_dischg_limit_volt_v", 0xE00E, "V", 18, 31, 0.2, 5),
    LCDParameter("16", "Permisiune de egalizare", "equalization_enabled", 0xE206, options=ON_OFF),
    LCDParameter("17", "Tensiune de egalizare", "bat_const_chg_volt_v", 0xE007, "V", 24, 29.6, 0.2, 5),
    LCDParameter("18", "Durată de egalizare", "bat_const_chg_time_min", 0xE011, "min", 5, 900, 5),
    LCDParameter("19", "Timp maxim de egalizare", "bat_equal_timeout_min", 0xE023, "min", 5, 900, 5),
    LCDParameter("20", "Interval între egalizări", "bat_equal_interval_days", 0xE013, "zile", 0, 30),
    LCDParameter("32", "Interfață BMS", "lcd_bms_bus", 0xE215, options=BUS_OPTIONS, read_only=True),
    LCDParameter("33", "Protocol BMS", "bms_protocol", 0xE21B, "", 0, 30),
    LCDParameter("35", "Revenire după subtensiune", "bat_over_dischg_back_volt_v", 0xE00B, "V", 18, 31, 0.2, 5),
    LCDParameter("37", "Prag de revenire la încărcarea boost", "bat_improve_chg_back_volt_v", 0xE00A, "V", 18, 31.8, 0.2, 5),
    LCDParameter("38", "Tensiune de ieșire AC", "output_volt_set_v", 0xE208, "V", 220, 240, 10, 10),
)
LCD_BY_COMMAND = {s.command: s for s in LCD_PARAMETERS if not s.read_only}
LCD_BY_NUMBER = {s.number: s for s in LCD_PARAMETERS}
EQUALIZATION_MENUS = {"16", "17", "18", "19", "20"}

# Ordinary numeric settings suitable for guarded CSV restore or MQTT opt-in.
# Chemistry, communication, equalization and discharge protections stay manual.
REMOTE_NUMERIC_MENUS = frozenset({"04", "05", "09", "10", "11", "37", "38"})
