# Ce lămurește protocolul SRNE V1.7 pe HF2430S80-H / APP 6.64

**Da: ediția din 4 iulie 2022 documentează o altă comandă de ștergere și exact banca de istoric citită de iPower NT. Nu documentează anul de bază al ceasului.** Sunt două hărți SRNE diferite, nu două comenzi de încercat pe rând.

- [PDF V1.7, 12 pagini](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor/blob/edbba96ac91782b1559489a24b7b1d00ab33380f/Resources/SRNE%20hybrid%20solar%20inverter%20MODBUS%20protocol%20V1%207.pdf) — copia publică este identică octet cu octet cu fișierul verificat; SHA-256 `46aa79a8627b69d98c9097534b922939c980f881ee2e5dc9e38ce2e693207ccb`. Contează **data și culoarea**: la p. 7, legenda spune că textul **gri nu se aplică invertorului**.
- [PDF V1.96, inclusiv istoricul reviziilor](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor/blob/edbba96ac91782b1559489a24b7b1d00ab33380f/Resources/SRNE.Solar.Charge.Inverter.MODBUS.Protocol1.96.pdf). Mai jos, paginile sunt numerotate de la prima pagină a fiecărui PDF. Adresele și cuvintele prefixate cu `0x` sunt hexazecimale.
- [Ce s-a observat pe aparat](IPOWER-NT-SMX-II.md): 2 370 cereri FC03 și 2 368 perechi cerere/răspuns cu CRC valid în cele cinci capturi USB. **Nicio scriere** și nicio cerere care să acopere `001C`. `APP 6.64` este versiunea aplicației, nu valoarea acestui registru.

## Istoric și ștergere

| | V1.7 (pp. 9, 12) | V1.96 (pp. 10, 14) |
|---|---|---|
| Istoricul erorilor | **P09**: 16 poziții × 16 cuvinte, adrese de început `F800` … `F8F0`. `F900/F901` sunt rezervate. | **P10**: tabelul continuă prin `F900` … `F9F0`. Deși nota de lângă el încă spune 16, jurnalul reviziilor (p. 1, V1.80) consemnează creșterea la **32**. |
| Ștergere istoric | **`DF05 = 1`**, „Clear history”, tipărit în negru. La `DF02` singura valoare activă documentată este `0xAA` (restabilire din fabrică); restul: „No action”. | **`DF02 = 0xCC`** șterge istoricul; `0xBB` este pentru statistici, `0xAA` pentru fabrică. **`DF05` este rezervat.** |
| Alarme active | `0204–0207` sunt altceva decât memoria de istoric. `DF03` (alarmă) și `DF04` (statistici) sunt **gri**. | `DF03–DF05` sunt rezervate. Ștergerea istoricului nu remediază cauza unei alarme. |

În ambele tabele, cuvântul `+0` este codul (`0` = înregistrare invalidă/liberă), `+1…+3` este ora evenimentului (poate lipsi la prima generație), iar `+4…+15` sunt 12 cuvinte memorate la defect. Amprenta folosită la verificarea ștergerii include poziția și toate cele 16 cuvinte; nu atribuim unități inventate instantaneului.

**În teren:** iPower a citit de trei ori prima bancă, cu aceleași 16 înregistrări: 9 × LCD 01, 5 × LCD 04, 2 × LCD 31. Nu a cerut `F900` și nu s-a observat o ștergere din aplicație. Separat, la comanda add-on-ului `DF02=0xCC` s-a primit ACK, dar au rămas **16 → 16**. Harta V1.7 oferă o explicație posibilă, nu dovada că `DF05` funcționează pe acest firmware.

### Cum verifici în HA, fără ștergere (3.7.0)

1. Lasă `write_lock: true` și `fault_history_clear_map: disabled`. În antetul panoului citește **Protocol: 001C**; același cuvânt este `protocol_version_raw` pe `<prefix>/state`. Se citește separat prin **FC03 `001C × 1`**: cuvântul `001D` este rezervat. Ambele ediții dau exemplul **100 zecimal = V1.00** (V1.7 p. 7; V1.96 p. 9).
2. Deschide **Erori → Recitește istoricul (fără ștergere)**. Pentru **170** (`0x00AA`, V1.70) se citesc 16 poziții; pentru edițiile enumerate în jurnal de la V1.80 la V2.04 (de exemplu **196**, `0x00C4`, sau **204**, `0x00CC`), 32. Pentru altă valoare (inclusiv 107 = V1.07), santinelă sau lipsă de răspuns, se afișează înregistrările din prima bancă, **fără a declara capacitatea, totalul sau ultima eroare**. Dacă versiunea cere 32 de poziții dar numai 16 răspund, citirea rămâne incompletă. Umplutura și timeout-ul nu înseamnă „memorie goală”.
3. Pentru diagnostic sunt suficiente **valoarea de la 001C**, numărul de poziții lizibile și, separat, **YY brut / anul de pe LCD 39**. Nu trebuie o altă captură, o sincronizare de ceas, o modificare BMS sau o încercare de ștergere.

