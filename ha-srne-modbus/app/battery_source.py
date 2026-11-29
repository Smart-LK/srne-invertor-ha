"""Read the two BMS menu settings and interpret them with the *live* LCD codes."""

import logging
from dataclasses import asdict, dataclass, replace

from lcd_parameters import BUS_OPTIONS, LCD_BY_NUMBER
from panel import complete_faults
from protocol_revision import MODERN_MAPS

LABELS = {
    "configured": ("SOC acumulator (BMS prin invertor)", "Tensiune acumulator (BMS prin invertor)"),
    "open": ("SOC acumulator (estimat de invertor)", "Tensiune acumulator (invertor)"),
    "lost": ("SOC acumulator (legătură BMS pierdută)", "Tensiune acumulator"),
    "unknown": ("SOC acumulator", "Tensiune acumulator"),
}
BUS = {0: "Dezactivat", 1: "RS485", 2: "CAN"}  # E215, LCD 32
# E21B, LCD 33. Only name corroborated options; keep other valid codes numeric.
PROTOCOL = {0: "PACE", 7: "SRNE/WOW", 8: "Pylontech"}
MENU_BLOCK = {"32": "bms_interface", "33": "bms_protocol"}


@dataclass(frozen=True)
class MenuRead:
    raw: int | None
    problem: str | None
    trace: str  # only this menu word / exception, never the contents of an unrelated register


def _probe(mb, setting, block) -> MenuRead:
    start, count = block
    offset = setting.register - start
    if not 0 <= offset < count:
        raise ValueError(f"Bloc FC03 incompatibil cu meniul {setting.number}")
    words = mb.read_registers(start, count)
    raw = None
    if words is None:
        exc = mb.last_read_exception  # captured before another FC03 can replace it
        problem = f"Excepție Modbus 0x{exc:02X}" if exc is not None else "Fără răspuns FC03 valid"
    elif len(words) != count:
        problem = "Răspuns FC03 incomplet"
    else:
        raw = words[offset]
        if raw in (0x7FFF, 0xFFFF):
            problem = f"Valoare indisponibilă (0x{raw:04X})"
        elif not setting.readable(raw):
            problem = f"Cod LCD nedocumentat: {raw} (0x{raw:04X})"
        else:
            problem = None  # includes a real zero: DIS on 32, PACE on 33
    observation = f"0x{setting.register:04X} = 0x{raw:04X}" if raw is not None else problem
    return MenuRead(raw, problem, f"FC03 0x{start:04X} × {count} → {observation}")


def read_bms_menu(mb, number: str, blocks) -> MenuRead:
    """Use the isolated iPower reads. A received sentinel is data, not a timeout."""
    block = blocks[MENU_BLOCK[number]]
    setting = LCD_BY_NUMBER[number]
    result = _probe(mb, setting, block)
    if number == "32" and result.raw is None:
        # Keep the previous pair as a fallback, using its SECOND word only.
        # Never reinterpret an actual 7FFF in a wider block.
        pair = _probe(mb, setting, blocks["bms_interface_pair"])
        result = replace(pair if pair.raw is not None else result, trace=f"{result.trace}; {pair.trace}")
    logging.debug("LCD %s: %s", number, result.trace)
    return result


def read_bms_state(mb, blocks, faults, revision=None):
    bus = read_bms_menu(mb, "32", blocks)
    protocol = read_bms_menu(mb, "33", blocks)  # independent: even DIS can have a stored protocol
    if bus.raw == 2 and revision not in MODERN_MAPS:
        bus = replace(bus, problem="E215 = 0x0002: CAN nu este confirmat pentru această hartă.")
    return {
        **provenance(bus.raw, protocol.raw, faults, revision),
        "bms_reads": {"32": asdict(bus), "33": asdict(protocol)},
    }


def provenance(mode, protocol, faults, revision=None):
    # In the July V1.7 table E215 is a boolean enable, not a transport selector.
    bus = BUS.get(mode) if revision in MODERN_MAPS else {0: "Dezactivat", 1: "BMS activat"}.get(mode)
    valid_protocol = protocol in range(31)  # zero is a protocol, not "off"
    protocol_name = PROTOCOL.get(protocol, f"protocol {protocol}") if valid_protocol else None
    info = " · ".join(s for s in (bus, protocol_name) if s) if bus and mode in (1, 2) else None
    if mode == 0:
        key, status = "open", "Buclă deschisă"
    elif faults and 58 in faults:
        key, status = "lost", "Comunicație BMS pierdută (LCD 58)"
    elif mode == 1 and revision not in MODERN_MAPS:
        key, status = "unknown", "BMS activat · transport neconfirmat"
    elif info and valid_protocol and complete_faults(faults):
        key, status = "configured", f"Buclă închisă ({info})"
    else:
        # Neither an unreadable fault list nor the default protocol 7 proves a loop.
        # Leave HA unknown, with neutral metric labels and no warning in the overview.
        key, status = "unknown", None
    result = {
        "bms_link": key,
        "bms_loop_status": status,
        "battery_soc_label": LABELS[key][0],
        "battery_voltage_label": LABELS[key][1],
    }
    if bus:
        label = "BMS activat (ENA)" if mode == 1 and revision not in MODERN_MAPS else BUS_OPTIONS[mode]
        result.update(bms_interface_code=mode, lcd_bms_bus=label)
    if valid_protocol:
        result.update(bms_protocol=protocol, bms_protocol_name=protocol_name)
    if info:
        result["bms_menu_info"] = info
    return result
