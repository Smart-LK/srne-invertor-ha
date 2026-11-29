# Punere în funcțiune: întâi citire, fără dezinstalare

**Nu reseta invertorul, nu șterge dispozitive și nu dezinstala Mosquitto.** Un config MQTT *retained* (păstrat de broker) poate popula pagina Dispozitive chiar dacă add-on-ul nu mai citește nimic. Proba utilă este o **valoare cu timestamp nou**, nu existența entității.

## 1. Verificări pe instalația existentă (inclusiv 3.0.1)

1. Fă un backup din **Setări → Sistem → Backup**. Păstrează opțiunile add-on-ului în privat și notează ce entități sunt în automatizări/Energy Dashboard. Nu trimite parole sau fișierul de backup.
2. În **Setări → Sistem → Hardware → Tot hardware-ul**, identifică portul care corespunde cablului **USB-A (Wyse) ↔ USB-B pătrat (invertor)**, nu adaptorului JBD. Dacă nu e clar, oprește add-on-ul și compară lista înainte/după scoaterea și reconectarea **doar a USB-ului de monitorizare**. Nu întrerupe legătura RS485 a acumulatorului. Folosește calea reală `/dev/serial/by-id/...`; pentru CH340 fără identificator unic, `/dev/serial/by-path/...` cu același port USB fizic. `/dev/ttyUSBn` este ultima soluție: numărul se poate schimba după reboot. Nu ghici `/dev/ttyUSB1`.
3. **Un singur master**: oprește orice scaner, a doua instanță a add-on-ului sau altă integrare care ar deschide același port. Mufa RS485 WiFi / SmartESS a invertorului rămâne **goală**. JBD ↔ invertor rămâne pe **RS485, protocol SRNE**, nu Pylontech. Acesta nu este protocolul PI30.
4. Verifică dacă Mosquitto rulează și integrarea **MQTT** din **Setări → Dispozitive și servicii** este conectată la același broker. La **MQTT → Configurare → Ascultă un subiect**, pornește ascultarea pe `srne/state` (înlocuiește `srne` dacă ai alt `mqtt_topic_prefix`). Nu folosi „Publică”.
5. Consultă **Aplicații/Add-ons → SRNE Invertor Modbus → Jurnal**. Dacă e necesar, corectează calea în Configurare, salvează și repornește **doar add-on-ul**. Dezactivează temporar automatizările care trimit comenzi. Nu proba butoanele Pornire/Oprire, Egalizare, Șterge Faulturi sau Șterge Statistici. **3.0.1 nu are opțiunea `read_only` și poate sincroniza ceasul automat**; pentru o probă strict fără scrieri folosește 3.5.0 cu `write_lock: true`.
6. Așteaptă inițializarea (3.0.1 citește inclusiv 32 de înregistrări de istoric înainte de prima stare), apoi cel puțin **două intervale de polling** (implicit 30 s fiecare). Caută două mesaje JSON pe `srne/state` cu `timestamp` diferit, `battery_soc`, `battery_voltage` și `pv_voltage`. Tensiunea trebuie să fie plauzibilă față de afișaj; puterea PV poate fi zero noaptea. Starea nu este retained, deci abonează-te înaintea probei.

### Cum localizezi întreruperea

| Ce observi | Ce verifici în continuare |
|---|---|
| Aplicația nu pornește / `No such file`, `Permission denied`, `busy` | Jurnalul add-on-ului și, dacă nu pornește containerul, **Setări → Sistem → Jurnale → Supervisor**. Verifică portul expus și cine îl folosește. 3.0.1 declară trei căi `/dev/ttyUSB*` fixe; 3.5.0 folosește acces UART, fără lista fixă. |
| `Serial OK`, apoi `Timeout FC03 0x0100x15` | `Serial OK` înseamnă doar port **deschis**. Verifică portul invertorului, cablul USB de date, **9600, 8N1, adresa 1**, lipsa altui master. Nu încerca Pylontech sau alte protocoale BMS. |
| `Exception FC03 ... 0x02` doar pe un registru opțional | Există răspuns Modbus; adresa/blocul nu e suportat. Compară cu blocul DC `0x0100 × 15`, nu cu o scanare generală. |
| `MQTT FAIL`, `Not authorized` sau broker inaccesibil | Verifică autentificarea, `mqtt_host` și `mqtt_port`. Mosquitto HAOS este de obicei `core-mosquitto:1883`. Cu 3.5.0 citirile seriale se văd în jurnal și când brokerul lipsește. |
| `MQTT OK` dar niciun JSON nou | Conectarea la broker nu confirmă Modbus. Caută `FC03 OK` (3.5.0) / `SOC=... Vbat=...` (3.0.1); verifică prefixul exact, brokerul și permisiunile MQTT de publicare/abonare. |
| JSON nou, dar senzor „Necunoscut” | Deschide **MQTT Info** pe senzor: `state_topic` trebuie să coincidă cu topicul ascultat, iar cheia din `value_template` să existe în JSON. Verifică MQTT Discovery în integrare, prefixul (`homeassistant` implicit), câmpul `availability_topic` în 3.5.0 și jurnalul integrării MQTT. |

