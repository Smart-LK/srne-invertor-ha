# SRNE Invertor Modbus pentru Home Assistant OS

Add-on pentru **invertor**, prin cablu: citește un Easun SMX/ISI Max II 3,6 kW / 24 V (SRNE **HF2450S80H**, APP **V6.64**) și oferă un panou LCD în Home Assistant, plus senzori și comenzi prin MQTT Discovery. Portul USB-B vorbește **SRNE Modbus RTU, 9600 8N1, slave 1**. Nu este Voltronic PI30/QPIGS.

```
HAOS pe Dell Wyse (master) ── USB-A ↔ USB-B ── invertor (slave Modbus)
                                                 │
                                      RS485, protocol BMS SRNE
                                                 │
                                          JBD UP16S015-K
```

> ⚠️ **Portul RS485 WiFi / SmartESS al invertorului rămâne GOL.** Nu pune un al doilea master pe magistrala de monitorizare. Lasă legătura funcțională invertor ↔ JBD pe **SRNE**; Pylontech nu funcționează în configurația testată. Add-on-ul nu schimbă protocolul BMS.

## Panou invertor · 3.4.1

**Deschide interfața web** pe pagina add-on-ului. Meniurile sunt grupate în **AC**, **Panouri**, **Baterie** și **Protecții**; ai separat **Erori**, **Energie** și **Setări CSV**. Nu trebuie să creezi un dashboard. De exemplu, `Prioritate alimentare consumatori_01` arată **Prioritate rețea (UTI)** dacă aceasta este valoarea citită. `Numai panouri (OSO)` este o alegere pentru **încărcarea bateriei** la `_06`, nu pentru `_01`.

- **Erori active:** apar deasupra măsurătorilor, cu text în română și cod LCD (de exemplu **LCD 21: Ventilator blocat sau defect**). Butonul din **Erori** șterge numai istoricul; confirmarea se bazează pe numărul de înregistrări recitite, nu pe ACK.
- **Baterie:** vezi bucla, interfața și protocolul selectat, de exemplu **Buclă închisă (RS485 · SRNE/WOW)**. În buclă închisă, SOC și tensiunea bateriei vin de la BMS prin invertor. Cu BMS dezactivat, SOC este estimat de invertor. Conversia Ah → kWh rămâne o estimare separată.
- **Import de la vecin:** contor virtual persistent pentru **AC-in** (consumatori din rețea + încărcare baterie din rețea), utilizabil în HA Energy. Se adună **diferențe**, nu indexurile citite: kWh pentru consumatori, iar pentru noii Ah de încărcare se folosește media tensiunii bateriei. Contorul fizic rămâne referința.
- **Este disponibilă rezerva?** În antet vezi tensiunea și frecvența de la intrarea AC chiar și când casa merge pe panouri/baterie. În HA ai o alarmă și durata lipsei observate. Date USB lipsă ≠ pană la vecin.
- **Editare și CSV:** panoul pornește în **R**. Apasă **Activează R/W…** în dreapta sus pentru 5 minute, fără schimbare de configurație sau restart. Exportul și previzualizarea importului merg și în R; aplicarea cere confirmarea individuală și recitirea parametrului. MQTT rămâne doar pentru citire dacă nu autorizezi separat automatizările.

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

Într-un mediu Python 3.11+ cu `pip install -r ha-srne-modbus/requirements.txt`, rulează `python -m unittest discover -s tests -v`. Testele nu accesează un port fizic și nu au nevoie de credențiale MQTT.
