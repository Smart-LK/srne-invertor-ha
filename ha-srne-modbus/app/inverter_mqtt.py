#!/usr/bin/env python3
"""
inverter_mqtt.py v3.1.0 - SRNE Invertor Modbus RTU -> MQTT -> Home Assistant
===========================================================================
Dispozitiv testat: Easun ISI Max II 3.6kW/24V = SRNE HF2450S80H
  Firmware: APP V6.64 (Jun 2022)
  Boot V2.01  |  HW V2.00  |  ProductType: 4 = All-in-one solar charger

Interfata: Port USB-B (mufa patrata) -> CH340 -> /dev/ttyUSB*
Protocol:  Modbus RTU, addr=1, 9600 8N1. FC03 implicit; FC06/FC16 numai cu read_only=false.

===============================================================================
REGISTER MAP CONFIRMAT (scan complet 2026-05-03, protocol v1.96)
===============================================================================

FAST POLL (poll_interval, default 30s):
  P01 0x0100 x 15: SOC, Vbat, Ibat(signed), Vpv1, Ipv1, Ppv1, ChargeState@010B
  P02 0x0210 x 16: MachineState(v1.96)=5=Inverter, AC data
  P02 0x0204 x 31: RTC + Temp DC/AC/Trafo (SINGURUL mod pt temperaturi!)
  P02 0x0204 x 4:  CurrFaultCode
  P09 0xF02C x 8:  BatChgToday(Ah), BatDchgToday(Ah), PvToday, LoadToday
  P09 0xF034 x 8:  BatChgTotal(Ah 32-bit), BatDchgTotal, PvTotal, LoadTotal
  P09 0xF03C x 6:  InvWorkToday(min)

SLOW POLL (slow_poll_interval, default 3600s):
  P09 0xF000 x 28: PV/BatChg/BatDchg/GridChg 7 zile
  P09 0xF01C x 11: Load energy 7 zile (confirmat)
  P09 0xF04A x 2:  InvWorkTotal(h), GridWorkTotal(h)
  P05 0xE000 x 5:  BatModel (type, cap, volt, pv chg max)
  P05 0xE005 x 10: Bat voltage thresholds (OverVolt...DischgLimit)
  P05 0xE00F x 16: Bat timers/SOC (E00F-E01E), E01F+ -> exception!
  P07 0xE200 x 10: OutputPriority@E204, VoltSet, FreqSet
  P07 0xE20A x 10: MaxChgCurr, ChgSourcePriority@E20F
  P07 0xE214 x 8:  BMS settings (pana la E21B), E21C+ -> exception!
  P10 0xF800+:     Fault records (32 x 16 regs), citit startup + 1/zi

DEVICE CONTROL (write, confirmat):
  0xDF00: Power on(1)/off(0)
  0xDF02: Clear stats(0xBB), Clear fault history(0xCC)
  0xDF0D: Equalize charge (1)
  0x020C-020E: RTC sync
  0xE204: Output priority (0=Solar, 1=Line, 2=SBU)
  0xE20F: Chg source priority (0=PV prio, 1=AC prio, 2=Hybrid, 3=PV only)

NOT AVAILABLE pe HF2450S80H:
  0x010F-0x0111: Pv2 -> exception_0x02
  0x0220+ standalone: Temps -> exception (doar via 0x0204 x 31)
  E01F-E04D: Timed chg/dischg -> exception
  E21C-E221: -> exception
  E400-E437: Grid connection -> exception (off-grid model)

===============================================================================
HA Energy Dashboard:
  pv_energy_total_kwh, load_energy_total_kwh  (total_increasing, device_class=energy)
  battery_charge_total_kwh, battery_discharge_total_kwh  <- NOU v3.0.1
    Calculat: Ah * Vref / 1000
    Vref prioritate:
      1. media(bat_float_chg_volt_v E009, bat_over_dischg_volt_v E00D)
         Ex: (31.6V + 27.0V) / 2 = 29.3V pt 9S LiFePO4
      2. BAT_TYPE_VNOM[bat_type_code]: N celule x Vcell_nominal
         LiFePO4 x9 = 9 * 3.2V = 28.8V
      3. bat_nominal_volt_v (E003): sistemul nominal 12/24/48V

  Senzorii Ah (battery_charge_total_ah, battery_discharge_total_ah)
  NU apar in HA Energy Dashboard (Ah nu este unitate de energie).
  Sunt pastrati pentru afisarea valorii exacte in Ah.
  Senzorul diagnostic battery_v_ref_v arata Vref folosita.

MQTT Write Commands (publica la srne/cmd/TOPIC):
  srne/cmd/output_priority -> 0/1/2 (solar/line/sbu)
  srne/cmd/chg_source      -> 0/1/2/3
  srne/cmd/power_on, power_off, clear_faults, clear_stats, equalize -> 1

Changelog:
  v3.0.1 - FIX: adaugat battery_charge_total_kwh si battery_discharge_total_kwh
           (device_class=energy, unit=kWh, state_class=total_increasing)
           Vref = media(bat_float_chg_volt_v E009, bat_over_dischg_volt_v E00D)
           Fallback 1: BAT_TYPE_VNOM[bat_type_code] (N celule x V_nominala)
           Fallback 2: bat_nominal_volt_v (E003 - ultimul resort)
           Adaugat senzor diagnostic battery_v_ref_v
           Adaugat BAT_TYPE_VNOM lookup dict
  v3.0.0 - Scan complet 2026-05-03, implementare finala
  v2.0.0 - Rewrite complet dupa scan 2026-05-02
  v1.0.0 - Initial

Autor: Smart-LK / Claude Sonnet, mai 2026
"""

