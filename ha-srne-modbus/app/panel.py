"""Front-panel profile for the SMX II 24 V. Sources and limits: PANEL.md.

Menu numbers are LCD identifiers, NOT Modbus addresses. This is a closed
allowlist; no caller supplies an address or a free-form register value.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from lcd_parameters import LCD_BY_COMMAND, LCD_FIELD_LEGENDS, LCD_PARAMETERS, ON_OFF

MODEL = "HF2450S80H (Easun ISI Max II 3.6kW/24V)"


def lcd_name(number, title):
    return f"{number}_{title}"


@dataclass(frozen=True)
class Setting:
    number: str
    command: str
    title: str
    register: int
    options: dict[int, str]

    @property
    def name(self):
        return lcd_name(self.number, self.title)

    unit = ""

    def physical(self, raw):
        return self.options.get(raw)

    display = physical

    def decode_command(self, payload: str) -> int:
        # Keep the pre-3.5.0 MQTT payload accepted; LCD token and wire word are unchanged.
        if self.command == "output_priority" and payload == "Solar, apoi baterie, apoi rețea (SBU)":
            return 2
        for raw, label in self.options.items():
            if payload == label:
                return raw
        # The two v3.0.1 number entities/automations send 0, 1.0, etc.
        if self.command in ("output_priority", "chg_source"):
            try:
                value = Decimal(payload)
                if value.is_finite() and value in self.options:
                    return int(value)
            except InvalidOperation:
                pass
        raise ValueError(f"Opțiune necunoscută pentru meniul {self.number}")


SETTINGS = (
    Setting("01", "output_priority", "Prioritate alimentare consumatori", 0xE204, {
        0: "Prioritate solară (SOL)", 1: "Prioritate rețea (UTI)",
        2: "Solar, apoi acumulator, apoi rețea (SBU)"}),
    Setting("02", "output_frequency", "Frecvență de ieșire", 0xE209, {
        5000: "50 Hz (50.0)", 6000: "60 Hz (60.0)"}),
    Setting("03", "input_range", "Interval de tensiune la intrarea AC", 0xE20B, {
        0: "Interval larg, electrocasnice (APL)", 1: "Interval îngust, UPS (UPS)"}),
    Setting("06", "chg_source", "Surse de încărcare a acumulatorului", 0xE20F, {
        0: "Prioritate panouri (CSO)", 1: "Prioritate rețea (CUB)",
        2: "Panouri și rețea (SNU)", 3: "Numai panouri (OSO)"}),
    Setting("22", "power_saving", "Economie de energie la sarcină mică", 0xE20C, ON_OFF),
    Setting("23", "restart_overload", "Repornire după suprasarcină", 0xE20D, ON_OFF),
    Setting("24", "restart_overtemp", "Repornire după supratemperatură", 0xE20E, ON_OFF),
    Setting("25", "buzzer", "Alarmă sonoră", 0xE210, ON_OFF),
    Setting("26", "source_alarm", "Semnal sonor la pierderea sursei", 0xE211, ON_OFF),
    Setting("27", "overload_bypass", "Transfer pe rețea la suprasarcină", 0xE212, ON_OFF),
)
BY_COMMAND = {s.command: s for s in SETTINGS}


@dataclass(frozen=True)
class CurrentLimit:
    number: str
    command: str
    title: str
    register: int
    state_key: str
    ceiling: str

    @property
    def name(self):
        return lcd_name(self.number, self.title)

    unit = "A"

    def physical(self, raw):
        return raw / 10 if raw is not None and 0 <= raw <= 2000 else None

    def display(self, raw):
        return f"{raw / 10:g} A"

    def decode_command(self, payload, cfg, *, manual=False):
        try:
            value = Decimal(payload.replace(",", "."))
        except InvalidOperation:
            raise ValueError("Curent invalid") from None
        limit = cfg[self.ceiling]
        if manual and not limit:
            limit = 80  # local LCD confirmation only; zero still blocks MQTT and CSV
        minimum, step = (0, 1) if manual else (5, 5)
        if not (value.is_finite() and minimum <= value <= limit
                and value == value.to_integral_value() and int(value) % step == 0):
            raise ValueError(f"Meniul {self.number}: scriere nepermisă (plafon {limit} A, pas {step} A)")
        return int(value) * 10  # E20A / E205 / E001 in 0.1 A


CURRENT_LIMITS = (
    CurrentLimit("07", "total_charge_limit", "Limită de curent total de încărcare", 0xE20A,
                 "max_chg_current_a", "write_limit_total_a"),
    CurrentLimit("36", "pv_charge_limit", "Limită de curent de încărcare din panouri", 0xE001,
                 "bat_pv_chg_max_a", "write_limit_pv_a"),
    CurrentLimit("28", "ac_charge_limit", "Limită de curent de încărcare din rețea", 0xE205,
                 "line_chg_limit_a", "write_limit_ac_a"),
)
LIMIT_BY_COMMAND = {s.command: s for s in CURRENT_LIMITS}
SETTINGS_BY_COMMAND = BY_COMMAND | LIMIT_BY_COMMAND | LCD_BY_COMMAND
PANEL_COMMANDS = set(SETTINGS_BY_COMMAND) | {"clear_faults", "sync_clock"}

RTC_TITLE = "Ceasul invertorului"
GROUPS = {
    "AC și consumatori": ("01", "02", "03", "04", "05", "22", "27", "28", "38"),
    "Panouri și surse de încărcare": ("06", "36"),
    "Acumulator": ("07", "08", "09", "10", "11", "12", "13", "14", "15", "16", "17", "18", "19", "20", "32", "33", "35", "37"),
    "Protecții și semnalizare": ("23", "24", "25", "26", "39"),
}


def catalog(cfg, data=None):
    data = data or {}
    nominal, chemistry = data.get("bat_nominal_volt_v"), data.get("bat_type_code")
    rows = {s.number: {"name": s.name, "command": s.command, "options": list(s.options.values())}
            for s in SETTINGS}
    for s in CURRENT_LIMITS:
        rows[s.number] = {"name": s.name, "command": s.command, "field": s.state_key,
                          "unit": "A", "min": 0, "max": cfg[s.ceiling] or 80, "step": 1}
    for s in LCD_PARAMETERS:
        row = {"name": lcd_name(s.number, s.title), "field": s.field, "unit": s.unit}
        if s.number in LCD_FIELD_LEGENDS:
            row["lcd_legend"] = LCD_FIELD_LEGENDS[s.number]
        if s.read_only:
            rows[s.number] = row  # no selector of family codes for an unqualified LCD binding
            continue
        row["command"] = s.command
        if reason := s.profile_error(nominal, chemistry):
            row["blocked"] = reason
        if s.options:
            row["options"] = list(s.options.values())
            row["disabled_options"] = [label for raw, label in s.options.items()
                                       if s.profile_error(nominal, chemistry, raw)]
        else:
            row.update(min=s.minimum, max=s.request_max(chemistry), step=s.step)
        rows[s.number] = row
    rows["39"] = {"name": lcd_name("39", RTC_TITLE), "field": "rtc_datetime"}
    return {group: [{"number": nr, **rows[nr]} for nr in numbers] for group, numbers in GROUPS.items()}


def supported_profile(info: dict) -> bool:
    return bool(info.get("serial_number") and info.get("model_code") == 21
                and info.get("fw_app_version") == 6.64)


# Four current **codes** at 0204..0207 (not the debugging bitmask at 0200).
# Same code space in historical records. Preserve numeric codes, including ones
# not documented for this variant, rather than guessing another model's label.
FAULTS = {
    1: "Acumulator: alarmă de subtensiune", 2: "Acumulator: supracurent la descărcare (software)",
    3: "Acumulator deconectat", 4: "Acumulator: descărcare oprită la subtensiune",
    5: "Acumulator: supracurent (hardware)", 6: "Supratensiune la încărcarea acumulatorului",
    7: "Magistrală DC: supratensiune (hardware)", 8: "Magistrală DC: supratensiune (software)",
    9: "Panouri: supratensiune", 10: "Convertor PV: supracurent (software)",
    11: "Convertor PV: supracurent (hardware)", 12: "Lipsă rețea AC",
    13: "Suprasarcină pe bypass", 14: "Suprasarcină la ieșirea invertorului",
    15: "Supracurent la ieșirea AC", 17: "Scurtcircuit la ieșirea invertorului",
    19: "Convertor PV: temperatură excesivă", 20: "Invertor: temperatură excesivă",
    21: "Ventilator blocat sau defect", 22: "Eroare memorie EEPROM",
    23: "Eroare identificare model", 26: "Defect la releul de bypass",
    30: "SOC acumulator sub 10 %", 31: "SOC acumulator sub 5 %",
    32: "Oprire la SOC scăzut",
    58: "Invertorul raportează pierderea comunicației BMS", 59: "Alarmă minoră raportată de BMS",
    60: "Temperatură scăzută raportată de BMS", 61: "Supratemperatură raportată de BMS",
    62: "Supracurent raportat de BMS", 63: "Subtensiune raportată de BMS",
    64: "Supratensiune raportată de BMS",
}


# iPower NT on APP 6.64: each byte is binary, e.g. 0x180B is Nov 2024.
RTC_YEAR_BASE = 2000


def decode_clock(regs):
    if not regs or len(regs) != 3 or any(type(v) is not int or not 0 <= v <= 0xFFFF for v in regs):
        return None
    ym, dh, ms = regs
    if ym >> 8 > 99:
        return None
    try:
        return datetime(RTC_YEAR_BASE + (ym >> 8), ym & 255, dh >> 8, dh & 255, ms >> 8, ms & 255)
    except ValueError:
        return None


def encode_clock(dt):
    year = dt.year - RTC_YEAR_BASE
    if not 0 <= year <= 99:
        raise ValueError("Anul nu poate fi reprezentat în RTC (2000–2099).")
    return [year << 8 | dt.month, dt.day << 8 | dt.hour, dt.minute << 8 | dt.second]


def fault_text(code: int) -> str:
    return f"{code:02d}: {FAULTS.get(code, 'Cod nedocumentat pentru acest profil')}"


def complete_faults(regs):
    return regs is not None and len(regs) == 4 and not any(v in (0x7FFF, 0xFFFF) for v in regs)


def active_faults(regs: list[int]) -> dict:
    codes = [code for code in dict.fromkeys(regs) if code not in (0, 0x7FFF, 0xFFFF)]
    complete = complete_faults(regs)
    parts = list(map(fault_text, codes))
    lcd = [f"LCD {text}" for text in parts]
    if not complete:
        parts.append("Listă de erori active incompletă")
    return {"fault_codes_raw": regs, "fault_active": True if codes else False if complete else None,
            "active_faults_lcd": lcd, "active_faults_text": "; ".join(parts) or "Nicio eroare activă"}