**Probă serială opțională, fără MQTT:** numai dacă ai deja un mediu Linux cu acces la port, `pyserial` și scriptul `srne_debug.py` din repo. Oprește add-on-ul (și orice alt master pe acel port). `python3 srne_debug.py --scan` doar listează porturile. Cu `PORT` setat la calea reală, `python3 srne_debug.py "$PORT" --addr 1 --baud 9600 --reg 0x0100 15` face o singură citire FC03 și afișează valorile brute. Un răspuns cu CRC valid izolează testul de HA/MQTT. Nu folosi `--write`. Închide scriptul înainte de repornirea add-on-ului. Nu trebuie instalat Python pe HAOS pentru pașii normali de mai sus.

Pentru ajutor sunt suficiente: calea USB aleasă, versiunea add-on-ului, 20–30 de linii de jurnal de la pornire și dacă au venit două mesaje pe `srne/state`. Ascunde parolele, tokenurile și, dacă dorești, seria.

## 2. Actualizare în loc sau instalare nouă

Folosește magazinul HAOS, **nu** copii în `/addons`. URL: `https://github.com/Smart-LK/srne-invertor-ha`. Dacă ai deja acest repo, reîncarcă magazinul / caută actualizări și alege **Actualizare la 3.5.0** cu backup. Nu schimba URL-ul depozitului sau calea USB care funcționează. Slug-ul rămâne `srne_invertor`; nu schimba prefixele existente. Pentru instalare nouă: **Magazin → ⋮ → Depozite → adaugă URL → SRNE Invertor Modbus → Instalează**.

**Important:** 3.0.1 a conținut credențiale MQTT implicite publice. Dacă le-ai folosit, schimbă parola la sursă (contul folosit de Mosquitto) și în toți clienții care folosesc acel cont. Actualizarea codului **nu** schimbă parola brokerului sau opțiunile deja salvate. Folosește propriul cont MQTT; nu lăsa credențialele în repo sau jurnale.

| Opțiune (3.5.0) | Alegere pentru prima probă |
|---|---|
| `serial_port` | Calea reală identificată la pasul 1; obligatorie la o instalare nouă. |
| `baud_rate`, `modbus_address` | `9600`, `1`. `modbus_address` este slave ID și păstrează numele din 3.0.1. 8 biți, fără paritate, 1 stop. |
| `read_only` | `true`. Blochează comenzile **prin MQTT**. Administratorul poate deschide R/W în interfața web, fără restart. RTC nu se sincronizează automat. |
| `write_lock` | `false` implicit. Dacă vrei **numai FC03 în orice situație** (ca la `read_only: true` în 3.3), setează `true`. Blochează și deblocarea din panou. |
| `energy_voltage_mode` | `interval` implicit: Vbat medie pentru **creșteri** în Ah, Vref la date insuficiente. `fixed` folosește mereu Vref pentru creșterile noi. Indexul acumulat nu se recalculează. |
| `allow_service_commands` | `false`. Comenzile de service rămân blocate chiar dacă activezi editarea meniurilor. |
| `write_limit_total_a`, `write_limit_ac_a`, `write_limit_pv_a` | `0`: meniul 07, 28, respectiv 36 este editabil **manual** în R/W (0–80 A), dar blocat pentru MQTT/CSV. Un plafon pozitiv se respectă și la editarea manuală. |
| `poll_interval`, `slow_poll_interval` | `30`, `3600` secunde. Datele lente/istoricul pot lipsi din primul eșantion. |
| `mqtt_host`, `mqtt_port` | `core-mosquitto`, `1883` pentru brokerul local HAOS. |
| `mqtt_user`, `mqtt_password` | Cont valid la broker, introdus local. Fără parolă predefinită. |
| `mqtt_topic_prefix`, `ha_discovery_prefix` | `srne`, `homeassistant` implicit; păstrează valorile reale din instalația ta. |
| `log_level` | `INFO` (temporar `DEBUG` pentru diagnostic). |