import json
import logging
import signal
import struct
import sys
import time
from datetime import datetime
from pathlib import Path
from threading import Event, Lock

# On Linux, tcflush (pyserial.reset_input_buffer) can raise termios.error,
# not OSError, when a USB cable is pulled between two reads.
try:
    from termios import error as TTYError
except ImportError:
    TTYError = OSError

import paho.mqtt.client as mqtt
import serial

# --- Config -------------------------------------------------------------------

DEFAULTS = {
    "serial_port":         None,
    "baud_rate":           9600,
    "read_only":           True,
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
    return cfg


with Path(__file__).with_name("smx_ii_24v.json").open() as f:
    BLOCKS = json.load(f)["fc03_blocks"]  # start, count (FC03)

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
def _u32(lo, hi): return (hi << 16) | lo
def _dec_str(regs): return ''.join(chr(r&0xFF) if 32<=r&0xFF<127 else '' for r in regs).strip()
def _is_unset(v): return v == 0x7FFF

# --- Receive with slave address filter ----------------------------------------

def _recv_slave_frame(ser, slave_addr: int, expected_regs: int, timeout=3.0):
    """Citeste frame Modbus valid de la slave_addr. Ignora alti slavi de pe bus."""
    buf = bytearray(); start = time.monotonic(); ignored = 0
    while time.monotonic() - start < timeout:
        c = ser.read(256)
        if c: buf.extend(c)
        i = 0
        while i < len(buf):
            if buf[i] != slave_addr: ignored += 1; i += 1; continue
            rest = buf[i:]
            if len(rest) >= 3 and rest[1] == 3:
                bc = rest[2]
                if bc != expected_regs * 2: i += 1; continue
                tot = 3 + bc + 2
                if len(rest) < tot: break
                frame = bytes(rest[:tot])
                if struct.unpack("<H", frame[-2:])[0] == _crc16(frame[:-2]):
                    if ignored > 0: logging.debug(f"Bus: ignorat {ignored}b")
                    return frame, False
                i += 1; continue
            if len(rest) >= 5 and rest[1] == 0x83:
                frame = bytes(rest[:5])
                if struct.unpack("<H", frame[-2:])[0] == _crc16(frame[:-2]):
                    if ignored > 0: logging.debug(f"Bus: ignorat {ignored}b")
                    return frame, True
                i += 1; continue
            i += 1
    if ignored > 0: logging.debug(f"Bus: ignorat {ignored}b (timeout)")
    return None, False

# --- Modbus RTU ---------------------------------------------------------------

class ModbusRTU:
    def __init__(self, port, baudrate=9600, device_addr=1, *, read_only=True):
        self.port = port
        self.device_addr = device_addr
        self.read_only = read_only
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

    def _send(self, frame):
        if self._ser is None:
            raise serial.PortNotOpenError()
        self._ser.reset_input_buffer()
        time.sleep(0.06)
        self._ser.write(frame)

    def read_registers(self, reg: int, cnt: int) -> list | None:
        if not 1 <= cnt <= 32:
            raise ValueError("FC03: sunt permise blocuri de 1–32 registre")
        with self._lock:
            self._send(_fc03(self.device_addr, reg, cnt))
            frame, is_exc = _recv_slave_frame(self._ser, self.device_addr, cnt)
        if frame is None:
            logging.warning(f"Timeout FC03 0x{reg:04X}x{cnt}"); return None
        if is_exc:
            logging.warning(f"Exception FC03 0x{reg:04X}: 0x{frame[2]:02X}"); return None
        return [struct.unpack(">H", frame[3+i*2:5+i*2])[0] for i in range(cnt)]

    def _write(self, frame: bytes, expected_ack: bytes) -> bool:
        if self.read_only:
            logging.warning("Scriere blocată (read_only)")
            return False
        with self._lock:
            self._send(frame)
            ack = self._ser.read(8)
        # FC06 echoes the request; FC16 acknowledges the address and count.
        ok = ack == expected_ack
        logging.info("FC%02X 0x%04X: %s", frame[1], int.from_bytes(frame[2:4], "big"),
                     "confirmat" if ok else "fără confirmare validă")
        return ok

    def write_register(self, reg: int, val: int) -> bool:
        frame = _fc06(self.device_addr, reg, val)
        return self._write(frame, frame)

    def write_registers(self, reg: int, values: list) -> bool:
        frame = _fc16(self.device_addr, reg, values)
        ack = frame[:6]
        return self._write(frame, ack + struct.pack("<H", _crc16(ack)))

    def read_rtc(self) -> datetime | None:
        r = self.read_registers(0x020C, 3)
        if not r: return None
        try:
            r0,r1,r2=r
            return datetime((r0>>8)+2002, r0&0xFF, r1>>8, r1&0xFF, r2>>8, r2&0xFF)
        except: return None

    def sync_rtc(self) -> bool:
        inv = self.read_rtc(); now = datetime.now()
        if inv is None:
            logging.warning("RTC check: nu pot citi; fără scriere"); return False
        drift = abs((now-inv).total_seconds())
        logging.info(f"RTC check: inv={inv.strftime('%H:%M:%S')} sys={now.strftime('%H:%M:%S')} drift={drift:.0f}s")
        if drift > 60:
            logging.info(f"RTC sync -> {now.strftime('%Y-%m-%d %H:%M:%S')}")
            return self._write_rtc(now)
        logging.info("RTC ok, fara sync"); return False

    def _write_rtc(self, dt: datetime) -> bool:
        yy = dt.year - 2002
        return self.write_registers(0x020C, [
            (yy<<8)|dt.month, (dt.day<<8)|dt.hour, (dt.minute<<8)|dt.second])

# --- Enums --------------------------------------------------------------------

CHARGE_STATE = {0:"Off", 1:"Quick charge", 2:"Const voltage",
                4:"Float", 6:"Li activate", 8:"Full"}

MACHINE_STATE_V196 = {  # la 0x0210, confirmat pe HF2450S80H
    0:"Init", 1:"Standby", 2:"AC power", 3:"Inverter", 4:"AC power",
    5:"Inverter operation", 6:"Inv->AC", 7:"AC->Inv",
    8:"Bat activate", 9:"Manual shutdown", 10:"Fault",
}

BATTERY_TYPE = {
    0:"User define", 1:"SLD", 2:"FLD", 3:"GEL",
    4:"LiFePO4 x14", 5:"LiFePO4 x15", 6:"LiFePO4 x16",
    7:"LiFePO4 x7",  8:"LiFePO4 x8",  9:"LiFePO4 x9",
    10:"Ternary x7", 11:"Ternary x8", 12:"Ternary x13", 13:"Ternary x14",
}

# Tensiunea nominala a pack-ului (V) per tip baterie.
# LiFePO4:  3.2 V/celula nominal (punct de repaus ~50% SOC)
# Ternary:  3.6 V/celula nominal
# Folosit ca fallback in calculul kWh din Ah, daca registrii de tensiune
# float/overdischarge nu sunt inca disponibili in slow_cache.
BAT_TYPE_VNOM = {
    4:  14 * 3.2,   # LiFePO4 x14 = 44.8V  (sistem 48V)
    5:  15 * 3.2,   # LiFePO4 x15 = 48.0V  (sistem 48V)
    6:  16 * 3.2,   # LiFePO4 x16 = 51.2V  (sistem 48V)
    7:   7 * 3.2,   # LiFePO4 x7  = 22.4V  (sistem 24V)
    8:   8 * 3.2,   # LiFePO4 x8  = 25.6V  (sistem 24V)
    9:   9 * 3.2,   # LiFePO4 x9  = 28.8V  (sistem 24V) <- sistemul nostru
    10:  7 * 3.6,   # Ternary x7  = 25.2V  (sistem 24V)
    11:  8 * 3.6,   # Ternary x8  = 28.8V  (sistem 24V)
    12: 13 * 3.6,   # Ternary x13 = 46.8V  (sistem 48V)
    13: 14 * 3.6,   # Ternary x14 = 50.4V  (sistem 48V)
}

OUTPUT_PRIORITY = {0:"Solar", 1:"Line", 2:"SBU"}
CHG_SOURCE = {0:"PV priority", 1:"AC priority", 2:"Hybrid", 3:"PV only"}

FAULT_CODES = {
    1:"Bat overvoltage",   2:"Bat undervoltage",
    3:"Bat discharge overcurrent", 4:"Load short",
    5:"Bat overtemperature", 6:"Bat undertemperature",
    7:"Inv overvoltage",   8:"Inv undervoltage",
    9:"Inv overcurrent",  10:"Bus overvoltage",
    11:"Bus undervoltage",12:"Inv overload",
    13:"Fan fault",       14:"PV overvoltage",
    15:"PV overcurrent",  16:"Bat reverse",
    17:"Bat temp sensor", 18:"Inv output short",
    19:"Grid overvoltage",20:"Grid undervoltage",
    21:"Grid over-freq",  22:"Grid under-freq",
    23:"Output inconsistency", 24:"Output imbalance",
}

# --- Battery Vref calculator --------------------------------------------------

def compute_bat_v_ref(data: dict) -> tuple[float, str]:
    """
    Calculeaza tensiunea de referinta (Vref) pentru conversia Ah -> kWh.

    Prioritate:
    1. Media dintre tensiunea de float (E009) si tensiunea de over-discharge (E00D).
       Reprezinta tensiunea medie reala de operare a pack-ului.
       Exemplu 9S LiFePO4: (31.6V + 27.0V) / 2 = 29.3V

    2. Tensiunea nominala din tipul bateriei (BAT_TYPE_VNOM):
       N celule x V_nominala/celula (LiFePO4: 3.2V, Ternary: 3.6V)
       Exemplu LiFePO4 x9: 9 * 3.2V = 28.8V

    3. bat_nominal_volt_v (E003): selectia sistemului (12/24/48V).
       Cel mai putin precis, ultimul resort.

    Returneaza (v_ref, sursa) unde sursa e un string descriptiv pentru log.
    """
    v_float = data.get('bat_float_chg_volt_v', 0)
    v_od    = data.get('bat_over_dischg_volt_v', 0)
    bt      = data.get('bat_type_code', -1)
    v_nom   = data.get('bat_nominal_volt_v', 24)

    if v_float > 0 and v_od > 0:
        v_ref = round((v_float + v_od) / 2, 2)
        src   = f"media float({v_float}V) + OD({v_od}V) = {v_ref}V"
    elif bt in BAT_TYPE_VNOM:
        v_ref = round(BAT_TYPE_VNOM[bt], 2)
        src   = f"tip {BATTERY_TYPE.get(bt, bt)} = {v_ref}V"
    else:
        v_ref = float(v_nom)
        src   = f"E003 nominal = {v_nom}V (fallback)"

    return v_ref, src

# --- Parse functions ----------------------------------------------------------

def parse_p01_dc(regs: list) -> dict:
    """P01 0x0100 x 15. Max 15 regs! ChargeState la 0x010B."""
    def r(a): return regs[a-0x0100] if 0<=a-0x0100<len(regs) else 0
    ibat=_s16(r(0x0102)); cs=r(0x010B)&0xFF
    return {
        "battery_soc":              r(0x0100)&0xFF,
        "battery_voltage":          round(r(0x0101)*0.1, 1),
        "battery_current":          round(ibat*0.1, 1),
        "pv_voltage":               round(r(0x0107)*0.1, 1),
        "pv_current":               round(r(0x0108)*0.1, 1),
        "pv_power":                 r(0x0109),
        "pv_total_power":           r(0x010A),
        "total_charge_power":       r(0x010E),
        "battery_charge_step":      CHARGE_STATE.get(cs, f"?({cs})"),
        "battery_charge_step_code": cs,
    }


def parse_p02_ac_v196(regs: list) -> dict:
    """P02 0x0210 x 16. MachineState v1.96, confirmat pe HF2450S80H."""
    def r(a): return regs[a-0x0210] if 0<=a-0x0210<len(regs) else 0
    ms=r(0x0210)&0xFF; pac=r(0x021B); pap=r(0x021C)
    return {
        "machine_state":        MACHINE_STATE_V196.get(ms, f"?({ms})"),
        "machine_state_code":   ms,
        "grid_voltage":         round(r(0x0213)*0.1, 1),
        "grid_frequency":       round(r(0x0215)*0.01, 2),
        "ac_output_voltage":    round(r(0x0216)*0.1, 1),
        "ac_output_current":    round(r(0x0219)*0.1, 1),
        "ac_output_frequency":  round(r(0x0218)*0.01, 2),
        "ac_active_power":      pac,
        "ac_apparent_power":    pap,
        "power_factor":         round(pac/pap, 3) if pap else 0.0,
        "load_ratio":           r(0x021F),
        "line_chg_current":     round(r(0x021E)*0.1, 1),
    }


def parse_p02_old_temps(regs: list) -> dict:
    """P02 0x0204 x 31. SINGURUL mod de citire temperaturi pe HF2450S80H."""
    def r(a): return regs[a-0x0204] if 0<=a-0x0204<len(regs) else 0
    r0,r1,r2=r(0x020C),r(0x020D),r(0x020E)
    try: rtc=f"{(r0>>8)+2002:04d}-{r0&0xFF:02d}-{r1>>8:02d}T{r1&0xFF:02d}:{r2>>8:02d}:{r2&0xFF:02d}"
    except: rtc="invalid"
    return {
        "rtc_datetime":     rtc,
        "temp_dc_side":     round(_s16(r(0x0220))*0.1, 1),
        "temp_ac_side":     round(_s16(r(0x0221))*0.1, 1),
        "temp_transformer": round(_s16(r(0x0222))*0.1, 1),
    }


def parse_f02c(regs: list) -> dict:
    def r(i): return regs[i] if i<len(regs) else 0
    return {
        "pv_to_grid_today_kwh":       round(r(0)*0.1, 1),
        "battery_charge_today_ah":    r(1),
        "battery_discharge_today_ah": r(2),
        "pv_energy_today_kwh":        round(r(3)*0.1, 1),
        "load_energy_today_kwh":      round(r(4)*0.1, 1),
        "operating_days_total":       r(5),
    }


def parse_f034(regs: list) -> dict:
    def r(i): return regs[i] if i<len(regs) else 0
    return {
        "battery_charge_total_ah":    _u32(r(0),r(1)),
        "battery_discharge_total_ah": _u32(r(2),r(3)),
        "pv_energy_total_kwh":        round(_u32(r(4),r(5))*0.1, 1),
        "load_energy_total_kwh":      round(_u32(r(6),r(7))*0.1, 1),
    }


def parse_f000_history(regs: list) -> dict:
    def r(i): return regs[i] if i<len(regs) else 0
    result={}; labels=["yesterday","2d_ago","3d_ago","4d_ago","5d_ago","6d_ago","7d_ago"]
    for i,lbl in enumerate(labels):
        result[f"pv_energy_{lbl}_kwh"] = round(r(i)*0.1, 1)
        result[f"bat_chg_{lbl}_ah"]    = r(7+i)
        result[f"bat_dischg_{lbl}_ah"] = r(14+i)
    return result


def parse_f01c_history(regs: list) -> dict:
    def r(i): return regs[i] if i<len(regs) else 0
    result={}; labels=["yesterday","2d_ago","3d_ago","4d_ago","5d_ago","6d_ago","7d_ago"]
    for i,lbl in enumerate(labels):
        result[f"load_energy_{lbl}_kwh"] = round(r(i)*0.1, 1)
    return result


def parse_f03c(regs: list) -> dict:
    def r(i): return regs[i] if i<len(regs) else 0
    return {
        "grid_charge_today_ah": r(0),
        "grid_load_today_kwh":  round(r(1)*0.1, 1),
        "inv_work_today_min":   r(2),
        "grid_work_today_min":  r(3),
    }


def parse_battery_settings(r1, r2, r3) -> dict:
    """P05. Praguri in sistem 12V x 0.1, scalate cu (Vnom/12)."""
    result={}
    if r1 and len(r1)>=5:
        bat_v=r1[3]; bt=r1[4]
        result.update({
            "bat_pv_chg_max_a":   r1[1],
            "bat_nominal_cap_ah": r1[2],
            "bat_nominal_volt_v": bat_v,
            "bat_type_code":      bt,
            "bat_type":           BATTERY_TYPE.get(bt, f"?({bt})"),
        })
    else: bat_v=24
    vf = bat_v/12.0 if (r1 and r1[3]>0) else 2.0
    if r2 and len(r2)>=10:
        vn=["bat_over_volt_v","bat_chg_limit_volt_v","bat_const_chg_volt_v",
            "bat_improve_chg_volt_v","bat_float_chg_volt_v",
            "bat_improve_chg_back_volt_v","bat_over_dischg_back_volt_v",
            "bat_under_volt_v","bat_over_dischg_volt_v","bat_dischg_limit_volt_v"]
        for i,name in enumerate(vn):
            result[name] = round(r2[i]*0.1*vf, 1)
    if r3 and len(r3)>=4:
        result.update({
            "bat_dischg_stop_soc":      r3[0],
            "bat_overdischg_delay_s":   r3[1],
            "bat_const_chg_time_min":   r3[2],
            "bat_improve_chg_time_min": r3[3],
        })
    return result


def parse_inverter_settings(ri1, ri2, ri3) -> dict:
    """P07. Confirmat pana la E21B. E21C+ exception. Filtru 0x7FFF."""
    result={}
    if ri1 and len(ri1)>=10:
        op=ri1[4]
        result.update({
            "output_priority_code": op,
            "output_priority":      OUTPUT_PRIORITY.get(op, f"?({op})"),
            "output_volt_set_v":    round(ri1[8]*0.1, 1),
            "output_freq_set_hz":   round(ri1[9]*0.01, 2),
        })
    if ri2 and len(ri2)>=10:
        mc=ri2[0]; cs=ri2[5]
        result.update({
            "max_chg_current_a":        round(mc*0.1,1) if not _is_unset(mc) else None,
            "chg_source_priority_code": cs,
            "chg_source_priority":      CHG_SOURCE.get(cs, f"?({cs})"),
        })
    if ri3 and len(ri3)>=8:
        bms=ri3[7]
        if not _is_unset(bms): result["bms_protocol"]=bms
    return {k:v for k,v in result.items() if v is not None}


def read_fault_records(mb: ModbusRTU) -> list | None:
    """P10: istoric, nu starea curentă. None dacă citirea e incompletă."""
    faults=[]
    for rec in range(32):
        base=0xF800+rec*0x10
        r=mb.read_registers(base,16)
        if r is None: return None
        fc=r[0]
        if fc==0: continue
        r0,r1,r2=r[1],r[2],r[3]
        try: yr=(r0>>8)+2002; t=f"{yr}-{r0&0xFF:02d}-{r1>>8:02d} {r1&0xFF:02d}:{r2>>8:02d}:{r2&0xFF:02d}"
        except: t="?"
        faults.append({"record":rec,"code":fc,"desc":FAULT_CODES.get(fc,f"code {fc}"),
            "time":t,"data":[f"0x{v:04X}" for v in r[4:16]]})
        time.sleep(0.05)
    logging.info(f"Fault records: {len(faults)} în istoric")
    return faults


def read_product_info(mb: ModbusRTU) -> dict:
    """P00: citit o data la startup."""
    info={}
    r=mb.read_registers(0x000A,2)
    if r: info["product_type_code"]=r[1]
    time.sleep(0.1)
    r=mb.read_registers(0x0014,3)
    if r:
        info["fw_app_version"] =round(r[0]/100,2)
        info["fw_boot_version"]=round(r[1]/100,2)
        info["hw_ctrl_version"]=round(r[2]/100,2)
    time.sleep(0.1)
    r=mb.read_registers(0x001A,2)
    if r: info["model_code"]=r[1]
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

def read_fast(mb: ModbusRTU) -> dict | None:
    result={"timestamp":datetime.now().isoformat()}
    r=mb.read_registers(*BLOCKS["dc"])
    if r is None: return None
    result.update(parse_p01_dc(r)); time.sleep(0.12)
    r=mb.read_registers(*BLOCKS["ac"])
    if r: result.update(parse_p02_ac_v196(r)); time.sleep(0.12)
    r=mb.read_registers(*BLOCKS["rtc_temperatures"])
    if r: result.update(parse_p02_old_temps(r)); time.sleep(0.12)
    r=mb.read_registers(*BLOCKS["fault_bits"])
    if r:
        fc=[r[i] for i in range(4)]
        result["fault_codes_raw"]=fc; result["fault_active"]=any(c!=0 for c in fc)
    time.sleep(0.1)
    r=mb.read_registers(*BLOCKS["daily"])
    if r: result.update(parse_f02c(r)); time.sleep(0.1)
    r=mb.read_registers(*BLOCKS["totals"])
    if r: result.update(parse_f034(r)); time.sleep(0.1)
    r=mb.read_registers(*BLOCKS["work_today"])
    if r: result.update(parse_f03c(r))
    return result

# --- Slow poll ----------------------------------------------------------------

def read_slow(mb: ModbusRTU) -> dict:
    result={}
    r=mb.read_registers(*BLOCKS["history"])
    if r:
        result.update(parse_f000_history(r))
    time.sleep(0.12)
    r=mb.read_registers(*BLOCKS["load_history"])
    if r:
        result.update(parse_f01c_history(r))
    time.sleep(0.12)
    r=mb.read_registers(*BLOCKS["work_total"])
    if r:
        result["inv_work_total_h"]=r[0]; result["grid_work_total_h"]=r[1]
    time.sleep(0.12)
    r1=mb.read_registers(*BLOCKS["battery_model"]); time.sleep(0.1)
    r2=mb.read_registers(*BLOCKS["battery_voltages"]); time.sleep(0.1)
    r3=mb.read_registers(*BLOCKS["battery_timers"])
    result.update(parse_battery_settings(r1,r2,r3)); time.sleep(0.12)
    ri1=mb.read_registers(*BLOCKS["inverter_output"]); time.sleep(0.1)
    ri2=mb.read_registers(*BLOCKS["inverter_charging"]); time.sleep(0.1)
    ri3=mb.read_registers(*BLOCKS["inverter_bms"])
    result.update(parse_inverter_settings(ri1,ri2,ri3))
    return result

# --- MQTT + HA Discovery ------------------------------------------------------

# (key, unit, device_class, name, icon, entity_category, precision, state_class_override)
# sc_override: None=auto, "total_increasing", "measurement", ""=no state_class
SENSORS = [
    # Battery
    ("battery_soc","%","battery","SOC Baterie","mdi:battery",None,0,None),
    ("battery_voltage","V","voltage","Tensiune Baterie","mdi:battery-charging",None,1,None),
    ("battery_current","A","current","Curent Baterie","mdi:current-dc",None,1,None),
    ("battery_charge_today_ah","Ah",None,"Incarcare Bat Azi","mdi:battery-arrow-up",None,0,"measurement"),
    ("battery_discharge_today_ah","Ah",None,"Descarcare Bat Azi","mdi:battery-arrow-down",None,0,"measurement"),
    # Ah total (pastrat pentru valoarea exacta, nu apare in Energy Dashboard)
    ("battery_charge_total_ah","Ah",None,"Incarcare Bat Total","mdi:battery-plus",None,0,"total_increasing"),
    ("battery_discharge_total_ah","Ah",None,"Descarcare Bat Total","mdi:battery-minus",None,0,"total_increasing"),
    # kWh total (HA Energy Dashboard - device_class=energy, state_class=total_increasing)
    # Calculat: Ah * Vref / 1000 (Vref = media float+OD > tip baterie > E003 nominal)
    ("battery_charge_total_kwh","kWh","energy","Incarcare Bat Total kWh","mdi:battery-plus",None,2,"total_increasing"),
    ("battery_discharge_total_kwh","kWh","energy","Descarcare Bat Total kWh","mdi:battery-minus",None,2,"total_increasing"),
    # PV
    ("pv_voltage","V","voltage","Tensiune PV","mdi:solar-panel",None,1,None),
    ("pv_current","A","current","Curent PV","mdi:solar-panel",None,1,None),
    ("pv_power","W","power","Putere PV","mdi:solar-power",None,0,None),
    ("pv_energy_today_kwh","kWh","energy","Energie PV Azi","mdi:solar-power",None,1,"total_increasing"),
    ("pv_energy_total_kwh","kWh","energy","Energie PV Total","mdi:solar-power",None,1,"total_increasing"),
    # AC Output
    ("ac_output_voltage","V","voltage","Tensiune AC Out","mdi:power-plug",None,1,None),
    ("ac_output_frequency","Hz","frequency","Frecventa AC Out","mdi:sine-wave",None,2,None),
    ("ac_output_current","A","current","Curent AC Out","mdi:current-ac",None,1,None),
    ("ac_active_power","W","power","Putere Activa AC","mdi:lightning-bolt",None,0,None),
    ("ac_apparent_power","VA",None,"Putere Aparenta AC","mdi:lightning-bolt",None,0,None),
    ("power_factor",None,"power_factor","Factor Putere","mdi:angle-acute",None,3,None),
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
    ("bat_pv_chg_max_a","A",None,"PV I Max Incarcare","mdi:solar-panel","diagnostic",0,""),
    ("bat_nominal_cap_ah","Ah",None,"Capacitate Nominala","mdi:battery","diagnostic",0,""),
    ("bat_nominal_volt_v","V",None,"Tensiune Nominala Bat","mdi:battery","diagnostic",0,""),
    ("bat_type",None,None,"Tip Baterie","mdi:battery-heart","diagnostic",None,""),
    ("bat_float_chg_volt_v","V","voltage","Tensiune Float","mdi:battery-charging","diagnostic",1,""),
    ("bat_over_dischg_volt_v","V","voltage","Tensiune OverDischg","mdi:battery-alert","diagnostic",1,""),
    ("bat_under_volt_v","V","voltage","Tensiune UnderVolt","mdi:battery-low","diagnostic",1,""),
    # Vref diagnostic - tensiunea de referinta folosita la calculul kWh
    ("battery_v_ref_v","V","voltage","Vref Bat (kWh calc)","mdi:calculator","diagnostic",1,""),
    # Faults
    ("fault_count",None,None,"Numar Faulturi","mdi:alert-circle","diagnostic",0,""),
    ("latest_fault_desc",None,None,"Ultimul Fault","mdi:alert","diagnostic",None,""),
    ("latest_fault_time",None,None,"Timp Ultim Fault","mdi:clock-alert","diagnostic",None,""),
    # 7-day history
    ("pv_energy_yesterday_kwh","kWh","energy","PV Ieri","mdi:solar-power","diagnostic",1,""),
    ("load_energy_yesterday_kwh","kWh","energy","Consum Ieri","mdi:home-lightning-bolt","diagnostic",1,""),
    ("bat_chg_yesterday_ah","Ah",None,"Incarcare Bat Ieri","mdi:battery-arrow-up","diagnostic",0,"measurement"),
    ("bat_dischg_yesterday_ah","Ah",None,"Descarcare Bat Ieri","mdi:battery-arrow-down","diagnostic",0,"measurement"),
]


def _make_device(pi: dict) -> dict:
    # Keep the v3.0.1 *serial-based* identifier. Never discover a different
    # (model-based) device just because one FC03 read timed out at boot.
    sn = pi["serial_number"]
    device = {"identifiers": [f"srne_{sn}"], "name": "SRNE Invertor",
              "model": "HF2450S80H (Easun ISI Max II 3.6kW/24V)",
              "manufacturer": "SRNE Solar", "serial_number": sn}
    if "fw_app_version" in pi:
        device["sw_version"] = f"APP V{pi['fw_app_version']}"
    return device


def publish_discovery(client, cfg: dict, pi: dict):
    prefix = cfg["ha_discovery_prefix"]
    base = cfg["mqtt_topic_prefix"]
    state, cmd = f"{base}/state", f"{base}/cmd"
    common = {"device": _make_device(pi), "availability_topic": f"{base}/availability"}
    # Preserve existing control entity IDs and automations without enabling
    # presses (or deleting retained discovery configs) during a read-only test.
    controls = dict(common)
    if cfg["read_only"]:
        controls["availability_template"] = "offline"

    for key,unit,dc,name,icon,ent_cat,precision,sc_override in SENSORS:
        p={**common, "name":name,"unique_id":f"srne_{key}","state_topic":state,
           "value_template":f"{{{{ value_json.get('{key}') }}}}","icon":icon}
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

    client.publish(f"{prefix}/binary_sensor/srne_fault_active/config",json.dumps({
        "name":"Fault Activ Invertor","unique_id":"srne_fault_active",
        **common, "state_topic":state,
        "value_template":"{{ {true: 'ON', false: 'OFF'}.get(value_json.get('fault_active'), none) }}",
        "device_class":"problem","entity_category":"diagnostic"}),retain=True)

    for key,name,vmin,vmax in [("output_priority","Prioritate Iesire (set)",0,2),
                                ("chg_source","Sursa Incarcare (set)",0,3)]:
        client.publish(f"{prefix}/number/srne_{key}_set/config",json.dumps({
            "name":name,"unique_id":f"srne_set_{key}","command_topic":f"{cmd}/{key}",
            "min":vmin,"max":vmax,"step":1,"mode":"box",**controls,
            "entity_category":"config","icon":"mdi:cog"}),retain=True)

    for key,name in [("clear_faults","Sterge Faulturi"),("clear_stats","Sterge Statistici"),
                     ("power_off","Oprire Invertor"),("power_on","Pornire Invertor"),("equalize","Egalizare")]:
        client.publish(f"{prefix}/button/srne_{key}/config",json.dumps({
            "name":name,"unique_id":f"srne_btn_{key}","command_topic":f"{cmd}/{key}",
            "payload_press":"1",**controls,"entity_category":"config",
            "icon":"mdi:gesture-tap"}),retain=True)

    logging.info("HA auto-discovery publicat.")


def handle_cmd(mb: ModbusRTU, topic: str, payload: str):
    cmd = topic.rsplit("/", 1)[-1]
    try:
        val = float(payload)  # HA number may send e.g. "1.0"
    except ValueError:
        logging.warning("Valoare invalidă pentru %s", cmd)
        return
    buttons = {"power_on": (0xDF00, 1), "power_off": (0xDF00, 0),
               "clear_stats": (0xDF02, 0xBB), "clear_faults": (0xDF02, 0xCC),
               "equalize": (0xDF0D, 1)}
    if cmd in buttons and val == 1:
        mb.write_register(*buttons[cmd])
    elif cmd == "output_priority" and val in range(3):
        mb.write_register(0xE204, int(val))
    elif cmd == "chg_source" and val in range(4):
        mb.write_register(0xE20F, int(val))
    elif cmd == "power_onoff" and val in (0, 1):
        mb.write_register(0xDF00, int(val))
    else:
        logging.warning("Comandă sau valoare nepermisă: %s", cmd)


class MqttBridge:
    def __init__(self, cfg, mb):
        self.cfg = cfg
        self.mb = mb
        self.base = cfg["mqtt_topic_prefix"]
        self.availability = f"{self.base}/availability"
        self.discovery_pending = Event()
        self.ready_for_commands = Event()
        c = self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="srne_invertor_addon")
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

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code != 0:
            logging.error("MQTT FAIL: %s (verifică brokerul și autentificarea)", reason_code)
            return
        logging.info("MQTT OK: %s:%s", self.cfg["mqtt_host"], self.cfg["mqtt_port"])
        self.ready_for_commands.clear()
        client.publish(self.availability, "offline", qos=1, retain=True)
        self.discovery_pending.set()
        if not self.cfg["read_only"]:
            client.subscribe(f"{self.base}/cmd/+")

    def on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        self.ready_for_commands.clear()
        logging.info("MQTT deconectat: %s", reason_code)

    def on_message(self, client, userdata, msg):
        if self.cfg["read_only"] or msg.retain or not self.ready_for_commands.is_set():
            logging.warning("Comandă ignorată (read_only, mesaj retained sau invertor neconfirmat)")
            return
        try:
            handle_cmd(self.mb, msg.topic, msg.payload.decode("ascii"))
        except (UnicodeError, OSError, TTYError) as exc:
            logging.warning("Comandă neconfirmată: %s", exc)

    def publish(self, data, product_info):
        if not self.client.is_connected():
            logging.warning("Citire Modbus OK, dar MQTT neconectat")
            return
        if self.discovery_pending.is_set() and product_info.get("serial_number"):
            self.discovery_pending.clear()
            publish_discovery(self.client, self.cfg, product_info)
        self.client.publish(f"{self.base}/state", json.dumps(data), retain=False)
        self.client.publish(self.availability, "online", qos=1, retain=True)
        if product_info.get("serial_number") and not self.cfg["read_only"]:
            self.ready_for_commands.set()

    def offline(self):
        self.ready_for_commands.clear()
        self.discovery_pending.set()
        if self.client.is_connected():
            self.client.publish(self.availability, "offline", qos=1, retain=True)

    def stop(self):
        self.offline()
        self.client.disconnect()
        self.client.loop_stop()


