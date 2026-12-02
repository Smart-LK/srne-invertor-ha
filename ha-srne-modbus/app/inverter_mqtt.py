#!/usr/bin/env python3
"""SRNE USB-B RTU → MQTT / Home Assistant. Profile: HF2430S80-H, APP 6.64.

See smx_ii_24v.json for supported read blocks and PANEL.md for LCD settings,
fault-code sources, write restrictions and derived measurements.
"""

import json
import logging
import signal
import struct
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from queue import Empty, Full, Queue
from threading import Event, Lock, Timer

# On Linux, tcflush (pyserial.reset_input_buffer) can raise termios.error,
# not OSError, when a USB cable is pulled between two reads.
try:
    from termios import error as TTYError
except ImportError:
    TTYError = OSError

import paho.mqtt.client as mqtt
import serial

from backup_supply import BackupSupply
from battery_source import LABELS, provenance, read_bms_menu, read_bms_state
from energy import BatteryEnergy
from fault_history import FaultHistory
from grid_history import WEEK_DAYS, valid_offset
from grid_meter import GridImportMeter, counter32
from lcd_parameters import LCD_BY_COMMAND, LCD_BY_NUMBER, LCDParameter, PACK_TYPES, REMOTE_NUMERIC_MENUS
from panel import (BLOCKS, BY_COMMAND, CURRENT_LIMITS, LIMIT_BY_COMMAND, MODEL, ON_OFF, PANEL_COMMANDS, SETTINGS,
                   SETTINGS_BY_COMMAND, active_faults, catalog, complete_faults, supported_profile)
from panel_session import EDIT_SECONDS, PanelSession
from panel_web import start_ingress
from protocol_revision import CLEAR_MAPS, MODERN_MAPS, clear_blocked, read_revision, version_text
from register_diagnostics import DiagnosticSurvey, dc_observations
from rtc import BASE_REQUIRED, YEAR_BASES, decode_clock, encode_clock, known_base
from setting_result import SettingResult

# --- Config -------------------------------------------------------------------

# Old service topics remain available, but opting in to edit the panel does
# NOT implicitly enable loss of power, equalization or erasing energy totals.
BUTTON_WRITES = {"clear_stats": (0xDF02, 0xBB),
                 "power_on": (0xDF00, 1), "power_off": (0xDF00, 0), "equalize": (0xDF0D, 1)}
SERVICE_COMMANDS = {"clear_stats", "power_on", "power_off", "power_onoff", "equalize"}

# MQTT payloads select a typed command, never a Modbus address or function.
# Service/erase require an explicit entry; service also needs its old opt-in.
DEFAULT_MQTT_TARGETS = sorted(s.number for s in (*SETTINGS, *CURRENT_LIMITS)) + ["39"]
MQTT_TARGET = {key: s.number for key, s in SETTINGS_BY_COMMAND.items()
               if not isinstance(s, LCDParameter) or s.number in REMOTE_NUMERIC_MENUS}
MQTT_TARGET.update({key: key for key in SERVICE_COMMANDS | {"clear_faults"}}, sync_clock="39")

DEFAULTS = {
    "serial_port":         None,
    "baud_rate":           9600,
    "read_only":           True,  # MQTT commands disabled by default; admin web unlock is local
    "write_lock":          False,  # optional absolute FC03-only policy, including Ingress
    "energy_voltage_mode": "interval",
    "ac_import_rebuild_from_history": False,
    "ac_import_offset_kwh": 0.0,
    "ac_charger_efficiency_pct": 100.0,
    "rtc_year_mode":       "unconfirmed",
    "fault_history_clear_map": "disabled",
    "read_extended_diagnostics": False,
    "allow_service_commands": False,
    "mqtt_write_allowlist": DEFAULT_MQTT_TARGETS,
    "write_limit_total_a": 0,
    "write_limit_ac_a":    0,
    "write_limit_pv_a":    0,
    "modbus_address":      1,
    "poll_interval":       30,
    "slow_poll_interval":  3600,
    "mqtt_host":           "core-mosquitto",
    "mqtt_port":           1883,
    "mqtt_user":           "",
    "mqtt_password":       "",
    "mqtt_topic_prefix":   "srne",
    "ha_discovery_prefix": "homeassistant",
    "log_level":           "INFO",
}

def load_config(options_path="/data/options.json") -> dict:
    with open(options_path, encoding="utf-8") as f:
        cfg = DEFAULTS | json.load(f)
    if not cfg["serial_port"]:
        raise ValueError("Alege serial_port pentru USB-B al invertorului în Configurare.")
    if not isinstance(cfg["read_only"], bool):
        raise ValueError("read_only trebuie să fie true sau false")
    if not isinstance(cfg["write_lock"], bool) or cfg["energy_voltage_mode"] not in ("interval", "fixed"):
        raise ValueError("write_lock sau energy_voltage_mode invalid")
    if type(cfg["ac_import_rebuild_from_history"]) is not bool:
        raise ValueError("ac_import_rebuild_from_history trebuie să fie true sau false")
    if not valid_offset(cfg["ac_import_offset_kwh"]):
        raise ValueError("ac_import_offset_kwh: număr între 0 și 1 000 000 000 kWh")
    pct = cfg["ac_charger_efficiency_pct"]
    if type(pct) not in (int, float) or not 1 <= pct <= 100:
        raise ValueError("ac_charger_efficiency_pct: procent între 1 și 100 (de exemplu 90 pentru 90%)")
    if not isinstance(cfg["allow_service_commands"], bool):
        raise ValueError("allow_service_commands trebuie să fie true sau false")
    if not isinstance(cfg["rtc_year_mode"], str) or cfg["rtc_year_mode"] not in YEAR_BASES:
        raise ValueError("rtc_year_mode: alege unconfirmed, base_2002 sau base_2000.")
    if cfg["fault_history_clear_map"] not in ("disabled", *CLEAR_MAPS.values()):
        raise ValueError("fault_history_clear_map: alege disabled, v1_7, v1_96 sau v2_04.")
    if not isinstance(cfg["read_extended_diagnostics"], bool):
        raise ValueError("read_extended_diagnostics trebuie să fie true sau false")
    menus = cfg["mqtt_write_allowlist"]
    if (not isinstance(menus, list) or any(not isinstance(n, str) or n not in MQTT_TARGET.values() for n in menus)
            or len(menus) != len(set(menus))):
        raise ValueError("mqtt_write_allowlist: selectează numai meniuri sau acțiuni documentate, fără duplicate.")
    for key in ("write_limit_total_a", "write_limit_ac_a", "write_limit_pv_a"):
        if type(cfg[key]) is not int or not 0 <= cfg[key] <= 80:
            raise ValueError(f"{key}: plafon invalid (0–80 A)")
    return cfg


# --- CRC16 --------------------------------------------------------------------

def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc

def _fc03(addr, reg, cnt):
    pdu = struct.pack(">BBHH", addr, 3, reg, cnt)
    return pdu + struct.pack("<H", _crc16(pdu))

def _fc06(addr, reg, val):
    pdu = struct.pack(">BBHH", addr, 6, reg, val & 0xFFFF)
    return pdu + struct.pack("<H", _crc16(pdu))

def _fc16(addr, reg, values):
    n = len(values)
    pdu = struct.pack(">BBHHB", addr, 0x10, reg, n, n*2)
    for v in values: pdu += struct.pack(">H", v & 0xFFFF)
    return pdu + struct.pack("<H", _crc16(pdu))

def _s16(v): return v if v < 0x8000 else v - 0x10000
def _dec_str(regs): return ''.join(chr(r&0xFF) if 32<=r&0xFF<127 else '' for r in regs).strip()
def _is_unset(v): return v in (0x7FFF, 0xFFFF)


# SRNE v1.96 §3.4 uses device-specific meanings for 04..0B.
MODBUS_ERRORS = {1: "funcție nesuportată", 2: "registru sau bloc nesuportat", 3: "valoare nepermisă",
                 4: "operație neacceptată", 5: "parolă incorectă", 6: "cadru sau CRC nevalid",
                 7: "parametru doar pentru citire", 8: "parametrul nu se modifică în timpul funcționării",
                 9: "protecție cu parolă", 10: "număr prea mare de registre", 11: "permisiune refuzată"}


def exception_text(code):
    return f"excepție Modbus 0x{code:02X}: {MODBUS_ERRORS.get(code, 'cod necunoscut')}"

# --- Receive with slave address filter ----------------------------------------

def _recv_slave_frame(ser, slave_addr: int, expected_regs: int, timeout=3.0):
    """Citeste frame Modbus valid de la slave_addr. Ignora alti slavi de pe bus."""
    buf = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        buf.extend(ser.read(256))
        while len(buf) >= 3:
            if buf[0] != slave_addr:
                del buf[0]
                continue
            if buf[1] == 3 and buf[2] == expected_regs * 2:
                length = 5 + buf[2]
            elif buf[1] == 0x83:
                length = 5
            else:
                del buf[0]
                continue
            if len(buf) < length:
                break  # retain a partial frame for the next read
            frame = bytes(buf[:length])
            if int.from_bytes(frame[-2:], "little") == _crc16(frame[:-2]):
                return frame, frame[1] == 0x83
            del buf[0]
    return None, False

# --- Modbus RTU ---------------------------------------------------------------

