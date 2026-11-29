"""Read the two BMS menu settings and interpret them with the *live* LCD codes."""

from lcd_parameters import BUS_OPTIONS
from panel import complete_faults

LABELS = {
    "configured": ("SOC acumulator (BMS prin invertor)", "Tensiune acumulator (BMS prin invertor)"),
    "open": ("SOC acumulator (estimat de invertor)", "Tensiune acumulator (invertor)"),
    "lost": ("SOC acumulator (legătură BMS pierdută)", "Tensiune acumulator"),
    "unknown": ("SOC acumulator", "Tensiune acumulator"),
}
BUS = {0: "Dezactivat", 1: "RS485", 2: "CAN"}  # E215, LCD 32
# E21B, LCD 33. Only name corroborated options; keep other valid codes numeric.
PROTOCOL = {0: "PACE", 7: "SRNE/WOW", 8: "Pylontech"}


def read_bms_settings(mb, block):
    """Keep the working block read. If a menu is missing, try just that word (FC03)."""
    words = mb.read_registers(*block)
    mode = words[1] if words and len(words) == 8 else None
    protocol = words[7] if words and len(words) == 8 else None

    def word(address):
        result = mb.read_registers(address, 1)
        return result[0] if result and len(result) == 1 else None

    if mode not in BUS:
        mode = word(0xE215)
    if mode != 0 and protocol not in range(31):
        protocol = word(0xE21B)
    return mode, protocol


def provenance(mode, protocol, faults):
    bus = BUS.get(mode)
    valid_protocol = protocol in range(31)  # zero is a protocol, not "off"
    protocol_name = PROTOCOL.get(protocol, f"protocol {protocol}") if valid_protocol else None
    info = " · ".join(s for s in (bus, protocol_name) if s) if mode in (1, 2) else None
    if mode == 0:
        key, status = "open", "Buclă deschisă"
    elif faults and 58 in faults:
        key, status = "lost", "Comunicație BMS pierdută (LCD 58)"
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
        result.update(bms_interface_code=mode, lcd_bms_bus=BUS_OPTIONS[mode])
    if valid_protocol:
        result.update(bms_protocol=protocol, bms_protocol_name=protocol_name)
    if info:
        result["bms_menu_info"] = info
    return result
