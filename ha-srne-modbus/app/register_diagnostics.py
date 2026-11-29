"""Optional FC03 observations for the identified single-phase HF, not write bindings.

The V2.04 revision log dates the ASF additions; it does NOT identify the HF's
implementation. Qualify optional groups separately, retain raw evidence and
never let a failed/zero-filled optional block replace the live telemetry.
"""

from dataclasses import dataclass
from datetime import datetime

from grid_meter import counter32
from protocol_revision import LATER_EDITIONS, V17
from rtc import decode_clock

# Enumerate editions in the compared revision records, not a >= rule for future products.
SOC_EDITIONS = {r for r in LATER_EDITIONS if r >= 194}
FILL = (0x7FFF, 0xFFFF)


@dataclass(frozen=True)
class Block:
    title: str
    start: int
    # Each field has a display label (including unit) and a decoder. Contiguous, no gaps.
    fields: tuple

    @property
    def size(self):
        return sum(width(fmt) for _, fmt in self.fields)


def width(fmt):
    return {"kwh32": 2, "rtc": 3}.get(fmt, 1)


def periods(kind):
    return tuple((f"Interval {i} · {edge}", "hhmm") for i in (1, 2, 3) for edge in ("de la", "până la")) + (
        (f"{kind} programată · activare (0/1)", "flag"),
    )


def three(label, fmt):
    return tuple((f"Interval {i} · {label}", fmt) for i in (1, 2, 3))


def blocks_for(raw):
    # Names/addresses of these three ratings are corroborated by the local iPower export AND wire.
    blocks = [
        Block("Putere nominală", 0xE118, (("Putere declarată (kW)", 0.1),)),
        Block("Tensiune nominală PV", 0xE11F, (("Tensiune (V)", 1),)),
        Block("Limită nominală PV", 0xE120, (("Curent maxim (A)", 0.1),)),
    ]
    if raw != V17 and raw not in LATER_EDITIONS:
        return blocks  # unknown lineage: only three locally corroborated, isolated rating reads
    blocks += [
        Block("Program de încărcare", 0xE026, periods("Încărcare")),
        Block("Program de descărcare", 0xE02D, periods("Descărcare")),
    ]
    if raw >= 191:  # V1.91 adds PV priority; the July V1.7 table reserves E039.
        blocks.append(Block("Prioritate putere PV", 0xE039, (("Cod (0 încărcare / 1 sarcină)", "flag"),)))
    if raw not in SOC_EDITIONS:
        return blocks
    blocks += [
        Block(
            "Ore memorate în statistici",
            0xF040,
            (("Pornire · RTC brut", "rtc"), ("Ultima egalizare · RTC brut", "rtc")),
        ),
        Block(
            "Praguri litiu/BMS",
            0xE01C,
            (
                ("Oprire încărcare (A)", 0.1),
                ("Oprire încărcare (%)", "soc"),
                ("Alarmă SOC (%)", "soc"),
                ("Transfer la rețea (%)", "soc"),
                ("Revenire la invertor (%)", "soc"),
            ),
        ),
        Block(
            "Activare litiu / limitare BMS",
            0xE024,
            (("Curent de activare (A)", 0.1), ("Mod de limitare (cod)", "mode")),
        ),
        Block(
            "Praguri SOC pe intervale",
            0xE03B,
            three("oprire încărcare (%)", "soc") + three("oprire descărcare (%)", "soc"),
        ),
    ]
    if raw == 194:
        return blocks
    # The published E041..46 example/range is for a different pack. Expose words only on 24 V.
    blocks.append(
        Block(
            "Praguri tensiune pe intervale (brut)",
            0xE041,
            three("încărcare", "raw") + three("descărcare", "raw"),
        )
    )
    scale = 1 if raw >= 197 else 10  # V1.97 (2024-02-21) changed W/tick
    blocks.append(Block("Putere maximă de descărcare", 0xE047, three("limită (W)", scale)))
    if raw == 195:
        return blocks
    blocks.append(
        Block(
            "Putere și surse de încărcare",
            0xE04A,
            three("limită (W)", scale) + (("Surse · mască brută", "raw"),),
        )
    )
    if raw >= 199:
        blocks.append(
            Block(
                "Date BMS raportate de invertor",
                0x0112,
                (
                    ("Tensiune (V)", 0.1),
                    ("Curent brut (sens neconfirmat)", "raw"),
                    ("Temperatură (°C)", "temp"),
                    ("Limită tensiune încărcare (V)", 0.1),
                    ("Limită curent încărcare (A)", 0.1),
                    ("Limită curent descărcare (A)", 0.1),
                    ("Alarme H (brut)", "raw"),
                    ("Alarme L (brut)", "raw"),
                    ("Protecții H (brut)", "raw"),
                    ("Protecții L (brut)", "raw"),
                ),
            )
        )
        blocks.append(Block("Limită de descărcare raportată", 0xE021, (("Curent cerut (A)", "limit200"),)))
    if raw >= 200:
        blocks += [
            Block(
                "Energie acumulator azi, din registru",
                0xF04D,
                (("Încărcare (kWh)", 0.1), ("Descărcare (kWh)", 0.1)),
            ),
            Block(
                "Energie cumulativă, din registru",
                0xF050,
                (
                    ("Încărcare (kWh)", "kwh32"),
                    ("Descărcare (kWh)", "kwh32"),
                ),
            ),
        ]
    if raw == 204:
        blocks.append(
            Block("Energie cumulativă AC, din registru", 0xF054, (("Încărcare din rețea (kWh)", "kwh32"),))
        )
    return blocks