class ModbusRTU:
    def __init__(self, port, baudrate=9600, device_addr=1, *, read_only=True, write_guard=None):
        self.port = port
        self.device_addr = device_addr
        self.read_only = read_only
        self.write_guard = write_guard
        self.last_write_error = ""
        self.last_write_exception = None
        self.last_write_sent = False
        self.last_read_exception = None
        self._baudrate = baudrate
        self._ser = None
        # Nu intercalăm o comandă MQTT cu o tranzacție de polling pe același port.
        self._lock = Lock()

    def connect(self):
        with self._lock:
            self._ser = serial.Serial(self.port, self._baudrate, bytesize=8,
                parity=serial.PARITY_NONE, stopbits=1, timeout=0.1, write_timeout=1,
                exclusive=True)
        logging.info("Serial OK: %s @ %s 8N1, slave=%s", self.port, self._baudrate, self.device_addr)

    def disconnect(self):
        with self._lock:
            if self._ser is not None:
                self._ser.close()
                self._ser = None

    def _write_allowed(self):
        return not self.read_only and (self.write_guard is None or self.write_guard())

    def _send(self, frame):
        if self._ser is None:
            raise serial.PortNotOpenError()
        time.sleep(0.06)
        self._ser.reset_input_buffer()
        # Check again at transmission, after the inter-frame wait. The serial
        # owner installs a guard for ONE request, never a permanent web unlock.
        if frame[1] != 3 and not self._write_allowed():
            return False
        self._ser.write(frame)
        return True

    def read_registers(self, reg: int, cnt: int) -> list | None:
        if not 1 <= cnt <= 32:
            raise ValueError("FC03: sunt permise blocuri de 1–32 registre")
        self.last_read_exception = None
        with self._lock:
            self._send(_fc03(self.device_addr, reg, cnt))
            frame, is_exc = _recv_slave_frame(self._ser, self.device_addr, cnt)
        if frame is None:
            logging.warning(f"Timeout FC03 0x{reg:04X}x{cnt}"); return None
        if is_exc:
            self.last_read_exception = frame[2]
            logging.warning("Exception FC03 0x%04X: %s", reg, exception_text(frame[2])); return None
        return [struct.unpack(">H", frame[3+i*2:5+i*2])[0] for i in range(cnt)]

    def _write(self, frame: bytes, expected_ack: bytes) -> bool:
        self.last_write_error = ""
        self.last_write_exception = None
        self.last_write_sent = False
        if not self._write_allowed():
            self.last_write_error = "scriere blocată în modul doar citire"
            return False
        # A write can take longer than one pyserial read timeout. Collect a
        # fragmented ACK, but never resend a write (especially clear/power).
        with self._lock:
            if self._send(frame) is False:
                self.last_write_error = "R/W revocat înainte de transmitere"
                return False
            self.last_write_sent = True
            deadline = time.monotonic() + 2
            ack = bytearray()
            while len(ack) < 8 and time.monotonic() < deadline:
                ack.extend(self._ser.read(8 - len(ack)))
                if (len(ack) >= 5 and ack[:2] == bytes((frame[0], frame[1] | 0x80))
                        and int.from_bytes(ack[3:5], "little") == _crc16(ack[:3])):
                    self.last_write_exception = ack[2]  # only a CRC-checked exception from this unit/function
                    self.last_write_error = exception_text(ack[2])
                    break
        if ack != expected_ack:
            self.last_write_error = self.last_write_error or "fără confirmare Modbus validă"
        logging.info("FC%02X 0x%04X: %s", frame[1], int.from_bytes(frame[2:4], "big"),
                     self.last_write_error or "ACK")
        return not self.last_write_error

    def write_register(self, reg: int, val: int) -> bool:
        frame = _fc06(self.device_addr, reg, val)
        return self._write(frame, frame)

    def write_registers(self, reg: int, values: list) -> bool:
        frame = _fc16(self.device_addr, reg, values)
        ack = frame[:6]
        return self._write(frame, ack + struct.pack("<H", _crc16(ack)))

    def read_rtc(self, base) -> datetime | None:
        stamp = decode_clock(self.read_registers(0x020C, 3), base)
        return stamp.when if stamp else None

    def sync_rtc(self, permitted, base=None) -> str:
        if not known_base(base):
            return BASE_REQUIRED
        inv = self.read_rtc(base)
        now = datetime.now()
        if inv is None:
            return "Ceas necitit; nu am scris nimic."
        if abs((now - inv).total_seconds()) <= 60:
            return "Ceasul diferă cu cel mult un minut; nu a fost necesară o scriere."
        if not permitted():
            return "Comandă expirată; ceasul nu a fost scris."
        if not self._write_rtc(now, base):
            return f"Ceas neconfirmat: {self.last_write_error}"
        observed = self.read_rtc(base)
        if observed and abs((datetime.now() - observed).total_seconds()) <= 60:
            return f"Ceas verificat prin recitire: {observed.isoformat(sep=' ')}"
        return "ACK primit, dar ora nu a fost confirmată prin recitire."

    def _write_rtc(self, dt: datetime, base) -> bool:
        try:
            words = encode_clock(dt, base)
        except ValueError as exc:
            self.last_write_error = str(exc)
            return False
        return self.write_registers(0x020C, words)


# --- Enums --------------------------------------------------------------------

CHARGE_STATE = {0:"Off", 1:"Quick charge", 2:"Const voltage",
                4:"Float", 6:"Li activate", 8:"Full"}

MACHINE_STATE_V196 = {  # la 0x0210, confirmat pe HF2430S80-H
    0:"Power-on delay", 1:"Standby", 2:"Initialization", 3:"Soft start", 4:"AC power",
    5:"Inverter operation", 6:"Inv->AC", 7:"AC->Inv",
    8:"Bat activate", 9:"Manual shutdown", 10:"Fault",
}

BATTERY_TYPE = {**PACK_TYPES, 4: "LiFePO4 ×14", 5: "LiFePO4 ×15", 6: "LiFePO4 ×16",
                11: "Litiu ternar 8S", 12: "Litiu ternar 13S", 13: "Litiu ternar 14S"}

OUTPUT_PRIORITY = {0:"Solar", 1:"Line", 2:"SBU"}
CHG_SOURCE = {0:"PV priority", 1:"AC priority", 2:"Hybrid", 3:"PV only"}

# --- Parse functions ----------------------------------------------------------

def unsigned_word(regs, idx):
    return regs[idx] if idx < len(regs) and not _is_unset(regs[idx]) else None


def ac_load_source(data, sampled_at, max_age):
    # Actual AC path on this single-phase profile, NOT LCD priority or a power balance.
    if not supported_profile(data) or sampled_at is None or not 0 <= time.monotonic() - sampled_at < max_age:
        return None
    return {4: "Rețea (bypass)", 5: "Invertor (PV/acumulator)",
            6: "Transfer spre rețea", 7: "Transfer spre invertor"}.get(data.get("machine_state_code"))


def scaled_word(regs, idx, divisor):
    word = unsigned_word(regs, idx)
    return None if word is None else word / divisor


def parse_p01_dc(regs: list) -> dict:
    """P01 0x0100 x 15. 0102 is signed: 0xFFFF is a valid −0.1 A."""
    soc = unsigned_word(regs, 0)
    ibat = _s16(regs[2]) if len(regs) > 2 and regs[2] != 0x7FFF and not all(map(_is_unset, regs)) else None
    cs = unsigned_word(regs, 11)
    return {
        "battery_soc": soc if soc is not None and soc <= 100 else None,
        "battery_voltage": scaled_word(regs, 1, 10),
        "battery_current": ibat / 10 if ibat is not None else None,
        "pv_voltage": scaled_word(regs, 7, 10), "pv_current": scaled_word(regs, 8, 10),
        "pv_power": unsigned_word(regs, 9), "pv_total_power": unsigned_word(regs, 10),
        "total_charge_power": unsigned_word(regs, 14),
        "battery_charge_step": CHARGE_STATE.get(cs, f"?({cs})") if cs is not None else None,
        "battery_charge_step_code": cs,
    }


def parse_p02_ac_v196(regs: list) -> dict:
    """P02 0x0210 x 16. Use 021B/021C from the same frame for P/S."""
    ms, pac, pap = (unsigned_word(regs, i) for i in (0, 11, 12))
    return {
        "machine_state": MACHINE_STATE_V196.get(ms, f"?({ms})") if ms is not None else None,
        "machine_state_code": ms,
        "bus_voltage": scaled_word(regs, 2, 10), "grid_current": scaled_word(regs, 4, 10),
        "inverter_inductive_current": scaled_word(regs, 7, 10),  # 0217, NOT 0219 load current
        "grid_voltage": scaled_word(regs, 3, 10), "grid_frequency": scaled_word(regs, 5, 100),
        "ac_output_voltage": scaled_word(regs, 6, 10), "ac_output_current": scaled_word(regs, 9, 10),
        "ac_output_frequency": scaled_word(regs, 8, 100),
        "ac_active_power": pac, "ac_apparent_power": pap,
        "power_factor": round(pac / pap, 3) if pap and pac is not None and pac <= pap else None,
        "load_ratio": unsigned_word(regs, 15), "line_chg_current": scaled_word(regs, 14, 10),
    }


def parse_p02_old_temps(regs: list, year_base=None) -> dict:
    """P02 0x0204 x 31. SINGURUL mod de citire temperaturi pe HF2430S80-H."""
    def temperature(address):
        idx = address - 0x0204
        if idx >= len(regs) or regs[idx] == 0x7FFF or all(map(_is_unset, regs[28:31])):
            return None
        return _s16(regs[idx]) / 10  # signed: ffff can mean -0.1 °C in a valid temperature group
    clock_words = regs[8:11]  # 020C–020E within the 0204 frame
    rtc = decode_clock(clock_words, year_base)
    return {
        "rtc_datetime": rtc.when.isoformat() if rtc and rtc.when else None,
        "rtc_raw_time": rtc.raw_label if rtc else None,
        "rtc_day": rtc.day_key if rtc else None,
        "rtc_words": clock_words if len(clock_words) == 3 else None,
        "temp_dc_side": temperature(0x0220),
        "temp_ac_side": temperature(0x0221),
        "temp_transformer": temperature(0x0222),
    }


def parse_f02c(regs: list) -> dict:
    fields = ("pv_to_grid_today_kwh", "battery_charge_today_ah", "battery_discharge_today_ah",
              "pv_energy_today_kwh", "load_energy_today_kwh", "operating_days_total")
    return {key: value / 10 if key.endswith("_kwh") else value for idx, key in enumerate(fields)
            if (value := unsigned_word(regs, idx)) is not None}


def parse_f034(regs: list) -> dict:
    result = {}
    for idx, key in enumerate(("battery_charge_total_ah", "battery_discharge_total_ah", "pv_energy_total_kwh", "load_energy_total_kwh")):
        value = counter32(regs, 2 * idx)
        if value is not None:
            result[key] = value / 10 if key.endswith("_kwh") else value
    return result


# Relative days, not PC calendar dates. Keep the existing MQTT key names.
WEEK_SERIES = (("pv_energy", "kwh"), ("bat_chg", "ah"), ("bat_dischg", "ah"),
               ("grid_charge", "ah"), ("load_energy", "kwh"), ("grid_load", "kwh"))


F03C_FIELDS = (("grid_charge_today_ah", 1), ("grid_load_today_kwh", 10),
               ("inv_work_today_min", 1), ("grid_work_today_min", 1))


def parse_f03c(regs: list, offset=0) -> dict:
    return {key: raw if scale == 1 else raw / scale
            for raw, (key, scale) in zip(regs, F03C_FIELDS[offset:]) if not _is_unset(raw)}


def read_work_today(mb, recover_grid):
    start, count = BLOCKS["work_today"]
    data = parse_f03c(mb.read_registers(start, count) or [])
    if recover_grid:
        # iPower on this HF read F03C and F03D separately. Preserve working
        # grouped reads (including a real zero); recover only this poll's gaps.
        for offset, (key, _) in enumerate(F03C_FIELDS[:2]):
            if key not in data:
                words = mb.read_registers(start + offset, 1)
                if words and len(words) == 1:
                    data.update(parse_f03c(words, offset))
    return data