FAULT_READ_INTERVAL = 86400


def add_battery_energy(data):
    # No invented zero for a failed totals read, or nominal guess before P05.
    if not (data.get("bat_float_chg_volt_v", 0) > 0 and data.get("bat_over_dischg_volt_v", 0) > 0
            or data.get("bat_type_code") in BAT_TYPE_VNOM or data.get("bat_nominal_volt_v", 0) > 0):
        return
    v_ref, _ = compute_bat_v_ref(data)
    data["battery_v_ref_v"] = v_ref
    for key in ("battery_charge_total", "battery_discharge_total"):
        if f"{key}_ah" in data:
            data[f"{key}_kwh"] = round(data[f"{key}_ah"] * v_ref / 1000, 2)


def poll_session(mb, bridge, cfg):
    product_info = None
    slow_data = {}
    fault_records = None
    next_slow = next_fault = 0
    rtc_checked = None

    while True:
        start = time.monotonic()
        # Probe DC first: a missing inverter must not trigger a fault scan,
        # fallback device discovery, an RTC write or an "online" status.
        data = read_fast(mb)
        if data is None:
            raise serial.SerialException("Fără date FC03 la 0x0100; verifică portul USB-B, adresa și masterul unic")
        logging.info("FC03 OK: SOC=%s%% Vbat=%s V, PV=%s V", data["battery_soc"],
                     data["battery_voltage"], data["pv_voltage"])
        if product_info is None:
            product_info = read_product_info(mb)
        elif not product_info.get("serial_number"):
            regs = mb.read_registers(0x0035, 20)
            if regs:
                product_info["serial_number"] = _dec_str(regs)
        if not product_info.get("serial_number"):
            logging.warning("Serie necitită (0x0035): amân discovery, reîncerc; continui telemetria.")

        data.update(product_info)
        data.update(slow_data)
        add_battery_energy(data)
        if fault_records is not None:
            data["fault_count"] = len(fault_records)
            if fault_records:
                data["latest_fault_desc"] = fault_records[-1]["desc"]
                data["latest_fault_time"] = fault_records[-1]["time"]
        bridge.publish(data, product_info)

        # Optional history and settings must not delay the first live sample.
        if start >= next_slow:
            slow_data.update(read_slow(mb))
            next_slow = start + cfg["slow_poll_interval"]
        if start >= next_fault:
            fault_records = read_fault_records(mb)
            next_fault = start + FAULT_READ_INTERVAL
        now = datetime.now()
        if (not cfg["read_only"] and product_info.get("serial_number") and
                (now.hour, now.minute) == (0, 5) and rtc_checked != now.date()):
            rtc_checked = now.date()
            mb.sync_rtc()
        time.sleep(max(0, start + cfg["poll_interval"] - time.monotonic()))


def main():
    cfg = load_config()
    logging.basicConfig(level=cfg["log_level"], stream=sys.stdout,
                        format="%(asctime)s [%(levelname)s] %(message)s")
    logging.info("SRNE Invertor Modbus v3.1.0 | port=%s baud=%s 8N1 slave=%s read_only=%s | state=%s/state",
                 cfg["serial_port"], cfg["baud_rate"], cfg["modbus_address"], cfg["read_only"], cfg["mqtt_topic_prefix"])
    mb = ModbusRTU(cfg["serial_port"], cfg["baud_rate"], cfg["modbus_address"], read_only=cfg["read_only"])
    bridge = MqttBridge(cfg, mb)
    bridge.start()
    try:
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


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        main()
    except KeyboardInterrupt:
        pass
