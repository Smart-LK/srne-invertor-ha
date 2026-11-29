# Punere în funcțiune: întâi citire, fără dezinstalare

**Nu reseta invertorul, nu șterge dispozitive și nu dezinstala Mosquitto.** Un config MQTT *retained* (păstrat de broker) poate popula pagina Dispozitive chiar dacă add-on-ul nu mai citește nimic. Proba utilă este o **valoare cu timestamp nou**, nu existența entității.

## 1. Verificări pe instalația existentă (inclusiv 3.0.1)

1. Fă un backup din **Setări → Sistem → Backup**. Păstrează opțiunile add-on-ului în privat și notează ce entități sunt în automatizări/Energy Dashboard. Nu trimite parole sau fișierul de backup.
2. În **Setări → Sistem → Hardware → Tot hardware-ul**, identifică portul care corespunde cablului **USB-A (Wyse) ↔ USB-B pătrat (invertor)**, nu adaptorului JBD. Dacă nu e clar, oprește add-on-ul și compară lista înainte/după scoaterea și reconectarea **doar a USB-ului de monitorizare**. Nu întrerupe RS485-ul bateriei. Folosește calea reală `/dev/serial/by-id/...`; pentru CH340 fără identificator unic, `/dev/serial/by-path/...` cu același port USB fizic. `/dev/ttyUSBn` este ultima soluție: numărul se poate schimba după reboot. Nu ghici `/dev/ttyUSB1`.
3. **Un singur master**: oprește orice scaner, a doua instanță a add-on-ului sau altă integrare care ar deschide același port. Mufa RS485 WiFi / SmartESS a invertorului rămâne **goală**. JBD ↔ invertor rămâne pe **RS485, protocol SRNE**, nu Pylontech. Acesta nu este protocolul PI30.
4. Verifică dacă Mosquitto rulează și integrarea **MQTT** din **Setări → Dispozitive și servicii** este conectată la același broker. La **MQTT → Configurare → Ascultă un subiect**, pornește ascultarea pe `srne/state` (înlocuiește `srne` dacă ai alt `mqtt_topic_prefix`). Nu folosi „Publică”.
5. Consultă **Aplicații/Add-ons → SRNE Invertor Modbus → Jurnal**. Dacă e necesar, corectează calea în Configurare, salvează și repornește **doar add-on-ul**. Dezactivează temporar automatizările care trimit comenzi. Nu proba butoanele Pornire/Oprire, Egalizare, Șterge Faulturi sau Șterge Statistici. **3.0.1 nu are opțiunea `read_only` și poate sincroniza ceasul automat**; pentru o probă strict fără scrieri folosește 3.1.0 în modul implicit.
6. Așteaptă inițializarea (3.0.1 citește inclusiv 32 de înregistrări de istoric înainte de prima stare), apoi cel puțin **două intervale de polling** (implicit 30 s fiecare). Caută două mesaje JSON pe `srne/state` cu `timestamp` diferit, `battery_soc`, `battery_voltage` și `pv_voltage`. Tensiunea trebuie să fie plauzibilă față de afișaj; puterea PV poate fi zero noaptea. Starea nu este retained, deci abonează-te înaintea probei.

### Cum localizezi întreruperea