def parse_battery_settings(r1, r2, r3) -> dict:
    """P05. Praguri in sistem 12V x 0.1, scalate cu (Vnom/12)."""
    result = {}
    bat_v = None
    if r1 and len(r1) == 5:
        _, pv_max, capacity, nominal, bt = r1
        if not _is_unset(pv_max):
            result["bat_pv_chg_max_a"] = round(pv_max * 0.1, 1)  # E001, 0.1 A
        if not _is_unset(capacity):
            result["bat_nominal_cap_raw"] = capacity  # E002 grey/invalid for inverter, not measured Ah
        if nominal in (12, 24, 36, 48):
            result["bat_nominal_volt_v"] = bat_v = nominal
        if not _is_unset(bt):
            result.update(bat_type_code=bt, bat_type=BATTERY_TYPE.get(bt, f"Cod {bt}"))
    result.update(battery_thresholds(bat_v, r2, r3))
    return result


def battery_thresholds(bat_v, r2, r3):
    result = {}
    if bat_v and r2 and len(r2) == 10:
        vf = bat_v / 12
        vn=["bat_over_volt_v","bat_chg_limit_volt_v","bat_const_chg_volt_v",
            "bat_improve_chg_volt_v","bat_float_chg_volt_v",
            "bat_improve_chg_back_volt_v","bat_over_dischg_back_volt_v",
            "bat_under_volt_v","bat_over_dischg_volt_v","bat_dischg_limit_volt_v"]
        for i,name in enumerate(vn):
            if not _is_unset(r2[i]) and r2[i] > 0:
                result[name] = round(r2[i]*0.1*vf, 1)
    if r3:
        for idx, name in enumerate(("bat_stop_soc_raw", "bat_overdischg_delay_s", "bat_const_chg_time_min",
                                    "bat_improve_chg_time_min", "bat_equal_interval_days")):
            if idx < len(r3) and not _is_unset(r3[idx]):
                result[name] = r3[idx]
        if bat_v and len(r3) > 12 and not _is_unset(r3[12]) and r3[12] > 0:
            result["bat_switch_to_line_v"] = round(r3[12] * 0.1 * bat_v / 12, 1)
    return result


def parse_inverter_settings(output, charging) -> dict:
    raw = {}
    for block, regs in (("inverter_output", output), ("inverter_charging", charging)):
        start, count = BLOCKS[block]
        if regs and len(regs) == count:
            raw.update((start + i, v) for i, v in enumerate(regs) if not _is_unset(v))
    # Missing/unrecognised option ≠ the first option. Never infer a menu state.
    result = {"panel": {s.number: s.options[raw[s.register]] for s in SETTINGS
                        if raw.get(s.register) in s.options}}
    result["panel_unknown"] = {s.number: raw[s.register] for s in SETTINGS
                               if s.register in raw and raw[s.register] not in s.options}
    if 1 <= raw.get(0xE200, 0) <= 254:
        result["rs485_address_setting"] = raw[0xE200]
    if 0xE201 in raw:
        result["parallel_mode_raw"] = raw[0xE201]  # 0x0060 is not "stand-alone/0"
    if raw.get(0xE213) in ON_OFF:
        result["fault_recording_enabled"] = bool(raw[0xE213])  # observation only, NOT erase
    if raw.get(0xE206) in ON_OFF:
        result["equalization_enabled"] = ON_OFF[raw[0xE206]]
    for reg, key, enum in ((0xE204, "output_priority", OUTPUT_PRIORITY),
                           (0xE20F, "chg_source_priority", CHG_SOURCE)):
        if reg in raw:
            result[key + "_code"] = raw[reg]
            result[key] = enum.get(raw[reg], f"Cod {raw[reg]}")
    for reg, key, divisor in ((0xE205, "line_chg_limit_a", 10), (0xE208, "output_volt_set_v", 10),
                              (0xE209, "output_freq_set_hz", 100), (0xE20A, "max_chg_current_a", 10)):
        if reg in raw:
            result[key] = raw[reg] / divisor
    return result


def read_panel(mb):
    settings = parse_inverter_settings(mb.read_registers(*BLOCKS["inverter_output"]),
                                       mb.read_registers(*BLOCKS["inverter_charging"]))
    model = mb.read_registers(*BLOCKS["battery_model"])
    settings.update(parse_battery_settings(model, None, None))
    return settings


def read_product_info(mb: ModbusRTU) -> dict:
    """P00: citit o data la startup."""
    info={}
    r=mb.read_registers(0x000A,2)
    if r and len(r) == 2 and not _is_unset(r[1]): info["product_type_code"]=r[1]
    time.sleep(0.1)
    r=mb.read_registers(0x0014,3)
    if r:
        for key, word in zip(("fw_app_version", "fw_boot_version", "hw_ctrl_version"), r):
            if word and not _is_unset(word):
                info[key] = round(word / 100, 2)
    time.sleep(0.1)
    r=mb.read_registers(0x001A,2)
    if r and len(r) == 2:
        if 1 <= r[0] <= 254:
            info["rs485_address_reported"] = r[0]
        if not _is_unset(r[1]):
            info["model_code"] = r[1]
    time.sleep(0.1)
    r=mb.read_registers(0x0021,20)
    if r: info["cpu_build_time"]=_dec_str(r)
    time.sleep(0.1)
    r=mb.read_registers(0x0035,20)
    if r: info["serial_number"]=_dec_str(r)
    time.sleep(0.1)
    if info:
        logging.info(f"Product: SN={info.get('serial_number')} "
                     f"APP=V{info.get('fw_app_version')} "
                     f"Boot=V{info.get('fw_boot_version')}")
    return info

# --- Fast poll ----------------------------------------------------------------

def read_fast(mb: ModbusRTU, retry_dc=False, *, year_base=None, recover_grid=False) -> dict | None:
    result={"timestamp":datetime.now().isoformat()}
    r=mb.read_registers(*BLOCKS["dc"])
    if r is None and retry_dc:
        r=mb.read_registers(*BLOCKS["dc"])  # one FC03 retry on an established link; never retry a write
    if r is None: return None
    result["_vbat_at"] = time.time()  # capture Vbat at the DC read, not after slower optional blocks
    result["_dc_variant"] = r[3:7]  # same frame; decode only after identifying the model/edition
    result.update(parse_p01_dc(r)); time.sleep(0.12)
    r=mb.read_registers(*BLOCKS["ac"])
    if r and len(r) == 16 and not all(map(_is_unset, r)):
        result["_ac_at"] = time.monotonic()
        result.update(parse_p02_ac_v196(r)); time.sleep(0.12)
    rtc_start = time.monotonic()
    r=mb.read_registers(*BLOCKS["rtc_temperatures"])
    if r:
        # iPower's 0204×31 contains the entire same-address AC frame. If the
        # short AC request failed, recover this poll only, with no extra I/O.
        ac = r[12:28]
        if "_ac_at" not in result and len(ac) == 16 and any(w not in (0, 0x7FFF, 0xFFFF) for w in ac):
            result["_ac_at"] = time.monotonic()
            result.update(parse_p02_ac_v196(ac))
        result.update(parse_p02_old_temps(r, year_base))
    codes = r[:4] if r else None
    if not complete_faults(codes):
        # The long block may contain filler. Take the most recent readable
        # word at each LCD address, strictly within THIS poll (never from P10).
        short = mb.read_registers(*BLOCKS["active_fault_codes"])
        if short:
            codes = ([old if _is_unset(new) else new for old, new in zip(codes, short)]
                     if codes and len(codes) == len(short) else short)
    if codes:
        result.update(active_faults(codes))
    time.sleep(0.1)
    r=mb.read_registers(*BLOCKS["daily"])
    if r: result.update(parse_f02c(r)); time.sleep(0.1)
    r=mb.read_registers(*BLOCKS["totals"])
    if r: result.update(parse_f034(r)); time.sleep(0.1)
    today = read_work_today(mb, recover_grid)
    if result.get("rtc_day"):
        # F03C/F03D are read AFTER the RTC. Its seconds are truncated: from
        # 23:59:59 onward even an immediate read might belong to tomorrow.
        _, day_hour, minute_second = result["rtc_words"]
        minute, second = divmod(minute_second, 256)
        remaining = 86399 - ((day_hour & 0xFF) * 3600 + minute * 60 + second)
        if time.monotonic() - rtc_start >= remaining:
            today.pop("grid_charge_today_ah", None)
            today.pop("grid_load_today_kwh", None)
            result["grid_day_uncertain"] = True
    result.update(today)
    return result

# --- Slow poll ----------------------------------------------------------------

def read_slow(mb: ModbusRTU) -> dict:
    result = {}
    for series, unit in WEEK_SERIES:
        words = mb.read_registers(*BLOCKS[f"{series}_history"])
        if words and len(words) == len(WEEK_DAYS):
            for day, raw in zip(WEEK_DAYS, words):
                if not _is_unset(raw):
                    result[f"{series}_{day}_{unit}"] = raw / 10 if unit == "kwh" else raw
        time.sleep(0.12)
    hours = mb.read_registers(*BLOCKS["work_total"])
    if hours and len(hours) == 2:
        for key, raw in zip(("inv_work_total_h", "grid_work_total_h"), hours):
            if not _is_unset(raw):
                result[key] = raw  # F04A/F04B are hours, not tenths
    return result


def read_lcd_thresholds(mb, model):
    r2 = mb.read_registers(*BLOCKS["battery_voltages"])
    r3 = mb.read_registers(*BLOCKS["battery_timers"])
    result = battery_thresholds(model.get("bat_nominal_volt_v"), r2, r3)
    if supported_profile(model) and model.get("bat_nominal_volt_v") == 24:
        for number in ("05", "19"):
            setting = LCD_BY_NUMBER[number]
            raw = read_setting(mb, setting.register)
            if setting.readable(raw):
                result[setting.field] = raw / setting.ticks
    if result:
        result["slow_read_at"] = datetime.now().isoformat(timespec="seconds")
    return result

# --- MQTT + HA Discovery ------------------------------------------------------

