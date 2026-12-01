# Ce citește iPower NT prin USB — SMX-II 24 V, APP 6.64

**29 noiembrie 2026.** La meniul **32**, invertorul răspunde și aplicației oficiale cu **`0x7FFF`**, nu cu zero. „Disable” pe PC și `0` în export nu sunt o citire a poziției SLA/485 de pe LCD. În schimb, pentru **07** și **33**, cuvintele primite explică exact **78,0 A** și **WOW**. Concluziile de mai jos privesc acest aparat și intervalele capturate, nu toate variantele SRNE.

## Configure: două citiri ale acelorași parametri

Numerele `cerere → răspuns` sunt cadre Wireshark din fișierul indicat. În ambele treceri, iPower citește prin **FC03** cele 46 de adrese din export, în ordinea rândurilor: câte **un cuvânt** pentru fiecare, cu excepția ceasului (`020C × 3`). Intervalele sunt **173–355** în `ReadParams` și **795–977** în `Record of reads-faults`. Cele trei rezultate de mai jos sunt identice la 19:47 și la 19:52 (ora PC, UTC+2).

| Meniu | Registru × lungime | Cuvânt primit | iPower: ecran / CSV | `ReadParams` | `Record of reads-faults` |
|---|---|---|---|---|---|
| **07** — limită totală de încărcare | `E20A × 1` | `0x030C` = 780 × 0,1 A = **78,0 A** | Max charger current: **78,0 A** / `78,0` | 197 → 199 | 819 → 821 |
| **32** — interfață BMS | `E215 × 1` | `0x7FFF` = 32767; **selecție indisponibilă** | BMS enable: **Disable** / `0` | 297 → 299 | 919 → 921 |
| **33** — protocol BMS | `E21B × 1` | `0x0007` = **7** | BMS Protocol: **WOW** / `7` | 301 → 303 | 923 → 925 |

- **32:** cerere la adresa corectă, răspuns complet cu CRC valid, fără excepție Modbus. Există un zero real în vecinătate: iPower citește **separat** `E214 = 0` (cadrele 285 → 287), dar nu acesta este cuvântul lui 32. Nici citirea singurului cuvânt `E215` de pe PC, nici cele două forme încercate anterior de add-on (`E214 × 2`, `E215 × 1`) nu dau o selecție validă. Nu știm cum alege aplicația ce să afișeze în acest caz. În HA rezultatul corect rămâne **„indisponibil (0x7FFF)”**, nu „Dezactivat”, „SLA” sau „485”.
- **33:** `7 = WOW` este **protocolul memorat**. Nici el, nici SOC-ul, nici lipsa alarmei 58 nu stabilesc dacă legătura BMS este activă. **SLA / 485** sunt opțiunile observate fizic la 32; nu s-a înregistrat o selecție LCD simultană. Lista aproximativă de la 33 nu poate fi numerotată după ordinea de pe LCD. Vezi [observațiile fizice și sursele pentru harta de familie](REGISTRE-SMX-II.md).
- **07:** 78 A este **limita raportată la aceste două citiri**, nu curentul care traversa bateria și nici o citire independentă a limitei permise de JBD. Mai devreme s-au observat separat **35 A** pe LCD și, în HA, **38 → 80 cerut → 80 A** imediat, apoi **38 → 80 cerut → 38 A** după ACK. Valorile nu sunt simultane; nu arată cine a schimbat limita între citiri. Nu e necesară o nouă probă la 80 A. În aceeași pagină, **28** `E205 = 250` înseamnă **25 A** limită AC, **36** `E001 = 50` înseamnă **5 A** limită PV, iar `E120 = 800` este **80 A nominal PV**, nu meniul 07.

### Tensiunile din export nu sunt tensiuni de pachet