| Ce observi | Ce verifici în continuare |
|---|---|
| Aplicația nu pornește / `No such file`, `Permission denied`, `busy` | Jurnalul add-on-ului și, dacă nu pornește containerul, **Setări → Sistem → Jurnale → Supervisor**. Verifică portul expus și cine îl folosește. 3.0.1 declară trei căi `/dev/ttyUSB*` fixe; 3.1.0 folosește acces UART, fără lista fixă. |
| `Serial OK`, apoi `Timeout FC03 0x0100x15` | `Serial OK` înseamnă doar port **deschis**. Verifică portul invertorului, cablul USB de date, **9600, 8N1, adresa 1**, lipsa altui master. Nu încerca Pylontech sau alte protocoale BMS. |
| `Exception FC03 ... 0x02` doar pe un registru opțional | Există răspuns Modbus; adresa/blocul nu e suportat. Compară cu blocul DC `0x0100 × 15`, nu cu o scanare generală. |
| `MQTT FAIL`, `Not authorized` sau broker inaccesibil | Verifică autentificarea, `mqtt_host` și `mqtt_port`. Mosquitto HAOS este de obicei `core-mosquitto:1883`. Cu 3.1.0 citirile seriale se văd în jurnal și când brokerul lipsește. |
| `MQTT OK` dar niciun JSON nou | Conectarea la broker nu confirmă Modbus. Caută `FC03 OK` (3.1.0) / `SOC=... Vbat=...` (3.0.1); verifică prefixul exact, brokerul și permisiunile MQTT de publicare/abonare. |
| JSON nou, dar senzor „Necunoscut” | Deschide **MQTT Info** pe senzor: `state_topic` trebuie să coincidă cu topicul ascultat, iar cheia din `value_template` să existe în JSON. Verifică MQTT Discovery în integrare, prefixul (`homeassistant` implicit), câmpul `availability_topic` în 3.1.0 și jurnalul integrării MQTT. |

**Probă serială opțională, fără MQTT:** numai dacă ai deja un mediu Linux cu acces la port, `pyserial` și scriptul `srne_debug.py` din repo. Oprește add-on-ul (și orice alt master pe acel port). `python3 srne_debug.py --scan` doar listează porturile. Cu `PORT` setat la calea reală, `python3 srne_debug.py "$PORT" --addr 1 --baud 9600 --reg 0x0100 15` face o singură citire FC03 și afișează valorile brute. Un răspuns cu CRC valid izolează testul de HA/MQTT. Nu folosi `--write`. Închide scriptul înainte de repornirea add-on-ului. Nu trebuie instalat Python pe HAOS pentru pașii normali de mai sus.

Pentru ajutor sunt suficiente: calea USB aleasă, versiunea add-on-ului, 20–30 de linii de jurnal de la pornire și dacă au venit două mesaje pe `srne/state`. Ascunde parolele, tokenurile și, dacă dorești, seria.

## 2. Actualizare în loc sau instalare nouă

Folosește magazinul HAOS, **nu** copii în `/addons`. URL: `https://github.com/Smart-LK/srne-invertor-ha`. Dacă ai deja acest repo, când **3.1.0** este disponibil pe ramura folosită de magazin: reîncarcă magazinul / caută actualizări și alege **Actualizare** cu backup. Slug-ul rămâne `srne_invertor`; nu schimba prefixele existente. Pentru instalare nouă: **Magazin → ⋮ → Depozite → adaugă URL → SRNE Invertor Modbus → Instalează**.

**Important:** 3.0.1 a conținut credențiale MQTT implicite publice. Dacă le-ai folosit, schimbă parola la sursă (contul folosit de Mosquitto) și în toți clienții care folosesc acel cont. Actualizarea codului **nu** schimbă parola brokerului sau opțiunile deja salvate. Folosește propriul cont MQTT; nu lăsa credențialele în repo sau jurnale.

| Opțiune (3.1.0) | Alegere pentru prima probă |
|---|---|
| `serial_port` | Calea reală identificată la pasul 1; obligatorie la o instalare nouă. |
| `baud_rate`, `modbus_address` | `9600`, `1`. `modbus_address` este slave ID și păstrează numele din 3.0.1. 8 biți, fără paritate, 1 stop. |
| `read_only` | `true`. Doar FC03; fără comenzi MQTT și fără scrierea ceasului (RTC). |
| `poll_interval`, `slow_poll_interval` | `30`, `3600` secunde. Datele lente/istoricul pot lipsi din primul eșantion. |
| `mqtt_host`, `mqtt_port` | `core-mosquitto`, `1883` pentru brokerul local HAOS. |
| `mqtt_user`, `mqtt_password` | Cont valid la broker, introdus local. Fără parolă predefinită. |
| `mqtt_topic_prefix`, `ha_discovery_prefix` | `srne`, `homeassistant` implicit; păstrează valorile reale din instalația ta. |
| `log_level` | `INFO` (temporar `DEBUG` pentru diagnostic). |