# (key, unit, device_class, name, icon, entity_category, precision, state_class_override)
# sc_override: None=auto, "total_increasing", "measurement", ""=no state_class
SENSORS = [
    # Battery
    ("battery_soc","%","battery","SOC acumulator","mdi:battery",None,0,None),
    ("battery_voltage","V","voltage","Tensiune acumulator","mdi:battery-charging",None,1,None),
    ("battery_current","A","current","Curent acumulator","mdi:current-dc",None,1,None),
    ("battery_charge_today_ah","Ah",None,"Încărcare acumulator astăzi","mdi:battery-arrow-up",None,0,"measurement"),
    ("battery_discharge_today_ah","Ah",None,"Descărcare acumulator astăzi","mdi:battery-arrow-down",None,0,"measurement"),
    # Ah total (pastrat pentru valoarea exacta, nu apare in Energy Dashboard)
    ("battery_charge_total_ah","Ah",None,"Încărcare totală acumulator","mdi:battery-plus",None,0,"total_increasing"),
    ("battery_discharge_total_ah","Ah",None,"Descărcare totală acumulator","mdi:battery-minus",None,0,"total_increasing"),
    # kWh total (HA Energy Dashboard - device_class=energy, state_class=total_increasing)
    # Legacy baseline at Vref, then incremental Wh only. See energy.py.
    ("battery_charge_total_kwh","kWh","energy","Energie încărcată în acumulator (estimată)","mdi:battery-plus",None,2,"total_increasing"),
    ("battery_discharge_total_kwh","kWh","energy","Energie descărcată din acumulator (estimată)","mdi:battery-minus",None,2,"total_increasing"),
    # PV
    ("pv_voltage","V","voltage","Tensiune PV","mdi:solar-panel",None,1,None),
    ("pv_current","A","current","Curent PV","mdi:solar-panel",None,1,None),
    ("pv_power","W","power","Putere PV","mdi:solar-power",None,0,None),
    ("pv_energy_today_kwh","kWh","energy","Energie PV Azi","mdi:solar-power",None,1,"total_increasing"),
    ("pv_energy_total_kwh","kWh","energy","Energie PV Total","mdi:solar-power",None,1,"total_increasing"),
    ("protocol_version",None,None,"Versiune protocol Modbus (001C)","mdi:identifier","diagnostic",None,""),
    ("bus_voltage","V","voltage","Tensiune magistrală DC","mdi:current-dc","diagnostic",1,None),
    ("grid_current","A","current","Curent intrare rețea (faza A)","mdi:current-ac","diagnostic",1,None),
    ("inverter_inductive_current","A","current","Curent inductiv invertor (faza A)","mdi:current-ac","diagnostic",1,None),
    # AC Output
    ("ac_output_voltage","V","voltage","Tensiune AC Out","mdi:power-plug",None,1,None),
    ("ac_output_frequency","Hz","frequency","Frecventa AC Out","mdi:sine-wave",None,2,None),
    ("ac_output_current","A","current","Curent AC Out","mdi:current-ac",None,1,None),
    ("ac_active_power","W","power","Putere activă la ieșirea AC","mdi:lightning-bolt",None,0,None),
    ("ac_apparent_power","VA","apparent_power","Putere aparentă la ieșirea AC","mdi:lightning-bolt",None,0,None),
    ("power_factor",None,"power_factor","Factor de putere (calculat P/S)","mdi:angle-acute",None,3,"measurement"),
    ("load_ratio","%",None,"Sarcina %","mdi:gauge",None,0,None),
    ("line_chg_current","A","current","Curent Incarcare Retea","mdi:transmission-tower",None,1,None),
    ("load_energy_today_kwh","kWh","energy","Consum Sarcina Azi","mdi:home-lightning-bolt",None,1,"total_increasing"),
    ("load_energy_total_kwh","kWh","energy","Consum Sarcina Total","mdi:home-lightning-bolt",None,1,"total_increasing"),
    # Temperatures
    ("temp_dc_side","\u00b0C","temperature","Temp DC Side","mdi:thermometer","diagnostic",1,None),
    ("temp_ac_side","\u00b0C","temperature","Temp AC Side","mdi:thermometer","diagnostic",1,None),
    ("temp_transformer","\u00b0C","temperature","Temp Trafo","mdi:thermometer","diagnostic",1,None),
    # Status
    ("battery_charge_step",None,None,"Etapa Incarcare","mdi:battery-charging","diagnostic",None,""),
    ("ac_load_source",None,None,"Sursa sarcinii AC","mdi:source-branch",None,None,""),
    ("machine_state",None,None,"Stare Invertor","mdi:information","diagnostic",None,""),
    ("output_priority",None,None,"Prioritate Iesire","mdi:priority-high","diagnostic",None,""),
    ("chg_source_priority",None,None,"Sursa Incarcare","mdi:solar-panel-large","diagnostic",None,""),
    ("grid_voltage","V","voltage","Tensiune Retea","mdi:transmission-tower","diagnostic",1,None),
    ("grid_frequency","Hz","frequency","Frecventa Retea","mdi:sine-wave","diagnostic",2,None),
    # Work time
    ("inv_work_today_min","min",None,"Inv Work Azi","mdi:timer","diagnostic",0,"measurement"),
    ("inv_work_total_h","h",None,"Inv Work Total","mdi:timer","diagnostic",0,"total_increasing"),
    # Product / Firmware
    ("fw_app_version",None,None,"Firmware APP","mdi:chip","diagnostic",2,""),
    ("fw_boot_version",None,None,"Firmware Boot","mdi:chip","diagnostic",2,""),
    ("serial_number",None,None,"Serial Number","mdi:barcode","diagnostic",None,""),
    ("model_code",None,None,"Cod Model","mdi:identifier","diagnostic",None,""),
    ("cpu_build_time",None,None,"Firmware Build Date","mdi:calendar-clock","diagnostic",None,""),
    # Battery settings (slow poll)
    ("bat_pv_chg_max_a","A",None,"36_Limită de încărcare din panouri","mdi:solar-panel","diagnostic",1,""),
    ("bat_nominal_cap_ah","Ah",None,"Capacitate nominală acumulator (neconfirmată)","mdi:battery","diagnostic",0,""),
    ("bat_nominal_volt_v","V",None,"Tensiune nominală acumulator","mdi:battery","diagnostic",0,""),
    ("bat_type",None,None,"08_Profil acumulator","mdi:battery-heart","diagnostic",None,""),
    ("bat_float_chg_volt_v","V","voltage","11_Tensiune de menținere","mdi:battery-charging","diagnostic",1,""),
    ("bat_over_dischg_volt_v","V","voltage","12_Prag de oprire la descărcare","mdi:battery-alert","diagnostic",1,""),
    ("bat_under_volt_v","V","voltage","14_Prag de avertizare la subtensiune","mdi:battery-low","diagnostic",1,""),
    # Vref diagnostic - tensiunea de referinta folosita la calculul kWh
    ("battery_v_ref_v","V","voltage","Tensiune de referință pentru energie (estimată)","mdi:calculator","diagnostic",1,""),
    ("bms_loop_status",None,None,"Buclă BMS","mdi:connection",None,None,""),
    ("neighbor_import_total_kwh","kWh","energy","Import energie AC","mdi:transmission-tower-import",None,3,"total_increasing"),
    ("backup_status",None,None,"Stare rețea de rezervă AC-in","mdi:transmission-tower",None,None,""),
    ("backup_outage_s","s","duration","Durată fără rețea de rezervă","mdi:timer-alert-outline",None,0,""),
    ("neighbor_meter_status",None,None,"Stare contor import energie AC","mdi:counter","diagnostic",None,""),
    ("grid_load_today_kwh","kWh","energy","Consumatori din rețea astăzi","mdi:home-import-outline","diagnostic",1,""),
    ("grid_charge_today_ah","Ah",None,"Încărcare din rețea astăzi","mdi:battery-arrow-up","diagnostic",0,""),
    # Faults
    ("fault_count",None,None,"Număr de erori în istoric","mdi:alert-circle","diagnostic",0,""),
    ("latest_fault_desc",None,None,"Ultima eroare datată","mdi:alert","diagnostic",None,""),
    ("latest_fault_time",None,None,"Ora ultimei erori datate","mdi:clock-alert","diagnostic",None,""),
    ("active_faults_text",None,None,"Erori active (cod și descriere)","mdi:alert-outline","diagnostic",None,""),
    ("panel_access",None,None,"Acces panou LCD","mdi:monitor-dashboard","diagnostic",None,""),
    ("max_chg_current_a","A","current","07_Limită totală de încărcare","mdi:battery-charging","diagnostic",1,""),
    ("line_chg_limit_a","A","current","28_Limită de încărcare din rețea","mdi:transmission-tower","diagnostic",1,""),
    ("output_volt_set_v","V","voltage","38_Tensiune AC configurată","mdi:power-socket-eu","diagnostic",1,""),
    # 7-day history
    ("pv_energy_yesterday_kwh","kWh","energy","PV Ieri","mdi:solar-power","diagnostic",1,""),
    ("load_energy_yesterday_kwh","kWh","energy","Consum Ieri","mdi:home-lightning-bolt","diagnostic",1,""),
    ("bat_chg_yesterday_ah","Ah",None,"Încărcare acumulator ieri","mdi:battery-arrow-up","diagnostic",0,"measurement"),
    ("bat_dischg_yesterday_ah","Ah",None,"Descărcare acumulator ieri","mdi:battery-arrow-down","diagnostic",0,"measurement"),
]


# Friendly names can evolve; keep predictable defaults on new installs too.
# HA keeps registry IDs for existing unique_ids, including user customisations.
SENSOR_IDS = {
    "ac_load_source": "sursa_sarcina_ac",
    "backup_status": "stare_retea_backup", "backup_outage_s": "durata_fara_backup",
    "battery_voltage": "tensiune_baterie", "bms_loop_status": "bucla_bms",
    "neighbor_import_total_kwh": "import_vecin_estimat", "neighbor_meter_status": "stare_contor_ac_in",
    "battery_soc": "soc_baterie", "battery_charge_total_kwh": "incarcare_bat_total_kwh",
    "battery_discharge_total_kwh": "descarcare_bat_total_kwh", "power_factor": "factor_putere",
    "battery_v_ref_v": "vref_bat_kwh_calc", "bat_type": "tip_baterie",
    "bat_float_chg_volt_v": "tensiune_float", "bat_over_dischg_volt_v": "tensiune_overdischg",
    "bat_under_volt_v": "tensiune_undervolt", "bat_pv_chg_max_a": "pv_i_max_incarcare",
    "fault_count": "numar_faulturi", "latest_fault_desc": "ultimul_fault", "latest_fault_time": "timp_ultim_fault",
    "active_faults_text": "erori_active", "panel_access": "acces_panou_lcd",
    "line_chg_limit_a": "limita_ac_citita_28", "max_chg_current_a": "limita_totala_citita_07",
    "output_volt_set_v": "tensiune_configurata_38",
}


def _make_device(pi: dict) -> dict:
    # Keep the v3.0.1 *serial-based* identifier. Never discover a different
    # (model-based) device just because one FC03 read timed out at boot.
    sn = pi["serial_number"]
    device = {"identifiers": [f"srne_{sn}"], "name": "SRNE Invertor",
              "manufacturer": "SRNE Solar", "serial_number": sn}
    if supported_profile(pi):
        device["model"] = MODEL
    if "fw_app_version" in pi:
        device["sw_version"] = f"APP V{pi['fw_app_version']}"
    return device


