# SRNE Invertor Modbus — registre și entități

Pentru Easun SMX/ISI Max II 3,6 kW / 24 V (HF2450S80H, APP V6.64).
**[Instalare, configurare și diagnostic pas cu pas](DOCS.md)**.

Wyse → USB A-B → invertor: SRNE Modbus RTU 9600 8N1, slave 1, un singur master. JBD ↔ invertor pe RS485/SRNE rămâne conectat; **portul WiFi/SmartESS rămâne gol**. Nu folosi Pylontech sau Voltronic PI30.

Blocurile de polling FC03 din [smx_ii_24v.json](app/smx_ii_24v.json) au forma `[adresă zecimală, număr de registre]`, maximum 32. Adresele din tabel sunt hexazecimale. Exemplu: 256 = `0x0100` (SOC), 257 = `0x0101` (Vbat), 263 = `0x0107` (Vpv). Acestea se **citesc**, nu se scriu. Scrierile FC06/FC16 sunt dezactivate implicit.

## Register Map confirmat pe HF2450S80H (scan 2026-05-03)

### P01 — Date DC (fast poll, 0x0100 x 15)

| Adresa | Descriere | Scala | Nota |
|--------|-----------|-------|------|
| 0x0100 | SOC baterie | % | |
| 0x0101 | Tensiune baterie | x0.1 V | |
| 0x0102 | Curent baterie | signed x0.1 A | neg=incarcare |
| 0x0107 | Tensiune PV1 | x0.1 V | |
| 0x0108 | Curent PV1 | x0.1 A | |
| 0x0109 | Putere PV1 | W | |
| 0x010B | **ChargeState** | enum | 0=Off,1=Quick,2=ConstV,4=Float,6=Li,8=Full |
| 0x010E | Total chg power | W | |
| 0x010F+ | PV2 | N/A | **exception_0x02 pe HF2450S80H** |

### P02 — Date AC (fast poll)

**0x0210 x 16 — Format v1.96 (confirmat):**

| Adresa | Descriere | Scala |
|--------|-----------|-------|
| 0x0210 | **MachineState v1.96** | 5=Inverter operation |
| 0x0213 | Tensiune retea | x0.1 V |
| 0x0215 | Frecventa retea | x0.01 Hz |
| 0x0216 | Tensiune AC out | x0.1 V |
| 0x0218 | Frecventa AC out | x0.01 Hz |
| 0x0219 | Curent AC out | x0.1 A |
| 0x021B | Putere activa AC | W |
| 0x021C | Putere aparenta AC | VA |
| 0x021E | Curent incarcare retea | x0.1 A |
| 0x021F | Sarcina % | % |

**0x0204 x 31 — Format vechi firmware (singura sursa pentru temperaturi!):**

| Adresa | Descriere |
|--------|-----------|
| 0x020C-020E | RTC (citire+scriere) |
| 0x0220 | Temp DC side (x0.1 °C) |
| 0x0221 | Temp AC side (x0.1 °C) |
| 0x0222 | Temp trafo (x0.1 °C) |

> **Important:** 0x0220+ cititi standalone dau `exception_0x02`. Temperaturile sunt accesibile DOAR in blocul 0x0204 x 31.

### P09 — Statistici

| Adresa | Descriere | Scala | state_class |
|--------|-----------|-------|-------------|
| F02D | Bat chg azi | Ah | measurement |
| F02E | Bat dischg azi | Ah | measurement |
| F02F | PV azi | x0.1 kWh | total_increasing |
| F030 | Consum azi | x0.1 kWh | total_increasing |
| F034-F035 | **Bat chg total** | Ah 32-bit LE | total_increasing |
| F036-F037 | Bat dischg total | Ah 32-bit LE | total_increasing |
| F038-F039 | **PV total** | x0.1 kWh 32-bit | total_increasing |
| F03A-F03B | **Consum total** | x0.1 kWh 32-bit | total_increasing |
| F000-F006 | PV last 7 days | x0.1 kWh/zi | F000=ieri |
| F007-F00D | Bat chg last 7 days | Ah/zi | |
| F00E-F014 | Bat dischg last 7 days | Ah/zi | |
| F01C-F022 | **Load energy 7 days** | x0.1 kWh/zi | |
| F04A | Inv work total | h | total_increasing |

### P10 — Fault Records (F800-F9F0)

32 inregistrari x 16 regs. `[0]=fault_code, [1-3]=time, [4-15]=data snapshot`.
Citite după primul eșantion și apoi zilnic; sunt înregistrări istorice, nu neapărat faulturi active.

---

## Entitati HA publicate

### Senzori principali

| Entitate | Unitate | state_class | Nota |
|----------|---------|-------------|------|
| SOC Baterie | % | measurement | |
| Tensiune/Curent Baterie | V, A | measurement | |
| Incarcare/Descarcare Bat Azi | Ah | measurement | |
| **Incarcare Bat Total** | Ah | total_increasing | Valoare exacta |
| **Descarcare Bat Total** | Ah | total_increasing | Valoare exacta |
| **Incarcare Bat Total kWh** | kWh | total_increasing | **HA Energy Dashboard** |
| **Descarcare Bat Total kWh** | kWh | total_increasing | **HA Energy Dashboard** |
| Energie PV Azi | kWh | total_increasing | |
| **Energie PV Total** | kWh | total_increasing | **HA Energy Dashboard** |
| Consum Sarcina Azi | kWh | total_increasing | |
| **Consum Sarcina Total** | kWh | total_increasing | **HA Energy Dashboard** |
| Temp DC/AC/Trafo | °C | measurement | |
| Stare Invertor | text | — | MachineState v1.96 |
| Vref Bat (kWh calc) | V | diagnostic | Tensiunea folosita pt kWh |
| Numar Faulturi | — | — | |
| Ultimul Fault / Timp | text | — | |

---

## HA Energy Dashboard

Pentru configurarea diagramei energetice:

- **Solar panels:** `Energie PV Total` (pv_energy_total_kwh)
- **Home consumption:** `Consum Sarcina Total` (load_energy_total_kwh)
- **Battery charged:** `Incarcare Bat Total kWh` (battery_charge_total_kwh)
- **Battery discharged:** `Descarcare Bat Total kWh` (battery_discharge_total_kwh)

### Nota calcul kWh baterie

Invertorul SRNE stocheaza energia bateriei in **Ah** (F034-F037), nu in kWh.
Conversia se face cu tensiunea de referinta **kWh ≈ Ah × Vref / 1000**.

Vref se calculeaza automat in urmatoarea ordine de prioritate:

1. **Media float + over-discharge** (din registri reali E009, E00D):
   - Este o estimare, nu o măsurare directă de energie
   - Exemplu 9S LiFePO4: (31.6V + 27.0V) / 2 = **29.3V**
2. **Din tipul bateriei** (N celule × V_nominala/celula):
   - LiFePO4: 3.2V/celula, Ternary: 3.6V/celula
   - Exemplu LiFePO4 x9: 9 × 3.2V = **28.8V**
3. **E003 nominal** (selectia sistemului 12/24/48V) — ultimul resort

Senzorul diagnostic `Vref Bat (kWh calc)` arata exact ce valoare este folosita.
