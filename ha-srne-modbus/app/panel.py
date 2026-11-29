"""Front-panel profile for the SMX II 24 V. Sources and limits: PANEL.md.

Menu numbers are LCD identifiers, NOT Modbus addresses. This is a closed
allowlist; no caller supplies an address or a free-form register value.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

MODEL = "HF2450S80H (Easun ISI Max II 3.6kW/24V)"


@dataclass(frozen=True)
class Setting:
    number: str
    command: str
    title: str
    register: int
    options: dict[int, str]

    @property
    def name(self):
        return f"{self.title}_{self.number}"

    def decode_command(self, payload: str) -> int:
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


ON_OFF = {0: "Dezactivat (DIS)", 1: "Activat (ENA)"}
SETTINGS = (
    Setting("01", "output_priority", "Prioritate alimentare consumatori", 0xE204, {
        0: "Prioritate solară (SOL)", 1: "Prioritate rețea (UTI)",
        2: "Solar, apoi baterie, apoi rețea (SBU)"}),
    Setting("02", "output_frequency", "Frecvență ieșire invertor", 0xE209, {
        5000: "50 Hz (50.0)", 6000: "60 Hz (60.0)"}),
    Setting("03", "input_range", "Interval tensiune acceptată la intrarea AC", 0xE20B, {
        0: "Interval larg, electrocasnice (APL)", 1: "Interval îngust, UPS (UPS)"}),
    Setting("06", "chg_source", "Surse pentru încărcarea bateriei", 0xE20F, {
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

    def decode_command(self, payload, cfg):
        try:
            value = Decimal(payload)
        except InvalidOperation:
            raise ValueError("Curent invalid") from None
        limit = cfg[self.ceiling]
        if not (value.is_finite() and 5 <= value <= limit and value % 5 == 0):
            raise ValueError(f"Meniul {self.number}: scriere nepermisă (plafon {limit} A, pas 5 A)")
        return int(value) * 10  # E20A / E205 in 0.1 A


CURRENT_LIMITS = (
    CurrentLimit("07", "total_charge_limit", "Limită curent total de încărcare", 0xE20A,
                 "max_chg_current_a", "write_limit_total_a"),
    CurrentLimit("36", "pv_charge_limit", "Limită curent de încărcare din panouri", 0xE001,
                 "bat_pv_chg_max_a", "write_limit_pv_a"),
    CurrentLimit("28", "ac_charge_limit", "Limită curent de încărcare din rețea", 0xE205,
                 "line_chg_limit_a", "write_limit_ac_a"),
)
LIMIT_BY_COMMAND = {s.command: s for s in CURRENT_LIMITS}
PANEL_COMMANDS = set(BY_COMMAND) | set(LIMIT_BY_COMMAND) | {"clear_faults", "sync_clock"}


# Additional corroborated menu positions, displayed without a write route.
# Thresholds remain visible without changing the live battery/BMS profile.
READOUTS = {
    "04": ("Prag de transfer la rețea", "bat_switch_to_line_v", "V"),
    "08": ("Profil baterie", "bat_type", ""),
    "09": ("Tensiune de încărcare boost", "bat_improve_chg_volt_v", "V"),
    "10": ("Durată încărcare boost", "bat_improve_chg_time_min", "min"),
    "11": ("Tensiune de menținere", "bat_float_chg_volt_v", "V"),
    "12": ("Prag oprire descărcare", "bat_over_dischg_volt_v", "V"),
    "13": ("Întârziere oprire la descărcare", "bat_overdischg_delay_s", "s"),
    "14": ("Prag avertizare subtensiune", "bat_under_volt_v", "V"),
    "15": ("Tensiune minimă de descărcare", "bat_dischg_limit_volt_v", "V"),
    "16": ("Permisiune de egalizare", "equalization_enabled", ""),
    "17": ("Tensiune de egalizare", "bat_const_chg_volt_v", "V"),
    "18": ("Durată de egalizare", "bat_const_chg_time_min", "min"),
    "20": ("Interval între egalizări", "bat_equal_interval_days", "zile"),
    "35": ("Revenire după subtensiune", "bat_over_dischg_back_volt_v", "V"),
    "37": ("Prag revenire la încărcare boost", "bat_improve_chg_back_volt_v", "V"),
    "38": ("Tensiune AC configurată", "output_volt_set_v", "V"),
    "39": ("Ceasul invertorului", "rtc_datetime", ""),
}
GROUPS = {
    "AC și consumatori": ("01", "02", "03", "04", "22", "27", "28", "38"),
    "Panouri și surse de încărcare": ("06", "36"),
    "Baterie": ("07", "08", "09", "10", "11", "12", "13", "14", "15", "16", "17", "18", "20", "35", "37"),
    "Protecții și semnalizare": ("23", "24", "25", "26", "39"),
}


def catalog(cfg):
    rows = {s.number: {"name": s.name, "command": s.command, "options": list(s.options.values())}
            for s in SETTINGS}
    for s in CURRENT_LIMITS:
        rows[s.number] = {"name": f"{s.title}_{s.number}", "command": s.command, "field": s.state_key,
                          "unit": "A", "ceiling": cfg[s.ceiling], "step": 5}
    for nr, (title, field, unit) in READOUTS.items():
        rows[nr] = {"name": f"{title}_{nr}", "field": field, "unit": unit}
    return {group: [{"number": nr, **rows[nr]} for nr in numbers] for group, numbers in GROUPS.items()}


def supported_profile(info: dict) -> bool:
    return bool(info.get("serial_number") and info.get("model_code") == 21
                and info.get("fw_app_version") == 6.64)


# Four current **codes** at 0204..0207 (not the debugging bitmask at 0200).
# Same code space in historical records. Preserve numeric codes, including ones
# not documented for this variant, rather than guessing another model's label.
FAULTS = {
    1: "Baterie: alarmă de subtensiune", 2: "Baterie: supracurent la descărcare (software)",
    3: "Baterie deconectată", 4: "Baterie: descărcare oprită la subtensiune",
    5: "Baterie: supracurent (hardware)", 6: "Supratensiune la încărcarea bateriei",
    7: "Magistrală DC: supratensiune (hardware)", 8: "Magistrală DC: supratensiune (software)",
    9: "Panouri: supratensiune", 10: "Convertor PV: supracurent (software)",
    11: "Convertor PV: supracurent (hardware)", 12: "Lipsă rețea AC",
    13: "Suprasarcină pe bypass", 14: "Suprasarcină la ieșirea invertorului",
    15: "Supracurent la ieșirea AC", 17: "Scurtcircuit la ieșirea invertorului",
    19: "Convertor PV: temperatură excesivă", 20: "Invertor: temperatură excesivă",
    21: "Ventilator blocat sau defect", 22: "Eroare memorie EEPROM",
    23: "Eroare identificare model", 26: "Defect la releul de bypass",
    30: "Capacitate baterie sub 10%", 31: "Capacitate baterie sub 5%",
    32: "Oprire din cauza capacității reduse a bateriei",
    58: "Invertorul raportează pierderea comunicației BMS", 59: "Alarmă minoră raportată de BMS",
    60: "Temperatură scăzută raportată de BMS", 61: "Supratemperatură raportată de BMS",
    62: "Supracurent raportat de BMS", 63: "Subtensiune raportată de BMS",
    64: "Supratensiune raportată de BMS",
}


def decode_clock(regs):
    year_month, day_hour, min_sec = regs
    try:
        return datetime(2002 + (year_month >> 8), year_month & 255,
                        day_hour >> 8, day_hour & 255, min_sec >> 8, min_sec & 255)
    except ValueError:
        return None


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
