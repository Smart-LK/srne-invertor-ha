"""P00 / 001C is a protocol revision, not APP, the manufacture date or the RTC epoch.

Exact editions compared for the HF profile. Never select an erase command by
ordering version numbers, the apparent capacity, or a value from another family.
See AUDIT-REGISTRE-HF.md and PROTOCOL-SRNE-V1.7.md.
"""

V17, V196, V204 = 170, 196, 204  # decimal hundredths (100 = V1.00); 107 is NOT 170
MODERN_MAPS = frozenset((V196, V204))  # agree on DF02, E215, F046 and the second history bank
# Read candidate layouts only for dated editions in the primary revision records.
# V1.80 explicitly adds bank 2. This is NOT the allowlist for destructive commands.
LATER_EDITIONS = frozenset((180, 190, 191, 192, 193, 194, 195, 196, 197, 198, 199, 200, 202, 203, 204))
CLEAR_MAPS = {V17: "v1_7", V196: "v1_96", V204: "v2_04"}


def history_capacity(raw):
    if raw in LATER_EDITIONS:
        return 32
    return 16 if raw == V17 else None


def read_revision(mb):
    words = mb.read_registers(0x001C, 1)  # optional; don't break the independent model read
    return words[0] if words and len(words) == 1 else None


def version_text(raw):
    if raw is None or raw in (0, 0x7FFF, 0xFFFF):
        return None
    return f"{raw // 100}.{raw % 100:02}"


def clear_blocked(raw, choice):
    if raw not in CLEAR_MAPS:
        return "Nu există o hartă de ștergere documentată pentru versiunea de la 001C."
    if choice == "disabled":
        return "Ștergerea este dezactivată în configurarea add-on-ului."
    if CLEAR_MAPS[raw] != choice:
        return "Harta de ștergere aleasă nu corespunde versiunii citite la 001C."
    return None