def freshness_limit(cfg):
    return cfg["poll_interval"] + 20  # allow for the other short RTU reads in a poll


def publish_discovery(client, cfg: dict, pi: dict, bms_link="unknown", *, battery_only=False, chemistry=None):
    prefix = cfg["ha_discovery_prefix"]
    base = cfg["mqtt_topic_prefix"]
    state, cmd = f"{base}/state", f"{base}/cmd"
    common = {"device": _make_device(pi), "availability_topic": f"{base}/availability"}
    # Preserve existing control entity IDs and automations without enabling
    # presses (or deleting retained discovery configs) during a read-only test.
    controls = dict(common)
    if cfg["read_only"] or cfg["write_lock"] or not supported_profile(pi):
        controls["availability_template"] = "offline"

    for key,unit,dc,name,icon,ent_cat,precision,sc_override in SENSORS:
        if key in ("battery_soc", "battery_voltage"):
            name = LABELS.get(bms_link, LABELS["unknown"])[0 if key == "battery_soc" else 1]
        elif battery_only:
            continue
        p={**common, "name":name,"unique_id":f"srne_{key}","state_topic":state,
           "value_template":f"{{{{ value_json.get('{key}') }}}}","icon":icon}
        if key in SENSOR_IDS:
            p["default_entity_id"] = f"sensor.srne_invertor_{SENSOR_IDS[key]}"
        if key in ("battery_soc", "battery_voltage"):
            p["json_attributes_topic"] = state
            p["json_attributes_template"] = ("{{ {'bucla_bms': value_json.get('bms_loop_status'), "
                                             "'interfata': value_json.get('bms_interface_code'), "
                                             "'protocol': value_json.get('bms_protocol_name'), "
                                             "'cod_protocol': value_json.get('bms_protocol')} | tojson }}")
        if key in ("battery_charge_total_kwh", "battery_discharge_total_kwh"):
            source = key.removesuffix("_total_kwh")
            p["json_attributes_topic"] = state
            p["json_attributes_template"] = ("{{ {'conversie': value_json.get('%s_conversion'), "
                                             "'tensiune_folosita_v': value_json.get('%s_conversion_v')} | tojson }}" % (source, source))
        if key == "neighbor_import_total_kwh":
            p["json_attributes_topic"] = state
            p["json_attributes_template"] = ("{{ {'estimat': true, 'de_la': value_json.get('neighbor_meter_since'), 'sursa': value_json.get('neighbor_meter_status'), "
                                             "'randament_ac_dc_configurat_pct': value_json.get('ac_charger_efficiency_pct'), "
                                             "'offset_kwh': value_json.get('neighbor_meter_offset_kwh'), 'consumatori_kwh': value_json.get('neighbor_load_kwh'), 'incarcare_ah': value_json.get('neighbor_charge_ah'), "
                                             "'incarcare_kwh': value_json.get('neighbor_charge_kwh'), 'vref_v': value_json.get('neighbor_meter_vref_v'), 'conversie': value_json.get('neighbor_conversion'), "
                                             "'tensiune_folosita_v': value_json.get('neighbor_conversion_v')} | tojson }}")
        if key == "protocol_version":
            p["json_attributes_topic"] = state
            p["json_attributes_template"] = "{{ {'001C_raw': value_json.get('protocol_version_raw')} | tojson }}"
        if key in ("panel_access", "fault_count"):
            # Attach only the small menu/history object, never the whole state.
            attr, field = ("parametri", "panel") if key == "panel_access" else ("inregistrari", "fault_history")
            p["json_attributes_topic"] = state
            p["json_attributes_template"] = "{{ {'%s': value_json.get('%s')} | tojson }}" % (attr, field)
        if key in ("backup_status", "backup_outage_s", "ac_load_source"):
            p["expire_after"] = freshness_limit(cfg)
        if key == "panel_access":
            p.update(state_topic=f"{base}/write_mode", value_template="{{ 'R/W temporar' if value == 'ON' else 'Doar citire' }}")
        if unit: p["unit_of_measurement"]=unit
        if dc: p["device_class"]=dc
        if ent_cat: p["entity_category"]=ent_cat
        if precision is not None: p["suggested_display_precision"]=precision
        if sc_override is None:
            if unit=="kWh" and "total" in key: p["state_class"]="total_increasing"
            elif unit=="Ah" and "total" in key: p["state_class"]="total_increasing"
            elif "total_h" in key: p["state_class"]="total_increasing"
            elif unit in ("W","VA","V","A","%","Hz","\u00b0C","Ah","min"): p["state_class"]="measurement"
        elif sc_override: p["state_class"]=sc_override
        client.publish(f"{prefix}/sensor/srne_{key}/config",json.dumps(p),retain=True)

    if battery_only:
        return

    client.publish(f"{prefix}/binary_sensor/srne_fault_active/config",json.dumps({
        "name":"Fault Activ Invertor","unique_id":"srne_fault_active",
        **common, "state_topic":state,
        "value_template":"{{ {true: 'ON', false: 'OFF'}.get(value_json.get('fault_active'), none) }}",
        "device_class":"problem","entity_category":"diagnostic"}),retain=True)

    client.publish(f"{prefix}/binary_sensor/srne_backup_missing/config", json.dumps({
        **common, "name": "Lipsă rețea de rezervă AC-in", "unique_id": "srne_backup_missing",
        "default_entity_id": "binary_sensor.srne_invertor_lipsa_backup", "device_class": "problem", "state_topic": state,
        "value_template": "{{ {true:'ON', false:'OFF'}.get(value_json.get('backup_missing'), none) }}",
        "expire_after": freshness_limit(cfg),
        "json_attributes_topic": state, "json_attributes_template": "{{ {'stare': value_json.get('backup_status'), 'de_la': value_json.get('backup_outage_since')} | tojson }}"}), retain=True)
    client.publish(f"{prefix}/switch/srne_write_mode/config", json.dumps({
        **controls, "name": "Mod R/W temporar", "unique_id": "srne_write_mode",
        "default_entity_id": "switch.srne_invertor_mod_rw", "entity_category": "config", "icon": "mdi:lock-clock",
        "state_topic": f"{base}/write_mode", "command_topic": f"{cmd}/write_mode", "optimistic": False, "retain": False}), retain=True)

    # Each menu entity uses real FC03 state, never an optimistic local echo.
    def menu_availability(condition):
        return {"availability_mode": "all", "availability": [
            {"topic": common["availability_topic"]},
            {"topic": f"{base}/write_mode", "payload_available": "ON", "payload_not_available": "OFF"},
            {"topic": state, "value_template": "{{ 'online' if value_json.get('mqtt_controls_allowed') and "
             + condition + " else 'offline' }}"}]}

    def setting_available(setting, condition):
        if setting.number not in cfg["mqtt_write_allowlist"]:
            return "false"
        return f"({condition}) and '{setting.command}' not in value_json.get('mqtt_held_commands', [])"

    def menu_config(component, setting, name, template, available, **extra):
        uid = f"srne_panel_{setting.command}"
        slug = setting.command if isinstance(setting, LCDParameter) else f"{setting.command}_{setting.number}"
        payload = {"device": common["device"], "entity_category": "config", "unique_id": uid,
                   "default_entity_id": f"{component}.srne_invertor_{slug}",
                   "name": name, "state_topic": state, "value_template": template,
                   "command_topic": f"{cmd}/{setting.command}", "optimistic": False, "retain": False,
                   **menu_availability(setting_available(setting, available)), **extra}
        client.publish(f"{prefix}/{component}/{uid}/config", json.dumps(payload), retain=True)

    for setting in SETTINGS:
        field = f"value_json.get('panel', {{}}).get('{setting.number}')"
        menu_config("select", setting, setting.name, "{{ " + field + " }}", field,
                    options=list(setting.options.values()))
    for setting in CURRENT_LIMITS:
        ceiling = cfg[setting.ceiling]
        field = f"value_json.get('{setting.state_key}')"
        maximum = max(5, ceiling - ceiling % 5)
        # HA rejects out-of-range number states *even when unavailable*. Show
        # those actual values in the read-only sensor / Ingress instead.
        available = f"({field} is number and 5 <= {field} <= {maximum})" if ceiling >= 5 else "false"
        template = "{{ " + field + " if " + available + " else none }}"
        menu_config("number", setting, setting.name, template, available,
                    min=5, max=maximum, step=5, mode="box", unit_of_measurement="A")

    # Stable entities even if permissions change on restart; unavailable and
    # never optimistic when not listed. Bounds and units come from the LCD codec.
    for number in sorted(REMOTE_NUMERIC_MENUS):
        setting = LCD_BY_NUMBER[number]
        high = setting.request_max(chemistry)
        field = f"value_json.get('{setting.field}')"
        readable = f"({field} is number and {setting.minimum} <= {field} <= {high})"
        ready = readable
        if setting.needs_pack:
            ready += f" and value_json.get('bat_nominal_volt_v') == 24 and value_json.get('bat_type_code') in {sorted(PACK_TYPES)}"
        menu_config("number", setting, f"{number}_{setting.title}", "{{ " + field + " if " + readable + " else none }}",
                    ready, min=setting.minimum, max=high, step=setting.step, mode="box", unit_of_measurement=setting.unit)

    # Preserve existing number.set_value automations. The panel uses selects.
    for key,name,field,vmax in [("output_priority","01_Prioritate de ieșire (cod)","output_priority_code",2),
                                ("chg_source","06_Sursă de încărcare (cod)","chg_source_priority_code",3)]:
        client.publish(f"{prefix}/number/srne_{key}_set/config",json.dumps({
            "device": common["device"], **menu_availability(setting_available(
                BY_COMMAND[key], f"'{BY_COMMAND[key].number}' in value_json.get('panel', {{}})")),
            "name":name,"unique_id":f"srne_set_{key}","command_topic":f"{cmd}/{key}",
            "state_topic":state,"value_template":"{{ value_json.get('%s') if '%s' in value_json.get('panel', {}) else none }}"
            % (field, BY_COMMAND[key].number),
            "min":0,"max":vmax,"step":1,"mode":"box",
            "optimistic": False,"entity_category":"config","icon":"mdi:cog"}),retain=True)

    client.publish(f"{prefix}/sensor/srne_command_result/config", json.dumps({
        **common, "name":"Rezultat comandă", "unique_id":"srne_command_result",
        "default_entity_id":"sensor.srne_invertor_rezultat_comanda", "entity_category":"diagnostic",
        "state_topic": f"{base}/command_result", "icon":"mdi:message-check-outline"}), retain=True)

    for key,name in [("clear_faults","Șterge istoricul erorilor"),("clear_stats","Sterge Statistici"),
                     ("power_off","Oprire Invertor"),("power_on","Pornire Invertor"),("equalize","Egalizare"),
                     ("sync_clock", "39_Sincronizare ceas invertor")]:
        if MQTT_TARGET[key] not in cfg["mqtt_write_allowlist"] or (key in SERVICE_COMMANDS and not cfg["allow_service_commands"]):
            access = {**common, "availability_template": "offline"}
        elif key == "clear_faults":
            has_history = "(value_json.get('fault_count') is number and value_json.fault_count > 0 and not value_json.get('fault_clear_held') and not value_json.get('fault_clear_blocked', true))"
            access = {"device": common["device"], **menu_availability(has_history)}
        elif key == "clear_stats":
            access = {"device": common["device"], **menu_availability(f"value_json.get('protocol_version_raw') in {sorted(MODERN_MAPS)}")}
        elif key == "sync_clock":
            # rtc_datetime exists only for a valid RTC and an explicitly chosen base.
            access = {"device": common["device"], **menu_availability("value_json.get('rtc_datetime')")}
        else:
            access = {"device": common["device"], **menu_availability("true")}
        button = {**access, "name":name,"unique_id":f"srne_btn_{key}","command_topic":f"{cmd}/{key}",
                  "payload_press":"1","entity_category":"config","icon":"mdi:gesture-tap"}
        if key == "clear_faults":
            button["default_entity_id"] = "button.srne_invertor_sterge_faulturi"
        client.publish(f"{prefix}/button/srne_{key}/config",json.dumps(button),retain=True)

    logging.info("HA auto-discovery publicat.")


