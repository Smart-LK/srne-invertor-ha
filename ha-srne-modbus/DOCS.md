# Punere în funcțiune: întâi citire, fără dezinstalare

**Nu reseta invertorul, nu șterge dispozitive și nu dezinstala Mosquitto.** Un config MQTT *retained* (păstrat de broker) poate popula pagina Dispozitive chiar dacă add-on-ul nu mai citește nimic. Proba utilă este o **valoare cu timestamp nou**, nu existența entității.

## 1. Verificări pe instalația existentă (inclusiv 3.0.1)

1. Fă un backup din **Setări → Sistem → Backup**. Păstrează opțiunile add-on-ului în privat și notează ce entități sunt în automatizări/Energy Dashboard. Nu trimite parole sau fișierul de backup.
2. În **Setări → Sistem → Hardware → Tot hardware-ul**, identifică portul care corespunde cablului **USB-A (Wyse) ↔ USB-B pătrat (invertor)**, nu adaptorului JBD. Dacă nu e clar, oprește add-on-ul și compară lista înainte/după scoaterea și reconectarea **doar a USB-ului de monitorizare**. Nu întrerupe legătura RS485 a acumulatorului. Folosește calea reală `/dev/serial/by-id/...`; pentru CH340 fără identificator unic, `/dev/serial/by-path/...` cu același port USB fizic. `/dev/ttyUSBn` este ultima soluție: numărul se poate schimba după reboot. Nu ghici `/dev/ttyUSB1`.
3. **Un singur master**: oprește orice scaner, a doua instanță a add-on-ului sau altă integrare care ar deschide același port. Mufa RS485 WiFi / SmartESS a invertorului rămâne **goală**. JBD ↔ invertor rămâne pe **RS485, protocol SRNE**, nu Pylontech. Acesta nu este protocolul PI30.
4. Verifică dacă Mosquitto rulează și integrarea **MQTT** din **Setări → Dispozitive și servicii** este conectată la același broker. La **MQTT → Configurare → Ascultă un subiect**, pornește ascultarea pe `srne/state` (înlocuiește `srne` dacă ai alt `mqtt_topic_prefix`). Nu folosi „Publică”.
5. Consultă **Aplicații/Add-ons → SRNE Invertor Modbus → Jurnal**. Dacă e necesar, corectează calea în Configurare, salvează și repornește **doar add-on-ul**. Dezactivează temporar automatizările care trimit comenzi. Nu proba butoanele Pornire/Oprire, Egalizare, Șterge Faulturi sau Șterge Statistici. **3.0.1 nu are opțiunea `read_only` și poate sincroniza ceasul automat**; pentru o probă strict fără scrieri folosește 3.6.0 cu `write_lock: true`.
6. Așteaptă inițializarea (3.0.1 citește inclusiv 32 de înregistrări de istoric înainte de prima stare), apoi cel puțin **două intervale de polling** (implicit 30 s fiecare). Caută două mesaje JSON pe `srne/state` cu `timestamp` diferit, `battery_soc`, `battery_voltage` și `pv_voltage`. Tensiunea trebuie să fie plauzibilă față de afișaj; puterea PV poate fi zero noaptea. Starea nu este retained, deci abonează-te înaintea probei.

### Cum localizezi întreruperea

| Ce observi | Ce verifici în continuare |
|---|---|
| Aplicația nu pornește / `No such file`, `Permission denied`, `busy` | Jurnalul add-on-ului și, dacă nu pornește containerul, **Setări → Sistem → Jurnale → Supervisor**. Verifică portul expus și cine îl folosește. 3.0.1 declară trei căi `/dev/ttyUSB*` fixe; 3.6.0 folosește acces UART, fără lista fixă. |
| `Serial OK`, apoi `Timeout FC03 0x0100x15` | `Serial OK` înseamnă doar port **deschis**. Verifică portul invertorului, cablul USB de date, **9600, 8N1, adresa 1**, lipsa altui master. Nu încerca Pylontech sau alte protocoale BMS. |
| `Exception FC03 ... 0x02` doar pe un registru opțional | Există răspuns Modbus; adresa/blocul nu e suportat. Compară cu blocul DC `0x0100 × 15`, nu cu o scanare generală. |
| `MQTT FAIL`, `Not authorized` sau broker inaccesibil | Verifică autentificarea, `mqtt_host` și `mqtt_port`. Mosquitto HAOS este de obicei `core-mosquitto:1883`. Cu 3.6.0 citirile seriale se văd în jurnal și când brokerul lipsește. |
| `MQTT OK` dar niciun JSON nou | Conectarea la broker nu confirmă Modbus. Caută `FC03 OK` (3.6.0) / `SOC=... Vbat=...` (3.0.1); verifică prefixul exact, brokerul și permisiunile MQTT de publicare/abonare. |
| JSON nou, dar senzor „Necunoscut” | Deschide **MQTT Info** pe senzor: `state_topic` trebuie să coincidă cu topicul ascultat, iar cheia din `value_template` să existe în JSON. Verifică MQTT Discovery în integrare, prefixul (`homeassistant` implicit), câmpul `availability_topic` în 3.6.0 și jurnalul integrării MQTT. |