def decode(fmt, words, i):
    w = words[i]
    if fmt == "kwh32":
        value = counter32(words, i)  # low 0xffff is legal
        return None if value is None else value / 10
    if fmt == "rtc":
        clock = decode_clock(words[i : i + 3])
        return clock.raw_label if clock else None
    if w == 0x7FFF or w == 0xFFFF and (fmt != "temp" or all(v in FILL for v in words)):
        return None
    if fmt == "hhmm":
        hour, minute = divmod(w, 256)
        return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None
    if fmt == "temp":
        return (w - 65536 if w >= 32768 else w) / 10
    if fmt in ("soc", "flag", "mode", "limit200"):
        return w if w <= {"soc": 100, "flag": 1, "mode": 2, "limit200": 200}[fmt] else None
    return w if fmt == "raw" else round(w * fmt, 1)


def observation(block, words, exception):
    row = {"title": block.title, "count": block.size, "read_at": datetime.now().isoformat(timespec="seconds")}
    if words is None or len(words) != block.size:
        return row | {
            "status": f"Excepție FC03 0x{exception:02X} la bloc"
            if exception is not None
            else "Fără răspuns complet"
        }
    row["words"] = list(words)
    if all(w in FILL for w in words):
        return row | {"status": "Cuvinte indisponibile"}
    values, i = {}, 0
    for name, fmt in block.fields:
        values[name] = decode(fmt, words, i)
        i += width(fmt)
    # Several products acknowledge reserved space with zeros. Show the raw reply, not a capability.
    if not any(v not in (None, 0, "00:00") for v in values.values()):
        return row | {"status": "Fără valori distinctive; funcția nu este confirmată"}
    return row | {"status": "Valori citite (nu confirmă activarea funcției)", "values": values}


def dc_observations(words, raw):
    # No extra serial transaction. The old table's packed temperatures and DC load
    # are greyed out. The V2.04 meanings at the SAME addresses are quite different.
    row = {
        "title": "Date baterie din cadrul DC",
        "count": 4,
        "words": list(words),
        "read_at": datetime.now().isoformat(timespec="seconds"),
        "status": "Brut; hartă sau senzor neconfirmat",
    }
    if raw not in SOC_EDITIONS:
        return row
    values = {}
    temp = decode("temp", words, 0)
    if temp is not None and temp != 0 and -50 <= temp <= 120:
        values["Temperatură baterie (°C)"] = temp
    soh, capacity, remaining = words[1:]
    if (
        raw >= 198
        and 0 < soh <= 100
        and capacity not in FILL
        and capacity > 0
        and remaining not in FILL
        and remaining <= capacity
    ):
        values.update(
            {"SOH (%)": soh, "Capacitate nominală (Ah)": capacity, "Capacitate rămasă (Ah)": remaining}
        )
    return row | {"values": values, "status": "Valori raportate, nu citire directă JBD"} if values else row


class DiagnosticSurvey:
    """One bounded optional block per poll; replace observations on failure/edition change."""

    def __init__(self):
        self.blocks = []
        self.revision = None
        self.rows = {}

    def select(self, raw):
        if not self.blocks or self.revision != raw:
            self.revision, self.blocks, self.rows = raw, blocks_for(raw), {}
            self.cursor = self.next_pass = 0

    def step(self, mb, now, interval):
        if now < self.next_pass:
            return
        block = self.blocks[self.cursor]
        words = mb.read_registers(block.start, block.size)
        self.rows[f"{block.start:04X}"] = observation(block, words, mb.last_read_exception)
        self.cursor = (self.cursor + 1) % len(self.blocks)
        if not self.cursor:
            self.next_pass = now + interval
