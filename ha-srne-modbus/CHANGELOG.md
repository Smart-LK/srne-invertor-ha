# Changelog — SRNE Invertor Modbus HA Addon

## [3.7.2]

- **Randament încărcător AC→DC** (`ac_charger_efficiency_pct`, 1–100%, implicit 100%): estimarea de azi, propunerea din istoric și Ah nou contorizați folosesc energia DC împărțită la randament. Nu modifică energia livrată direct sarcinii, offsetul, contoarele DC ale bateriei sau kWh deja acumulați. Setare locală, fără scriere în invertor.
- **[Reconstrucție opțională a indexului AC-in](PANEL.md#reconstrucție-din-istoric-și-offset):** previzualizare în Energie și `ac_import_rebuild_from_history` + `ac_import_offset_kwh` în Configurare. Se însumează o dată ambele serii AC pe 7 zile complete și azi, inclusiv dacă `001C` nu confirmă `F046`. Offsetul precedă fereastra, nu se adună la fiecare pornire. Sursa veche rămâne pe disc; aceeași entitate HA continuă din diferențe validate, fără a număra o zi de două ori.
- **Import din rețea:** în Energie sunt vizibile simultan sarcina (kWh), încărcarea acumulatorului (Ah), conversia încărcării la Vref și suma estimată pentru ziua invertorului. Estimarea zilei rămâne separată de indexul HA. Dacă indexul nu poate fi publicat, cardul principal arată motivul; lipsa unei componente sau a zilei RTC nu devine zero.
- Pe profilul HF identificat, dacă blocul uzual nu furnizează `F03C` sau `F03D`, se încearcă numai citirea cuvântului lipsă, prin FC03, ca în capturile iPower. La inițializare, Vref nu mai așteaptă totalul în Ah al bateriei (`F034/F035`), care nu intră în calculul importului AC. Fără solicitarea explicită de reconstrucție se păstrează sursa, originea și formatul indexului existent.
- **Scriere meniu 04:** [verificarea la nivel de cadru](AUDIT-REGISTRE-HF.md#verificarea-scrierii-din-meniul-04). Detaliile comenzii indică FC06/un singur registru când transmisia este cunoscută. Nicio nouă scriere, reîncercare sau modificare a tensiunilor permise.

## [3.7.1] — 2026-11-29

- **Model corectat:** `HF2450S80H` → `HF2430S80-H` în Home Assistant, în panou și în exporturile CSV. Identificatorul MQTT bazat pe serie și entitățile nu se schimbă. CSV-urile anterioare cu eticheta greșită sunt în continuare acceptate dacă se potrivesc codul model, APP și BootApp. [Comparația cu proiectul HF de referință](AUDIT-REGISTRE-HF.md#comparație-cu-srne-hybrid-inverter-monitor).
- **Energie:** total pentru seria selectată pe șapte zile încheiate, în Ah sau kWh; ziua în curs nu intră în sumă. Dacă lipsește o zi, panoul indică acoperirea, nu un total parțial. Fără citiri suplimentare sau modificarea indexurilor HA.
- **Configurare după actualizare:** HA poate salva o modificare precum `write_lock` și atunci când formularul omite `rtc_year_mode`, `fault_history_clear_map` sau `read_extended_diagnostics`. Când lipsesc, add-on-ul folosește `unconfirmed`, `disabled`, respectiv `false`; valorile trimise explicit se validează ca înainte.
- **Diagnostic protocol:** explicație pentru răspunsul `001C = 0 · 0x0000` observat pe HF / APP 6.64. Ediția rămâne necunoscută. Nu s-au schimbat comenzile sau registrele citite.

## [3.7.0] — 2026-11-29

- [Audit complet al hărții ASF/ASP și al modificărilor din V2.04](AUDIT-REGISTRE-HF.md) față de capturile HF. În HA apar versiunea `001C`, tensiunea magistralei `0212`, curentul rețelei `0214` și curentul inductiv `0217` distinct de `0219`. Fără alt master sau comandă nouă de configurare a bateriei.
- Filă **Diagnostic protocol**, citiri extinse **dezactivate implicit**. Cu acord explicit, numai FC03 pe profilul de 24 V; valori nominale iPower, programe și extensii conform ediției, cu limitele de putere în unitatea corectă. Nici datele BMS, nici contoarele kWh noi nu înlocuiesc sursele și statisticile existente.
- Istoric: capacitate raportată separat de pozițiile lizibile; fără total sau ultimă eroare la citire incompletă. Ștergere **dezactivată implicit**, hartă exactă + reconfirmare `001C` + R/W; V1.7 din iulie și V1.96/V2.04 au comenzi diferite. Alarmele active și RTC rămân separate.
- Pe harta veche/neidentificată `E215=1` nu identifică transportul BMS. Un index AC-in cumulativ deja salvat se **suspendă fără reset** dacă ediția nu confirmă unitatea `F046`; sursa zilnică poate funcționa fără ea. Păstrează backup-ul datelor. Slug, ID-uri HA existente și politicile de acces rămân aceleași.

## [3.6.3] — 2026-11-29

- **Meniul 39 și istoricul P10:** o citire USB confirmă octetul anului, nu data reală a evenimentului. Implicit (`rtc_year_mode: unconfirmed`), panoul și CSV arată zi/lună, oră și YY brut. În MQTT se păstrează codurile, ordinea RTC și cuvintele brute; nu se publică o dată calendaristică pentru ultima eroare până la alegerea bazei. Nu se modifică istoricul din invertor sau din HA.
- Pentru aceeași citire `YY=24`, `base_2002` înseamnă 2026, iar `base_2000` înseamnă 2024 (afișajul iPower). Alege baza numai după comparația cu anul de pe LCD 39. Schimbarea opțiunii nu scrie nimic. Sincronizarea este blocată cu an neconfirmat, inclusiv prin MQTT; cu bază aleasă rămâne explicită, protejată și verificată prin recitire.
- Statisticile relative și indexul zilnic AC-in folosesc **ziua brută** chiar și fără an calendaristic. Indexurile zilnice vechi sunt convertite folosind convenția versiunii care le-a salvat, fără reset sau recalcularea energiei. Sursa cumulativă nu se schimbă.

## [3.6.2] — 2026-11-29 (versiune de ramură)

- Pe baza [citirilor iPower NT pe APP 6.64](IPOWER-NT-SMX-II.md), 32 se citește direct (`E215 × 1`), independent de 33 (`E21B × 1`). Un cuvânt `7FFF` rămâne indisponibil, nu declanșează o nouă sondare și nu devine „Disable”. Perechea de compatibilitate se încearcă numai în lipsa unui cuvânt. 32 rămâne numai pentru citire.
- Panoul distinge limita 07 de curentul măsurat la 0102. Pentru verificarea comenzilor 07/28/36 se recitește un singur registru. Scările P05 de pachet și protecțiile de scriere nu se schimbă. Exportul iPower nu se acceptă ca backup al panoului.
- **Energie → Statisticile invertorului:** șase serii de șapte zile prin FC03, plus contoarele de azi. Valorile lipsă sunt distincte de zero. F04A/F04B sunt ore întregi. Se păstrează entitățile HA existente.
- **Ceas și istoric P10:** anul este `2000 + YY`, ca în iPower (24 → 2024, nu 2026). Aceeași conversie la sincronizarea **explicită** protejată; nicio scriere la upgrade. Indexul AC-in bazat pe zile păstrează energia și ia o bază nouă la prima citire validă, fără a aduna intervalul de tranziție. Indexul cumulativ nu depinde de RTC. Nu s-a introdus altă comandă de ștergere.

## [3.6.1] — 2026-11-29

- **07:** rezultatul comenzii distinge recitirea imediată a limitei E20A de valoarea citită la ultimul sondaj, afișată cu ora. Nu presupune că limita a rămas setată, nu rescrie și nu suprascrie citirea cu valoarea cerută sau cea transcrisă de pe LCD.
- **32/33:** panoul și CSV separă legenda raportată pe LCD (32: **SLA / 485**) de codurile Modbus. 32 rămâne doar pentru citire pe acest profil; nu se mai oferă sau acceptă o scriere E215 bazată pe opțiunile generice DIS/485/CAN. La 33 rămâne vizibil codul citit independent. Grafiile incerte de pe afișaj nu devin comenzi. [Observații în teren și comparația cu PC-ul](REGISTRE-SMX-II.md).

## [3.6.0] — 2026-11-29

- **LCD 32/33:** citiri FC03 independente în blocurile scurte SMX-II (`E214 × 2`, respectiv `E21B × 1`); dacă 32 rămâne neclar se încearcă doar `E215 × 1`. În loc de „Necitit” generic, panoul distinge lipsa datelor de o excepție sau un cuvânt necunoscut și arată ce s-a citit. Nu deduce 485 din protocolul 07 și nu modifică setările BMS. [Surse și verificare doar prin citire](REGISTRE-SMX-II.md).
- Scriere prin MQTT pentru 04/05/09/10/11/37/38 cu opt-in individual în `mqtt_write_allowlist`. Fereastră R/W de cel mult 5 minute, profil și valoare recitite, o singură scriere; fără adrese arbitrare. Toate scrierile MQTT respectă lista. La upgrade, `clear_faults` și acțiunile de service necesită acum înscriere explicită. Un **broker MQTT 5** este necesar în modul cu scrieri MQTT, pentru a respinge și comenzile retained publicate în timp real. Telemetria implicită rămâne pe 3.1.1.
- Rezultat JSON pe `<prefix>/setting_result`, plus detalii brute în panou. Excepția invertorului (inclusiv `0x0B`) este distinctă de „ACK fără efect”, de lipsa confirmării și de refuzul local. Meniul nereușit nu se reîncearcă prin MQTT în aceeași fereastră. Intrare cu `.` sau `,`, fără rotunjirea pragurilor.
- **Istoric P10:** recitire fără scriere din panou, inclusiv în R. Dacă după ACK lista rămâne identică, este afișată ca neștearsă; nu se retrimite comanda cât timp conținutul rămâne același pe conexiunea curentă. Nicio resetare și nicio modificare a alarmelor active.
- Aceste schimbări nu transformă refuzul fizic la 04/05 sau 36 într-o scriere reușită și nu garantează că firmware-ul șterge istoricul. Nu se modifică bucla BMS, entitățile existente sau contoarele de energie. [Instrucțiuni și exemplu MQTT](DOCS.md#scriere-protejată-prin-mqtt).

## [3.5.0] — 2026-11-29

- **Editare LCD în R/W**: curenți, profil de acumulator, praguri, temporizări și meniurile documentate ale profilului 24 V. Se citește registrul, se scrie o singură dată și se recitește. Rezultatul distinge valoarea păstrată de cea cerută; nu se dezactivează BMS pentru a scrie un prag. P05 se actualizează la fiecare sondaj în R/W și după comandă.
- **07 / 28 / 36:** cu plafon 0, editarea manuală permite 0–80 A în pași de 1 A. Plafoanele pozitive rămân obligatorii. La 0, curenții sunt în continuare blocați prin MQTT și CSV. Blocarea strictă `write_lock` rămâne absolută.
- CSV cu 34 de poziții, cinci coloane și aceleași metadate. Restaurare individuală și pentru 04/05, 09/10/11, 37/38, cu verificarea valorii inițiale. Chimia, protecțiile de descărcare, egalizarea, BMS și RTC nu se importă.
- Afișare `NN_Parametru`, **Rețea de rezervă: V / Hz**, **Import energie AC** și **Sursa sarcinii AC** (invertor/bypass/transfer). Clase HA corectate pentru VA și factorul de putere. Aceleași ID-uri, indexuri și date persistente; nu se rescriu statisticile HA.

## [3.4.1] — 2026-11-29

- **Șterge doar istoricul**: pre-citire, o singură comandă `DF02 = 0x00CC` (FC16, un singur registru) și verificare în P10, inclusiv recitire întârziată după ACK dacă este necesar. Rezultatul indică **înainte → după** și deosebește istoricul neschimbat de o citire incompletă. Nu se repetă scrierea și nu se resetează invertorul. Sloturile indisponibile nu sunt coduri LCD 65535/32767.
- **Erori active pe prima pagină**, cu cod LCD și explicație în română. Nu se ascund la ștergerea istoricului.
- **Buclă închisă (RS485 · SRNE/WOW)** când ambele meniuri sunt citite astfel și nu există alarmă activă de comunicație. Se reîncearcă doar citirea registrelor lipsă; nu se modifică setările BMS. Fără avertizări de „buclă neconfirmată” la date lipsă; o alarmă reală LCD 58 rămâne vizibilă.
- Aceleași opțiuni și ID-uri HA. Verificare în simulator; efectul pe firmware-ul fizic se stabilește prin recitire, nu prin ACK.

## [3.4.0] — 2026-11-29

- În dreapta sus, **Activează R/W…** funcționează cu opțiunile implicite, fără restart. Revine la R după 5 minute, la deconectare sau la cerere. Activarea nu scrie nimic în invertor. Plafoanele, lista de meniuri, pre-citirea și verificarea răspunsului rămân active.
- **Schimbare de permisiuni:** `read_only: true` blochează acum **MQTT**, nu deblocarea manuală din Ingress. Pentru interdicție absolută (numai FC03), folosește noul `write_lock: true`. Cu `read_only: false`, automatizările existente trebuie să deschidă întâi **Mod R/W temporar**, să aștepte confirmarea `on` și să închidă după rezultat. Accesul de service rămâne opt-in separat.
- **Alarmă AC-in indisponibil** și durata episodului observat, în antet și în Home Assistant. Verifică V/Hz de intrare chiar și pe acumulator, cu confirmare la două citiri. Date lipsă sau USB deconectat nu devin pană de rețea. [Exemplu de notificare](PANEL.md#alarmă-pentru-rețeaua-de-rezervă).
- **Conversie incrementală Ah → kWh:** implicit media Vbat observată (maximum 5 minute) doar pentru diferențe noi, Vref pentru intervale insuficiente; `energy_voltage_mode: fixed` rămâne disponibil. Se păstrează componenta directă în kWh, vechiul index virtual din 3.3, baza contorului acumulatorului la Vref și ID-urile din HA. Fără recalcularea istoricului, fără a include consumul total al casei. Nu este contor de decontare.
- Verificări cu registre/USB simulate, broker MQTT și browser; nu reprezintă validare pe un invertor fizic.

## [3.3.0] — 2026-11-29

- Vederea generală și MQTT indică bucla BMS. În buclă închisă configurată, atât SOC cât și tensiunea sunt etichetate **BMS prin invertor**. SOC este estimat de invertor când bucla este dezactivată. Datele neconfirmate și alarma activă 58 au stări distincte; ID-urile existente sunt păstrate.
- Contor virtual de import AC (estimat) în panou și HA Energy. Pornește la zero, persistă per invertor, separă consumatorii pe AC de încărcarea acumulatorului din AC și nu preia energia istorică a casei. Registrul de export nu este folosit. Pierderile nu sunt măsurate; folosește contorul fizic pentru decontare.
- Panoul pornește în **R**; comutator temporar **R/W** după autorizarea `read_only: false`. Nu modifică permisiunile MQTT sau plafoanele de curent. Fără modificări la configurările existente.
- **Export + import CSV** cu cinci coloane LCD și metadate dată, tip/model, APP și BootApp. Previzualizare fără scriere, verificare model/versiuni, confirmare pe rând, verificarea valorii inițiale și recitire după comandă. Nu se importă praguri de protecție, RTC, BMS sau operații de service.
- [Utilizare și limite de măsurare](PANEL.md). Teste pe registre/USB simulate, broker MQTT și panou în browser; nu reprezintă test de scriere pe un invertor fizic.

## [3.2.0] — 2026-11-29

- Panou LCD în română prin Ingress HA (butonul **Deschide interfața web**). Blocuri AC, panouri, acumulator, protecții, erori și energie. Nume cu `_NN`, opțiuni cu marcajul de pe LCD, valori citite separat de cele solicitate. Fără configurare de dashboard și fără port expus în LAN.
- Selectoare MQTT și limite cu stare reală. Comenzi permise doar pentru profilul identificat, serializate, expirabile și verificate prin recitire. `read_only` implicit; plafoane pentru `_07`/`_28`/`_36` inițial zero. Service cu opt-in separat, fără egalizare pe litiu. Sincronizarea ceasului numai la cerere.
- Decodare corectată pentru codurile active (0204–0207) și traduceri în română. Istoric P10 distinct, în ordine cronologică după RTC valid. Ștergere numai istoric, confirmare în panou, recitire a sloturilor; o citire incompletă nu valorează „zero”.
- Corecții la scala E001, stările 2/3 ale mașinii, PF la 0 VA și confirmările Modbus fragmentate. Datele lente absente nu se completează cu praguri vechi sau nominale presupuse.
- SOC, Vref și energia acumulatorului din Ah sunt identificate ca estimări. Vref este fixată per serie în datele persistente ale add-on-ului, pentru a nu rescrie artificial totalul istoric la schimbarea setărilor. Energia PV și a sarcinii rămân contoare raportate.
- Actualizare în loc din 3.0.1, fără schimbarea slug-ului, a topologiei sau a ID-urilor vechi. Nu repară retroactiv statisticile HA deja înregistrate. [Ghidul panoului](PANEL.md).

## [3.1.0] — 2026-11-29

- Actualizare în loc pentru `srne_invertor`: repository.yaml la rădăcină și director de add-on; aceleași prefixe/ID-uri de entități ca în 3.0.1.
- Configurare explicită a portului USB al invertorului, fără lista fixă de ttyUSB; `baud_rate` configurabil, implicit 9600 8N1, slave 1. Fără credențiale MQTT implicite. **Schimbă parola veche la broker dacă ai folosit-o.**
- `read_only: true` implicit, inclusiv pentru RTC. În modul cu scriere, comenzile nu întrerup citirile, se verifică răspunsul Modbus și nu se execută comenzile retained redate la abonare.
- Întâi verifică blocul DC, apoi publică telemetrie înainte de istoricul lent. Reîncearcă același port după o deconectare. Un contor necitit nu mai este convertit la 0 kWh.
- MQTT: corecție callback Paho v2, discovery la (re)conectare cu identificatorul bazat pe seria reală, disponibilitate online/offline. O citire eșuată a seriei nu mai creează dispozitivul alternativ pe baza modelului.
- Ghid de diagnostic pentru USB A-B, MQTT și dispozitive duplicate, fără deconectarea JBD ↔ invertor pe SRNE.

## [3.0.1] — 2026-05-04

- Adăugat totalul de încărcare/descărcare a acumulatorului în kWh pentru HA Energy Dashboard, estimat din Ah și tensiunea de referință (media pragurilor, apoi tipul acumulatorului, apoi tensiunea nominală). Senzorii Ah sunt păstrați.

## [3.0.0] — 2026-05-03

### Bazat pe scan complet P00-P10 (2026-05-03, protocol SRNE v1.96)

#### Added
- **MachineState v1.96** la 0x0210: `5=Inverter operation` (mai precis decat blocul vechi)
- **Fault Records (P10)**: toate 32 records citite la startup si 1/zi; 4 active gasite pe hw
- **Write commands via MQTT** (`srne/cmd/`): output_priority, chg_source, power_on/off, clear_faults, clear_stats, equalize_charge
- **HA Buttons si Number entities** pentru write commands
- **Load energy 7-day history** (F01C-F022, confirmat)
- **Senzori noi**: fault_count, latest_fault_desc, latest_fault_time
- **Senzori noi**: model_code, cpu_build_time, hw_ctrl_version
- **Senzori noi**: chg_source_priority, grid_voltage, grid_frequency
- **Senzori noi**: bat_under_volt_v, bat_improve_chg_volt_v
- **slow_poll_interval** configurabil in config.yaml (default 3600s)
- RTC sync inteligent: verifica drift, sincronizeaza doar daca > 60s, zilnic la 00:05

#### Fixed
- Temperaturi accesibile DOAR via blocul 0x0204 x 31 (0x0220+ standalone → exception_0x02)
- Eliminat E01F-E04D (timed chg/dischg) → exception_0x02 pe HF2430S80-H
- Eliminat E21C-E221 → exception_0x02
- Eliminat E400-E437 (grid connection) → exception_0x02 (off-grid model)
- Filtrate valori 0x7FFF (registri neinitializati: E215, E216, E218)
- MachineState enum corectat per v1.96 (5=Inverter operation vs 9=Running)
- ChargeState corect la 0x010B (nu 0x010C)

#### Changed
- `srne_modbus.py`: structura refacuta cu `read_fast()` si `read_slow()`
- `config.yaml`: adaugat `slow_poll_interval` in options/schema
- Fault records citite separat (nu in slow poll), refresh 24h
- Battery total Ah (total_increasing) prezent in HA Energy Dashboard

---

## [2.0.0] — 2026-05-02

### Bazat pe scan initial (2026-05-02)

#### Added
- Battery charge/discharge Ah azi (F02D, F02E)
- Battery charge/discharge total Ah 32-bit (F034-F037) = 17572 Ah confirmat DessMonitor
- PV/Load total kWh 32-bit (F038-F03B)
- Work times: inv_work_today_min (F03E), inv_work_total_h (F04A)
- Product info: serial_number (0x0035), fw_app_version, fw_boot_version
- 7-day PV/BatChg/BatDchg history (F000-F01B)
- Battery settings: bat_type (LiFePO4 x9), voltage thresholds
- Output priority si chg source (E200/E20F)

#### Fixed
- E-registers in blocuri <= 10 regs (>22 → timeout pe HF2430S80-H)
- ChargeState la 0x010B (per v1.96)
- E004 = BatType (per v1.96), nu MachineState

---

## [1.x.x] — 2026-05-01

### Versiuni intermediare

- v1.3.1: fix output_priority, model info
- v1.3.0: RTC smart sync zilnic la 00:05
- v1.2.0: eliminat temp_controller/temp_battery (0 pe HF2430S80-H)
- v1.1.0: recv_slave_frame cu filtrare adresa bus, Ibat signed, log fisier
- v1.0.0: versiune initiala
