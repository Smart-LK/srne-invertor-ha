# Panoul LCD din Home Assistant · Easun SMX II / SRNE HF2450S80H

Deschide **Setări → Aplicații → SRNE Invertor Modbus → Deschide interfața web**. Opțional, activează „Afișează în bara laterală”. Panoul face parte din add-on (Ingress HA), fără HACS, YAML de copiat, port de rețea de publicat sau al doilea master Modbus. Funcționează și dacă ai redenumit entitățile MQTT. Meniurile arată **ultima valoare citită**, inclusiv în modul doar citire. „Necitit” nu înseamnă zero sau dezactivat.

## Cum schimbi o setare

1. Începe cu `read_only: true`. Compară codul și opțiunea unui meniu cu LCD-ul. Numărul după `_` **este poziția pe LCD**, nu adresa registrului. Verifică ora ultimei citiri din subsol; setările lente au propriul timestamp.
2. Pentru o schimbare pe care chiar dorești s-o faci, verifică efectul asupra sursei AC, consumatorilor și bateriei. Alege `read_only: false`, salvează și repornește **add-on-ul**. Nu trebuie oprit sau resetat invertorul ca să activezi panoul. Lasă `allow_service_commands: false`.
3. În blocul potrivit, alege valoarea dorită → **Aplică…** → confirmă. Exemplu: **Surse pentru încărcarea bateriei_06 → Numai panouri (OSO)**. Aceasta oprește încărcarea *din rețea*; nu stabilește din ce se alimentează casa. Pentru consumatori se folosește `_01`.
4. Citește **Rezultat comandă** și valoarea din stânga. Pentru meniuri, add-on-ul citește registrul înaintea comenzii, verifică ecoul FC06 (adresă + valoare + CRC), apoi **recitește**. „Deja…” înseamnă citire fără scriere; „verificat prin recitire” înseamnă că valoarea cerută a și fost citită. La refuz, expirare, ACK lipsă sau valoare diferită, nu pretinde succes și nu retrimite scrierea. Nu încerca să forțezi un registru blocat. În cazul întreruperii USB în timpul unei comenzi, verifică LCD-ul sau următoarea citire înainte să decizi dacă mai e necesară.

Scrierile necesită serie citită, **cod model 21 + APP 6.64**, date seriale recente și MQTT conectat. Identificarea modelului și citirea reușită nu garantează că firmware-ul acceptă orice scriere în orice mod de lucru. De exemplu, `0x07` înseamnă parametru doar pentru citire, `0x08` înseamnă că nu se modifică în timpul funcționării. Nici panoul, nici MQTT nu primesc adrese de registre de la utilizator. Nu există comandă de resetare la setările din fabrică.

## Ce se poate opera, pe blocuri

În modul de scriere, selectoarele oferă următoarele opțiuni. În paranteză este marcajul de pe LCD. „Vezi opțiunile LCD” funcționează și în modul doar citire. Un cod citit și necunoscut este afișat ca atare, nu devine prima opțiune. SNU autorizează încărcarea mixtă când modul de lucru permite; nu garantează curent din ambele surse în orice moment.

