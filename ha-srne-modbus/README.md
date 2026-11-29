# SRNE Invertor Modbus — registre și entități

Pentru Easun SMX/ISI Max II 3,6 kW / 24 V (HF2450S80H, APP V6.64).
**[Instalare, actualizare și diagnostic](DOCS.md)** · **[Panoul LCD: meniuri, erori și estimări](PANEL.md)**.

Wyse → USB A-B → invertor: SRNE Modbus RTU 9600 8N1, slave 1, un singur master. JBD ↔ invertor pe RS485/SRNE rămâne conectat; **portul WiFi/SmartESS rămâne gol**. Nu folosi Pylontech sau Voltronic PI30.

Blocurile de polling FC03 din [smx_ii_24v.json](app/smx_ii_24v.json) au forma `[adresă zecimală, număr de registre]`, maximum 32. Adresele din tabel sunt hexazecimale. Exemplu: 256 = `0x0100` (SOC), 257 = `0x0101` (Vbat), 263 = `0x0107` (Vpv). Acestea se **citesc**, nu se scriu. Scrierile FC06/FC16 sunt dezactivate implicit.

## Registre de bază pe HF2450S80H (scan 2026-05-03)

### P01 — Date DC (fast poll, 0x0100 x 15)

| Adresa | Descriere | Scala | Nota |
|--------|-----------|-------|------|
| 0x0100 | SOC baterie | % | BMS prin invertor în buclă închisă; estimat de invertor când E215 = 0. |
| 0x0101 | Tensiune baterie | x0.1 V | BMS prin invertor în buclă închisă; tensiune din invertor fără buclă.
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

**Contor AC-in (din 3.3.0):** în plus față de scanarea de bază, pe profilul recunoscut se încearcă totalurile de protocol F046–F049 (Ah din rețea, kWh pentru consumatori din rețea). F03C/F03D + RTC constituie alternativa zilnică la inițializare. F032–F033 sunt **export**, nu import. [Calcul, persistență și verificare cu contorul fizic](PANEL.md#contorul-ac-in-de-la-vecin).

### P10 — Fault Records (F800-F9F0)

Până la 32 de înregistrări × 16 registre. `[0]=fault_code, [1-3]=time, [4-15]=data snapshot`. Nu se numără umplutura `FFFF/7FFF` ca eroare LCD. Vezi [ce confirmă ștergerea și cum sunt tratate cele 16/32 poziții](PANEL.md#erori-acum-și-în-istoric).
Citite după primul eșantion, periodic (intervalul lent), la schimbarea alarmelor și după ștergere. Codurile **active** sunt valorile individuale de la 0204–0207, nu numărul de înregistrări P10.

---

## Entități pentru Energy Dashboard

| Rol | Entitate | Sursă | HA |
|---|---|---|---|
| Import AC din rezerva vecinului | Import AC-in de la vecin **(estimat)** (`neighbor_import_total_kwh`) | Diferențe kWh consumatori din AC-in + diferențe Ah încărcare din AC-in × V medie (sau Vref) / 1000 | `energy`, `total_increasing` |
| Producție PV | Energie PV Total (`pv_energy_total_kwh`) | Contor kWh F038–F039 | `energy`, `total_increasing` |
| Consum la ieșire | Consum Sarcina Total (`load_energy_total_kwh`) | Contor kWh F03A–F03B | `energy`, `total_increasing` |
| Baterie încărcată | Energie încărcată în baterie **(estimată)** (`battery_charge_total_kwh`) | Creșteri F034–F035 în Ah × V medie (sau Vref) / 1000 | `energy`, `total_increasing` |
| Baterie descărcată | Energie descărcată din baterie **(estimată)** (`battery_discharge_total_kwh`) | Creșteri F036–F037 în Ah × V medie (sau Vref) / 1000 | `energy`, `total_increasing` |

Entitățile pentru totalurile Ah rămân separate și nemodificate. Din 3.2.0, Vref este media primei perechi valide de praguri float/oprire descărcare, **fixată per invertor**, nu tensiunea instantanee a bateriei și nu o medie măsurată. Din 3.4.0, Vref este folosită pentru baza istorică, intervale fără eșantioane suficiente și modul `fixed`. În modul `interval` se aplică media Vbat numai la **diferențe noi de Ah**, nu la tot indexul. La timeout al blocului de totaluri nu se publică energie falsă de 0 kWh. Numele estimărilor sunt explicite la discovery; `unique_id` rămân cele din 3.0.1 pentru continuitatea automatizărilor și a statisticilor. Nu șterge istoricul pentru a actualiza aplicația. [Exemplu în cifre și limite](PANEL.md#ce-este-măsurat-și-ce-este-estimat).

Senzorul **Rezultat comandă** și starea recitită sunt confirmarea utilă în HA, nu timestamp-ul la care a fost apăsat un buton. În mod normal, schimbările se fac din **Deschide interfața web** pe pagina add-on-ului.
