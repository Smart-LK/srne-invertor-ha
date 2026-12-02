# SRNE Invertor Modbus pentru Home Assistant OS

Add-on pentru **invertor**, prin cablu: citește un Easun SMX/ISI Max II de 24 V cu profilul SRNE **HF2430S80-H** (cod 21, APP **6.64**) și oferă un panou LCD în Home Assistant, plus senzori și comenzi prin MQTT Discovery. Portul USB-B vorbește **SRNE Modbus RTU, 9600 8N1, slave 1**. Nu este Voltronic PI30/QPIGS.

```
HAOS pe Dell Wyse (master) ── USB-A ↔ USB-B ── invertor (slave Modbus)
                                                 │
                                      RS485, protocol BMS SRNE
                                                 │
                                          JBD UP16S015-K
```

> ⚠️ **Portul RS485 WiFi / SmartESS al invertorului rămâne GOL.** Nu pune un al doilea master pe magistrala de monitorizare. Lasă legătura funcțională invertor ↔ JBD pe **SRNE**; Pylontech nu funcționează în configurația testată. Citirea și editarea pragurilor nu schimbă protocolul BMS.

**Modelul și puterea sunt lucruri diferite:** [proiectul de referință](https://github.com/shakthisachintha/SRNE-Hybrid-Inverter-Monitor/blob/edbba96ac91782b1559489a24b7b1d00ab33380f/README.md#L40-L44) listează 3 kW; exemplarul Easun raportează **3,60 kW** în iPower. [Comparația registrelor și a celor patru comenzi](ha-srne-modbus/AUDIT-REGISTRE-HF.md#comparație-cu-srne-hybrid-inverter-monitor).

## Panou invertor · 3.7.2

**Deschide interfața web** pe pagina add-on-ului. În fila cu **R/W** poți edita, de exemplu, `07_Limită de curent total de încărcare`, `08_Profil acumulator` sau `11_Tensiune de menținere`. Confirmi un singur meniu; panoul recitește registrul. Dacă invertorul păstrează valoarea veche, vezi **cerut / recitit**, nu o confirmare falsă. Nu trebuie să întrerupi bucla BMS.

- **[Audit complet al registrelor V1.7–V2.04 pe acest HF](ha-srne-modbus/AUDIT-REGISTRE-HF.md):** în fila **Diagnostic protocol** vezi `001C`, magistrala DC și curenții distincți rețea / invertor / sarcină. Citirile extinse sunt opționale și nu oferă comenzi noi.
- **Sarcină AC:** sursa de la ieșire (invertor sau bypass) este distinctă de linia **Rețea de rezervă: V / Hz** și de contorul **Import energie AC** în kWh.
- **Acumulator:** în buclă închisă, SOC și tensiunea vin de la BMS prin invertor. În buclă deschisă, SOC este estimat de invertor. Conversia Ah → kWh rămâne o estimare. [LCD 32/33: citirea brută, sursele și comparația cu aplicația SRNE](ha-srne-modbus/REGISTRE-SMX-II.md).
- **Erori:** poți **reciti istoricul fără ștergere**, chiar și în R. Dacă după ACK rămân aceleași înregistrări, ele rămân vizibile și comanda nu se repetă pe aceeași listă. Alarmele LCD active sunt separate. La **39** și în P10 vezi implicit ziua, luna, ora și **YY brut**. Anul calendaristic se afișează numai după alegerea bazei comparate cu LCD-ul; nici iPower, nici ora HA nu datează singure o eroare.
- **Scrieri MQTT:** alegi local numerele LCD în `mqtt_write_allowlist`, deschizi R/W pentru cel mult 5 minute și trimiți o valoare în unități LCD. Rezultatul separă refuzul invertorului de o scriere confirmată prin recitire. [Configurare, topicuri și exemplu →](ha-srne-modbus/DOCS.md#scriere-protejată-prin-mqtt)
- **Energie:** vezi separat importul de azi (rețea → sarcină în kWh, rețea → acumulator în Ah și conversia estimată) și [indexul continuu pentru HA](ha-srne-modbus/PANEL.md#contor-import-energie-ac). Un index suspendat poate fi [reconstruit din cele două serii AC-in pe 7 zile, azi și un offset](ha-srne-modbus/PANEL.md#reconstrucție-din-istoric-și-offset), fără a modifica invertorul. Lângă offset poți seta randamentul încărcătorului AC→DC: corectează doar energia pentru încărcare, nu sarcina în bypass. Rămân cele șase serii zilnice; totalul seriei selectate însumează cele șapte zile încheiate, fără azi, numai când toate au fost citite. [Rezultatele verificate pe USB →](ha-srne-modbus/IPOWER-NT-SMX-II.md)
- **Setări CSV:** export și previzualizare în R, aplicare individuală în R/W. MQTT rămâne doar pentru citire cu opțiunile implicite.

[Meniuri disponibile, limite și proveniența valorilor →](ha-srne-modbus/PANEL.md)

## Ai deja 3.0.1 și senzori „Necunoscut”?

**Nu dezinstala.** Mai întâi ascultă `srne/state` în integrarea MQTT și verifică jurnalul add-on-ului. „SRNE Invertor Modbus” (Supervisor) este serviciul, nu dispozitivul cu telemetrie. Vezi [pașii de diagnostic, actualizare și revenire](ha-srne-modbus/DOCS.md).

## Instalare din magazinul HAOS

[![Adaugă repository în Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FSmart-LK%2Fsrne-invertor-ha)

Sau **Setări → Aplicații (Add-ons) → Magazin → ⋮ → Depozite**: `https://github.com/Smart-LK/srne-invertor-ha`. Instalează **SRNE Invertor Modbus**. Dacă e deja instalat din acest URL, folosește **Actualizare**, nu instala a doua copie. Nu copia fișiere în `/addons`.

În **Configurare** alege `serial_port` al **invertorului** din Hardware (preferabil `/dev/serial/by-id/...`, alternativ `by-path`), introdu propriile credențiale Mosquitto și păstrează `read_only: true` la prima probă. Pentru a interzice și deblocarea manuală, folosește `write_lock: true`. În jurnal, `FC03 OK` înseamnă răspuns de la invertor; două mesaje JSON noi pe `srne/state` confirmă și traseul până la broker.

- [Configurare și diagnostic pe Wyse](ha-srne-modbus/DOCS.md)
- [Harta registrelor și senzorii pentru Energy Dashboard](ha-srne-modbus/README.md)
- [Modificări pe versiuni](ha-srne-modbus/CHANGELOG.md)

Accesul **direct** la celule, calibrare și SOC pe JBD este un proiect separat. Nu este necesar pentru a citi invertorul și nu se instalează un al doilea add-on din acest depozit.

## Teste locale fără hardware

Într-un mediu Python 3.11+ cu `pip install -r tests/requirements.txt`, rulează `python -m unittest discover -s tests -v`. Testele nu accesează un port fizic și nu au nevoie de credențiale MQTT. Dacă există `mosquitto` 2.x în `PATH`, se testează și livrarea live a comenzilor cu/fără `retain` pe un broker temporar legat exclusiv la loopback.