**Probă serială opțională, fără MQTT:** numai dacă ai deja un mediu Linux cu acces la port, `pyserial` și scriptul `srne_debug.py` din repo. Oprește add-on-ul (și orice alt master pe acel port). `python3 srne_debug.py --scan` doar listează porturile. Cu `PORT` setat la calea reală, `python3 srne_debug.py "$PORT" --addr 1 --baud 9600 --reg 0x0100 15` face o singură citire FC03 și afișează valorile brute. Un răspuns cu CRC valid izolează testul de HA/MQTT. Nu folosi `--write`. Închide scriptul înainte de repornirea add-on-ului. Nu trebuie instalat Python pe HAOS pentru pașii normali de mai sus.

**Dacă numai „32_Interfață BMS” apare necitit:** verifică mai întâi 32 și 33 în panou, în R. Vezi [cum interpretezi FC03 și cum compari cu aplicația SRNE pe PC](REGISTRE-SMX-II.md). Nu ai nevoie de un alt master sau de modificarea setărilor acumulatorului.

Pentru ajutor sunt suficiente: calea USB aleasă, versiunea add-on-ului, 20–30 de linii de jurnal de la pornire și dacă au venit două mesaje pe `srne/state`. Ascunde parolele, tokenurile și, dacă dorești, seria.

## 2. Actualizare în loc sau instalare nouă

Folosește magazinul HAOS, **nu** copii în `/addons`. URL: `https://github.com/Smart-LK/srne-invertor-ha`. Dacă ai deja acest repo, fă backup inclusiv la datele add-on-ului și alege **Actualizare** când noua versiune apare în magazin. Nu schimba URL-ul depozitului sau calea USB care funcționează. Slug-ul rămâne `srne_invertor`; nu schimba prefixele existente. Pentru instalare nouă: **Magazin → ⋮ → Depozite → adaugă URL → SRNE Invertor Modbus → Instalează**.

**De la 3.7.0 la 3.7.1:** după pornire, în dispozitivul MQTT **SRNE Invertor** apare modelul `HF2430S80-H`. Nu șterge dispozitivul: identificatorul bazat pe serie, entitățile și prefixele nu s-au schimbat. Dacă ai verificat deja LCD 39 și ai sincronizat cu `rtc_year_mode: base_2000`, păstrează acea opțiune; nu este nevoie de o nouă sincronizare.