Salvează, pornește aplicația și repetă proba din §1. În 3.5.0, `srne/availability` devine `online` după o citire validă și `offline` la pierderea legăturii (inclusiv last will MQTT). Discovery se publică după citirea seriei și se reia după reconectarea la broker. Verifică din nou `srne/state` după o repornire a add-on-ului, fără a schimba portul sau a acționa invertorul.

## 3. Ce sunt cele trei intrări din Dispozitive?

- **SRNE Invertor Modbus — Home Assistant Supervisor** este serviciul aplicației (actualizare, senzori de administrare adesea dezactivați). Nu trebuie să aibă tensiunea acumulatorului.
- **SRNE Invertor — MQTT** este invertorul. Două intrări pot fi urme ale unui discovery vechi: 3.0.1 folosea `srne_<serie>` dacă citea seria, dar `srne_hf2450s80h` dacă acea citire eșua. Nici zona „Living”, nici o dată pe un buton nu dovedesc care primește date. `unknown` pe un buton neapăsat este normal; timestamp-ul arată apăsarea, nu confirmarea Modbus.
- Întâi confirmă date noi pe topic. Compară **MQTT Info** pentru `device.identifiers`, `unique_id`, `state_topic` și verifică ce dispozitiv are senzorii actualizați și automatizările. **Abia după backup și confirmarea intrării inactive** poți elimina din UI un dispozitiv orfan fără entități folosite; îl poți și lăsa. Dacă revine, identifică vechiul publisher/config discovery înainte de orice curățare. Nu șterge în masă `homeassistant/#`, `srne/#`, integrarea MQTT sau istoricul.

Dacă proba eșuează, oprește **doar** add-on-ul, păstrează jurnalul și restaurează backup-ul add-on-ului/opțiunile anterioare dacă e necesar. Pentru revenirea la 3.3.0 restaurează și **datele add-on-ului din backup-ul de dinaintea actualizării**: formatul nou al indexului conține și Wh acumulați. O reinstalare nu repară un port greșit și nu șterge automat discovery-ul păstrat de broker.

## 4. După confirmarea telemetriei

Apasă **Deschide interfața web** în pagina **SRNE Invertor Modbus**. Nu se copiază fișiere în HA. În modul implicit, compară, de exemplu, `01_Prioritate alimentare consumatori` și `06_Surse de încărcare a acumulatorului` cu opțiunile de pe LCD. La **Erori** vezi textele active separat de înregistrările mai vechi. La **Energie**, energia încărcată și descărcată în kWh este estimată din Ah; kWh pentru PV și sarcină provin direct din invertor.

**În antet:** un cod LCD activ apare cu explicația în română, indiferent de fila deschisă. Ștergerea istoricului nu îl înlătură. În **Erori** verifică rezultatul **N → M înregistrări** după recitire, nu doar ACK din jurnal. Pentru bucla BMS vezi, de exemplu, **Buclă închisă (RS485 · SRNE/WOW)** și ambele etichete **BMS prin invertor**. Cu BMS dezactivat, numai SOC este estimat de invertor. La date lipsă nu apare o alertă BMS; pierderea de comunicație semnalată de aparat apare ca **LCD 58**. Nu umbla la cablul BMS ca să testezi.

În **Energie** găsești **Import energie AC**. În HA Energy adaugă acest senzor la **Rețea electrică → Consum**, nu producția PV sau consumul total al casei. Așteaptă citirea contoarelor și Vref; un contor nou începe la zero. Dacă vii din 3.3.0, își păstrează indexul și data de început. Păstrează `/data` în backup. Compară diferențele de index cu contorul fizic pe aceeași perioadă și folosește-l pe cel fizic pentru decontare.

În **Setări CSV** poți descărca un instantaneu și previzualiza un import **fără scrieri**. Fișierul are cinci coloane, plus metadate în rânduri separate (data exportului, tip/model, APP, BootApp). Se aplică numai rândurile permise, individual.

