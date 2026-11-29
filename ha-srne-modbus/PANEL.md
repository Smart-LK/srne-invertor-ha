# Panoul LCD din Home Assistant · Easun SMX II / SRNE HF2450S80H

Deschide **Setări → Aplicații → SRNE Invertor Modbus → Deschide interfața web**. Opțional, activează „Afișează în bara laterală”. Panoul face parte din add-on (Ingress HA), fără HACS, YAML de copiat, port de rețea de publicat sau al doilea master Modbus. Funcționează și dacă ai redenumit entitățile MQTT. Meniurile arată **ultima valoare citită**, inclusiv în modul doar citire. „Necitit” nu înseamnă zero sau dezactivat.

## Cum schimbi o setare

1. Începe cu `read_only: true`. Compară codul și opțiunea unui meniu cu LCD-ul. Numărul după `_` **este poziția pe LCD**, nu adresa registrului. Verifică ora ultimei citiri din subsol; setările lente au propriul timestamp.
2. Pentru o schimbare pe care chiar dorești s-o faci, verifică efectul asupra sursei AC, consumatorilor și bateriei. Cu opțiunile implicite **nu modifica Configurare și nu reporni nimic**. Lasă `allow_service_commands: false`.
3. Panoul web începe în **R** inclusiv când scrierile sunt permise în Configurare. Apasă **Activează R/W…** în dreapta sus și confirmă. Simplul comutator nu modifică nicio setare a invertorului. În blocul potrivit, alege valoarea dorită → **Aplică…** → confirmă. Exemplu: **Surse pentru încărcarea bateriei_06 → Numai panouri (OSO)**. Aceasta oprește încărcarea *din rețea*; nu stabilește din ce se alimentează casa. Pentru consumatori se folosește `_01`.
4. Citește **Rezultat comandă** și valoarea din stânga. Pentru meniuri, add-on-ul citește registrul înaintea comenzii, verifică ecoul FC06 (adresă + valoare + CRC), apoi **recitește**. „Deja…” înseamnă citire fără scriere; „verificat prin recitire” înseamnă că valoarea cerută a și fost citită. La refuz, expirare, ACK lipsă sau valoare diferită, nu pretinde succes și nu retrimite scrierea. Nu încerca să forțezi un registru blocat. În cazul întreruperii USB în timpul unei comenzi, verifică LCD-ul sau următoarea citire înainte să decizi dacă mai e necesară.

**R/W durează cel mult 5 minute.** Numai fila care l-a activat primește dreptul de editare manuală. O filă nouă sau reîncărcată rămâne în R: poate prelua explicit editarea sau poate închide fereastra pentru toți. **Revino la R** anulează comenzile încă în așteptare, nu și o scriere deja transmisă. Pierderea USB/MQTT, înlocuirea dispozitivului sau restartul add-on-ului revocă accesul; nu se reactivează la reconectare.

| Configurare | Panou web (administrator HA) | Comenzi prin MQTT / automatizări |
|---|---|---|
| Implicit: `read_only: true`, `write_lock: false` | R la început; activezi R/W de aici | Blocate, chiar dacă ai activat R/W din panou. Senzorii și notificările funcționează. |
| `read_only: false`, `write_lock: false` | Aceeași confirmare în filă | Permise **doar** în fereastra R/W. Se poate deschide și închide din HA cu **Mod R/W temporar**. |
| `write_lock: true` | Numai citire (FC03) | Numai citire, indiferent de `read_only` |