Scara [profilului SMX-II de 24 V](https://github.com/groove-max/ha-eybond-local/blob/6d70ca77a07157edd78f93099fb9fb6401178edc/custom_components/eybond_local/protocol_catalogs/register_schemas/srne_modbus/smx_ii_24v.json#L109-L126) pentru aceste praguri P05 este **0,2 V/cuvânt** (0,1 V pe bază de 12 V). Sunt întregi de 16 biți, nu valori IEEE float. „Float” la 11 înseamnă *tensiune de menținere*. `E004 = 9` corespunde profilului afișat LF9 / LiFePo ×9.

| Meniu | Registru | Brut în ambele citiri | PC / CSV | Pachet 24 V | Cadre `ReadParams` |
|---|---|---:|---:|---:|---|
| 04 — transfer la rețea | `E01B` | 135 | 13,5 V | **27,0 V** | 185 → 187 |
| 05 — revenire la invertor | `E022` | 147 | 14,7 V | **29,4 V** | 189 → 191 |
| 09 — boost | `E008` | 156 | 15,5 V | **31,2 V** | 205 → 207 |
| 11 — menținere | `E009` | 158 | 15,5 V | **31,6 V** | 213 → 215 |
| 37 — revenire la boost | `E00A` | 155 | 15,5 V | **31,0 V** | 317 → 319 |

PC-ul afișează aceeași valoare **15,5** pentru trei cuvinte **diferite**. La 09 și 11, nici pe baza de 12 V nu afișează 15,6 și 15,8; acest comportament este compatibil cu o limită de afișare la 15,5, nu dovedește cauza. Nici toate selectoarele nu exportă cuvântul brut: la „Parallel Mode”, `E201 = 0x0060`, dar ecranul arată „Stand-alone” și CSV-ul `0`. **Nu importa acest CSV iPower drept backup HA și nu seta aceste tensiuni după ecran.** Măsurătorile confirmă citirile, nu permisiunea de scriere: refuzurile anterioare la 04/05 nu sunt un test de scriere la 11.

## Main Page și Statistics

În `Start of ipowerNtApp`, la **19:39:26**, două citiri succesive reproduc valorile de pe Main Page: `0100 × 15` (959 → 963) dă **44 %, 29,3 V, 4,2 A** la baterie (`0102 = 42`) și **0 W** la PV; `0204 × 31` (965 → 971) dă **232,7 V / 50 Hz** la rețea, **0 A** încărcare din rețea, stare **5** (pe invertor) și **229,7 V, 109 W / 114 VA, 3 %** la sarcină. Prezența tensiunii de rețea nu înseamnă că sarcina e pe bypass. „Const current” este o etichetă de stare, nu o încărcare măsurată de 78 A. În sondaj apare și `DF29 × 16`; nu există aici o corespondență demonstrată între acel bloc și selecția LCD 32.

În `Dropdown-Statistics`, pentru fiecare grafic se citesc **șapte cuvinte de istoric** (primul = ieri, ultimul = acum șapte zile) și **un cuvânt separat pentru azi**. Așa apar opt bare. Blocurile conțin valori relative, **nu date calendaristice**; etichetele 22–29.11.2026 sunt cele afișate de PC.

| Grafic | Început istoric × 7 | Ieri | Suma celor 7 zile încheiate din captură | Registrul pentru azi | Azi, la citire |
|---|---|---:|---:|---|---:|
| Producție PV | `F000` | 0,9 kWh | 3,2 kWh | `F02F` | 2,2 kWh |
| Încărcare baterie | `F007` | 41 Ah | 173 Ah | `F02D` | 62 Ah |
| Descărcare baterie | `F00E` | 42 Ah | 168 Ah | `F02E` | 32, apoi 33 Ah |
| Încărcare baterie din rețea | `F015` | 2 Ah | 2 Ah | `F03C` | 0 Ah |
| Consum sarcină | `F01C` | 1,3 kWh | 3,9 kWh | `F030` | 1,9 kWh |
| Consum sarcină din rețea | `F023` | 0 kWh | 0 kWh | `F03D` | 0,1 kWh |

În add-on-ul **3.7.0 → Energie → Statisticile invertorului → Serie** apar valorile pe zile, fără să aștepți șapte zile de funcționare în HA. Coloana „Suma” de mai sus este calculată din cele șapte cuvinte ale fiecărei serii din captură, fără „Azi”; nu este un registru sau un senzor săptămânal separat. Din 3.7.1, panoul afișează și această sumă când toate cele șapte zile ale seriei sunt lizibile.

**Totalurile** sunt alți contori: `F034 × 2` = **26 302 Ah** încărcați, `F036 × 2` = **5 950 → 5 951 Ah** descărcați, `F038 × 2` = **423,5 kWh** PV, `F03A × 2` = **382,7 kWh** sarcină (cuvântul inferior primul; 0,1 kWh pentru ultimele două). `F04A × 1` răspunde **12 870**, `F04B × 1` răspunde **43**; [tabelul de registre](https://github.com/phinix-org/SRNE-inverters-by-modbus-rs485/blob/5c39f8c292a9b7a866ff7f66705347af34fdc9df/docs/MODBUS%20Protocol%20for%20Energy%20Storage%20Inverter%20-%20Register%20Address%20Table.txt#L521-L522) le dă în **ore** (invertor, respectiv rețea). În captura de ecran se vede „1287…” cu ultima cifră tăiată lângă `h`; nu justifică o împărțire la zece. **`F046–F049` nu au fost citite** în cele cinci capturi: graficul sarcinii din rețea nu validează contorul cumulativ de import AC al add-on-ului.

## Ora invertorului și istoricul erorilor

- **39, RTC:** `020C × 3` (325 → 327) răspunde `180B / 1D13 / 2F0D` în hex: an **24**, luna 11, ziua 29, ora **19:47:13**. iPower afișează/exportă **29.11.2024 19:47**; ceasul PC la răspuns este **29.11.2026 19:47:21**. La a doua citire (947 → 949), aceiași an/lună/zi și **19:52:27**. Acestea confirmă **ce a afișat iPower**, nu anul calendaristic al invertorului. `YY=24` ar da **2026** cu baza 2002 (versiunile 3.6.0/3.6.1) sau **2024** cu baza 2000 (iPower și versiunea de ramură 3.6.2). În 3.6.3, [decodarea](app/rtc.py) nu alege implicit niciuna: compară YY brut cu anul curent de pe LCD 39, fără sincronizare. Nici ceasul PC nu este o referință pentru data unei erori trecute.
- **Verificare ulterioară pe aparat:** utilizatorul a văzut **2024 și pe LCD-ul fizic**. Împreună cu `YY=24` citit, aceasta indică `rtc_year_mode: base_2000` pe acest exemplar. Ceasul invertorului indica alt an decât HA; nu știm de ce și nu rezultă că toate aparatele cu APP 6.64 au aceeași bază. Alegerea bazei nu potrivește ora.
- **După sincronizarea manuală din HA:** în meniul 39, panoul a afișat `020C–020E: 1A0B / 1D16 / 2222`, adică **29.11.2026 22:34:34** cu baza 2000. Octetul de an citit din invertor s-a schimbat din `0x18` (24) în `0x1A` (26); nu este doar o schimbare de afișare în HA. Aceasta este o citire din panou, nu o captură USB a scrierii. Sincronizarea nu schimbă datele erorilor deja memorate.
- **History:** în `ReadFaults`, cadrele **121–215** citesc `F800, F810, …, F8F0`, **16 poziții × 16 cuvinte**. Lista conține **9 × 01** (BatVoltLow), **5 × 04** (BatLowEod), **2 × 31** (BatCapacityLow2). De exemplu, prima înregistrare este 01, **07.11.2024 18:25:56** în convenția iPower, exact ca pe ecran; pe fir este **YY=24**, nu dovada unei erori în 2024. Cele două treceri din `Record of reads-faults` au aceleași 16 înregistrări, inclusiv conținutul pozițiilor. Aplicația **nu a citit banca `F900`** în aceste capturi; asta nu demonstrează că banca este goală sau nesuportată.
- **Alarme curente:** toate cele **149** citiri care acoperă `0204–0207` au dat **patru zerouri**. Nu contrazic istoricul P10 și nu confirmă starea buclei BMS. Nu s-a capturat nicio comandă de ștergere; citirea din History nu poate explica de ce o comandă de ștergere anterioară a primit ACK fără efect.

## Cum au fost verificate fișierele

Analiză offline: cinci fișiere `.txt` au semnătură **pcapng/USBPcap**. Pentru portul de monitorizare am folosit datele bulk OUT (cereri) și IN (răspunsuri), nu evenimentele USB goale. Am reunit fragmentele IN și am verificat adresa Modbus **1**, funcția, lungimea în octeți față de numărul de registre cerute și **CRC-16 Modbus**. Un răspuns FC03 nu conține adresa registrului: aceasta provine din cererea asociată, nu din poziția unui câmp în interfață.

| Captură (nume scurt) | Cereri RTU | Perechi complete | Margini fără pereche |
|---|---:|---:|---|
| Start of ipowerNtApp | 848 | 847 | Ultima cerere `F02F × 13`, fără răspuns în fișier |
| Dropdown-Statistics | 1 164 | 1 163 | Ultima cerere `F04A × 1`, fără răspuns în fișier |
| ReadParams | 93 | 93 | În plus, un răspuns inițial cu CRC valid, fără cererea sa; nu i-am atribuit un registru |
| ReadFaults | 40 | 40 | — |
| Record of reads-faults | 225 | 225 | — |
| **Total** | **2 370** | **2 368** | **2 cereri finale și 1 răspuns inițial** |

**Toate cele 2 370 de cereri Modbus observate sunt FC03. Zero scrieri de registre și zero răspunsuri de excepție în perechile capturate.** Deschiderea COM presupune trafic USB; nu este o scriere Modbus în invertor. `Easun record.txt` este jurnal text: 162 perechi `send/receive`. Cererile includ CRC; la recepție jurnalul omite cei doi octeți CRC. Toate cele 162 se regăsesc în aceeași ordine și cu aceleași valori în `Record of reads-faults`; nu sunt încă 162 de măsurători independente.

Raportul nu include capturi brute, identificatori de aparat sau câmpuri de autentificare. Nu este necesară repetarea capturii, schimbarea setărilor BMS sau întreruperea buclei pentru a verifica aceste rezultate.
