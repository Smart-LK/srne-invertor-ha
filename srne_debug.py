#!/usr/bin/env python3
"""
srne_debug.py v1.4 - Diagnosticare SRNE Invertor Modbus RTU
============================================================
Unealtă standalone (Linux + pyserial), nu o instalare în /addons pe HAOS.
Oprește add-on-ul înainte de a deschide portul. Portul WiFi/SmartESS rămâne gol.
Pentru interpretarea câmpurilor folosește harta HF2430S80-H din ha-srne-modbus.

Diagnostic doar de citire (PORT este calea identificată a invertorului):
  python3 srne_debug.py --scan
  python3 srne_debug.py "$PORT" --addr 1 --baud 9600 --reg 0x0100 15
Rezultatul este salvat lângă script, în srne_debug.log.

Arhitectura bus:
  Portul USB-B al invertorului prezinta o interfata Modbus SLAVE (addr=1)
  pentru monitorizare externa. Scriptul este MASTER care interogheaza
  invertorul. Receive-ul filtreaza raspunsurile dupa addr=0x01 + CRC.

Changelog:
  v1.4 - Ibat interpretat ca signed int16; convenția de sens diferă între ediții
         eliminat 0x0113 si 0x0121 din test complet (nesusținute de proba locală)
  v1.3 - log relativ la folder script
  v1.2 - log in fisier, filtrare dupa adresa slave
  v1.1 - receive inteligent, citire 0x0100 x 15 regs
  v1.0 - initial

Autor: Smart-LK / Claude Sonnet, mai 2026
"""

import sys
import time
import struct
import argparse
import glob
import os
import logging
from datetime import datetime

try:
    import serial
except ImportError:
    print("Lipsa: pip install pyserial")
    sys.exit(1)

# --- Logger -------------------------------------------------------------------

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "srne_debug.log")

