# Panoul LCD din Home Assistant · Easun SMX II / SRNE HF2430S80-H

Deschide **Setări → Aplicații → SRNE Invertor Modbus → Deschide interfața web**. Opțional, activează „Afișează în bara laterală”. Panoul face parte din add-on (Ingress HA), fără HACS, YAML de copiat, port de rețea de publicat sau al doilea master Modbus. Funcționează și dacă ai redenumit entitățile MQTT. Meniurile arată **ultima valoare citită**, inclusiv în modul doar citire. „Necitit” nu înseamnă zero sau dezactivat.

## Cum schimbi o setare

1. Numărul din `11_Tensiune de menținere` este poziția pe LCD. În stânga vezi valoarea citită, în V pentru întregul acumulator.
2. În fila de administrare cu R/W activ, introdu valoarea dorită și confirmă **Aplică…**. Nu trebuie să autorizezi MQTT, să schimbi profilul sau să întrerupi BMS-ul pentru a edita un prag.
3. La **Rezultat comandă**, „verificat prin recitire” cere atât ecoul FC06 valid, cât și valoarea solicitată la FC03. Exemplu de refuz observabil: **cerut: 31,4 V; recitit: 31,6 V**. Un ACK singur nu dovedește modificarea; o valoare neschimbată nu identifică singură motivul. Dacă valoarea era deja cea dorită, nu se scrie. La lipsă ACK se încearcă doar citirea, niciodată repetarea scrierii.

**R/W durează cel mult 5 minute.** Numai fila care l-a activat primește dreptul de editare manuală. O filă nouă sau reîncărcată rămâne în R: poate prelua explicit editarea sau poate închide fereastra pentru toți. **Revino la R** anulează comenzile încă în așteptare, nu și o scriere deja transmisă. Pierderea USB/MQTT, înlocuirea dispozitivului sau restartul add-on-ului revocă accesul; nu se reactivează la reconectare.

| Configurare | Panou web (administrator HA) | Comenzi prin MQTT / automatizări |
|---|---|---|
| Implicit: `read_only: true`, `write_lock: false` | R la început; activezi R/W de aici | Blocate, chiar dacă ai activat R/W din panou. Senzorii și notificările funcționează. |
| `read_only: false`, `write_lock: false` | Aceeași confirmare în filă | Permise **doar** în fereastra R/W. Se poate deschide și închide din HA cu **Mod R/W temporar**. |
| `write_lock: true` | Numai citire (FC03) | Numai citire, indiferent de `read_only` |