**La upgrade din 3.3.0:** dacă dorești o interdicție absolută ca vechiul `read_only: true`, configurează `write_lock: true`. Dacă ai deja automatizări care scriu, vezi [secvența ON → verificare → OFF](DOCS.md#compatibilitate-cu-mqtt). Nu autoriza MQTT doar pentru a folosi panoul. Plafoanele de curent și permisiunea separată pentru service nu se schimbă la activarea R/W.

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

## Setări CSV

**Setări CSV → Descarcă setările CSV** funcționează și în R. Așteaptă identificarea aparatului și o citire a pragurilor (ora din subsol). Exportul conține **30 de poziții ale acestui profil LCD**: opțiunea citită, nu valoarea propusă, plus parametrii numai pentru afișare. Câmpurile necitite rămân goale; un cod LCD necunoscut rămâne vizibil, dar nu se importă. Parametrii lenți provin din ultima citire a pragurilor. Nu este un dump al tuturor registrelor și nu conține parole, chei de acces sau serie.

Fișierul este **CSV UTF-8 cu BOM, separator `;`**, inclusiv pentru Excel/LibreOffice. Toate rândurile au exact cinci coloane. După antet, rândurile `#meta` conțin **data exportului cu fus orar, tipul invertorului, codul modelului, firmware-ul APP și BootApp**. Fragment ilustrativ (nu un fișier complet):

```csv
Meniu LCD;Nume meniu;Valoare actuală din invertor;Explicația valorii;Opțiuni posibile
#meta;Firmware APP;6.64;;
#meta;Firmware BootApp;2.01;;
01;Prioritate alimentare consumatori;UTI;Consumatorii sunt alimentați prioritar din rețea.;SOL: Prioritate solară | UTI: Prioritate rețea | SBU: Solar, apoi baterie, apoi rețea
```

1. Păstrează originalul. Într-o copie schimbă **numai coloana a treia**, folosind codul LCD (de exemplu `CSO`, nu adresa unui registru) sau valoarea în amperi fără unitate. Salvează în același format. Sunt acceptate și numerele de meniu fără zeroul inițial. Pentru plajele numerice neconfirmate nu se inventează opțiuni.
2. Alege fișierul în **Previzualizare import**. Se compară cu citiri recente de la aparatul conectat; **nu se execută nicio scriere**, nici dacă R/W este deja activ. Alt model/APP/BootApp, antet incompatibil, meniu necunoscut sau duplicat → fișier refuzat. Pentru fiecare rând se văd valoarea curentă, valoarea din CSV și rezultatul validării. Valorile identice, lipsă/nepermise și meniurile de afișare sunt omise. Limitele de curent sunt cele din **configurația locală**, nu cele scrise în fișier.
3. Dacă diferența este intenționată, activează **R/W**, apasă **Aplică _NN…** și confirmă **un singur rând**. Add-on-ul recitește valoarea înainte de scriere: dacă s-a schimbat între timp, nu o suprascrie. Verifică **Rezultat comandă** și starea recitită. Nu există „aplică tot”, scriere brută, import de oră/istoric/statistici sau modificare a profilului BMS. Previzualizarea expiră în 10 minute și un rând poate fi trimis o singură dată; reîncarcă fișierul pentru o comparație nouă.

## Erori: acum și în istoric

**Atenționarea de pe prima pagină** afișează numai alarmele **active acum**, cu text și codul de pe LCD (de exemplu **LCD 14: Suprasarcină la ieșirea invertorului**). Rămâne vizibilă și când schimbi fila sau ștergi istoricul. Registrele 0204–0207 conțin până la patru coduri zecimale, nu biți. `0` înseamnă poziție liberă. Un cod real necunoscut păstrează numărul; valorile indisponibile nu devin alarme. La o citire lipsă, fila **Erori** nu afirmă că totul este în regulă.

**Istoricul** este memoria P10 a invertorului, nu istoricul HA și nu o listă de alarme încă active. Se sondează până la 32 de poziții, după primul eșantion, la intervalul lent și la schimbarea codurilor active. Panoul arată câte poziții a putut verifica. Dacă toate primele 16 sunt lizibile și *întreaga* bancă superioară răspunde cu umplutură uniformă (`FFFF`/`7FFF`) sau adresă nesuportată, se raportează cele 16 poziții lizibile. Dacă banca superioară a fost deja citită pe aceeași conexiune, dispariția ei este o citire incompletă, nu trecerea de la 32 la 16 poziții. Un timeout, o citire parțială sau un bloc de memorie integral indisponibil nu înseamnă „0 erori”. Înregistrările sunt ordonate după data RTC validă.

**Șterge doar istoricul…** cere R/W și confirmare. Păstrează informațiile importante înainte: ștergerea din invertor este definitivă. Add-on-ul citește mai întâi istoricul; dacă este deja gol sau nu se poate verifica, nu scrie. Altfel trimite **o singură scriere FC16 (`0x10`), un registru, `DF02 = 0x00CC`**. ACK înseamnă răspuns la comandă, nu dovada ștergerii. Urmează o recitire P10; după ACK, dacă memoria încă nu e goală sau nu e lizibilă, se mai face **doar o citire**, nu o altă scriere.

- **„Ștergere confirmată: N → 0”**: istoricul a fost găsit gol în toate pozițiile verificate. Dacă avertizarea cu un cod LCD rămâne, invertorul încă raportează acea condiție.
- **„Ștergere neconfirmată: N → M”**: au rămas înregistrări. Rezultatul spune dacă sunt aceleași sau dacă lista s-a schimbat. **„Neverificată”** indică o citire incompletă. La lipsă ACK se arată separat ce s-a putut reciti. Pentru diagnostic, notează mesajul complet de la **Rezultat comandă**, numărul de poziții verificate și codurile **active**; nu este nevoie de încercări repetate.

Nu se scriu zerouri în sloturile P10, nu se resetează invertorul, nu se șterg contoarele și nu se suprimă alarmele. MQTT/automatizările nu afișează dialog de confirmare; limitează cine poate publica pe topicurile de comandă.

## Ce este măsurat și ce este estimat

| Afișaj | Proveniență |
|---|---|
| Tensiuni, curenți, frecvențe, temperaturi, W, VA | Registre de telemetrie ale invertorului cu unitatea/scara protocolului. Nu sunt date citite separat de la JBD. |
| PV și consum total (kWh), încărcare/descărcare baterie (Ah) | Contoare raportate de invertor, nu conversii ale add-on-ului. |
| **SOC și tensiune baterie** | În buclă închisă: **BMS → invertor → HA**, pentru ambele valori. Fără buclă configurată: **SOC estimat de invertor**, tensiune din invertor. Datele rămân citirile P01 0100/0101, nu procente recalculate și nu o interogare separată a JBD. |
| **Import AC-in de la vecin (estimat)** | Numai energia pentru consumatori din AC-in + estimarea încărcării din AC-in de la inițializarea contorului. Nu este întregul consum al casei. |
| **Energie încărcată / descărcată din baterie (estimată)** | Două indexuri distincte. Baza istorică în Ah se convertește la Vref fixă; apoi se adaugă **numai diferența nouă de Ah × tensiunea de conversie / 1000**. Nu se înmulțește totalul de ieri cu tensiunea de azi. |
| Factor de putere (calculat P/S) | W / VA din aceeași citire; fără rezultat la 0 VA. Este un raport calculat, nu un al treilea traductor. |

### Ce tensiune se folosește pentru Ah → kWh?

- **`energy_voltage_mode: interval` (implicit):** pentru fiecare increment de Ah se ia media în timp a tensiunilor **0101** între citiri: două eșantioane → `(V₁ + V₂)/2`; mai multe → medie trapezoidală ponderată cu secundele dintre ele. Fereastra începe după ultimul increment al **acelui** contor, dar nu depășește ultimele **5 minute**, ca să nu cântărească o noapte întreagă fără încărcare. Încărcarea totală, descărcarea totală și încărcarea **din AC** au ferestre independente.
- După o întrerupere, restart, contor necitit, Vbat neplauzibilă sau alarmă de legătură BMS pierdută, nu se interpolează peste lacună. Dacă la increment nu sunt cel puțin două tensiuni valide consecutive, se folosește **Vref** pentru acel increment. O pauză mai mare decât `poll_interval + 20 s` rupe fereastra. În modul **`fixed`** se folosește întotdeauna Vref. Panoul **Energie** indică metoda folosită la ultimul increment; schimbarea modului afectează numai viitorul. Dacă lipsește doar identificarea sursei, o valoare plauzibilă **0101 efectiv citită** poate servi estimării, fără a fi etichetată „BMS”.
- **La actualizare:** dacă există deja contorul vecinului din 3.3, se păstrează data inițială, kWh pentru consumatori și componenta istorică `Ah × Vref` din fișierul lui. Pentru baterie, 3.2/3.3 salvau Vref, nu un index separat: prima citire a fiecărui total Ah devine baza la **aceeași Vref**, de exemplu `26.240 Ah × 27,9 V / 1000 ≈ 732,10 kWh`. Ulterior se păstrează Wh acumulați și ultima citire Ah per serie în `/data/battery-energy-….json`; `/data/battery-reference-….json` păstrează prima medie validă a pragurilor float/oprire. Un contor care regresează se reconfirmă înainte de a lega noua serie, fără a scădea indexul și fără a importa un salt istoric. Păstrează `/data` în backup.

Metoda nu știe tensiunea exactă la care a intrat fiecare fracțiune de Ah, mai ales la curent variabil. Este o **estimare**, nu un wattmetru pe AC, nici o rescriere a statisticilor mai vechi din HA.

### Cum se afișează bucla BMS

| Ce raportează invertorul în sondajul curent | Ce vezi în vedere generală și în MQTT |
|---|---|
| LCD 32 / E215 = RS485 sau CAN, protocol selectat la LCD 33 / E21B și coduri active citite fără 58 | **Buclă închisă (RS485 · SRNE/WOW)**, de exemplu pentru protocolul 07. Atât SOC cât și tensiunea sunt **BMS prin invertor**. Alte selecții afișează protocolul citit (codul numeric dacă numele diferă între modele). |
| E215 = 0 (dezactivat) | **Buclă deschisă**; numai SOC este etichetat „estimat de invertor”. Tensiunea este cea raportată de invertor. |
| Comunicație configurată sau necunoscută și cod **activ** 58 | **Comunicație BMS pierdută (LCD 58)**. Codul din istoric nu declanșează această stare. |
| Meniu indisponibil sau listă de erori incompletă | Etichete neutre pentru SOC și tensiune; cel mult setările de comunicație citite între paranteze. Nu apare o avertizare BMS doar pentru lipsa datelor. |

Dacă blocul E214–E21B nu oferă setările necesare, se recitesc separat numai meniurile lipsă prin FC03. Un protocol implicit fără interfață activată nu dovedește o legătură. Aceasta este indicația invertorului, nu o citire independentă a JBD. Nu modifica RS485 sau setările bateriei ca test. Numele de discovery și atributele `bucla_bms`, `interfata`, `protocol` și `cod_protocol` sunt disponibile fără schimbarea ID-urilor senzorilor. Energia calculată din Ah rămâne estimată inclusiv în buclă închisă.

## Contorul AC-in de la vecin

În **Energie** vezi indexul, momentul inițializării, sursa contoarelor și componentele în kWh și Ah. Nu este necesar R/W. Indexul pornește de la **0 la prima citire utilizabilă**, nu de la totalul istoric al invertorului. Pentru două citiri din aceeași serie:

`creștere index [kWh] = creștere consumatori din AC-in [kWh] + creștere încărcare din AC-in [Ah] × tensiune de conversie [V] / 1000`

Exemplu: 2,0 kWh spre consumatori și 10 Ah noi din AC, la o medie de 29,4 V, adaugă **2,294 kWh estimați**. Cu Vref 27,9 V pentru aceiași Ah ar fi 2,279 kWh. Producția PV, descărcarea bateriei, consumul total al sarcinii și exportul F032 **nu se adună**. `230 V × A` nu este o măsurare de energie activă; curentul de încărcare 021E este pe partea bateriei.

- Se încearcă totalurile SRNE v1.96 **F046–F047** (încărcare din rețea, Ah) și **F048–F049** (`LoadConsumLineTotal`, consumatori din rețea, 0,1 kWh), cuvânt inferior primul. Denumirea și descrierea chineză pentru F048 indică sarcina alimentată din rețea, deși observația engleză din tabelul v1.96 spune „battery side”. Verifică variația în utilizare normală (pe baterie versus pe AC-in) și compară cu contorul fizic; suportul pe acest firmware nu este demonstrat de simplul fapt că răspunde la FC03. Dacă la inițializare nu oferă o bază utilizabilă, se pot folosi **F03C/F03D** zilnice și data RTC. Panoul spune care sursă e folosită. Nu se amestecă două serii la un timeout.
- Cu totaluri cumulative, următoarea citire validă poate acoperi perioada offline. Cu totaluri **zilnice**, la schimbarea zilei se ia o bază nouă: energia din intervalul care traversează miezul nopții sau din zilele ratate poate lipsi. Dacă RTC revine în trecut se suspendă calculul. La citiri lipsă, regres sau salt neverosimil nu se publică un zero fals sau un salt de index; o serie reinițializată se reconfirmă fără a adăuga diferența istorică.
- Indexul, ultima bază și conversia acumulată în Wh sunt salvate per serie în `/data/ac-in-meter-….json`. Păstrează **datele add-on-ului** în backup. La restart se continuă indexul; la fișier nevalid calculul se suspendă. CSV-ul setărilor LCD nu modifică și nu restaurează contorul.
- Este import **de la vecin** numai cât alimentarea de rezervă de la vecin este singura sursă pe **AC-in**. Invertorul nu identifică proprietarul cablului. Aparatele care nu trec prin invertor, consumul propriu, pierderile de conversie și cele de pe traseu nu sunt măsurate de acest calcul. **Contorul fizic de pe proprietatea vecinului este referința pentru decontare.** Când îl ai, notează simultan ambele indexuri la începutul și la sfârșitul unui interval normal de utilizare; compară **diferențele**, nu valorile absolute.

În **Setări → Tablouri de bord → Energie → Rețea electrică → Adaugă consum**, selectează **Import AC-in de la vecin (estimat)** de pe dispozitivul MQTT al invertorului (ID implicit `sensor.srne_invertor_import_vecin_estimat`, `kWh` / `energy` / `total_increasing`). Nu selecta „Consum Sarcina Total” ca import și nu aduna ulterior contorul fizic la cel virtual pentru același cablu.

## Alarmă pentru rețeaua de rezervă

Aceasta răspunde la **„aș avea rezervă la intrare?”**, nu la „cât am consumat?”. Folosește numai date ale sondajului curent: tensiune și frecvență **AC-in 0213/0215**, alarma activă 12 dacă este raportată și `_03` când contează intervalul APL/UPS. **Nu** se deduce din bypass, prioritate, curent de încărcare, putere la ieșire sau din creșterea contorului. O casă alimentată complet din baterie poate avea simultan o rezervă disponibilă de 230 V / 50 Hz.

| Ce vezi în panou / HA | Interpretare |
|---|---|
| **Lipsă rețea de rezervă AC-in** (`binary_sensor.srne_invertor_lipsa_backup`) = `on` | Două citiri consecutive indică lipsă de tensiune sau intrare în afara ferestrei monitorizate. Motivul este în **Stare rețea de rezervă AC-in**. Nu dovedește că e pană în toată casa vecinului. |
| Alarma = `off` | Intrarea e în interval, fără alarmă de lipsă. Revenirea cere tot două citiri. Nu este o probă de transfer sau de capacitate sub sarcină. |
| `unknown` / `unavailable` | Citire lipsă/expirată/nevalidă, profil neconfirmat, deconectare sau prima citire după pornire. Nu interpreta asta ca pană sau revenire. |
| **Durată fără rețea de rezervă** (`sensor.srne_invertor_durata_fara_backup`) | Secunde ale **episodului curent**, de la prima observație de lipsă, nu de la o oră ghicită. Se actualizează la sondaj, revine la 0 după revenire confirmată. Fără continuitate a observației durata devine necunoscută; nu se adună timpul cu USB scos/add-on oprit. |

Ferestre de **monitorizare**, nu praguri scrise în invertor: sub 10 V se semnalează lipsa tensiunii; intervalul urmărit este 90–280 V în APL, 170–280 V în UPS și 47–55 Hz sau 57–65 Hz. Dacă `_03` nu e citit, în zona 90–<170 V verdictul rămâne necunoscut. Valorile imposibile, santinelele și câmpurile absente nu sunt înlocuite cu zero. Limitele sunt orientative pentru familia HF, nu o certificare a pragurilor exacte pe APP 6.64. Compară cu LCD-ul când rezerva apare/dispare în utilizarea normală.

**Exemplu de notificare în HA** (nu necesită R/W). Într-o automatizare nouă, editor YAML; înlocuiește ID-ul dacă ai redenumit entitatea. Notificarea rămâne în HA; alege explicit destinația dacă preferi telefonul.

```yaml
alias: Rezerva de la vecin lipsește de 5 minute
triggers:
  - trigger: state
    entity_id: binary_sensor.srne_invertor_lipsa_backup
    to: "on"
    for: "00:05:00"
actions:
  - action: persistent_notification.create
    data:
      notification_id: srne_lipsa_backup
      title: "Invertor: rezervă AC-in indisponibilă"
      message: "Intrarea AC este absentă sau în afara intervalului de cel puțin 5 minute. Verifică starea în panou."
```

Pentru o notificare separată de **revenire**, folosește tranziția `from: "on"` → `to: "off"`, nu `unavailable` → `off`. Pentru a informa vecinul verifică motivul: măsurarea este la **intrarea ta**, nu la contorul lui.

### Surse și nivel de verificare

- [Protocol SRNE Energy Storage Inverter v1.96, §§3–4 și P02/P03/P05/P07/P09/P10 (PDF)](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor/blob/edbba96ac91782b1559489a24b7b1d00ab33380f/Resources/SRNE.Solar.Charge.Inverter.MODBUS.Protocol1.96.pdf) — funcții, excepții, scale, semnificația registrelor și ștergerea istoricului.
- [Manualul familiei HF, §§4.2 și 6.2](https://github.com/krimsonkla/srne_ble_modbus/blob/f514bf7240ae68e9db2e9a17baa9ca668a7a9b01/resources/SRNE_HF_Series_User_Manual.md) și [tabelul de meniuri pentru Easun SMX II 3,6 kW, APP 6.63](https://github.com/suletom/EASUN-ISOLAR-SMX-II-CONTROL/blob/93b6f755dfb6000f4cd92ddf9074e8fcb075aa30/commands.json) — corespondența între meniuri, coduri și registre; nu sunt dovada că orice mod permite scrieri pe APP 6.64. Referința 6.63 este folosită pentru etichete, **nu** pentru conectare prin WiFi.
- [Implementare SRNE a comenzii `DF02=CC`](https://github.com/timbit123/srne-modbus/blob/2de2d04c3233ae2494eca9d27946c8341fa91d13/modbus.py#L128-L155) cu [MinimalModbus `write_register`, implicit FC16](https://github.com/pyhys/minimalmodbus/blob/785262db5f582f5262ddbe67afa9a192208558fc/minimalmodbus.py#L496-L505). Forma de comandă este documentată; numai recitirea pe aparatul conectat îi confirmă efectul. [Selecții E215/E21B, inclusiv 07 WOW/SRNE](https://github.com/phinix-org/SRNE-inverters-by-modbus-rs485/blob/5c39f8c292a9b7a866ff7f66705347af34fdc9df/include/modules/P07-SettingInverter-User/SR-E200-E221-select.yaml#L199-L243).
- [Blocurile scurte folosite pe HF2450S80H APP 6.64](app/smx_ii_24v.json), [catalogul panoului](app/panel.py) și [testele](../tests/) fac distincția dintre ce poate fi citit, ce poate fi solicitat și ce invertorul a confirmat efectiv. Testele simulate nu înlocuiesc comparația cu LCD-ul din instalație.