def command_value(key, payload, cfg, *, source="mqtt"):
    if key in SERVICE_COMMANDS and not cfg["allow_service_commands"]:
        raise ValueError("Comenzile de service sunt blocate în configurare")
    if source == "mqtt" and MQTT_TARGET.get(key) not in cfg["mqtt_write_allowlist"]:
        raise ValueError("Comanda nu este autorizată în mqtt_write_allowlist.")
    if key == "sync_clock" and YEAR_BASES[cfg["rtc_year_mode"]] is None:
        raise ValueError(BASE_REQUIRED)
    if setting := LCD_BY_COMMAND.get(key):
        if source == "panel" or (source in ("csv", "mqtt") and setting.number in REMOTE_NUMERIC_MENUS):
            return setting.decode(payload)
        raise ValueError("Meniul nu este permis prin acest canal.")
    if key in BY_COMMAND:
        return BY_COMMAND[key].decode_command(payload)
    if key in LIMIT_BY_COMMAND:
        return LIMIT_BY_COMMAND[key].decode_command(payload, cfg, manual=source == "panel")
    if key in (*BUTTON_WRITES, "sync_clock", "clear_faults") and payload == "1":
        return 1
    if key == "power_onoff" and payload in ("0", "1"):
        return int(payload)
    raise ValueError("Comandă sau valoare nepermisă")


@dataclass(frozen=True)
class Request:
    key: str
    value: int
    generation: int
    deadline: float
    lease: str | None = None  # generation of the temporary R/W window (also for MQTT)
    expected: int | None = None  # raw precondition for CSV and numeric MQTT menus
    chemistry: int | None = None  # pack at preview/admission; never write across profiles
    source: str = "mqtt"


def read_setting(mb, register):
    # Read the word again, never a cached state. The current limits and
    # E022/E023 accept isolated iPower reads; other settings reuse poll blocks.
    if register in (0xE215, 0xE21B):
        return read_bms_menu(mb, "32" if register == 0xE215 else "33", BLOCKS).raw
    if register in (0xE20A, 0xE205, 0xE001, 0xE022, 0xE023):
        regs = mb.read_registers(register, 1)
        return regs[0] if regs and len(regs) == 1 else None
    for block in ("battery_model", "battery_voltages", "battery_timers", "inverter_output", "inverter_charging"):
        start, count = BLOCKS[block]
        if start <= register < start + count:
            regs = mb.read_registers(start, count)
            return regs[register - start] if regs and len(regs) == count else None
    raise ValueError("Parametru LCD nedocumentat")


def change_setting(mb, setting, target, permitted, expected=None, chemistry=None, source="panel"):
    compared_at = "previzualizare" if source == "csv" else "ultima citire"
    reg = setting.register
    display = setting.display
    if isinstance(setting, LCDParameter) and setting.read_only:
        return SettingResult("blocked", f"Meniu {setting.number}: numai citire pe acest profil; nu am scris.")
    if isinstance(setting, LCDParameter) and setting.needs_pack:
        model = mb.read_registers(*BLOCKS["battery_model"])
        nominal, kind = model[3:5] if model and len(model) == 5 else (None, None)
        if reason := setting.profile_error(nominal, kind, target):
            return SettingResult("blocked", f"Meniu {setting.number}: {reason}; nu am scris.")
        if chemistry is not None and kind != chemistry:
            return SettingResult("stale", f"Profilul acumulatorului s-a schimbat după {compared_at}; nu am scris.")
    current = read_setting(mb, reg)
    if setting.physical(current) is None:
        return SettingResult("blocked", f"Meniu {setting.number}: valoare curentă necitită/nesuportată; nu am scris.", current)
    if current == target:
        return SettingResult("already_set", f"Meniu {setting.number}: deja {display(current)} (citit, fără scriere).", current)
    if expected is not None and current != expected:
        return SettingResult("stale", f"Meniu {setting.number}: valoarea s-a schimbat după {compared_at}; nu am scris.", current)
    if not permitted():
        return SettingResult("blocked", "Comandă expirată sau conexiune schimbată; nu am scris.", current)
    ack = mb.write_register(reg, target)
    if not ack and mb.last_write_sent is False:
        return SettingResult("blocked", f"Meniu {setting.number}: {mb.last_write_error}; nu am scris.", current)
    exception = mb.last_write_exception if not ack else None
    observed = read_setting(mb, reg)  # also after missing ACK: the write may have taken effect
    if ack and observed == target:
        message = (f"Meniu 07: {display(observed)} la recitirea imediată E20A; păstrarea limitei nu este confirmată."
                   if setting.number == "07" else f"Meniu {setting.number}: verificat prin recitire — {display(observed)}.")
        return SettingResult("applied", message, current, observed, True)
    if observed is None or _is_unset(observed):
        actual = "necunoscută"
    elif setting.physical(observed) is not None:
        actual = display(observed)
    else:
        actual = f"{observed} brut (în afara profilului)"
    if exception is not None:
        status, verdict, why = "refused", "refuzat de invertor", mb.last_write_error
    elif ack and setting.physical(observed) is not None:
        same = observed == current
        status, verdict = ("unchanged" if same else "adjusted"), "neconfirmat"
        why = "ACK, valoare neschimbată" if same else "ACK, valoare diferită"
    else:
        status, verdict, why = "unverified", "neconfirmat", "ACK" if ack else mb.last_write_error
    return SettingResult(status, f"Meniu {setting.number}: {verdict} ({why}); cerut: {display(target)}; recitit: {actual}.",
                         current, observed, ack, exception)


def perform_command(mb, bridge, request, history):
    """Only called by the serial owner; never perform I/O on Paho's thread."""
    key, value = request.key, request.value
    permitted = lambda: bridge.permits(request)
    setting = SETTINGS_BY_COMMAND.get(key)
    if setting is not None:
        outcome = (change_setting(mb, setting, value, permitted, request.expected, request.chemistry, request.source)
                   if permitted() else SettingResult("blocked", "Comandă expirată, revocată sau suspendată; nu am scris."))
        bridge.setting_receipt(request, setting, outcome)
        return
    if not permitted():
        bridge.report("Comandă expirată sau legătură indisponibilă; nu am scris.")
        return
    if key == "clear_faults":
        message = history.clear(permitted, bridge.report)
    elif key == "sync_clock":
        message = mb.sync_rtc(permitted, YEAR_BASES[bridge.cfg["rtc_year_mode"]])
    else:
        if key == "clear_stats" and read_revision(mb) not in MODERN_MAPS:
            bridge.report("Ștergere statistici blocată: 001C nu confirmă harta V1.96/V2.04. Nu am scris.")
            return
        if key == "equalize":
            battery = mb.read_registers(*BLOCKS["battery_model"])
            if not battery or battery[4] not in (1, 2) or read_setting(mb, 0xE206) != 1:
                bridge.report("Egalizare refuzată: necesită profil SLD/FLD și egalizare deja activată.")
                return
        if not permitted():
            bridge.report("Comandă expirată; nu am scris.")
            return
        reg, word = (0xDF00, value) if key == "power_onoff" else BUTTON_WRITES[key]
        ack = mb.write_register(reg, word)
        message = f"{key}: " + ("ACK primit" if ack else f"neconfirmat ({mb.last_write_error})")
    bridge.report(message)