| Bloc | Nume / meniu LCD | Opțiuni sau unitate | Registru (hex) |
|---|---|---|---|
| AC și consumatori | Prioritate alimentare consumatori_01 | Prioritate solară **(SOL)**; prioritate rețea **(UTI)**; solar → baterie → rețea **(SBU)** | E204 |
| AC | Frecvență ieșire invertor_02 | 50 Hz **(50.0)**; 60 Hz **(60.0)**. Nu este frecvența măsurată a rețelei. | E209, 0,01 Hz |
| AC | Interval tensiune acceptată la intrarea AC_03 | Larg, electrocasnice **(APL)**; îngust, UPS **(UPS)** | E20B |
| AC | Economie de energie la sarcină mică_22 | Dezactivat **(DIS)** / activat **(ENA)** | E20C |
| AC | Transfer pe rețea la suprasarcină_27 | DIS / ENA | E212 |
| AC | Limită curent de încărcare din rețea_28 | A, plafon separat | E205, 0,1 A |
| Panouri și surse | Surse pentru încărcarea bateriei_06 | Prioritate panouri **(CSO)**; prioritate rețea **(CUB)**; panouri și rețea **(SNU)**; numai panouri **(OSO)** | E20F |
| Panouri | Limită curent de încărcare din panouri_36 | A **pe partea de încărcare**, nu curentul măsurat al stringului; plafon separat | E001, 0,1 A |
| Baterie | Limită curent total de încărcare_07 | A, plafon separat | E20A, 0,1 A |
| Protecții | Repornire după suprasarcină_23 / după supratemperatură_24 | DIS / ENA, separat | E20D / E20E |
| Semnalizare | Alarmă sonoră_25 / semnal la pierderea sursei_26 | DIS / ENA, separat | E210 / E211 |
| Ceas | Ceasul invertorului_39 | Afișare RTC; sincronizare **doar la cerere** cu ora locală a add-on-ului, dacă diferența depășește 60 s; recitire | 020C–020E, FC16 (`0x10`) |

**Plafoane de scriere** (`write_limit_total_a`, `write_limit_ac_a`, `write_limit_pv_a`): implicit **0**, deci aceste trei meniuri sunt doar afișate. Configurarea unui plafon **nu scrie** curentul respectiv în invertor. Numai dacă ai verificat valoarea admisă pe LCD și limitele bateriei/BMS, ale cablurilor și ale invertorului, poți autoriza un plafon pentru acel meniu. Panoul permite intenționat numai valori pozitive în pași de 5 A, cel mult plafonul (maxim software 80 A). **80 A nu este o recomandare** pentru instalația ta. Invertorul poate refuza o valoare chiar sub plafon. Dacă setarea actuală depășește plafonul local, controlul numeric MQTT este indisponibil: vezi valoarea reală în panou sau în senzorul de citire. Configurația BMS rămâne neatinsă.

### Afișate fără comandă de scriere

- **AC:** prag transfer la rețea `_04` (E01B); tensiune configurată `_38` (E208). Tensiunea de ieșire *măsurată* este alt registru, 0216.
- **Baterie:** profil `_08` (E004, de exemplu „LiFePO4 ×9 (LF09)”), boost `_09`/`_10` (E008/E012), menținere `_11` (E009), oprire descărcare `_12`/întârziere `_13` (E00D/E010), avertizare `_14`/limită `_15` (E00C/E00E), reveniri `_35`/`_37` (E00B/E00A). Tensiunile P05 sunt scalate la pachet **numai după citirea tensiunii nominale** E003; E012 este în minute.
- **Egalizare:** permisiune `_16` (E206), tensiune `_17` (E007), durată `_18` (E011), interval `_20` (E013). Afișarea acestor parametri nu recomandă egalizarea unei baterii cu litiu.
- Nu pretindem o clonă a tuturor variantelor de LCD. `_05` și `_19` sunt dincolo de blocul P05 citit pe acest profil; `_29` are interpretări diferite între modele. Fără scrieri la praguri/chimie, adresa slave, parole, paralelizare, protocolul BMS sau meniurile de fabrică. Pentru alte poziții sunt necesare numărul, toate opțiunile de pe LCD și documentația firmware-ului respectiv; nu încerca adrese prin tatonare.

## Erori: acum și în istoric

**Erori active**: 0204–0207 conțin până la **patru coduri zecimale**, nu biți. `0` înseamnă poziție liberă. De exemplu: `01: Baterie: alarmă de subtensiune`, `14: Suprasarcină la ieșirea invertorului`, `21: Ventilator blocat sau defect`. Pentru un cod fără corespondență sigură se păstrează numărul. Dacă citirea lipsește, panoul nu spune „Nicio eroare”.

**Istoric**: 32 de poziții P10, citite după primul eșantion, la `slow_poll_interval`, la schimbarea codurilor active și după o comandă de ștergere. Înregistrările sunt ordonate după data RTC validă, nu după numărul slotului. O dată nevalidă e marcată separat; o citire incompletă nu devine „0 erori”. Un istoric plin poate coexista cu **nicio eroare activă**.