**Prima probă 3.7.x:** setează `write_lock: true` și lasă `fault_history_clear_map: disabled`. În **Home Assistant → Setări → Aplicații (Add-ons) → SRNE Invertor Modbus → Deschide interfața web → Diagnostic protocol**, citește rândul **Protocol (001C brut)** (zecimal și hex). Poți deschide HA în browserul de pe laptop; cablul USB rămâne la Wyse și nu pornești iPower. Nu trebuie să activezi `read_extended_diagnostics` pentru această citire. APP 6.64 și vârsta aparatului nu identifică versiunea protocolului. La **Acumulator**, 32 poate arăta `0x7FFF` și 33 `07 · SRNE/WOW` în același timp; 07 este limita, nu măsurătoarea 0102. În **Energie** verifică seriile după primul sondaj lent. În **Erori** folosește **Recitește istoricul (fără ștergere)**. La **Protecții și semnalizare → 39** compară **YY brut** cu anul afișat simultan în meniul **39 de pe invertor**, fără să salvezi sau să sincronizezi. Pe aparatul verificat, [YY brut 24 și LCD fizic 2024](IPOWER-NT-SMX-II.md#ora-invertorului-și-istoricul-erorilor) corespund opțiunii `rtc_year_mode: base_2000`. Nu folosi `base_2002` pentru a masca diferența de doi ani: alegerea bazei nu potrivește ceasul. Dacă pe alt aparat anul de pe LCD nu dă un reper clar, lasă `unconfirmed`. Nu este necesară altă captură USB. La revenirea la versiunea veche restaurează și backup-ul de date, în special pentru contorul AC-in zilnic.

**Dacă 3.7.0 refuză salvarea cu `Missing option 'rtc_year_mode' in root`:** formularul trimis nu conține toate câmpurile noi. Eroarea este în configurarea add-on-ului, nu pe USB. Oprește doar add-on-ul, redeschide **Configurare**, salvează și pornește-l. Dacă eroarea revine, în **Editare în YAML** adaugă la rădăcina configurației existente doar câmpurile care lipsesc: `rtc_year_mode: unconfirmed`, `fault_history_clear_map: disabled`, `read_extended_diagnostics: false`, câte unul pe linie. Nu înlocui configurația și nu divulga parola MQTT. După pornire, mesajul **„Doar FC03: blocarea strictă este activă în Configurare.”** confirmă `write_lock: true`.

**Important:** 3.0.1 a conținut credențiale MQTT implicite publice. Dacă le-ai folosit, schimbă parola la sursă (contul folosit de Mosquitto) și în toți clienții care folosesc acel cont. Actualizarea codului **nu** schimbă parola brokerului sau opțiunile deja salvate. Folosește propriul cont MQTT; nu lăsa credențialele în repo sau jurnale.

| Opțiune (3.7.x) | Alegere pentru prima probă |
|---|---|
| `serial_port` | Calea reală identificată la pasul 1; obligatorie la o instalare nouă. |
| `baud_rate`, `modbus_address` | `9600`, `1`. `modbus_address` este slave ID și păstrează numele din 3.0.1. 8 biți, fără paritate, 1 stop. |
| `read_only` | `true`. Blochează comenzile **prin MQTT**. Administratorul poate deschide R/W în interfața web, fără restart. RTC nu se sincronizează automat. |
| `write_lock` | `false` implicit. Dacă vrei **numai FC03 în orice situație** (ca la `read_only: true` în 3.3), setează `true`. Blochează și deblocarea din panou. |
| `fault_history_clear_map` | `disabled` implicit. Numai pentru ștergere intenționată: `v1_7`, `v1_96`, `v2_04` și `001C` corespunzător. Nu este necesară pentru recitire și nu forțează ediția. |
| `read_extended_diagnostics` | `false` implicit. Activează [citiri FC03 de diagnostic](AUDIT-REGISTRE-HF.md) în R, maximum un bloc adițional per sondaj pe HF de 24 V, fără schimbarea contoarelor. |
| `rtc_year_mode` | `unconfirmed` implicit: niciun an presupus la 39 sau P10. `base_2002` sau `base_2000` numai după comparația cu LCD 39; folosește octetul fiecărei înregistrări, nu anul curent al HA. Salvarea opțiunii și repornirea add-on-ului nu scriu în invertor. |
| `energy_voltage_mode` | `interval` implicit: Vbat medie pentru **creșteri** în Ah, Vref la date insuficiente. `fixed` folosește mereu Vref pentru creșterile noi. Indexul acumulat nu se recalculează. |
| `ac_import_rebuild_from_history` | `false` implicit. Activează numai după backup și verificarea propunerii în Energie. Reconstruiește din perechile AC-in ale celor șapte zile + azi **o singură dată per serie**, inclusiv cu `write_lock: true`. |
| `ac_import_offset_kwh` | `0.0` implicit. Index în kWh **anterior** ferestrei de reconstrucție; nu este indexul de azi. Nu se reaplică la restart. [Pași, formulă, exemplu și continuitatea HA](PANEL.md#reconstrucție-din-istoric-și-offset). |
| `ac_charger_efficiency_pct` | `100.0` implicit (fără corecție). Introdu randamentul AC→DC în procente (1–100), de exemplu `90`. Alege-l înainte de reconstrucție: se împarte energia DC de încărcare la `0,90`, nu și sarcina AC sau offsetul. O modificare ulterioară nu recalculează indexul salvat. |
| `mqtt_write_allowlist` | Lista locală de meniuri/acțiuni autorizate prin MQTT. `[]` interzice toate scrierile MQTT; nu afectează panoul sau CSV. Detalii și exemplu mai jos. |
| `allow_service_commands` | `false`. Comenzile de service rămân blocate chiar dacă activezi editarea meniurilor. |
| `write_limit_total_a`, `write_limit_ac_a`, `write_limit_pv_a` | `0`: meniul 07, 28, respectiv 36 este editabil **manual** în R/W (0–80 A), dar blocat pentru MQTT/CSV. Un plafon pozitiv se respectă și la editarea manuală. |
| `poll_interval`, `slow_poll_interval` | `30`, `3600` secunde. Datele lente/istoricul pot lipsi din primul eșantion. |
| `mqtt_host`, `mqtt_port` | `core-mosquitto`, `1883` pentru brokerul local HAOS. |
| `mqtt_user`, `mqtt_password` | Cont valid la broker, introdus local. Fără parolă predefinită. |
| `mqtt_topic_prefix`, `ha_discovery_prefix` | `srne`, `homeassistant` implicit; păstrează valorile reale din instalația ta. |
| `log_level` | `INFO` (temporar `DEBUG` pentru diagnostic). |

Salvează, pornește aplicația și repetă proba din §1. În 3.6.0, `srne/availability` devine `online` după o citire validă și `offline` la pierderea legăturii (inclusiv last will MQTT). Discovery se publică după citirea seriei și se reia după reconectarea la broker. Verifică din nou `srne/state` după o repornire a add-on-ului, fără a schimba portul sau a acționa invertorul.

## 3. Ce sunt cele trei intrări din Dispozitive?

- **SRNE Invertor Modbus — Home Assistant Supervisor** este serviciul aplicației (actualizare, senzori de administrare adesea dezactivați). Nu trebuie să aibă tensiunea acumulatorului.
- **SRNE Invertor — MQTT** este invertorul. Două intrări pot fi urme ale unui discovery vechi: 3.0.1 folosea `srne_<serie>` dacă citea seria, dar `srne_hf2450s80h` dacă acea citire eșua. Nici zona „Living”, nici o dată pe un buton nu dovedesc care primește date. `unknown` pe un buton neapăsat este normal; timestamp-ul arată apăsarea, nu confirmarea Modbus.
- Întâi confirmă date noi pe topic. Compară **MQTT Info** pentru `device.identifiers`, `unique_id`, `state_topic` și verifică ce dispozitiv are senzorii actualizați și automatizările. **Abia după backup și confirmarea intrării inactive** poți elimina din UI un dispozitiv orfan fără entități folosite; îl poți și lăsa. Dacă revine, identifică vechiul publisher/config discovery înainte de orice curățare. Nu șterge în masă `homeassistant/#`, `srne/#`, integrarea MQTT sau istoricul.

Dacă proba eșuează, oprește **doar** add-on-ul, păstrează jurnalul și restaurează backup-ul add-on-ului/opțiunile anterioare dacă e necesar. Pentru revenirea la 3.3.0 restaurează și **datele add-on-ului din backup-ul de dinaintea actualizării**: formatul nou al indexului conține și Wh acumulați. O reinstalare nu repară un port greșit și nu șterge automat discovery-ul păstrat de broker.

## 4. După confirmarea telemetriei

Apasă **Deschide interfața web** în pagina **SRNE Invertor Modbus**. Nu se copiază fișiere în HA. În modul implicit, compară, de exemplu, `01_Prioritate alimentare consumatori` și `06_Surse de încărcare a acumulatorului` cu opțiunile de pe LCD. La **Erori** vezi textele active separat de înregistrările mai vechi. La **Energie**, energia încărcată și descărcată în kWh este estimată din Ah; kWh pentru PV și sarcină provin direct din invertor.

**În antet:** un cod LCD activ apare cu explicația în română, indiferent de fila deschisă. Ștergerea istoricului nu îl înlătură. În **Erori** verifică rezultatul **N → M înregistrări** după recitire, nu doar ACK din jurnal. Pe hartă V1.96/V2.04 poți vedea, de exemplu, **Buclă închisă (RS485 · SRNE/WOW)** și ambele etichete **BMS prin invertor**. Cu BMS dezactivat, numai SOC este estimat de invertor. La date lipsă nu apare o alertă BMS; pierderea de comunicație semnalată de aparat apare ca **LCD 58**. Nu umbla la cablul BMS ca să testezi.

În **Energie** găsești **Import energie AC**. În HA Energy adaugă acest senzor la **Rețea electrică → Consum**, nu producția PV sau consumul total al casei. Așteaptă citirea contoarelor și Vref; un contor nou începe implicit la zero. Dacă vii din 3.3.0, își păstrează indexul și data de început. Păstrează `/data` în backup. Compară diferențele de index cu contorul fizic pe aceeași perioadă și folosește-l pe cel fizic pentru decontare.

**Dacă apare „Import energie AC: Necitit”**, deschide **Energie** și citește textul de sub index. În 3.7.1, **Contoare → Detalii de conversie Ah → kWh** arată „Sarcină din rețea astăzi” și „Încărcare din rețea astăzi”; din 3.7.2 sunt afișate împreună chiar sub index, cu estimarea de azi. Mesajul „Index cumulativ păstrat, dar suspendat” nu înseamnă că lipsesc datele zilnice. Poți folosi [reconstrucția din istoric și offset](PANEL.md#reconstrucție-din-istoric-și-offset); verifică întâi propunerea, nu seta o ediție de protocol presupusă. Nu șterge indexul, nu activa R/W și nu modifica un prag sau ceasul. [De ce o zi citibilă nu garantează disponibilitatea indexului HA](PANEL.md#contor-import-energie-ac).

În **Setări CSV** poți descărca un instantaneu și previzualiza un import **fără scrieri**. Fișierul are cinci coloane, plus metadate în rânduri separate (data exportului, tip/model, APP, BootApp). Se aplică numai rândurile permise, individual.

**Disponibilitatea rezervei nu depinde de consum.** În antet, linia „Rețea de rezervă: V / Hz” arată ce se observă la intrare. Poți crea o notificare pe **Lipsă rețea de rezervă AC-in** (`on` = problemă) sau folosi **Durată fără rețea de rezervă**. Dacă se pierde USB-ul ori nu sunt valori valide nu se declară pană. Nu deconecta alimentări pentru o probă; compară V/Hz cu LCD-ul în utilizarea normală. [Praguri și exemplu de notificare](https://github.com/Smart-LK/srne-invertor-ha/blob/main/ha-srne-modbus/PANEL.md#alarmă-pentru-rețeaua-de-rezervă).

**Scriere manuală:** în dreapta sus apasă **Activează R/W…** și confirmă. Cu opțiunile implicite nu trebuie să modifici configurația sau să repornești nimic. Schimbă numai parametrul dorit, verifică **Rezultat comandă** și valoarea recitită, apoi apasă **Revino la R**. Fereastra expiră după 5 minute. Lasă `allow_service_commands: false` pentru utilizare normală. [Lista meniurilor și protecțiilor](https://github.com/Smart-LK/srne-invertor-ha/blob/main/ha-srne-modbus/PANEL.md#cum-schimbi-o-setare).

### Compatibilitate cu MQTT

- **Migrare 3.3 → 3.4 pentru automatizări care scriu:** cu `read_only: false` acestea nu mai pot scrie permanent. Mai întâi apelează `switch.turn_on` pe **Mod R/W temporar** (`switch.srne_invertor_mod_rw` implicit), așteaptă starea `on`, trimite schimbarea, verifică rezultatul și starea recitită, apoi `switch.turn_off`. Nu trimite OFF imediat după comandă: poate anula comanda încă în așteptare. ON repetat nu prelungește o fereastră deja activă. `ON`/`OFF` pe `<prefix>/cmd/write_mode` nu scriu în invertor; starea confirmată este `<prefix>/write_mode`. ID-urile vechi ale meniurilor rămân neschimbate. **Pentru alarmă, observație și export CSV poți lăsa `read_only: true`.**
- Starea rămâne `<prefix>/state`, fără retain. Meniurile de tip select au opțiuni text (inclusiv eticheta LCD), topic de stare și `optimistic: false`. Selectoarele și butoanele sunt indisponibile în modul doar citire; **panoul Ingress afișează în continuare valorile curente**. În HA poți folosi și atributele `parametri` la **Acces panou LCD** / `inregistrari` la **Număr de erori în istoric**.
- Comenzile sunt `<prefix>/cmd/<comandă>`, **fără retain**; rezultatul apare la `<prefix>/command_result`, în senzorul **Rezultat comandă**, în panou și în jurnal. În modul cu scrieri, add-on-ul se abonează cu MQTT 5: nu cere comenzi păstrate la abonare și respinge și publicările live cu `retain`. Folosește credențiale/ACL-uri de broker care nu permit altor clienți neautorizați să publice comenzi. Ingress și automatizările folosesc același master serial. Profilul de acumulator și interfața/protocolul BMS nu pot fi modificate prin MQTT.
- `output_priority` și `chg_source` acceptă în continuare indicii întregi 0–2 (SOL/UTI/SBU), respectiv 0–3 (CSO/CUB/SNU/OSO). Cele două entități `number` vechi și ID-urile lor se păstrează pentru automatizări. Pentru utilizare manuală folosește selectoarele cu descrieri. La upgrade, HA păstrează și numele personalizate de utilizator, dacă există.
- `clear_faults` înseamnă **numai ștergere istoric**. `clear_stats`, `power_on`, `power_off`, `power_onoff` și `equalize` sunt comenzi vechi de **service**, blocate implicit. Chiar și cu opt-in, egalizarea este refuzată pe profilul litiu și dacă permisiunea de egalizare nu a fost citită ca activă. Pentru aceste comenzi de service, „ACK” înseamnă răspuns Modbus, nu măsurare a efectului fizic. Nu le folosi ca teste.

### Scriere protejată prin MQTT

**Configurația locală decide ce poate fi scris**; payload-ul nu conține adresă, funcție Modbus sau parolă. Pentru un broker local cu MQTT 5 (de exemplu Mosquitto 2), exemplu restrâns **numai la meniul 25**, alarma sonoră:

```yaml
read_only: false
write_lock: false
mqtt_write_allowlist: ["25"]
allow_service_commands: false
```

Păstrează celelalte opțiuni ale instalației. Salvează și repornește doar add-on-ul după schimbarea opțiunilor. Add-on-ul folosește **MQTT 5 când autorizezi scrieri MQTT**, pentru a distinge inclusiv mesajele live cu `retain`; clienții HA/automatizările care publică pot folosi și MQTT 3.1.1. Cu un broker exclusiv 3.1.1, lasă `read_only: true`: telemetria și panoul funcționează fără scrieri MQTT. Autorizează la broker numai clienți de încredere: publicare strict pe topicurile de comandă necesare; starea, rezultatele și discovery trebuie publicate numai de add-on. Fereastra R/W este comună clienților autorizați, **nu înlocuiește autentificarea sau ACL-ul**.

**Exemplu de secvență** (prefix implicit `srne`; toate comenzile fără `retain`, preferabil QoS 0):

1. Abonează-te **înainte** la `srne/command_result` (text), `srne/setting_result` (JSON), `srne/write_mode` și `srne/state`. Așteaptă telemetrie nouă de la aparatul corect.
2. Publică `ON` pe `srne/cmd/write_mode`. Așteaptă confirmarea pe **`srne/write_mode`**. ON repetat nu prelungește fereastra. Nu salva o comandă pentru livrare offline.
3. Dacă dorești activarea sonorului, publică textul **`Activat (ENA)`** pe **`srne/cmd/buzzer`** sau folosește selectorul `25_…` de pe dispozitivul MQTT. Așteaptă rezultatul pentru meniul `25`. Dacă este deja activ, se face numai citirea. Verifică și valoarea în `srne/state` → `panel` → `25`.
4. După rezultat, publică `OFF` pe `srne/cmd/write_mode`; dacă lipsește rezultatul, închide fereastra și **verifică starea**, nu retrimite orbește. OFF, expirarea, pierderea USB/MQTT sau schimbarea aparatului invalidează cererile vechi. Nu se persistă o coadă de scrieri. O scriere deja transmisă nu poate fi anulată.

**Meniurile numerice adăugate** sunt autorizate individual, ca șiruri cu două cifre (de exemplu `"11"`). Descoperirea HA creează șapte entități `number`, cu stare citită și fără actualizare optimistă. În afara ferestrei, fără permisiune, profil sau valoare validă, nu sunt disponibile. Pentru automatizări directe:

| Permisiune | Topic după `srne/cmd/` | Payload: unitate fizică | Câmp recitit în `srne/state` |
|---|---|---|---|
| `04` | `lcd_04` | V acumulator, pas 0,2 | `bat_switch_to_line_v` |
| `05` | `lcd_05` | V acumulator, pas 0,2 | `bat_switch_to_inverter_v` |
| `09` | `lcd_09` | V boost, pas 0,2 | `bat_improve_chg_volt_v` |
| `10` | `lcd_10` | minute, pas 5 | `bat_improve_chg_time_min` |
| `11` | `lcd_11` | V menținere (float), pas 0,2 | `bat_float_chg_volt_v` |
| `37` | `lcd_37` | V revenire la boost, pas 0,2 | `bat_improve_chg_back_volt_v` |
| `38` | `lcd_38` | V ieșire AC configurată: 220/230/240 | `output_volt_set_v` |

Punctul și virgula zecimală sunt acceptate; nu se rotunjește la pasul cel mai apropiat. Valorile P05 sunt **întregi scalați**, nu IEEE float. Se recitesc valoarea inițială și, pentru P05, profilul de 24 V/chimia. Dacă nu mai corespund citirii de la admiterea cererii, nu se suprascrie noua setare. Panoul nu schimbă 01/08/32/33 ca să facă un prag inscriptibil.

**Rezultat pentru automatizări.** `srne/setting_result` este un eveniment fără retain pentru **o setare ajunsă la execuție**, din `mqtt`, `panel` sau `csv`; nu este stare dorită și nu acoperă butoanele de service. Include `menu`, `source`, `register`, `unit`, `requested`, `before`, `readback`, cuvintele corespunzătoare `*_raw`, `ack`, `exception` și `status`. De exemplu, pentru captura de la 04, traseul echivalent reprodus în simulator dă:

```json
{"source":"mqtt","menu":"04","register":"0xE01B","unit":"V","status":"refused","requested":26.8,"before":27.0,"readback":27.0,"requested_raw":134,"before_raw":135,"readback_raw":135,"ack":false,"exception":"0x0B"}
```

- `applied` = ACK valid **și** FC03 exact cât s-a cerut. `already_set` = pre-citirea era deja egală; niciun FC06.
- `refused` = excepție explicită a aparatului; `unchanged` / `adjusted` = ACK dar valoarea a rămas aceeași / a fost recitită alta. `unverified` = nu se poate confirma (ACK invalid/absent, recitire indisponibilă sau pierdere serială). După aceste rezultate, acel meniu nu mai primește scrieri **MQTT** în fereastra curentă; celelalte nu se blochează. Nu redeschide R/W automat ca să forțezi o valoare.
- `blocked` / `stale` = interdicție sau precondiție invalidată, fără scriere. `null` înseamnă că nu există acea observație, nu zero. Pentru respingere înainte de admitere, anulare în coadă, RTC și istoric, urmărește `command_result`. Mesajele retained nu se execută. Nici absența unui eveniment, nici acceptarea publicării de către broker nu confirmă o scriere.

**La 07**, `applied` în `setting_result` înseamnă că E20A a corespuns cererii la recitirea imediată, nu că limita persistă. Pentru limita de la sondajul curent folosește `max_chg_current_a` și `timestamp` din `<prefix>/state`; nu repeta automat o comandă pentru a contracara o limită de încărcare.

**Migrare din 3.5.0:** implicit sunt listate `01, 02, 03, 06, 07, 22–28, 36, 39` (39 = `sync_clock`). Se păstrează topicurile/ID-urile vechi. În 3.6.3 simpla înscriere a lui 39 nu permite sincronizarea: cu `rtc_year_mode: unconfirmed` comanda este refuzată chiar și în R/W. Pentru 07, 28 și 36 rămâne obligatoriu plafonul de curent nenul și pasul de 5 A la MQTT. Cele șapte setări noi nu sunt autorizate automat. **Ștergerea prin MQTT** cere și harta selectată cu `001C` corespunzător, și adăugarea explicită a `clear_faults` (nu necesită service); din Ingress nu este nevoie de această opțiune. Pentru vechile operații de service trebuie atât `allow_service_commands: true`, cât și numele exact în listă. Pentru operare normală lasă-le blocate. O listă goală nu permite nicio scriere MQTT, nici prin aliasurile vechi. Nu există topic pentru registre brute, profil 08, protecțiile acumulatorului, egalizare din meniurile 16–20 sau configurația BMS 32/33.

Add-on-ul nu scrie în registrele de telemetrie 256 (SOC), 257 (Vbat), 263 (Vpv), nu schimbă automat RS485/BMS și nu comunică direct cu JBD. Proiectul pentru acces direct la BMS rămâne separat.