**Disponibilitatea rezervei nu depinde de consum.** În antet, linia „Rețea de rezervă: V / Hz” arată ce se observă la intrare. Poți crea o notificare pe **Lipsă rețea de rezervă AC-in** (`on` = problemă) sau folosi **Durată fără rețea de rezervă**. Dacă se pierde USB-ul ori nu sunt valori valide nu se declară pană. Nu deconecta alimentări pentru o probă; compară V/Hz cu LCD-ul în utilizarea normală. [Praguri și exemplu de notificare](https://github.com/Smart-LK/srne-invertor-ha/blob/main/ha-srne-modbus/PANEL.md#alarmă-pentru-rețeaua-de-rezervă).

**Scriere manuală:** în dreapta sus apasă **Activează R/W…** și confirmă. Cu opțiunile implicite nu trebuie să modifici configurația sau să repornești nimic. Schimbă numai parametrul dorit, verifică **Rezultat comandă** și valoarea recitită, apoi apasă **Revino la R**. Fereastra expiră după 5 minute. Lasă `allow_service_commands: false` pentru utilizare normală. [Lista meniurilor și protecțiilor](https://github.com/Smart-LK/srne-invertor-ha/blob/main/ha-srne-modbus/PANEL.md#cum-schimbi-o-setare).

### Compatibilitate cu MQTT

- **Migrare 3.3 → 3.4 pentru automatizări care scriu:** cu `read_only: false` acestea nu mai pot scrie permanent. Mai întâi apelează `switch.turn_on` pe **Mod R/W temporar** (`switch.srne_invertor_mod_rw` implicit), așteaptă starea `on`, trimite schimbarea, verifică rezultatul și starea recitită, apoi `switch.turn_off`. Nu trimite OFF imediat după comandă: poate anula comanda încă în așteptare. ON repetat nu prelungește o fereastră deja activă. `ON`/`OFF` pe `<prefix>/cmd/write_mode` nu scriu în invertor; starea confirmată este `<prefix>/write_mode`. ID-urile vechi ale meniurilor rămân neschimbate. **Pentru alarmă, observație și export CSV poți lăsa `read_only: true`.**
- Starea rămâne `<prefix>/state`, fără retain. Meniurile de tip select au opțiuni text (inclusiv eticheta LCD), topic de stare și `optimistic: false`. Selectoarele și butoanele sunt indisponibile în modul doar citire; **panoul Ingress afișează în continuare valorile curente**. În HA poți folosi și atributele `parametri` la **Acces panou LCD** / `inregistrari` la **Număr de erori în istoric**.
- Comenzile sunt `<prefix>/cmd/<comandă>`, **fără retain**; rezultatul apare la `<prefix>/command_result`, în senzorul **Rezultat comandă**, în panou și în jurnal. Mesajele retained redate la (re)abonare sunt ignorate. Folosește credențiale/ACL-uri de broker care nu permit altor clienți neautorizați să publice comenzi. Ingress și automatizările folosesc același master serial. Noile comenzi pentru profil, praguri și BMS nu sunt publicate ca entități MQTT inscriptibile.
- `output_priority` și `chg_source` acceptă în continuare indicii întregi 0–2 (SOL/UTI/SBU), respectiv 0–3 (CSO/CUB/SNU/OSO). Cele două entități `number` vechi și ID-urile lor se păstrează pentru automatizări. Pentru utilizare manuală folosește selectoarele cu descrieri. La upgrade, HA păstrează și numele personalizate de utilizator, dacă există.
- `clear_faults` înseamnă **numai ștergere istoric**. `clear_stats`, `power_on`, `power_off`, `power_onoff` și `equalize` sunt comenzi vechi de **service**, blocate implicit. Chiar și cu opt-in, egalizarea este refuzată pe profilul litiu și dacă permisiunea de egalizare nu a fost citită ca activă. Pentru aceste comenzi de service, „ACK” înseamnă răspuns Modbus, nu măsurare a efectului fizic. Nu le folosi ca teste.

Add-on-ul nu scrie în registrele de telemetrie 256 (SOC), 257 (Vbat), 263 (Vpv), nu schimbă automat RS485/BMS și nu comunică direct cu JBD. Proiectul pentru acces direct la BMS rămâne separat.