**Șterge doar istoricul…** cere confirmare în panou; este `DF02 = 0xCC`, urmat de recitirea tuturor sloturilor. Un ecou Modbus singur nu dovedește că istoricul e gol. Nu șterge cauza unei alarme, nu comandă pornire/oprire și nu atinge statisticile de energie. Salvează informațiile utile înainte: ștergerea din invertor este definitivă. MQTT/automatizările nu afișează dialog de confirmare; limitează cine poate publica pe topicurile de comandă.

## Ce este măsurat și ce este estimat

| Afișaj | Proveniență |
|---|---|
| Tensiuni, curenți, frecvențe, temperaturi, W, VA | Registre de telemetrie ale invertorului cu unitatea/scara protocolului. Nu sunt date citite separat de la JBD. |
| PV și consum total (kWh), încărcare/descărcare baterie (Ah) | Contoare raportate de invertor, nu conversii ale add-on-ului. |
| **SOC baterie (estimat, raportat de invertor)** | Procentul citit din 0100. Add-on-ul nu îl recalculează și nu verifică algoritmul cu care invertorul/BMS l-a obținut. Nu declanșa oprirea pe o singură mostră anormală. |
| **Energie încărcată / descărcată din baterie (estimată)** | Total Ah × Vref fixă / 1000. Vref este o **estimare**, nu tensiunea medie măsurată în timp. Exemplu: praguri 31,6 V și 24,2 V → Vref 27,9 V; 26.240 Ah ≈ 732,10 kWh. |
| Factor de putere (calculat P/S) | W / VA din aceeași citire; fără rezultat la 0 VA. Este un raport calculat, nu un al treilea traductor. |

Pentru continuitatea statisticilor, prima pereche validă de praguri (float și oprire la descărcare) este memorată **per serie**, în `/data/battery-reference-….json`, odată cu o citire validă a totalului Ah. Vref rămâne fixă inclusiv la restart: o modificare a pragului nu rescrie instantaneu valoarea tuturor kWh istorici. Păstrează datele add-on-ului în backup. Dacă lipsesc registre, nu se inventează 0 kWh. Aceasta nu repară retroactiv eventualele salturi deja înregistrate în HA în 3.0.1. Un viitor contor de energie măsurată ar trebui publicat separat, nu lipit în aceeași serie statistică.

### Surse și nivel de verificare

- [Protocol SRNE Energy Storage Inverter v1.96, §§3–4 și P02/P03/P05/P07/P10 (PDF)](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor/blob/edbba96ac91782b1559489a24b7b1d00ab33380f/Resources/SRNE.Solar.Charge.Inverter.MODBUS.Protocol1.96.pdf) — funcții, excepții, scale, semnificația registrelor și ștergerea istoricului.
- [Manualul familiei HF, §§4.2 și 6.2](https://github.com/krimsonkla/srne_ble_modbus/blob/f514bf7240ae68e9db2e9a17baa9ca668a7a9b01/resources/SRNE_HF_Series_User_Manual.md) și [tabelul de meniuri pentru Easun SMX II 3,6 kW, APP 6.63](https://github.com/suletom/EASUN-ISOLAR-SMX-II-CONTROL/blob/93b6f755dfb6000f4cd92ddf9074e8fcb075aa30/commands.json) — corespondența între meniuri, coduri și registre; nu sunt dovada că orice mod permite scrieri pe APP 6.64. Referința 6.63 este folosită pentru etichete, **nu** pentru conectare prin WiFi.
- [Blocurile scurte folosite pe HF2450S80H APP 6.64](app/smx_ii_24v.json), [catalogul panoului](app/panel.py) și [testele](../tests/) fac distincția dintre ce poate fi citit, ce poate fi solicitat și ce invertorul a confirmat efectiv. Testele simulate nu înlocuiesc comparația cu LCD-ul din instalație.