def setup_logger():
    logger = logging.getLogger("srne")
    logger.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S")
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)
    fh = logging.FileHandler(LOG_FILE, mode="w", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    return logger

log = setup_logger()

def p(msg=""):
    log.info(msg)

# --- CRC16 Modbus -------------------------------------------------------------

def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc

def build_fc03(addr, reg_start, count):
    pdu = struct.pack(">BBHH", addr, 0x03, reg_start, count)
    return pdu + struct.pack("<H", crc16(pdu))

def build_fc06(addr, reg, value):
    pdu = struct.pack(">BBHH", addr, 0x06, reg, value & 0xFFFF)
    return pdu + struct.pack("<H", crc16(pdu))

def to_signed16(val: int) -> int:
    """uint16 → int16 cu semn (two's complement). Folosit pentru Ibat."""
    return val if val < 0x8000 else val - 0x10000

# --- Receive cu filtrare dupa adresa slave ------------------------------------

def recv_slave_frame(ser, slave_addr, expected_regs, timeout=3.0):
    """
    Citeste bytes de pe bus si cauta un frame Modbus valid pentru slave_addr.
    Orice byte cu alta adresa este ignorat; nu conecta alt master pe acest bus.

    Frame normal FC03:  [addr][0x03][byte_count][data...][CRC_L][CRC_H]
    Frame exception:    [addr][0x83][exc_code][CRC_L][CRC_H]
    """
    buf = bytearray()
    start = time.time()
    ignored_bytes = 0

    while time.time() - start < timeout:
        chunk = ser.read(256)
        if chunk:
            buf.extend(chunk)

        i = 0
        while i < len(buf):
            b = buf[i]
            if b != slave_addr:
                ignored_bytes += 1
                i += 1
                continue

            rest = buf[i:]

            # Raspuns normal FC03
            if len(rest) >= 3 and rest[1] == 0x03:
                byte_count = rest[2]
                if byte_count != expected_regs * 2:
                    i += 1
                    continue
                total = 3 + byte_count + 2
                if len(rest) < total:
                    break
                frame = bytes(rest[:total])
                if struct.unpack("<H", frame[-2:])[0] == crc16(frame[:-2]):
                    if ignored_bytes > 0:
                        p(f"  [bus] ignorat {ignored_bytes}b trafic de la alte dispozitive")
                    return frame, False
                i += 1
                continue

            # Raspuns exception FC03 (0x83)
            if len(rest) >= 5 and rest[1] == 0x83:
                frame = bytes(rest[:5])
                if struct.unpack("<H", frame[-2:])[0] == crc16(frame[:-2]):
                    if ignored_bytes > 0:
                        p(f"  [bus] ignorat {ignored_bytes}b trafic de la alte dispozitive")
                    return frame, True
                i += 1
                continue

            i += 1

    if ignored_bytes > 0:
        p(f"  [bus] ignorat {ignored_bytes}b (timeout)")
    return None, False


def transact(ser, slave_addr, request, expected_regs, timeout=3.0):
    ser.reset_input_buffer()
    time.sleep(0.05)
    ser.write(request)
    p(f"  TX ({len(request)}b): {request.hex(' ').upper()}")

    frame, is_exc = recv_slave_frame(ser, slave_addr, expected_regs, timeout)

    if frame is None:
        p(f"  RX: timeout - niciun raspuns de la addr=0x{slave_addr:02X}")
        return None

    p(f"  RX ({len(frame)}b): {frame.hex(' ').upper()}")

    if is_exc:
        exc_code = frame[2]
        exc_map = {1: "FC nesuportat", 2: "Adresa/count invalid",
                   3: "Valoare nepermisă", 4: "Eroare internă"}
        p(f"  FAIL Exception 0x{exc_code:02X}: {exc_map.get(exc_code, f'cod {exc_code}')}")
        return None

    p(f"  OK")
    return frame


def read_regs(ser, slave_addr, reg_start, count):
    frame = transact(ser, slave_addr, build_fc03(slave_addr, reg_start, count), count)
    if frame is None:
        return None
    return [struct.unpack(">H", frame[3+i*2:5+i*2])[0] for i in range(count)]


def write_reg(ser, slave_addr, reg, value):
    request = build_fc06(slave_addr, reg, value)
    ser.reset_input_buffer()
    ser.write(request)
    p(f"  TX ({len(request)}b): {request.hex(' ').upper()}")
    resp = bytearray()
    start = time.time()
    while len(resp) < 8 and time.time() - start < 2.0:
        chunk = ser.read(8 - len(resp))
        if chunk:
            resp.extend(chunk)
    if len(resp) >= 8:
        p(f"  RX ({len(resp)}b): {bytes(resp[:8]).hex(' ').upper()}")
        ok = bytes(resp) == request  # FC06: slave, registru, valoare și CRC
        p(f"  {'OK' if ok else 'FAIL echo FC06'}")
        return ok
    p(f"  FAIL raspuns scurt ({len(resp)}b)")
    return False

# --- Scanare porturi ----------------------------------------------------------

def scan_ports():
    p("")
    p("=== Porturi seriale disponibile ==============================")
    for directory in ("/dev/serial/by-id", "/dev/serial/by-path"):
        links = sorted(glob.glob(directory + "/*"))
        if not links:
            p(f"  {directory}: fără intrări")
        for link in links:
            p(f"  {link} -> {os.path.realpath(link)}")
    tty_list = sorted(glob.glob("/dev/ttyUSB*"))
    p(f"  ttyUSB: {', '.join(tty_list) if tty_list else 'niciun'}")
    p("")

# --- Main ---------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="SRNE Modbus RTU Debug Tool v1.4",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemple (doar citire; un singur master):
  python3 srne_debug.py --scan
  python3 srne_debug.py "$PORT" --addr 1 --baud 9600 --reg 0x0100 15

Log salvat langa script: srne_debug.log
        """
    )
    parser.add_argument("port", nargs="?", help="calea USB-B identificată cu --scan")
    parser.add_argument("--addr", type=lambda x: int(x, 0), default=1)
    parser.add_argument("--baud", type=int, default=9600)
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--reg",  nargs=2, metavar=("START", "COUNT"))
    parser.add_argument("--write",nargs=2, metavar=("REG", "VALUE"))
    parser.add_argument("--raw",  action="store_true")
    args = parser.parse_args()

    p("=" * 60)
    p("  SRNE Invertor - Modbus RTU Debug Tool v1.4")
    p(f"  Log: {LOG_FILE}")
    p(f"  Data: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    p("=" * 60)

    scan_ports()

    if args.scan and not args.reg and not args.write:
        p(f"Log: {LOG_FILE}")
        return

    if not args.port:
        parser.error("Alege explicit portul USB al invertorului; --scan doar listează porturile.")
    p(f"  Port: {args.port} | Baud: {args.baud} 8N1 | Addr: {args.addr}")
    p("")

    try:
        ser = serial.Serial(args.port, args.baud, bytesize=8,
                            parity=serial.PARITY_NONE, stopbits=1, timeout=0.1, exclusive=True)
        p(f"  Port deschis OK: {args.port}")
        p("")
    except serial.SerialException as e:
        p(f"  FAIL Nu pot deschide {args.port}: {e}")
        sys.exit(1)

    time.sleep(0.3)

    # --- Citire registru specific ---
    if args.reg:
        reg_start = int(args.reg[0], 0)
        count     = int(args.reg[1])
        if not 1 <= count <= 32:
            parser.error("FC03: numărul de registre trebuie să fie între 1 și 32")
        p(f"=== Citire 0x{reg_start:04X} x {count} registri ========================")
        regs = read_regs(ser, args.addr, reg_start, count)
        if regs:
            p("")
            p("  Registru    Dec(u)  Dec(s)   Hex     Binar")
            p("  " + "-" * 58)
            for i, v in enumerate(regs):
                s = to_signed16(v)
                p(f"  [0x{reg_start+i:04X}]  {v:>6}  {s:>7}  0x{v:04X}  {v:016b}b")
        ser.close()
        p(f"\nLog: {LOG_FILE}")
        if regs is None:
            sys.exit(1)
        return

    # --- Scriere registru ---
    if args.write:
        reg = int(args.write[0], 0)
        val = int(args.write[1], 0)
        p(f"=== Scriere 0x{reg:04X} = {val} (0x{val:04X}) =========================")
        if not (1 <= args.addr <= 247 and 0 <= reg <= 65535 and 0 <= val <= 65535):
            parser.error("Slave, registru sau valoare în afara intervalului")
        ok = write_reg(ser, args.addr, reg, val)
        p(f"  Rezultat: {'OK' if ok else 'FAIL'}")
        ser.close()
        p(f"\nLog: {LOG_FILE}")
        if not ok:
            sys.exit(1)
        return

    # Keep this standalone probe raw rather than decoding with an old model's
    # register table. The add-on is the single source of interpreted values.
    for reg, count, label in [(0x0100, 15, "DC"), (0x0210, 16, "AC"),
                              (0x0204, 31, "coduri active / RTC / temperaturi"),
                              (0xF02C, 8, "astăzi"), (0xF034, 8, "totaluri")]:
        p(f"FC03 0x{reg:04X} × {count} ({label})")
        regs = read_regs(ser, args.addr, reg, count)
        if regs:
            p(f"  Raw: {[f'0x{v:04X}' for v in regs]}")
    p(f"Log: {LOG_FILE}")
    ser.close()

if __name__ == "__main__":
    main()
