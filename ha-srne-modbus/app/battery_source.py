"""Battery provenance as reported by the inverter, not an independent BMS poll.

E215 selects the BMS interface; the *current* fault 58 reports communication
loss. Neither E21B (selected protocol) nor an old P10 record is a heartbeat.
"""

LABELS = {
    "configured": ("SOC baterie (BMS prin invertor)", "Tensiune baterie (BMS prin invertor)"),
    "open": ("SOC baterie (estimat de invertor)", "Tensiune baterie (invertor)"),
    "lost": ("SOC baterie (legătură BMS pierdută)", "Tensiune baterie (sursă neconfirmată)"),
    "unknown": ("SOC baterie (sursă neconfirmată)", "Tensiune baterie (sursă neconfirmată)"),
}


def provenance(settings, faults):
    mode = settings[1] if settings and len(settings) == 8 else None  # E215
    protocol = settings[7] if settings and len(settings) == 8 else None  # E21B (raw)
    if mode == 0:
        key, status = "open", "Buclă deschisă · BMS dezactivat pe invertor"
        if faults and 58 in faults:
            status += " · alarmă 58 prezentă"
    elif faults and 58 in faults:
        key, status = "lost", "Legătură BMS pierdută · alarmă activă 58"
    elif (
        mode in (1, 2)
        and faults is not None
        and len(faults) == 4
        and not any(word in (0x7FFF, 0xFFFF) for word in faults)
    ):
        bus = "RS485" if mode == 1 else "CAN"
        key, status = "configured", f"Buclă închisă configurată · {bus} · fără alarmă 58"
    else:
        key, status = "unknown", "Stare buclă BMS neconfirmată · date lipsă sau necunoscute"
    result = {
        "bms_link": key,
        "bms_loop_status": status,
        "battery_soc_label": LABELS[key][0],
        "battery_voltage_label": LABELS[key][1],
    }
    if mode in (0, 1, 2):
        result["bms_interface_code"] = mode
    if protocol is not None and 0 <= protocol <= 30:
        result["bms_protocol"] = protocol
    return result