class MqttBridge:
    def __init__(self, cfg):
        self.cfg = cfg
        self.sample = (0, {})
        self.sample_device = None
        self.last_result = self.last_setting = None
        self.panel = PanelSession()
        self.expiry_timer = None
        self.discovered_bms_link = None
        self.discovered_lf09 = None
        self.base = cfg["mqtt_topic_prefix"]
        self.availability = f"{self.base}/availability"
        self.discovery_pending = Event()
        self.ready_for_commands = Event()
        self.clearing_history = Event()
        self.next_history_read = 0
        self.mqtt_holds = set()  # unsuccessful setting keys in the current R/W window only
        self.pending = Queue(maxsize=1)
        self.generation = 0
        # v3 brokers strip RETAIN on a live forwarded publication. For remote
        # writes require v5 Retain As Published, not just rejection on reconnect.
        mqtt_writes = not cfg["read_only"] and not cfg["write_lock"]
        c = self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="srne_invertor_addon",
                                      protocol=mqtt.MQTTv5 if mqtt_writes else mqtt.MQTTv311)
        if cfg["mqtt_user"]:
            c.username_pw_set(cfg["mqtt_user"], cfg["mqtt_password"])
        c.will_set(self.availability, "offline", qos=1, retain=True)
        c.on_connect = self.on_connect
        c.on_connect_fail = self.on_connect_fail
        c.on_disconnect = self.on_disconnect
        c.on_message = self.on_message

    def start(self):
        # Retry the broker independently; serial diagnostics must still work.
        self.client.connect_async(self.cfg["mqtt_host"], self.cfg["mqtt_port"], keepalive=60)
        self.client.loop_start()

    def on_connect_fail(self, client, userdata):
        logging.warning("MQTT: broker inaccesibil la %s:%s; reîncerc.",
                        self.cfg["mqtt_host"], self.cfg["mqtt_port"])

    def disarm(self):
        with self.panel.lock:
            self.ready_for_commands.clear()
            self.generation += 1
            self.panel.revoke()
            self.mqtt_holds.clear()
            self.publish_mode()
            self.cancel_pending()

    def cancel_pending(self):
        try:
            cancelled = self.pending.get_nowait()
            if cancelled.key == "clear_faults":
                self.clearing_history.clear()
            self.report(f"{cancelled.key}: comandă anulată; nu am scris.")
        except Empty:
            pass

    def on_connect(self, client, userdata, flags, reason_code, properties):
        self.disarm()
        if reason_code != 0:
            logging.error("MQTT FAIL: %s (verifică brokerul și autentificarea; scrierile MQTT necesită un broker MQTT 5)", reason_code)
            return
        logging.info("MQTT OK: %s:%s", self.cfg["mqtt_host"], self.cfg["mqtt_port"])
        client.publish(self.availability, "offline", qos=1, retain=True)
        self.discovery_pending.set()
        if not self.cfg["read_only"] and not self.cfg["write_lock"]:
            client.subscribe(f"{self.base}/cmd/+", options=mqtt.SubscribeOptions(
                qos=0, retainAsPublished=True, retainHandling=2))

    def on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        self.disarm()
        logging.info("MQTT deconectat: %s", reason_code)

    def report(self, message, receipt=None):
        logging.info("Comandă: %s", message)
        with self.panel.lock:
            self.last_result, self.last_setting = f"{datetime.now():%H:%M:%S} — {message}", receipt
            if self.client.is_connected():
                self.client.publish(f"{self.base}/command_result", self.last_result, retain=False)
                if receipt is not None:
                    self.client.publish(f"{self.base}/setting_result", json.dumps(receipt), retain=False)

    def setting_receipt(self, request, setting, outcome):
        if outcome.status in ("refused", "unchanged", "adjusted", "unverified"):
            with self.panel.lock:
                # Never keep resending a failed write from an automation. Only
                # this MQTT menu in THIS lease is held, not the panel or a group.
                if request.lease and self.panel.active_lease() == request.lease:
                    self.mqtt_holds.add(request.key)
        self.report(outcome.message, outcome.event(setting, request))

    def on_message(self, client, userdata, msg):
        if self.cfg["read_only"] or self.cfg["write_lock"] or msg.retain or getattr(msg, "dup", False):
            logging.warning("Comandă MQTT ignorată (permisiuni, retain sau duplicat)")
            return
        try:
            if len(msg.payload) > 160:
                raise ValueError("Mesaj de comandă prea lung")
            prefix = f"{self.base}/cmd/"
            if not msg.topic.startswith(prefix):
                return
            key = msg.topic[len(prefix):]
            payload = msg.payload.decode("utf-8").strip()
            if key == "write_mode":
                if payload not in ("ON", "OFF"):
                    raise ValueError("Mod R/W: folosește ON sau OFF, fără retain.")
                self.set_access(payload == "ON", mqtt_request=True)
            else:
                self.submit(key, payload)
        except (ValueError, RuntimeError) as exc:
            self.report(str(exc))

    def fresh_sample(self):
        at, data = self.sample
        return data if time.monotonic() - at < freshness_limit(self.cfg) else {}

    def can_arm(self):
        return (not self.cfg["write_lock"] and self.ready_for_commands.is_set() and self.client.is_connected()
                and bool(self.fresh_sample().get("profile_eligible")))

    def publish_mode(self):
        # Caller holds panel.lock. Retain STATE only; LWT marks the switch unavailable.
        active = self.panel.active_lease()
        if not active and self.expiry_timer:
            self.expiry_timer.cancel()
            self.expiry_timer = None
        if self.client.is_connected():
            self.client.publish(f"{self.base}/write_mode", "ON" if active else "OFF", qos=1, retain=True)

    def expire(self, token):
        with self.panel.lock:
            if self.panel.lease == token and not self.panel.seconds(token):
                self.panel.set_mode(False, self.can_arm)
                self.mqtt_holds.clear()
                self.cancel_pending()
                self.publish_mode()

    def set_access(self, write, *, mqtt_request=False):
        with self.panel.lock:
            if mqtt_request and (self.cfg["read_only"] or self.cfg["write_lock"]):
                raise RuntimeError("Activarea prin MQTT este blocată.")
            if write and mqtt_request and self.can_arm() and self.panel.active_lease():
                self.publish_mode()  # ON is idempotent; don't keep a session alive via repeated ON
                return None
            reply = self.panel.set_mode(write, self.can_arm)
            self.mqtt_holds.clear()
            self.cancel_pending()
            if self.expiry_timer:
                self.expiry_timer.cancel()
            if write:
                self.expiry_timer = Timer(EDIT_SECONDS, self.expire, (reply["token"],))
                self.expiry_timer.daemon = True
                self.expiry_timer.start()
            self.publish_mode()
            logging.info("Acces panou: %s prin %s", "R/W temporar" if write else "R", "MQTT" if mqtt_request else "Ingress")
            return reply if not mqtt_request else None  # never publish a web credential

    def snapshot(self, lease=None):
        allowed = self.can_arm()
        seconds = self.panel.seconds(lease) if allowed else 0
        data = self.fresh_sample()
        with self.panel.lock:
            result, receipt = self.last_result, self.last_setting
        return {"data": data, "menu": catalog(self.cfg, data), "writable": bool(seconds), "can_unlock": allowed,
                "mode_on": bool(allowed and self.panel.active_lease()), "edit_seconds": seconds,
                "write_lock": self.cfg["write_lock"], "read_only": self.cfg["read_only"],
                "energy_voltage_mode": self.cfg["energy_voltage_mode"], "clearing_history": self.clearing_history.is_set(),
                "can_read_history": bool(data.get("profile_eligible") and not self.clearing_history.is_set()
                                         and time.monotonic() >= self.next_history_read),
                "mqtt": self.client.is_connected(), "result": result, "setting_result": receipt}

    def submit_panel(self, key, payload, lease):
        if key not in PANEL_COMMANDS:
            raise ValueError("Comandă de panou nepermisă.")
        self.enqueue(key, payload, lease, source="panel")

    def submit_import(self, change, lease):
        if change.command not in SETTINGS_BY_COMMAND:
            raise ValueError("Meniu nepermis la import.")
        self.enqueue(change.command, change.payload, lease, expected=change.expected, chemistry=change.chemistry, source="csv")

    def submit(self, key, payload):
        if self.cfg["read_only"]:
            raise RuntimeError("Comenzile MQTT sunt blocate.")
        self.enqueue(key, payload, self.panel.active_lease())

    def enqueue(self, key, payload, lease, expected=None, *, source="mqtt", chemistry=None):
        with self.panel.lock:
            if not self.can_arm() or not self.panel.seconds(lease):
                raise RuntimeError("Scrieri blocate: verifică R/W, profilul, USB și MQTT.")
            value = command_value(key, payload, self.cfg, source=source)
            if source == "mqtt":
                if key in self.mqtt_holds:
                    raise RuntimeError("Scriere MQTT suspendată pentru acest meniu până la închiderea ferestrei R/W.")
                if setting := LCD_BY_COMMAND.get(key):
                    sample = self.fresh_sample()
                    chemistry = sample.get("bat_type_code") if setting.needs_pack else None
                    if reason := setting.profile_error(sample.get("bat_nominal_volt_v"), chemistry, value):
                        raise ValueError(reason)
                    expected = setting.observed_word(sample.get(setting.field))  # FC03 compare-and-set, not rounding
            if key == "clear_faults":
                if reason := clear_blocked(self.fresh_sample().get("protocol_version_raw"), self.cfg["fault_history_clear_map"]):
                    raise RuntimeError(reason)
                if self.clearing_history.is_set():
                    raise RuntimeError("Ștergerea istoricului este deja în curs; așteaptă rezultatul recitirii.")
                if self.fresh_sample().get("fault_clear_held"):
                    raise RuntimeError("Ștergere suspendată după ACK. Recitește istoricul; nu am repetat scrierea.")
                self.clearing_history.set()  # mark busy before handing over to the serial owner
            try:
                self.pending.put_nowait(Request(key, value, self.generation, time.monotonic() + 15, lease,
                                                expected=expected, chemistry=chemistry, source=source))
            except Full:
                if key == "clear_faults":
                    self.clearing_history.clear()
                raise RuntimeError("Altă comandă așteaptă deja.") from None

    def permits(self, request):
        with self.panel.lock:
            if request.source == "mqtt" and (self.cfg["read_only"] or request.key in self.mqtt_holds
                    or MQTT_TARGET.get(request.key) not in self.cfg["mqtt_write_allowlist"]):
                return False
            return (self.can_arm() and self.generation == request.generation and time.monotonic() < request.deadline
                    and bool(self.panel.seconds(request.lease)))

    def request_history_read(self):
        # Ingress only, including strict read-only. Use the same single serial owner,
        # but this request never installs a write guard or grants a lease.
        with self.panel.lock:
            now = time.monotonic()
            if not self.fresh_sample().get("profile_eligible"):
                raise RuntimeError("Așteaptă date seriale recente de la profilul compatibil.")
            if now < self.next_history_read or self.clearing_history.is_set():
                raise RuntimeError("Așteaptă citirea în curs sau cele 30 s dintre două recitiri.")
            try:
                self.pending.put_nowait(Request("read_history", 0, self.generation, now + 15, source="panel"))
            except Full:
                raise RuntimeError("Altă comandă așteaptă deja.") from None
            self.next_history_read = now + 30

    def wait_command(self, timeout):
        try:
            return self.pending.get(timeout=timeout)
        except Empty:
            return None

    def publish(self, data, product_info):
        identity = PanelSession.device(product_info, self.generation)[1:]
        previous = self.sample[1]
        if previous and (self.sample_device != identity or not self.fresh_sample()):
            self.disarm()
        data["profile_eligible"] = supported_profile(product_info)
        data["profile_model"] = MODEL if data["profile_eligible"] else None
        data["mqtt_controls_allowed"] = data["profile_eligible"] and not self.cfg["read_only"] and not self.cfg["write_lock"]
        with self.panel.lock:
            active = self.panel.active_lease() is not None
            data["mqtt_held_commands"] = sorted(self.mqtt_holds) if active else []
        data["panel_writable"] = active  # poll-time snapshot; write_mode is the live state
        data["panel_access"] = "R/W temporar" if active else "Doar citire"
        self.sample_device = identity
        self.sample = (time.monotonic(), dict(data))
        if not self.client.is_connected():
            logging.warning("Citire Modbus OK, dar MQTT neconectat")
            return
        if product_info.get("serial_number"):
            link = data.get("bms_link", "unknown")
            chemistry = data.get("bat_type_code")
            lf09 = chemistry == 9
            if self.discovery_pending.is_set() or lf09 != self.discovered_lf09:
                self.discovery_pending.clear()
                publish_discovery(self.client, self.cfg, product_info, link, chemistry=chemistry)
                with self.panel.lock:
                    self.publish_mode()
            elif link != self.discovered_bms_link:
                publish_discovery(self.client, self.cfg, product_info, link, battery_only=True)
            self.discovered_bms_link, self.discovered_lf09 = link, lf09
        if data["profile_eligible"] and not self.cfg["write_lock"]:
            self.ready_for_commands.set()
        else:
            self.ready_for_commands.clear()
        self.client.publish(f"{self.base}/state", json.dumps(data), retain=False)
        self.client.publish(self.availability, "online", qos=1, retain=True)

    def offline(self):
        self.sample = (0, {})
        self.disarm()
        self.discovery_pending.set()
        if self.client.is_connected():
            self.client.publish(self.availability, "offline", qos=1, retain=True)

    def stop(self):
        self.offline()
        self.client.disconnect()
        self.client.loop_stop()


