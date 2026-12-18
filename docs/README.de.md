# A2 ECU Tool – Kurzüberblick (deutsch)

Lesen, sichern, ändern und flashen der Motorsteuergeräte des **Audi A2** über OBD (K-Line) oder im Bootmode –
mit Werkstatt-Fallnetz: unantastbare Originale, reproduzierbare Stände, immer geprüfte Prüfsummen, Trockenlauf
gegen ein simuliertes Steuergerät und ein protokollierter Rückweg.

Ausführlich (englisch): [README](../README.md) · [Anleitung](USER_GUIDE.md) · [Technik](TECHNICAL.md) ·
[Release Notes](RELEASE_NOTES.md). Oberfläche und Ausgabe gibt es auf Deutsch und Englisch (Auswahl oben rechts).

## Stand

| Steuergerät | Fahrzeug | Diagnose & Service | Lesen über OBD | Flashen über OBD | EEPROM | Bootmode |
|---|---|---|---|---|---|---|
| **Bosch MED7.5.11** | A2 1.6 FSI (BAD) | **belegt** (KWP2000 + KWP1281) | **belegt** | **belegt am Teststeuergerät** (SGO & komplette BIN) | OBD lesen + Bootmode lesen/schreiben, **Virgin** | Flash + EEPROM lesen/schreiben, **belegt** |
| **Magneti Marelli 4MV** | A2 1.4 (BBY) | **belegt** (Auto & Tisch, KWP2000 + KWP1281) | **belegt** (512 KB, `--direkt` am Tisch) | **belegt am Steuergerät** (496 KB SGO/BIN, z. B. `GM 5159` → `CA 5949`) | **OBD lesen (`2C/21`, PIN/WFS3) & Schreiben per K-Line ohne Öffnen** (8-KB-Helfer, Virgin & 95080-Dump), **belegt** | – (nicht nötig) |
| Bosch ME7.1.1 | nur Referenz (SGO-Format) | – | – | – | – | – |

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
* **Bootmode (nur MED7, Gehäuse offen):** Steuergerät stromlos, Pin 24 des Flash über 1 kΩ auf Masse brücken,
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
a2tool obd eeprom-schreiben bby_test --virgin --port ...           # 4MV Virgin über K-Line ohne Öffnen
a2tool obd eeprom-schreiben bby_test --datei ee.bin --port ...     # 4MV 95080-Dump über K-Line schreiben
a2tool obd boot-schreiben bby_test --bin full512k.bin --port ...   # 4MV Experte+: Voll-BIN inkl. Bootloader (Sektor 0)
a2tool obd flashen bby_test --sgo 036906034CA_5949.sgo --port ...  # 4MV & MED7: SGO flashen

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