Salvează, pornește aplicația și repetă proba din §1. În 3.1.0, `srne/availability` devine `online` după o citire validă și `offline` la pierderea legăturii (inclusiv last will MQTT). Discovery se publică după citirea seriei și se reia după reconectarea la broker. Verifică din nou `srne/state` după o repornire a add-on-ului, fără a schimba portul sau a acționa invertorul.

## 3. Ce sunt cele trei intrări din Dispozitive?

- **SRNE Invertor Modbus — Home Assistant Supervisor** este serviciul aplicației (actualizare, senzori de administrare adesea dezactivați). Nu trebuie să aibă tensiunea bateriei.
- **SRNE Invertor — MQTT** este invertorul. Două intrări pot fi urme ale unui discovery vechi: 3.0.1 folosea `srne_<serie>` dacă citea seria, dar `srne_hf2450s80h` dacă acea citire eșua. Nici zona „Living”, nici o dată pe un buton nu dovedesc care primește date. `unknown` pe un buton neapăsat este normal; timestamp-ul arată apăsarea, nu confirmarea Modbus.
- Întâi confirmă date noi pe topic. Compară **MQTT Info** pentru `device.identifiers`, `unique_id`, `state_topic` și verifică ce dispozitiv are senzorii actualizați și automatizările. **Abia după backup și confirmarea intrării inactive** poți elimina din UI un dispozitiv orfan fără entități folosite; îl poți și lăsa. Dacă revine, identifică vechiul publisher/config discovery înainte de orice curățare. Nu șterge în masă `homeassistant/#`, `srne/#`, integrarea MQTT sau istoricul.

Dacă proba eșuează, oprește **doar** add-on-ul, păstrează jurnalul și restaurează backup-ul add-on-ului/opțiunile anterioare dacă e necesar. O reinstalare nu repară un port greșit și nu șterge automat discovery-ul păstrat de broker.

## 4. După confirmarea telemetriei

Scrierile sunt **opționale** (`read_only: false`, apoi repornire). FC06 este limitat la comenzile existente (prioritate ieșire/sursă încărcare, alimentare, egalizare, ștergeri); FC16 / `0x10` este folosit pentru RTC. Nu sunt teste de comunicație. Nu publica mesaje retained de comandă. Registrele 256 (SOC), 257 (Vbat), 263 (Vpv) sunt **telemetrie**, nu parametri de setat. Add-on-ul nu scrie praguri de baterie, protocol BMS sau calibrare JBD.

Pentru utilizare după test, prefix implicit `srne`:

| Topic de comandă (fără retain) | Valori recunoscute | Registru |
|---|---|---|
| `srne/cmd/output_priority` | 0 = Solar, 1 = Line, 2 = SBU | `0xE204` |
| `srne/cmd/chg_source` | 0 = prioritate PV, 1 = prioritate AC, 2 = hibrid, 3 = doar PV | `0xE20F` |
| `srne/cmd/power_on`, `power_off`, `clear_faults`, `clear_stats`, `equalize` (toate sub `srne/cmd/`) | 1 = acționare, ca butoanele HA | `0xDF00`, `0xDF02`, `0xDF0D` după comandă |

**Acces direct la JBD**, numai dacă îl vrei ulterior: proiect/repo separat, JBD-TOOLS-R V1.7 (RS485) → USB Wyse; pe UP16S015-K V1.3, mufa RJ45 din mijloc este RS485-2 **A2/B2/GNDB**, testată la 9600 8N1 (nu RS232 6P6C). Cele trei mufe RS485-2 sunt în paralel: verifică ce magistrală folosește deja invertorul înainte de a conecta un adaptor. Nu introduce doi masteri pe același bus. Nimic din acest pas nu e necesar pentru testul de mai sus.