def poll_session(mb, bridge, cfg):
    product_info = None
    slow_data = {}
    slow_day = slow_serial = None
    battery_energy = BatteryEnergy()
    grid_meter = GridImportMeter()
    backup = BackupSupply()
    year_base = YEAR_BASES[cfg["rtc_year_mode"]]
    history = FaultHistory(mb, year_base, clear_map=cfg["fault_history_clear_map"])
    survey = DiagnosticSurvey() if cfg["read_extended_diagnostics"] else None
    protocol_word = None
    next_slow = next_fault = next_protocol = 0
    thresholds, refresh_lcd = {}, False
    previous_codes = previous_bms_status = None

    while True:
        start = time.monotonic()
        data = read_fast(mb, retry_dc=product_info is not None, year_base=year_base,
                         recover_grid=supported_profile(product_info or {}))
        if data is None:
            raise serial.SerialException("Fără date FC03 la 0x0100; verifică portul USB-B, adresa și masterul unic")
        logging.info("FC03 OK: SOC=%s%% Vbat=%s V, PV=%s V", data["battery_soc"],
                     data["battery_voltage"], data["pv_voltage"])
        if product_info is None or not all(product_info.get(k) for k in ("serial_number", "model_code", "fw_app_version", "fw_boot_version")):
            updated = {**(product_info or {}), **{k: v for k, v in read_product_info(mb).items() if v}}
            if updated != product_info:
                bridge.discovery_pending.set()
            product_info = updated
        if not product_info.get("serial_number"):
            logging.warning("Serie necitită (0x0035): amân discovery, reîncerc; continui telemetria.")

        eligible = supported_profile(product_info)
        if start >= next_protocol:
            raw = read_revision(mb)
            if next_protocol == 0 or raw != protocol_word:
                word = f"{raw} (0x{raw:04X})" if raw is not None else "necitit"
                logging.info("Protocol RS485: FC03 0x001C × 1 → %s", word)
            protocol_word = raw
            next_protocol = start + (cfg["slow_poll_interval"] if version_text(raw) else 60)
        revision = protocol_word if eligible else None  # version counters are not global across SRNE models
        history.observe_revision(revision)
        data.update(product_info, protocol_version_raw=protocol_word, protocol_version=version_text(protocol_word),
                    fault_clear_blocked=clear_blocked(revision, cfg["fault_history_clear_map"]))
        dc = data.pop("_dc_variant", None)
        if revision not in MODERN_MAPS:
            data.pop("pv_total_power", None)  # 010A is a controller command in the July edition; 0109 remains live
            data.pop("pv_to_grid_today_kwh", None)  # F02C is reserved in the July V1.7 table
        data["rtc_year_base"] = year_base
        day = data.get("rtc_day")
        serial_number = product_info.get("serial_number")
        if serial_number != slow_serial:
            thresholds = {}  # Vref inputs must belong to this unit as well
        if (day and day != slow_day) or serial_number != slow_serial:
            # The slots moved or the unit changed. Don't label yesterday's cached
            # values as today's history while the next slow read is pending.
            slow_data = {}
            next_slow = 0
        data.update(slow_data)
        data.update(read_panel(mb))
        diagnostics = survey is not None and eligible and data.get("bat_nominal_volt_v") == 24
        if diagnostics:
            survey.select(revision)
            data["register_diagnostics"] = survey.rows.copy()
            if dc and len(dc) == 4:
                data["register_diagnostics"]["0103"] = dc_observations(dc, revision)
        # Replace, never merge, the last P05 snapshot. In R/W external LCD/BMS
        # changes become visible at the fast poll rate. Even if the lease ends
        # mid-command, refresh the whole group once (08 may change many fields).
        editing = refresh_lcd or bridge.panel.active_lease() is not None
        if editing:
            thresholds = read_lcd_thresholds(mb, data)
        refresh_lcd = False
        data.update(thresholds)
        cutoff = thresholds.get("bat_stop_soc_raw")
        if revision in MODERN_MAPS and cutoff is not None and cutoff <= 100:
            data["bat_dischg_stop_soc"] = cutoff  # earlier tables describe packed cutoffs, greyed out
        # Two LCD menus and the live fault slots from the same poll, not cached P10.
        faults = data.get("fault_codes_raw")
        if eligible:
            data.update(read_bms_state(mb, BLOCKS, faults, revision))
        else:
            data.update(provenance(None, None, faults))
        if data["bms_loop_status"] != previous_bms_status:
            previous_bms_status = data["bms_loop_status"]
            if previous_bms_status:
                logging.info("BMS: %s", previous_bms_status)
        max_gap = freshness_limit(cfg)
        conversion = {"mode": cfg["energy_voltage_mode"], "max_gap": max_gap, "now": data.pop("_vbat_at", None)}
        battery_energy.apply(data, **conversion)
        if eligible:
            grid_meter.apply(data, lambda: mb.read_registers(*BLOCKS["grid_import_totals"]), **conversion,
                             rebuild=cfg["ac_import_rebuild_from_history"], offset_kwh=cfg["ac_import_offset_kwh"],
                             efficiency_pct=cfg["ac_charger_efficiency_pct"], history_day=slow_day)
            if grid_meter.waiting_history:
                next_slow = min(next_slow, start + 60)  # recover missing pairs without waiting an hour
        else:
            data["neighbor_meter_status"] = "Index indisponibil: profil HF neidentificat (serie, cod model și APP necesare)."
        ac_at = data.pop("_ac_at", None)
        data["ac_load_source"] = ac_load_source(data, ac_at, max_gap)
        backup.apply(data, max_gap, sampled_at=ac_at)
        if history.latest is not None:
            data.update(history.state())
        bridge.publish(data, product_info)

        # Optional history and settings must not delay the first live sample.
        if start >= next_slow:
            slow_data = read_slow(mb)
            slow_day, slow_serial = day, serial_number
            if not editing:
                thresholds = read_lcd_thresholds(mb, data)
            delay = cfg["slow_poll_interval"]
            if eligible and not {"bat_float_chg_volt_v", "bat_over_dischg_volt_v"} <= thresholds.keys():
                delay = min(delay, 60)  # don't wait an hour to establish Vref after a transient P05 timeout
            next_slow = time.monotonic() + delay
        codes = data.get("fault_codes_raw")
        changed = codes is not None and codes != previous_codes
        if codes is not None:
            previous_codes = codes
        if history.latest is None or start >= next_fault or changed:
            scan = history.refresh()
            next_fault = start + (60 if scan.needs_retry else cfg["slow_poll_interval"])

        if diagnostics and not editing and bridge.panel.active_lease() is None:
            survey.step(mb, time.monotonic(), cfg["slow_poll_interval"])  # optional FC03, after live publication
        request = bridge.wait_command(max(0, start + cfg["poll_interval"] - time.monotonic()))
        if request is not None and request.key == "read_history":
            if (request.generation != bridge.generation or time.monotonic() >= request.deadline
                    or not bridge.fresh_sample().get("profile_eligible")):
                bridge.report("Recitire expirată; nu am scris.")
            else:
                scan = history.refresh()  # FC03 only, works with write_lock: true
                result = f"{len(scan.records)} înregistrări" + ("" if scan.complete else " în pozițiile lizibile")
                bridge.report(f"Istoric recitit: {result} ({scan.coverage}). Fără scriere.")
                next_fault = time.monotonic() + (60 if scan.needs_retry else cfg["slow_poll_interval"])
            continue
        if request is not None:
            mb.write_guard = partial(bridge.permits, request)
            try:
                perform_command(mb, bridge, request, history)
            except (OSError, TTYError):
                msg = "Legătură serială pierdută. Comanda nu este confirmată și nu se retrimite."
                setting = SETTINGS_BY_COMMAND.get(request.key)
                if setting is not None:
                    bridge.setting_receipt(request, setting, SettingResult("unverified", msg))
                else:
                    bridge.report(msg)
                raise
            finally:
                mb.write_guard = deny_write
                if request.key == "clear_faults":
                    bridge.clearing_history.clear()
            if request.key == "clear_faults" and history.latest is None:
                next_protocol = next_fault = 0  # 001C may have changed during the preflight
            elif request.key == "clear_faults" and history.latest.needs_retry:
                next_fault = 0
            refresh_lcd = request.key in LCD_BY_COMMAND
            # Poll immediately: selectors, counters and active faults reflect
            # new reads, never the desired payload or a stale slow-poll cache.


def deny_write():
    return False


def main():
    cfg = load_config()
    logging.basicConfig(level=cfg["log_level"], stream=sys.stdout,
                        format="%(asctime)s [%(levelname)s] %(message)s")
    logging.info("SRNE Invertor Modbus v3.7.2 | port=%s baud=%s 8N1 slave=%s mqtt_read_only=%s write_lock=%s | state=%s/state",
                 cfg["serial_port"], cfg["baud_rate"], cfg["modbus_address"], cfg["read_only"], cfg["write_lock"], cfg["mqtt_topic_prefix"])
    mb = ModbusRTU(cfg["serial_port"], cfg["baud_rate"], cfg["modbus_address"], read_only=cfg["write_lock"], write_guard=deny_write)
    bridge = MqttBridge(cfg)
    panel_server = start_ingress(bridge)
    try:
        bridge.start()
        while True:
            try:
                mb.connect()
                poll_session(mb, bridge, cfg)
            except (OSError, TTYError) as exc:  # unplug, busy/missing port
                bridge.offline()
                logging.error("Serial: %s. Reîncerc același port în 15 s.", exc)
            finally:
                mb.disconnect()
            time.sleep(15)
    finally:
        bridge.stop()
        panel_server.shutdown()
        panel_server.server_close()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        main()
    except KeyboardInterrupt:
        pass
