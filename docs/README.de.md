# A2 ECU Tool – Kurzüberblick (deutsch)

Lesen, sichern, ändern und flashen der Motorsteuergeräte des **Audi A2** über OBD (K-Line) oder im Bootmode –
mit Werkstatt-Fallnetz: unantastbare Originale, reproduzierbare Stände, immer geprüfte Prüfsummen, Trockenlauf
gegen ein simuliertes Steuergerät und ein protokollierter Rückweg.

Ausführlich (englisch): [README](../README.md) · [Anleitung](USER_GUIDE.md) · [Technik](TECHNICAL.md) ·
[Release Notes](RELEASE_NOTES.md). Oberfläche und Ausgabe gibt es auf Deutsch und Englisch (Auswahl oben rechts).

## Stand

| Steuergerät | Fahrzeug | Status | Diagnose & Service | OBD-Flash | EEPROM | Bootmode |
|---|---|---|---|---|---|---|
| **Bosch MED7.5.11** | A2 1.6 FSI (BAD) | **belegt** | KWP2000 + KWP1281 + **WFS3 Kanal 50** | Lesen & Flashen **belegt** (SGO, BIN, Chip-Erase `4628 ↔ 5130`) | OBD lesen + **K-Line schreiben ohne Öffnen** (C167 3-Sektor-Helfer, Virgin & 95040-Datei) + Bootmode | Flash + EEPROM, **belegt** |
| **Magneti Marelli 4MV** | A2 1.4 (AUA/BBY) | **belegt** | KWP2000 + KWP1281 + **WFS3 Kanal 50** | Lesen & Flashen **belegt** (`--direkt` am Tisch, SGO/BIN, Experte+ Sektor 0) | **OBD lesen (`2C/21`, PIN/WFS3) & K-Line schreiben ohne Öffnen** (8-KB-Helfer, Virgin & 95080-Dump), **belegt** | – (nicht nötig) |
| **Bosch EDC15P+** | A2 1.2/1.4 TDI (`ANY/AMF/BHC/ATL`) | `[EXPERIMENTELL]` | KWP1281 + WFS3 Kanal 50 vorbereitet | 512-KB-Strukturcheck (`29F400BT`) | 24C04 (512 B) Auswertung (PIN/FIN/WFS-ID) | C167-Fallnetz |
| **Bosch EDC15V/VM+** | VAG 1.9 TDI VP37 | `[EXPERIMENTELL]` | KWP1281 + WFS3 Kanal 50 vorbereitet | 512-KB-Strukturcheck (`29F400BT`) | 24C04 (512 B) Auswertung | C167-Fallnetz |
| **Bosch EDC16U1/U31/U34** | VAG TDI PD (`MPC555/562`) | `[EXPERIMENTELL]` | K-Line-Diagnose / WFS3-U1 vorbereitet | 1–2-MB-Strukturcheck | ST95320 (4 KB) Auswertung (FIN/WFS-ID) | BDM (kein C167) |
| **Bosch ME7.1.1** | VAG 3.2 VR6 (`022906032LP`, ST10F275) | `[EXPERIMENTELL]` | KWP1281 + WFS3/WFS4a-Info | SGO `0x11` & 64× Multipoint belegt | **95P08 (1 KB) / 95160 (2 KB)** WFS3/WFS4a (MAC+CS+PIN) Virgin + **ST10 K-Line-Helfer** (`P6.3`, 16-Bit-SPI, simuliert) | ST10/C167-Bootmode |

Zusätzlich offline eingebaut: **Audi A2 VDO Kombiinstrument (93C86, 2 KB)** im Reiter *VDO Tacho (93C86)* (Analyse inkl. WFS3-Mode-4/6-Status & 8-Wort-km-Stand strikt nur lesend, Benzin↔Diesel, 34 L↔42 L, 240/200/UK mph, Wassertemp 60–120 °C Plateau↔Linear, manuelle Kennlinien, **Live-Tacho-Simulator & VDO-Kurvenplotter**, sowie am echten Tacho belegter **SW7300-Staging-Generator** mit freiem 16-Bit-Endpunkt & Erhalt beider D04/D06-Werkspatches, individueller Endpunkt-Kalibrierung je Dump, freier Dauer & 65C02-Selbsttest).

> ⚠️ Das Werkzeug schreibt in Motorsteuergeräte. Erst an einem Teststeuergerät üben, immer ein vollständiges
> Backup (Flash **und** EEPROM) haben und den Rückweg kennen.

## Start

Einzeldatei aus dem [Release](../../../releases/latest) laden: `A2-ECU-Tool.exe` (Windows) oder
`A2-ECU-Tool-linux`. Ohne Argumente startet die Oberfläche, mit Argumenten die Kommandozeile.
Hardware: KKL-Kabel mit FTDI-Chip (Latency Timer **1 ms**), Zündung an, Motor aus, beim Flashen Ladegerät.

Aus dem Quelltext: `pip install pyserial`, dann `python3 a2gui.py` bzw. `python3 a2tool.py --help`
(Windows: `A2-ECU-Tool.bat`). Werkstatt-Ordner `./werkstatt` (oder `A2ECU_WERKSTATT`), Port `--port` oder
`A2ECU_PORT`.