Numai pentru o ștergere **intenționată**, administratorul poate selecta `v1_7`, `v1_96` ori `v2_04`. Opțiunea **nu suprascrie** versiunea citită. Se cer profilul acceptat, fereastra R/W, un istoric complet și nevid și reconfirmarea lui `001C` înainte de transmitere. Se trimite cel mult **o** scriere: FC06 `DF05=1` sau FC16, un cuvânt, `DF02=0x00CC`. Verdictul vine din recitire, nu din ACK. Nu există trecere automată la cealaltă hartă, resetare, scriere în sloturi sau ștergere de statistici ca înlocuitor. [Interblocări și rezultate în panou](PANEL.md#erori-acum-și-în-istoric).

## Ceas, BMS și energie: ce schimbăm și ce nu

| Subiect | Ce arată documentele și capturile | Consecință |
|---|---|---|
| **39 / RTC** (V1.7 pp. 8, 10) | `020C–020E`: octeți binari `YY/lună`, `zi/oră`, `min/sec`. Exemplul de la `E034` este `99 × 256 + 12`, nu un an absolut. V1.96 p. 11 rezervă `E034–E036`. | `180B` = YY **24**, luna **11**, nu „2024”. `rtc_year_mode: unconfirmed` rămâne implicit. Numai comparația simultană cu **LCD 39 fizic** justifică alegerea unei baze. Nicio scriere alternativă la `E034`. |
| **32 / 33** (V1.7 p. 11; V1.96 pp. 12–13) | `E215`: în V1.7 **0/1 = dezactivat/activat**, fără nume de magistrală; în V1.96 **0/1/2 = dezactivat/485/CAN**. `E214` înseamnă transformator split-phase, respectiv oprire la defect BMS, nu selecția lui 32. `E21B` are intervalul 0–30 în ambele, fără o corespondență completă cu legendele LCD. | Pentru V1.7 sau o hartă neidentificată, `1` nu certifică RS485, `2` nu se etichetează CAN. Pe acest aparat **`E215=7FFF` rămâne indisponibil**; **`E21B=7` / WOW** s-a observat separat. Nu deducem sursa SOC din protocolul stocat. |
| **07 și praguri P05** (V1.7 pp. 6, 9–11) | `E20A/E205/E001`: 0,1 A. Tensiunile *de configurare* sunt pe bază de 12 V: 0,1 × 24/12 = **0,2 V/cuvânt**. `E009` este descris ca menținere la plumb / revenire după supraîncărcare la litiu în V1.7; V1.96 p. 11 îl numește float pentru plumb. | `E20A=780` înseamnă limită **78 A**, nu curent măsurat. `E009=158` înseamnă **31,6 V** pe profilul de 24 V; nu confirmă ce etapă aplică firmware-ul pe LF09 și nu este o recomandare. „RW” nu garantează permisiunea de a scrie (`0x0B`, V1.7 p. 3). |
| **Curent măsurat `0102`** | Ambele spun semnat × 0,1 A; V1.7 p. 7 spune **pozitiv = încărcare**, V1.96 p. 9 spune **pozitiv = descărcare**. | Păstrăm semnul citit, fără inversare sau deducerea sursei sarcinii din el. |
| **Statistici** (V1.7 P08, pp. 11–12; V1.96 P09, pp. 13–14) | V1.7 tipărește `F000` în Ah; pe HF2430S80-H seria PV a iPower corespunde la **0,1 kWh**, ca în V1.96. `F032/F033` sunt două contoare de evenimente în gri în V1.7, nu totalul de export pe 32 biți din V1.96. `F02C` este rezervat în V1.7. | Păstrăm seria PV verificată pe acest model; nu folosim `F032/F033` pentru import și nu publicăm export din `F02C` fără una dintre hărțile V1.96/V2.04. Pentru totalurile pe 32 biți, cuvântul inferior este la adresa mai mică (V1.7 p. 6). `F04A/B` sunt **ore**, nu zecimi. |
| **Import AC** | `F046–47`: **0,1 kWh** în PDF-ul din 4 iulie. În jurnalul V1.96 p. 1, corecția din **28 iulie 2022**, tot sub **V1.7**, schimbă unitatea în **Ah**. V1.96 p. 14 dă Ah. `F048–49` sunt 0,1 kWh; `F03C/D` sunt Ah și 0,1 kWh zilnic în ambele ediții. Nicio citire `F046–49` în capturi. | Nu convertim aceste două ediții una în cealaltă. Un index **nou**, fără `001C=196` sau `204`, poate folosi numai sursa zilnică + zi RTC. Un index zilnic rămâne zilnic; un index **cumulativ existent** se suspendă fără versiunea potrivită: fișierul rămâne intact, fără reset, schimbare de sursă sau recalcularea kWh. |

Pentru V2.04, inclusiv `DF03` arc fault (nu alarmă generică), cronologie și toate celelalte adrese: [auditul complet al sintezei](AUDIT-REGISTRE-HF.md).