**La upgrade din 3.3.0:** dacă dorești o interdicție absolută ca vechiul `read_only: true`, configurează `write_lock: true`. Dacă ai deja automatizări care scriu, vezi [secvența ON → verificare → OFF](DOCS.md#compatibilitate-cu-mqtt). Nu autoriza MQTT doar pentru a folosi panoul. Plafoanele de curent și permisiunea separată pentru service nu se schimbă la activarea R/W.

Scrierile necesită serie citită, **cod model 21 + APP 6.64**, date seriale recente și MQTT conectat. Identificarea modelului și citirea reușită nu garantează că firmware-ul acceptă orice scriere în orice mod de lucru. De exemplu, `0x07` înseamnă parametru doar pentru citire, `0x08` înseamnă că nu se modifică în timpul funcționării. `0x0B` în protocolul SRNE înseamnă **permisiune refuzată**, fără să indice cauza exactă. Nici panoul, nici MQTT nu primesc adrese de registre de la utilizator. Nu există comandă de resetare la setările din fabrică.

## Ce se poate opera, pe blocuri

| Meniu LCD | Parametru | Registru (hex) și unitate |
|---|---|---|
| 01, 02, 03 | Prioritate alimentare SOL/UTI/SBU, frecvență 50/60 Hz, intrare APL/UPS | E204, E209 (0,01 Hz), E20B |
| 04, 05 | Transfer la rețea / revenire la invertor, după tensiunea acumulatorului | E01B / E022, 0,2 V¹ |
| 06 | Prioritate încărcare CSO/CUB/SNU/OSO; nu stabilește sursa sarcinii | E20F |
| 07, 28, 36 | Curent maxim de încărcare: total / din rețea / din panouri | E20A / E205 / E001, 0,1 A pe partea acumulatorului |
| 08 | Profil: USE, SLd, FLd, GEL, LF07, LF08, LF09, NCA (7S) | E004; schimbarea poate modifica mai multe praguri |
| 09, 10, 11 | Tensiune boost, durată boost, tensiune de menținere | E008 (0,2 V¹), E012 (**min**), E009 (0,2 V¹) |
| 12, 13, 14, 15 | Oprire la descărcare, întârziere, avertizare, limită inferioară | E00D (0,2 V¹), E010 (**s**), E00C / E00E (0,2 V¹) |
| 16–20 | Permisiune de egalizare, tensiune, durată, timp maxim, interval | E206 DIS/ENA, E007 (0,2 V¹), E011 / E023 (min), E013 (zile) |
| 22–27 | Economie, repornire după suprasarcină / supratemperatură, buzzer, semnal la pierderea sursei, bypass la suprasarcină | E20C / E20D / E20E / E210 / E211 / E212, DIS/ENA |
| 32, 33 | Interfață și protocol BMS | LCD 32 observat: **SLA / 485**. E215: numai citire, cu hartă Modbus de familie separată; în teren a dat `0x7FFF`, nu o selecție. 33: E21B `0x0007` = SRNE/WOW. Nu schimba protocolul pentru a testa interfața. |
| 35, 37 | Revenire după subtensiune / revenire la boost | E00B / E00A, 0,2 V¹ |
| 38 | Tensiune de ieșire AC configurată (nu cea măsurată) | E208, 0,1 V; în panou 220/230/240 V |
| 39 | RTC: YY brut, zi/lună, oră | 020C–020E. [Cuvintele citite și diferența față de iPower](IPOWER-NT-SMX-II.md#ora-invertorului-și-istoricul-erorilor). Implicit anul rămâne neconfirmat și sincronizarea este blocată. Cu o bază aleasă, sincronizarea rămâne manuală: R/W, diferență >60 s, FC16 și recitire. |

¹ Pe acest profil, după citirea tensiunii nominale **E003 = 24 V**, un pas brut P05 înseamnă 0,1 V × 24/12 = **0,2 V la borne**. Astfel 158 în E009 înseamnă 31,6 V, nu 15,8 V. Eticheta LCD 11 nu garantează o etapă de float pe litiu: V1.7 menționează și revenirea după supraîncărcare, V2.04 descrie float pentru plumb. Plajele din [catalog](app/lcd_parameters.py) limitează **cererile**, nu sunt recomandări de încărcare sau garanții că APP 6.64 le acceptă. Pentru LF09 sunt reprezentabile inclusiv valorile de boost/menținere peste 31 V. În R/W, pragurile se recitesc la fiecare sondaj și imediat în ciclul de după comandă, nu abia după intervalul lent. Un prag necitit nu este înlocuit cu valoarea cerută.

**Ce arată testul fizic pe APP 6.64:** 03 (UPS), 25 (ENA) și 28 (25 A) s-au confirmat. La **04** s-au cerut 26,8 și 26 V; invertorul a refuzat (`0x0B`) și a rămas la **27 V**. La **05**, 29,2 și 29,6 V au primit aceeași excepție; s-au recitit **29,4 V**. La scara P05, cererile corespund cuvintelor 134/130 și 146/148, iar la recitire se așteaptă 135 și 147 pentru valorile păstrate. Acestea sunt conversiile din codec, nu o captură brută de pe cablu. Manualul familiei HF descrie pragurile de transfer în SOL/SBU și intervalele generice 22–26 / 24–30 V; asta nu explică singură refuzul pe acest aparat. Nu schimba prioritatea, profilul sau BMS-ul pentru test. **04/05 nu sunt meniul 11** (tensiunea de menținere); din aceste rezultate nu se poate concluziona că 11 a fost încercat sau că toate valorile cu zecimale sunt refuzate. În **Detalii registru Modbus** poți verifica adresa și cuvintele înainte/cerut/recitit, inclusiv la un refuz. Intrarea cu punct sau virgulă nu schimbă scara transmisă. [Scriere protejată și diagnostic prin MQTT](DOCS.md#scriere-protejată-prin-mqtt).

**07 în teren (3.6.0):** limita totală `E20A` (0,1 A/cuvânt, nu curentul instantaneu) a dat **380 → 800 cerut → 800** la recitirea imediată; la a doua încercare, **380 → 800 cerut → 380**, cu ACK. LCD-ul a fost văzut separat la **35 A**, fără posibilitate de editare în acel moment. Primul rezultat nu dovedește o setare persistentă. Rândul 07 arată ora **sondajului**: până la următorul sondaj poate fi încă valoarea dinaintea comenzii. Nu rotunjim 38 la 35 A, nu deducem cine a schimbat limita și nu reluăm comanda ca să o impunem BMS-ului.

**Curenți, schimbare față de 3.4.1:** plafoanele `write_limit_total_a`, `write_limit_ac_a`, `write_limit_pv_a` nu sunt setări trimise invertorului. Cu **0** implicit, administratorul poate solicita **manual** 0–80 A (pas 1 A) după confirmare; MQTT și importul CSV nu pot scrie acel curent. Un **plafon pozitiv** limitează și editarea manuală. Pentru MQTT/CSV rămân valorile de la 5 A în pași de 5 A, sub plafon sau egale cu el. 80 A este limita panoului, nu o recomandare. `write_lock: true` interzice toate scrierile.

Bucla BMS închisă **nu blochează local toate pragurile**. La 36, cererea de 60 A a primit `0x0B`, cu 5 A recitiți. Curentul rămâne sub controlul BMS în buclă închisă; nu încercăm să-l forțăm. Invertorul poate păstra valoarea, o poate ajusta sau poate răspunde cu o excepție; panoul raportează ce a recitit. Egalizarea nu poate fi activată pe litiu; parametrii ei se modifică numai pe profilurile cu plumb SLd/FLd. Nu se schimbă automat chimia sau comunicația BMS pentru a obține o scriere.

Panoul acoperă meniurile documentate, nu un editor de registre. Egalizarea imediată (21) este o **acțiune de service**, nu un parametru de restaurat. Nu se scriu meniurile de fabrică, adresa slave, paralelizarea, parolele sau pozițiile rezervate / ambigue între modele.

## Setări CSV

**Setări CSV → Descarcă setările CSV** funcționează și în R. Așteaptă identificarea aparatului și o citire a pragurilor (ora din subsol). Exportul conține **34 de poziții ale acestui profil LCD**, cu valorile citite, nu cele propuse. Câmpurile necitite rămân goale; un cod LCD necunoscut rămâne vizibil, dar nu se importă. Parametrii lenți provin din ultima citire a pragurilor. Nu este un dump al tuturor registrelor și nu conține parole, chei de acces sau serie.

Fișierul este **CSV UTF-8 cu BOM, separator `;`**, inclusiv pentru Excel/LibreOffice. Toate rândurile au exact cinci coloane. După antet, rândurile `#meta` conțin **data exportului cu fus orar, tipul invertorului, codul modelului, firmware-ul APP și BootApp**. Fragment ilustrativ (nu un fișier complet):

```csv
Meniu LCD;Nume meniu;Valoare actuală din invertor;Explicația valorii;Opțiuni posibile
#meta;Firmware APP;6.64;;
#meta;Firmware BootApp;2.01;;
01;Prioritate alimentare consumatori;UTI;Consumatorii sunt alimentați prioritar din rețea.;SOL: Prioritate solară | UTI: Prioritate rețea | SBU: Solar, apoi acumulator, apoi rețea
```

Exporturile de la 3.7.1 folosesc `HF2430S80-H` la **Tip invertor**. Este acceptat și textul exact din exporturile HA anterioare corecției, fără editarea fișierului. Verificările de cod model, APP și BootApp rămân obligatorii.

1. Păstrează originalul. Într-o copie schimbă **numai coloana a treia**, folosind codul LCD (de exemplu `CSO`, nu adresa unui registru) sau valoarea numerică fără unitate (V, A, min etc., conform meniului). Salvează în același format. Sunt acceptate și numerele de meniu fără zeroul inițial. Pentru plajele numerice neconfirmate nu se inventează opțiuni.
2. Alege fișierul în **Previzualizare import**. Se compară cu citiri recente de la aparatul conectat; **nu se execută nicio scriere**, nici dacă R/W este deja activ. Alt model/APP/BootApp, antet incompatibil, meniu necunoscut sau duplicat → fișier refuzat. Pentru fiecare rând se văd valoarea curentă, valoarea din CSV și rezultatul validării. Se omit valorile identice, lipsă sau nepermise. În plus față de selectoare și curenți, se pot restaura individual 04, 05, 09, 10, 11, 37 și 38. Protecțiile de descărcare, chimia, protocolul BMS 33, egalizarea și RTC rămân numai manuale. Interfața BMS 32 este doar pentru citire. Limitele de curent sunt cele din **configurația locală**, nu cele scrise în fișier.
3. Dacă diferența este intenționată, activează **R/W**, apasă **Aplică NN…** și confirmă **un singur rând**. Add-on-ul recitește valoarea înainte de scriere: dacă s-a schimbat între timp, nu o suprascrie. Pentru un prag P05 trebuie să corespundă și profilul acumulatorului de la previzualizare. Verifică **Rezultat comandă** și starea recitită. Nu există „aplică tot”, scriere brută, import de oră/istoric/statistici sau modificare a profilului BMS. Previzualizarea expiră în 10 minute și un rând poate fi trimis o singură dată; reîncarcă fișierul pentru o comparație nouă.

## Erori: acum și în istoric

**Atenționarea de pe prima pagină** afișează numai alarmele **active acum**, cu text și codul de pe LCD (de exemplu **LCD 14: Suprasarcină la ieșirea invertorului**). Rămâne vizibilă și când schimbi fila sau ștergi istoricul. Registrele 0204–0207 conțin până la patru coduri zecimale, nu biți. `0` înseamnă poziție liberă. Un cod real necunoscut păstrează numărul; valorile indisponibile nu devin alarme. La o citire lipsă, fila **Erori** nu afirmă că totul este în regulă.

**Istoricul** este memoria invertorului (P09 în iulie 2022, apoi P10), nu istoricul HA. Prima bancă are 16 poziții, iar jurnalul V1.80 introduce o a doua bancă. Pentru `001C=170` se citesc 16; pentru edițiile enumerate de la 1.80 la 2.04 se caută 32. Fără ediție recunoscută se afișează numai ce s-a putut citi din prima bancă, fără o afirmație despre capacitatea totală sau ultima eroare. Un slot cu cod 0 este liber; umplutura `7FFF/FFFF`, o excepție sau un timeout nu înseamnă „0 erori”. Dacă se așteaptă 32 de poziții dar se citesc 16, panoul arată **16/32**, nu un istoric complet. Citirea are loc după primul eșantion, la intervalul lent și la schimbarea alarmelor. Codurile cu dată validă sunt ordonate după ora brută din memorie, nu după ora PC-ului. `snapshot_words` păstrează cele 12 cuvinte de la defect, fără interpretări de pe alt model.

**Cum verifici anul, fără scriere:** cu `rtc_year_mode: unconfirmed`, un exemplu de rând este `07.11. 18:25:56 · YY brut 24`. În aceeași perioadă compară octetul **curent** din panou la 39 cu anul de pe **LCD 39 fizic**. Dacă `YY=24` și LCD arată 2026, corespunde `base_2002`; dacă LCD arată 2024, corespunde `base_2000`. Dacă nu corespunde niciuna, lasă anul neconfirmat. Alegerea bazei în configurarea add-on-ului schimbă interpretarea la următoarea pornire, nu cuvintele din invertor. În modul neconfirmat `rtc_datetime` și `fault_history[].time` nu primesc date absolute, iar `latest_fault_time` rămâne necunoscut; `rtc_words`, `rtc_raw_time` și `fault_history[].time_raw` păstrează ce se poate citi. Chiar și cu bază aleasă, dacă ceasul era greșit când s-a înregistrat o eroare, nu putem reconstrui data reală.

**Dacă vrei să potrivești ceasul după verificarea bazei:** notează întâi valorile din **Energie → Statisticile invertorului** și verifică dacă ora **Telemetrie** din panou corespunde orei locale dorite. În Configurare selectează baza confirmată, lasă **Doar citire prin MQTT** activă și dezactivează temporar numai **Blocare strictă a tuturor scrierilor**. Salvează și repornește add-on-ul. În panou apasă **Activează R/W… → Protecții și semnalizare → 39 → Sincronizează ceasul…** și confirmă o singură dată. Se folosește ora add-on-ului, nu a browserului. Verifică mesajul **Ceas verificat prin recitire** și data de pe LCD. Dacă lipsește confirmarea, nu retrimite automat. Apasă **Revino la R** și reactivează blocarea strictă în Configurare (salvare și repornire). Nu sunt necesare comenzi de service, ștergerea istoricului sau o versiune validă la `001C`.

**Șterge doar istoricul…** este dezactivat implicit (`fault_history_clear_map: disabled`); recitirea funcționează independent. Pentru o ștergere intenționată cere hartă selectată explicit, R/W și confirmare. Păstrează informațiile importante înainte: ștergerea din invertor este definitivă. Add-on-ul citește mai întâi istoricul; dacă este deja gol sau nu se poate verifica, nu scrie. Se reconfirmă `001C` chiar înaintea comenzii: **170 + `v1_7` → FC06 `DF05=1`**; **196 + `v1_96` sau 204 + `v2_04` → FC16 (`0x10`) un registru `DF02=00CC`**. Cel mult o scriere, fără schimbare de hartă sau alternativă la eșec. [De ce diferă comenzile](PROTOCOL-SRNE-V1.7.md). ACK înseamnă răspuns la comandă, nu dovada ștergerii. Urmează o recitire P10; după ACK, dacă memoria încă nu e goală sau nu e lizibilă, se mai face **doar o citire**, nu o altă scriere.

- **„Ștergere confirmată: N → 0”**: istoricul a fost găsit gol în toate pozițiile verificate. Dacă avertizarea cu un cod LCD rămâne, invertorul încă raportează acea condiție.
- **„Istoric neșters: N → N”**: ACK, dar aceleași poziții ocupate cu același conținut P10 (toate cele 16 cuvinte per înregistrare). Pe invertorul fizic în 3.5.0 au rămas **16 → 16**; nu este dovada unei ștergeri. Pe aceeași conexiune serială se suspendă ștergerea atât în panou, cât și prin MQTT până când o citire completă arată o modificare reală. **Recitește istoricul (fără ștergere)** funcționează și în R sau cu `write_lock: true` (FC03, cel mult o cerere manuală la 30 s). O citire incompletă nu deblochează ștergerea. Nu se ascund înregistrările și nu există o altă comandă de ștergere demonstrată pentru acest firmware.
- **„Ștergere neconfirmată: N → M”**: au rămas înregistrări. Rezultatul spune dacă sunt aceleași sau dacă lista s-a schimbat. **„Neverificată”** indică o citire incompletă. La lipsă ACK se arată separat ce s-a putut reciti. Pentru diagnostic, notează mesajul complet de la **Rezultat comandă**, numărul de poziții verificate și codurile **active**; nu este nevoie de încercări repetate.

Nu se scriu zerouri în sloturile P10, nu se resetează invertorul, nu se șterg contoarele și nu se suprimă alarmele. MQTT/automatizările nu afișează dialog de confirmare; limitează cine poate publica pe topicurile de comandă.

## Diagnostic protocol

Fila arată `001C`, APP, build-ul CPU dacă este citibil și măsurătorile distincte `0212/14/17/19`. `read_extended_diagnostics` este opțional, numai FC03 și numai în R pe profilul identificat de 24 V. Fiecare grup are ora ultimei observații; zero, excepția și timeout-ul nu sunt dovezi de suport. Nu se editează timpi, puteri sau protecții aici. [Matricea și semnificația fiecărui grup](AUDIT-REGISTRE-HF.md).

## Ce este măsurat și ce este estimat

| Afișaj | Proveniență |
|---|---|
| Tensiuni, curenți, frecvențe, temperaturi, W, VA | Registre de telemetrie ale invertorului cu unitatea/scara protocolului. Nu sunt date citite separat de la JBD. |
| PV și consum total (kWh), încărcare/descărcare acumulator (Ah) | Contoare raportate de invertor, nu conversii ale add-on-ului. |
| **SOC și tensiune acumulator** | În buclă închisă: **BMS → invertor → HA**, pentru ambele valori. Fără buclă configurată: **SOC estimat de invertor**, tensiune din invertor. Datele rămân citirile P01 0100/0101, nu procente recalculate și nu o interogare separată a JBD. |
| **Import energie AC** | Numai energia pentru consumatori din AC-in + estimarea încărcării din AC-in de la inițializarea contorului. Nu este întregul consum al casei. |
| **Energie încărcată în acumulator / descărcată din acumulator (estimată)** | Două indexuri distincte. Baza istorică în Ah se convertește la Vref fixă; apoi se adaugă **numai diferența nouă de Ah × tensiunea de conversie / 1000**. Nu se înmulțește totalul de ieri cu tensiunea de azi. |
| Factor de putere (calculat P/S) | W / VA din aceeași citire; fără rezultat la 0 VA. Este un raport calculat, nu un al treilea traductor. |

### Ce tensiune se folosește pentru Ah → kWh?

- **`energy_voltage_mode: interval` (implicit):** pentru fiecare increment de Ah se ia media în timp a tensiunilor **0101** între citiri: două eșantioane → `(V₁ + V₂)/2`; mai multe → medie trapezoidală ponderată cu secundele dintre ele. Fereastra începe după ultimul increment al **acelui** contor, dar nu depășește ultimele **5 minute**, ca să nu cântărească o noapte întreagă fără încărcare. Încărcarea totală, descărcarea totală și încărcarea **din AC** au ferestre independente.
- După o întrerupere, restart, contor necitit, Vbat neplauzibilă sau alarmă de legătură BMS pierdută, nu se interpolează peste lacună. Dacă la increment nu sunt cel puțin două tensiuni valide consecutive, se folosește **Vref** pentru acel increment. O pauză mai mare decât `poll_interval + 20 s` rupe fereastra. În modul **`fixed`** se folosește întotdeauna Vref. Panoul **Energie** indică metoda folosită la ultimul increment; schimbarea modului afectează numai viitorul. Dacă lipsește doar identificarea sursei, o valoare plauzibilă **0101 efectiv citită** poate servi estimării, fără a fi etichetată „BMS”.
- **La actualizare:** dacă există deja contorul de import din 3.3, se păstrează data inițială, kWh pentru consumatori și componenta istorică `Ah × Vref` din fișierul lui. Pentru acumulator, 3.2/3.3 salvau Vref, nu un index separat: prima citire a fiecărui total Ah devine baza la **aceeași Vref**, de exemplu `26.240 Ah × 27,9 V / 1000 ≈ 732,10 kWh`. Ulterior se păstrează Wh acumulați și ultima citire Ah per serie în `/data/battery-energy-….json`; `/data/battery-reference-….json` păstrează prima medie validă a pragurilor float/oprire. Un contor care regresează se reconfirmă înainte de a lega noua serie, fără a scădea indexul și fără a importa un salt istoric. Păstrează `/data` în backup.

Metoda nu știe tensiunea exactă la care a intrat fiecare fracțiune de Ah, mai ales la curent variabil. Este o **estimare**, nu un wattmetru pe AC, nici o rescriere a statisticilor mai vechi din HA.

### Cum se afișează bucla BMS

| Ce raportează invertorul în sondajul curent | Ce vezi în vedere generală și în MQTT |
|---|---|
| Hartă V1.96/V2.04 și LCD 32 / E215 = RS485 sau CAN, protocol selectat la LCD 33 / E21B și coduri active citite fără 58 | **Buclă închisă (RS485 · SRNE/WOW)**, de exemplu pentru protocolul 07. Atât SOC cât și tensiunea sunt **BMS prin invertor**. Alte selecții afișează protocolul citit (codul numeric dacă numele diferă între modele). |
| E215 = 1 cu hartă veche/neidentificată | **BMS activat · transport neconfirmat**. Nu este dovada magistralei RS485. Codul 2 nu este CAN verificat pe această hartă. |
| E215 = 0 (dezactivat) | **Buclă deschisă**; numai SOC este etichetat „estimat de invertor”. Tensiunea este cea raportată de invertor. |
| Comunicație configurată sau necunoscută și cod **activ** 58 | **Comunicație BMS pierdută (LCD 58)**. Codul din istoric nu declanșează această stare. |
| Meniu indisponibil sau listă de erori incompletă | Etichete neutre pentru SOC și tensiune; cel mult setările de comunicație citite între paranteze. Nu apare o avertizare BMS doar pentru lipsa datelor. |

În **Acumulator → 32 / 33 → Detalii citire FC03** vezi cuvântul brut sau motivul pentru care nu există o selecție validă. Pentru 32 se citește `E215 × 1`. Numai în lipsa unui cuvânt se încearcă `E214 × 2` (contează al doilea cuvânt). Un `0x7FFF` primit direct este un răspuns, nu un motiv de reîncercare. Pentru 33 se citește independent `E21B × 1`. Un protocol implicit fără interfață activată nu dovedește o legătură. Aceasta este indicația invertorului, nu o citire independentă a JBD. ID-urile senzorilor și atributele `bucla_bms`, `interfata`, `protocol` și `cod_protocol` rămân neschimbate. Energia calculată din Ah rămâne estimată inclusiv în buclă închisă.

[Ce au verificat alte proiecte SMX-II și când ajută o captură USB fără scriere →](REGISTRE-SMX-II.md)

### Energie → Statisticile invertorului

Alege producție PV, încărcare/descărcare acumulator, încărcare din rețea, consum sarcină sau sarcină din rețea. Sunt șapte zile relative (sondaj lent) plus azi (sondaj curent), în Ah sau kWh. Sub grafic, **Total 7 zile încheiate (fără azi)** însumează numai seria selectată, în unitatea ei. Dacă lipsesc valori apare numărul de zile citite (de exemplu `6/7`), nu o sumă parțială. Nu se calculează date din ceasul PC și nu se umplu citirile lipsă cu zero. Selectarea unui grafic nu modifică indexul. Numai seriile din rețea pot servi la [reconstrucția cerută explicit](#reconstrucție-din-istoric-și-offset).

## Contor import energie AC

În **Configurarea add-on-ului**, lângă offset, **Randament încărcător AC → DC (%)** (`ac_charger_efficiency_pct`) reprezintă raportul dintre energia livrată acumulatorului și energia absorbită la intrarea încărcătorului. Introdu un procent de la 1 la 100: `90` înseamnă `η = 0,90`. **Implicit 100%** păstrează calculul anterior fără corecție; nu este un randament măsurat pe invertor. Nu folosi randamentul nominal al conversiei inverse (DC→AC) ca și cum ar fi cel al încărcătorului.

În **Energie** există două valori distincte, ambele disponibile în modul **R**:

- **Import de azi · ziua invertorului:** `F03D` arată energia livrată sarcinii din rețea (0,1 kWh/cuvânt), `F03C` încărcarea acumulatorului **din rețea** (Ah). Din 3.7.2 sunt afișate împreună. Pentru comparația zilnică, `kWh azi ≈ F03D × 0,1 + F03C × Vref / (1000 × η)`, cu Vref fixă și randamentul configurat acum. Numai energia pentru încărcare se corectează. O componentă validă rămâne vizibilă dacă cealaltă lipsește; nu apare o sumă parțială ca și cum ar fi importul zilei. În capturile iPower, `FC03 F03C × 1` și `FC03 F03D × 1` au întors **0 Ah**, respectiv **0,1 kWh** (câte trei răspunsuri); nu sunt valorile de azi ale instalației. Pe profilul identificat, dacă în blocul obișnuit lipsește una dintre aceste valori, add-on-ul o citește individual, o singură dată în acel sondaj. Un zero valid nu declanșează o recitire.
- **Indexul HA „Import energie AC”:** implicit începe la **0 la prima citire utilizabilă**, nu de la energia zilei sau totalul istoric al invertorului. Motivul pentru un index indisponibil apare și pe cardul din antet. Vezi separat sursa și momentul inițializării în fila Energie. Estimarea zilei nu înlocuiește indexul, nici dacă acesta este suspendat. Pentru două citiri acceptate din aceeași serie, calculul indexului este:

`creștere index [kWh] = creștere consumatori din AC-in [kWh] + creștere încărcare din AC-in [Ah] × tensiune de conversie [V] / (1000 × η)`

Exemplu: 2,0 kWh spre consumatori și 10 Ah noi din AC, la o medie de 29,4 V, adaugă **2,294 kWh** la 100% sau **2,327 kWh** la 90% (`2 + 0,294 / 0,90`). Dacă schimbi procentul, estimarea zilei și previzualizarea folosesc noua valoare. În indexul salvat se corectează numai Ah încă necontabilizați: nu se recalculează Wh deja înscriși, nici după restart. Producția PV, descărcarea acumulatorului, consumul total al sarcinii și exportul F032 **nu se adună**. `230 V × A` nu este o măsurare de energie activă; curentul de încărcare 021E este pe partea acumulatorului.

- Doar pe profilul recunoscut, cu `001C=196` sau `204`, sunt calificate totalurile **F046–F047** (încărcare din rețea, Ah) și **F048–F049** (`LoadConsumLineTotal`, consumatori din rețea, 0,1 kWh), cuvânt inferior primul. Denumirea și descrierea chineză pentru F048 indică sarcina alimentată din rețea, deși observația engleză din tabelul v1.96 spune „battery side”. Verifică variația în utilizare normală (pe invertor și pe bypass) și compară cu contorul fizic; suportul pe acest firmware nu este demonstrat de simplul fapt că răspunde la FC03. Dacă la inițializare nu oferă o bază utilizabilă, se pot folosi **F03C/F03D** zilnice și data RTC. Panoul spune care sursă e folosită. Nu se amestecă două serii la un timeout. Un index cumulativ existent se suspendă fără ediția potrivită și rămâne în `/data`; la reconfirmare poate continua. Un index zilnic nu trece la cumulativ.
- Cu totaluri cumulative, următoarea citire validă poate acoperi perioada offline. Cu sursa **zilnică inițializată la zero** (fără reconstrucție), la schimbarea zilei se ia o bază nouă: energia din intervalul care traversează miezul nopții sau din zilele ratate poate lipsi. Dacă RTC revine în trecut se suspendă calculul. La citiri lipsă, regres sau salt neverosimil nu se publică un zero fals sau un salt de index; o serie reinițializată se reconfirmă fără a adăuga diferența istorică.
- **Actualizare la 3.6.3:** pentru sursa *zilnică* se compară ziua brută `YY-MM-DD`; schimbarea bazei de afișare nu mută ziua contorului. Din data salvată de versiunile anterioare se recuperează exact YY folosind baza cu care a fost salvată. Se păstrează originea, sumele și ultimele contoare. Fără zi RTC validă nu se incrementează. Formatul și calculul sursei *cumulative* nu se schimbă.
- Indexul, ultima bază și conversia acumulată în Wh sunt salvate per serie în `/data/ac-in-meter-….json`. Păstrează **datele add-on-ului** în backup. La restart se continuă indexul; la fișier nevalid calculul se suspendă. CSV-ul setărilor LCD nu modifică și nu restaurează contorul.
- Compară **diferențele** față de contorul fizic pe același interval. Pierderile încărcătorului sunt doar estimate prin randamentul ales, iar consumul în gol nu este contorizat separat. Contorul fizic rămâne referința.

În **Setări → Tablouri de bord → Energie → Rețea electrică → Adaugă consum**, selectează **Import energie AC** de pe dispozitivul MQTT al invertorului (ID implicit `sensor.srne_invertor_import_vecin_estimat`, `kWh` / `energy` / `total_increasing`). Nu selecta „Consum Sarcina Total” ca import și nu aduna ulterior contorul fizic la cel virtual pentru același cablu.

### Reconstrucție din istoric și offset

Pentru un index nou sau unul suspendat, de exemplu la `001C = 0`, poți porni aceeași entitate HA din **șapte zile încheiate plus ziua curentă**. Nu se citește `F046` în acest mod. Nu este suma mobilă a ultimei săptămâni și nu este o comandă pentru invertor.

1. Fă backup la **datele și opțiunile add-on-ului**. În **Energie → Reconstrucție din istoric și offset** compară previzualizarea cu indexul local salvat și cu ultima valoare cunoscută în HA. Cu `ac_import_rebuild_from_history: false` vezi numai propunerea; contorul își păstrează comportamentul anterior.
2. În **Configurare**, `ac_import_offset_kwh` este indexul în kWh **dinainte de cea mai veche zi inclusă**. Dacă intrarea de backup a fost conectată doar de trei zile și nu există import anterior, offsetul este `0`. Nu introduce indexul de azi: acesta conține deja consumul din fereastră. Alege și randamentul încărcătorului **înainte** de reconstrucție. Salvează opțiunile și repornește cu reconstrucția oprită pentru a verifica propunerea.
3. Când vrei să aplici, setează `ac_import_rebuild_from_history: true`, salvează și repornește add-on-ul. Poți păstra `write_lock: true`. După primul sondaj lent și confirmarea zilei RTC, se cer toate **7/7 perechi** pentru încărcare și sarcină, cele două contoare de azi și Vref validă. Zero este o citire; un registru necitit nu este zero. Dacă lipsesc date sau propunerea e mai mică decât ultimul index local salvat, contorul vechi nu este înlocuit. Nu inventa un offset ca să treci de această verificare.

`Index propus [kWh] = offset + (Σ sarcină AC 7 zile + sarcină AC azi) [kWh] + (Σ încărcare AC 7 zile + încărcare AC azi) [Ah] × Vref / (1000 × η)`

`F023–F029` sunt în pași de **0,1 kWh**, `F015–F01B` în **Ah**; primul cuvânt din fiecare serie este ieri. Azi se ia **o singură dată** din `F03D/F03C`. Exemplul din panou: 2 Ah acum trei zile, 0,1 kWh spre sarcină acum două zile, **4 Ah și 0 kWh azi**. La Vref **27,9 V**, cei 6 Ah înseamnă 0,1674 kWh pe partea DC. Cu un randament **ales ca exemplu de 90%**, încărcătorul ar fi absorbit `0,1674 / 0,90 = 0,186 kWh` din rețea. Cu offset 0, indexul propus este **0,286 kWh** (`0,1 + 0,186`); la 100% ar fi **0,267 kWh** afișați. Offsetul se adaugă în kWh, fără corecție. Cei 1,7 kWh PV nu intră în calcul. Rotunjirea se face după adunare.

**După reconstrucție:** în `/data/ac-in-meter-….history.json` se păstrează per serie offsetul aplicat, indexul, ziua RTC și **doar contoarele de azi** ca punct de continuare. Vechiul `ac-in-meter-….json` rămâne intact; nu i se adună valoarea. Poți dezactiva opțiunea după reușită; fă asta înainte de a conecta un alt invertor ca să nu-i aplici același offset. Nici restartul, nici rebifarea, modificarea ulterioară a offsetului sau reapariția unei versiuni la `001C` nu repetă reconstrucția. Nu șterge fișierele; la corupere restaurează backup-ul. Și pentru revenirea la o versiune mai veche restaurează datele corespunzătoare.

În aceeași zi se adaugă **numai diferențele** (Ah noi la tensiunea de conversie configurată). La schimbarea zilei, din totalul final al zilei deja începute se scade ce s-a contorizat; se includ zilele intermediare și noul „azi”. Pentru intervalele fără eșantioane se folosește Vref salvată. După mai mult de șapte zile lipsă, se păstrează indexul și se adaugă numai zilele vizibile fără suprapunere; mesajul semnalează porțiunea omisă. Dacă sondajul poate traversa miezul nopții între citirea RTC și F03C/F03D, se așteaptă următorul sondaj. Nici la zi RTC întoarsă, salt neverosimil sau perechi necesare lipsă nu se înregistrează o diferență presupusă. **HA primește indexul în prezent**, nu înregistrări retroactive pe zile: la un senzor deja folosit, diferența față de valoarea precedentă poate apărea în statisticile momentului reconstrucției.

## Alarmă pentru rețeaua de rezervă

Aceasta răspunde la **„aș avea rezervă la intrare?”**, nu la „cât am consumat?”. Folosește numai date ale sondajului curent: tensiune și frecvență **AC-in 0213/0215**, alarma activă 12 dacă este raportată și meniul 03 când contează intervalul APL/UPS. **Nu** se deduce din bypass, prioritate, curent de încărcare, putere la ieșire sau din creșterea contorului. Ieșirea poate funcționa pe invertor în timp ce intrarea AC are 230 V / 50 Hz.

| Ce vezi în panou / HA | Interpretare |
|---|---|
| **Lipsă rețea de rezervă AC-in** (`binary_sensor.srne_invertor_lipsa_backup`) = `on` | Două citiri consecutive indică lipsă de tensiune sau intrare în afara ferestrei monitorizate. Motivul este în **Stare rețea de rezervă AC-in**. |
| Alarma = `off` | Intrarea e în interval, fără alarmă de lipsă. Revenirea cere tot două citiri. Nu este o probă de transfer sau de capacitate sub sarcină. |
| `unknown` / `unavailable` | Citire lipsă/expirată/nevalidă, profil neconfirmat, deconectare sau prima citire după pornire. Nu interpreta asta ca pană sau revenire. |
| **Durată fără rețea de rezervă** (`sensor.srne_invertor_durata_fara_backup`) | Secunde ale **episodului curent**, de la prima observație de lipsă, nu de la o oră ghicită. Se actualizează la sondaj, revine la 0 după revenire confirmată. Fără continuitate a observației durata devine necunoscută; nu se adună timpul cu USB scos/add-on oprit. |

Ferestre de **monitorizare**, nu praguri scrise în invertor: sub 10 V se semnalează lipsa tensiunii; intervalul urmărit este 90–280 V în APL, 170–280 V în UPS și 47–55 Hz sau 57–65 Hz. Dacă meniul 03 nu e citit, în zona 90–<170 V verdictul rămâne necunoscut. Valorile imposibile, santinelele și câmpurile absente nu sunt înlocuite cu zero. Limitele sunt orientative pentru familia HF, nu o certificare a pragurilor exacte pe APP 6.64. Compară cu LCD-ul când rezerva apare/dispare în utilizarea normală.

**Exemplu de notificare în HA** (nu necesită R/W). Într-o automatizare nouă, editor YAML; înlocuiește ID-ul dacă ai redenumit entitatea. Notificarea rămâne în HA; alege explicit destinația dacă preferi telefonul.

```yaml
alias: Rețeaua de rezervă lipsește de 5 minute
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

Pentru o notificare separată de **revenire**, folosește tranziția `from: "on"` → `to: "off"`, nu `unavailable` → `off`.

### Surse și nivel de verificare

- [Protocol SRNE Energy Storage Inverter v1.96, §§3–4 și P02/P03/P05/P07/P09/P10 (PDF)](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor/blob/edbba96ac91782b1559489a24b7b1d00ab33380f/Resources/SRNE.Solar.Charge.Inverter.MODBUS.Protocol1.96.pdf) — funcții, excepții, scale, semnificația registrelor și ștergerea istoricului.
- [Manualul familiei HF, §§4.2 și 6.2](https://github.com/krimsonkla/srne_ble_modbus/blob/f514bf7240ae68e9db2e9a17baa9ca668a7a9b01/resources/SRNE_HF_Series_User_Manual.md) și [tabelul de meniuri pentru Easun SMX II 3,6 kW, APP 6.63](https://github.com/suletom/EASUN-ISOLAR-SMX-II-CONTROL/blob/93b6f755dfb6000f4cd92ddf9074e8fcb075aa30/commands.json) — corespondența între meniuri, coduri și registre; nu sunt dovada că orice mod permite scrieri pe APP 6.64. Referința 6.63 este folosită pentru etichete, **nu** pentru conectare prin WiFi.
- [Implementare SRNE a comenzii `DF02=CC`](https://github.com/timbit123/srne-modbus/blob/2de2d04c3233ae2494eca9d27946c8341fa91d13/modbus.py#L128-L155) cu [MinimalModbus `write_register`, implicit FC16](https://github.com/pyhys/minimalmodbus/blob/785262db5f582f5262ddbe67afa9a192208558fc/minimalmodbus.py#L496-L505). Forma de comandă este documentată; numai recitirea pe aparatul conectat îi confirmă efectul. [Selecții E215/E21B, inclusiv 07 WOW/SRNE](https://github.com/phinix-org/SRNE-inverters-by-modbus-rs485/blob/5c39f8c292a9b7a866ff7f66705347af34fdc9df/include/modules/P07-SettingInverter-User/SR-E200-E221-select.yaml#L199-L243).
- [Blocurile scurte folosite pe HF2430S80-H APP 6.64](app/smx_ii_24v.json), [catalogul panoului](app/panel.py) și [testele](../tests/) fac distincția dintre ce poate fi citit, ce poate fi solicitat și ce invertorul a confirmat efectiv. Testele simulate nu înlocuiesc comparația cu LCD-ul din instalație.