* **4MV ohne Öffnen (`Boot4MV r06`):** Flash lesen (`--direkt`), Flash flashen (SGO & BIN), 95080-EEPROM über
  OBD lesen (`2C/21` inkl. PIN/WFS3) und 95080-EEPROM über K-Line schreiben (**Virgin** oder komplette
  1024-Byte-Datei über 8-KB-Sektor-Helfer mit Countdown-Timer und Notfall-Restore) funktionieren komplett ohne
  Öffnen des Gehäuses.
* **MED7.5.11 & ME7.1.1 (ST10) ohne Öffnen:** Sobald die WFS freigegeben ist (im Fahrzeug oder am Tisch mit
  Test-KI + Transponder über CAN-Antrieb), schreiben die neuen C167-/ST10-Helfer (`obd eeprom-schreiben`)
  das 95040 (MED7, 3 Sektoren, CS=`P4.7`) bzw. 95P08/95160 (ME7.1.1 ST10 `[EXPERIMENTELL]`, 2 externe Sektoren,
  CS=`P6.3`, 16-Bit-SPI) komplett über K-Line – mit eingebauter CPU+SPI-Selbstprüfung vor dem Schreiben.
* **Bootmode (MED7/EDC15/ME7, Gehäuse offen):** Steuergerät stromlos, Pin 24 des Flash über 1 kΩ auf Masse brücken,
  Strom einschalten und die Brücke halten, bis die erste Bootmode-Aktion verbunden ist. Danach kann die Brücke
  weg; mehrere Bootmode-Aktionen gehen nacheinander, bis das Steuergerät neu startet. Nichts muss ausgelötet werden.

## Typische Abläufe (Kommandozeile)

```
a2tool geraet anlegen bby_test --profil 4mv
a2tool diag ident bby_test --port /dev/ttyUSB0          # Ident, Flash-Status, 4MV-Sperrtimer
a2tool diag eeprom bby_test --port ...                  # 4MV & MED7: EEPROM lesen (PIN, WFS3, FIN)
a2tool diag fehler|loeschen bby_test --port ...
a2tool diag anpassen bby_test --kanal 50 --wert 01234 --port ...   # KWP1281 WFS3-Anpassung

a2tool obd lesen bby_test --direkt --port ...           # 4MV 512-KB-Backup am Tisch ohne Öffnen
a2tool obd eeprom-schreiben bby_test --virgin --port ...           # 4MV/MED7/ME7 Virgin über K-Line ohne Öffnen
a2tool obd eeprom-schreiben bby_test --datei ee.bin --port ...     # 4MV/MED7/ME7 EEPROM-Dump über K-Line schreiben
a2tool obd boot-schreiben bby_test --bin full512k.bin --port ...   # 4MV Experte+: Voll-BIN inkl. Bootloader (Sektor 0)
a2tool obd flashen bby_test --sgo 036906034CA_5949.sgo --port ...  # 4MV & MED7: SGO flashen
a2tool anlernen starten bby_test --fahrzeug-pin 01234 --modus virgin --port ...  # WFS3 Kanal 50 anlernen
a2tool tacho umbauen ki_orig.bin ki_tdi.bin --drehzahl tdi_5000 --tank 42l_neu_inv  # A2 VDO 93C86 Tacho-Umbau

a2tool stand neu bad_test versuch --basis o1 --patch 0x810B7C=0x34,0x36
a2tool stand korrigieren bad_test versuch               # neue Version mit korrekten Prüfsummen
a2tool stand sgo bad_test versuch_ks                    # 4MV & MED7: eingebaute Vorlage
a2tool obd flashen bad_test versuch_ks --trocken
a2tool obd flashen bad_test versuch_ks --port ...
a2tool obd zurueck bad_test --port ...                  # Original wieder einspielen

a2tool eeprom virgin eeprom.bin                         # Offline: Virgin-EEPROM für 4MV oder MED7 erzeugen
a2tool pruefsumme pruefen|korrigieren datei.bin         # Offline: alle 4MV- & MED7.5.11-Prüfsummen
a2tool sgo info|entpacken|bauen datei.sgo               # Offline: SGO <-> BIN für 4MV & MED7
```

Bestätigungswörter: `FLASHEN`, `EEPROM`, `EXPERTE`, `CHIPERASE`, `BOOTLOADER`, `LOESCHEN`.

## Grundsätze

1. Originale sind unantastbar (SHA-256, vor jeder Nutzung geprüft).
2. Jeder Stand ist reproduzierbar (Basis + Änderungsliste in `stand.json`).
3. Prüfsummen werden immer vollständig geprüft (4MV: alle 3 Summen; MED7.5.11: alle 71+2 Summen) und nie
   stillschweigend korrigiert – korrigiert wird nur auf Wunsch und immer in einen neuen Stand.
4. Kein Schreiben ohne Rückweg (importiertes Flash-Original).
5. Der Bootbereich wird über OBD nie geschrieben (Ausnahme: MED7 Experte+ Chip-Erase).
6. Erst Trockenlauf (`Sim4MV` / `SimBosch`), dann echt.
7. Jede Anfrage und Antwort landet in `werkstatt/<Gerät>/protokoll/`.

Dumps, EEPROMs und Protokolle enthalten Fahrgestellnummer, Wegfahrsperren-Daten und urheberrechtlich
geschützte Software – nie hochladen.

Lizenz: GPL-3.0-or-later.
