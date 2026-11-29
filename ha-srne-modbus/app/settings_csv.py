"""Five-column UTF-8 LCD settings snapshot. Parsing has no side effects.

Only the menu number and requested display value can describe a change. Never
interpret descriptions, register addresses, option lists or commands from a file.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from panel import CURRENT_LIMITS, MODEL, READOUTS, SETTINGS, supported_profile

HEADER = ["Meniu LCD", "Nume meniu", "Valoare actuală din invertor", "Explicația valorii", "Opțiuni posibile"]
META_DATE = "Data exportului"
MAX_BYTES = 48 * 1024
ENUMS = {s.number: s for s in SETTINGS}
LIMITS = {s.number: s for s in CURRENT_LIMITS}
NUMBERS = sorted(ENUMS.keys() | LIMITS.keys() | READOUTS.keys())


MEANINGS = {
    "SOL": "Energia solară alimentează consumatorii cu prioritate; rețeaua este rezervă.",
    "UTI": "Consumatorii sunt alimentați prioritar din rețea.",
    "SBU": "Consumatorii folosesc solarul și bateria înainte de transferul la rețea.",
    "CSO": "Prioritate la încărcare din panouri, rețea în rezervă.",
    "CUB": "Prioritate la încărcare din rețea, panouri în rezervă.",
    "SNU": "Încărcare din panouri și rețea, când modul de lucru permite.",
    "OSO": "Bateria se încarcă numai din panouri, nu din rețea.",
}
EXPLANATIONS = {
    "04": "Pragul de tensiune al bateriei pentru trecerea consumatorilor pe rețea în modurile care permit transferul.",
    "09": "Ținta de tensiune a etapei de încărcare boost, pentru întregul pachet.",
    "10": "Durata configurată pentru etapa de încărcare boost.",
    "11": "Tensiunea țintă a pachetului în etapa de menținere; nu este tensiunea măsurată acum.",
    "12": "Pragul de tensiune pentru oprirea descărcării bateriei.",
    "13": "Timpul de așteptare configurat înaintea opririi la descărcare.",
    "14": "Pragul care declanșează avertizarea de subtensiune, distinct de oprire.",
    "15": "Limita inferioară de protecție la descărcare a pachetului.",
    "17": "Ținta de tensiune la egalizare. O valoare setată nu înseamnă că funcția este activă.",
    "18": "Durata configurată pentru o etapă de egalizare; nu comandă egalizarea.",
    "20": "Numărul de zile configurat între egalizări, dacă funcția este permisă.",
    "35": "Pragul de tensiune pentru revenire după protecția la subtensiune.",
    "37": "Pragul de tensiune pentru revenire din menținere la încărcarea boost.",
    "38": "Tensiunea AC țintă la ieșirea invertorului, nu tensiunea măsurată la intrarea AC.",
    "39": "Data și ora citite din ceasul invertorului.",
}
LIMIT_MEANINGS = {
    "07": "Curentul maxim de încărcare a bateriei din toate sursele, în amperi.",
    "28": "Limita de încărcare a bateriei din AC, în amperi pe partea bateriei, nu pe cablul de 230 V.",
    "36": "Limita de încărcare a bateriei din panouri, în amperi, nu curentul stringului PV.",
}
READOUT_OPTIONS = {
    "08": "Coduri LCD documentate: USE | SLd | FLd | GEL | LF07/LF08/LF09 (după model)",
    "16": "DIS | ENA",
    "39": "Dată și oră RTC; sincronizarea se solicită separat, nu din CSV",
}


def identity(data):
    if not supported_profile(data) or not data.get("fw_boot_version"):
        raise ValueError("Așteaptă citirea modelului, seriei și versiunilor APP/Boot înainte de transfer.")
    return {
        "Tip invertor": MODEL,
        "Cod model": str(data["model_code"]),
        "Firmware APP": f"{data['fw_app_version']:.2f}",
        "Firmware BootApp": f"{data['fw_boot_version']:.2f}",
    }


def label_parts(label):
    text, token = label.rsplit(" (", 1)
    return text, token.removesuffix(")")


def fields(nr, data, cfg):
    if s := ENUMS.get(nr):
        labels = {label: label_parts(label) for label in s.options.values()}
        current = data.get("panel", {}).get(nr)
        unknown = data.get("panel_unknown", {}).get(nr)
        desc, value = labels.get(
            current,
            ("Cod LCD necunoscut; nu se importă", str(unknown)) if unknown is not None else ("Necitit", ""),
        )
        desc = MEANINGS.get(value, desc)
        if value in ("DIS", "ENA"):
            desc = f"{s.title}: funcție {'activată' if value == 'ENA' else 'dezactivată'}."
        elif nr == "02" and current in labels:
            desc = f"Frecvența configurată a ieșirii AC: {desc}, nu frecvența măsurată a rețelei."
        options = " | ".join(f"{token}: {text}" for text, token in labels.values())
        return [nr, s.title, value, desc, options]
    if s := LIMITS.get(nr):
        value = data.get(s.state_key)
        cap = cfg[s.ceiling]
        options = (
            (" | ".join(str(i) for i in range(5, cap + 1, 5)) + " A")
            if cap >= 5
            else "Scriere blocată: plafon 0–4 A"
        )
        return [
            nr,
            s.title,
            "" if value is None else f"{value:g}",
            "Necitit" if value is None else LIMIT_MEANINGS[nr],
            f"Limita LCD depinde de instalație. În panou: {options}",
        ]
    name, key, unit = READOUTS[nr]
    value = data.get(key)
    options = READOUT_OPTIONS.get(nr, f"Valoare în {unit}; intervalul admis depinde de profilul LCD")
    options += "; numai afișare, nu se importă"
    if value is None:
        return [nr, name, "", "Necitit", options]
    if nr in ("08", "16") and " (" in str(value) and value.endswith(")"):
        desc, token = label_parts(value)
        return [nr, name, token, desc, options]
    desc = EXPLANATIONS.get(nr, name)
    return [nr, name, str(value), f"{value} {unit} — {desc}" if unit else desc, options]


def export_csv(data, cfg):
    meta = identity(data)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(HEADER)
    for key, value in {META_DATE: datetime.now().astimezone().isoformat(timespec="seconds"), **meta}.items():
        writer.writerow(["#meta", key, value, "", ""])
    writer.writerows(fields(nr, data, cfg) for nr in NUMBERS)
    return stream.getvalue().encode("utf-8-sig")


@dataclass(frozen=True)
class Change:
    command: str
    payload: str
    expected: int  # raw word actually observed when the preview was made


def preview_csv(text, data, cfg):
    target = identity(data)
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Fișierul CSV depășește limita sau nu este text UTF-8.")
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), delimiter=";", strict=True)
    if next(reader, None) != HEADER:
        raise ValueError("Antet CSV incorect: folosește cele cinci coloane exportate, separate prin «;».")
    meta, requested = {}, {}
    for row in reader:
        if len(row) != 5:
            raise ValueError(f"Linia {reader.line_num}: sunt necesare exact cinci coloane.")
        nr, name, value = (v.strip() for v in row[:3])
        if nr == "#meta":
            if name not in (META_DATE, *target) or name in meta:
                raise ValueError(f"Linia {reader.line_num}: metadată nepermisă sau duplicată.")
            if name in ("Firmware APP", "Firmware BootApp"):
                value = value.replace(",", ".")  # decimal comma from spreadsheet software
            meta[name] = value
        else:
            if not re.fullmatch(r"[0-9]{1,2}", nr) or nr.zfill(2) not in NUMBERS or nr.zfill(2) in requested:
                raise ValueError(f"Linia {reader.line_num}: meniu necunoscut sau duplicat.")
            requested[nr.zfill(2)] = value
    if not requested or not meta.get(META_DATE) or any(meta.get(k) != v for k, v in target.items()):
        raise ValueError("CSV incomplet sau alt model/APP/Boot decât invertorul citit. Nimic aplicat.")
    try:
        datetime.fromisoformat(meta[META_DATE])
    except ValueError:
        raise ValueError("Data exportului nu este validă.") from None

    rows, changes = [], {}
    for nr, desired in requested.items():
        _, title, actual, _, _ = fields(nr, data, cfg)
        row = {"number": nr, "name": title, "current": actual, "desired": desired, "ready": False}
        if nr in READOUTS:
            status = "Numai afișare"
        elif nr in data.get("panel_unknown", {}) or not desired or not actual:
            status = "Valoare lipsă/nesuportată; omis"
        elif desired == actual:
            status = "Identic"
        else:
            try:
                if s := ENUMS.get(nr):
                    by_token = {label_parts(v)[1]: (raw, v) for raw, v in s.options.items()}
                    # A spreadsheet may save the numeric LCD token 50.0 as 50 or 50,0.
                    token = desired
                    if nr == "02" and re.fullmatch(r"(?:50|60)(?:[,.]0+)?", token):
                        token = token[:2] + ".0"
                    raw, payload = by_token[token]
                    expected = by_token[actual][0]
                else:
                    s = LIMITS[nr]
                    payload = desired.replace(",", ".")
                    if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]+)?", payload):
                        raise ValueError("Număr incorect")
                    expected = int(Decimal(actual) * 10)
                    raw = s.decode_command(payload, cfg)  # local ceiling and 5 A step, never the CSV's limits
                if raw != expected:
                    changes[nr] = Change(s.command, payload, expected)
                    row["ready"] = True
                status = "Modificare propusă" if row["ready"] else "Identic"
            except (KeyError, ValueError, InvalidOperation):
                status = "Valoare nepermisă sau peste plafon; blocat"
        rows.append({**row, "status": status})
    return {"exported": meta[META_DATE], "rows": rows}, changes
