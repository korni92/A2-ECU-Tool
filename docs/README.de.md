# A2 ECU Tool – Kurzüberblick (deutsch)

Lesen, sichern, ändern und flashen der Motorsteuergeräte des **Audi A2** über OBD (K-Line) oder im Bootmode –
mit Werkstatt-Fallnetz: unantastbare Originale, reproduzierbare Stände, immer geprüfte Prüfsummen, Trockenlauf
gegen ein simuliertes Steuergerät und ein protokollierter Rückweg.

Ausführlich (englisch): [README](../README.md) · [Anleitung](USER_GUIDE.md) · [Technik](TECHNICAL.md) ·
[Release Notes](RELEASE_NOTES.md). Oberfläche und Ausgabe gibt es auf Deutsch und Englisch (Auswahl oben rechts).

## Stand

| Steuergerät | Fahrzeug | Diagnose | Lesen über OBD | Flashen über OBD | Bootmode |
|---|---|---|---|---|---|
| **Bosch MED7.5.11** | A2 1.6 FSI (BAD) | belegt | belegt | belegt am Teststeuergerät (SGO und komplette BIN) | Flash + EEPROM lesen/schreiben, belegt |
| **Magneti Marelli 4MV** | A2 1.4 (BBY) | **belegt im Auto** | umgesetzt, ungetestet | aus dem Bootloader umgesetzt, ungetestet | – |
| Bosch ME7.1.1 | nur Referenz (SGO-Format) | – | – | – | – |

> ⚠️ Das Werkzeug schreibt in Motorsteuergeräte. Erst an einem Teststeuergerät üben, immer ein vollständiges
> Backup (Flash **und** EEPROM) haben und den Rückweg kennen.

## Start

Einzeldatei aus dem [Release](../../../releases/latest) laden: `A2-ECU-Tool.exe` (Windows) oder
`A2-ECU-Tool-linux`. Ohne Argumente startet die Oberfläche, mit Argumenten die Kommandozeile.
Hardware: KKL-Kabel mit FTDI-Chip (Latency Timer **1 ms**), Zündung an, Motor aus, beim Flashen Ladegerät.

Aus dem Quelltext: `pip install pyserial`, dann `python3 a2gui.py` bzw. `python3 a2tool.py --help`
(Windows: `A2-ECU-Tool.bat`). Werkstatt-Ordner `./werkstatt` (oder `A2ECU_WERKSTATT`), Port `--port` oder
`A2ECU_PORT`.

**Bootmode (nur MED7, Gehäuse offen):** Steuergerät stromlos, Pin 24 des Flash über 1 kΩ auf Masse brücken,
Strom einschalten und die Brücke halten, bis die erste Bootmode-Aktion verbunden ist. Danach kann die Brücke
weg; mehrere Bootmode-Aktionen gehen nacheinander, bis das Steuergerät neu startet. Nichts muss ausgelötet werden.

## MED7 und 4MV in einem Satz

Beide melden sich auf Adresse 0x01 zuerst mit KWP1281 und erst beim nächsten Init mit KWP2000. Die **MED7**
arbeitet dabei immer mit 10400 Baud und ohne Adressen im Kopf. Die **4MV** sendet KWP1281 mit ~9800 Baud,
wechselt nur, wenn der neue Init 1–4 s nach der KWP1281-Sitzung kommt, verlangt einen Kopf mit Adressen
(Ziel `0x10`) und nimmt beim Fehlerspeicher nur die ISO-Formen (`18 02 FF 00`, `14 FF 00`). Das Tool erkennt das
an den Keybytes (`EF 8F` bzw. `6B 8F`) und stellt sich selbst ein. Details: [TECHNICAL.md](TECHNICAL.md).

## Typische Abläufe (Kommandozeile)

```
a2tool geraet anlegen bad_test --profil med7
a2tool diag ident bad_test --port /dev/ttyUSB0          # Ident, bei MED7 mit Flash-Status
a2tool diag fehler|loeschen bad_test --port ...
a2tool diag baudsuche bby_test --port ...               # 4MV: Baudraten im Auto messen und merken

a2tool boot lesen bad_test --port ...                   # MED7 Backup: Flash im Bootmode ...
a2tool boot eeprom-lesen bad_test --port ...            # ... und EEPROM (gleiche Bootmode-Sitzung)
a2tool obd lesen bad_test --port ... [--abschluss-erzwingen]   # oder Flash über OBD (Bit 7 danach löschen)
a2tool import bby_test flash.bin --art flash            # 4MV: Klammer-Dumps importieren
a2tool import bby_test eeprom.bin --art eeprom

a2tool stand neu bad_test versuch --basis o1 --patch 0x810B7C=0x34,0x36
a2tool stand korrigieren bad_test versuch               # neue Version versuch_ks mit korrekten Prüfsummen
a2tool stand sgo bad_test versuch_ks                    # MED7: eingebaute Vorlage, keine fremde SGO nötig
a2tool obd flashen bad_test versuch_ks --trocken
a2tool obd flashen bad_test versuch_ks --port ... [--modus schnell]
a2tool obd zurueck bad_test --port ...                  # Original wieder einspielen

a2tool obd flashen bad_test --bin tune.bin --port ... [--schreiben aenderungen|alles]   # Experte, MED7
a2tool boot eeprom-schreiben bad_test --flags 0x00 --logins 0 --programmierungen 0 --port ...
```

Bestätigungswörter: `FLASHEN`, `EEPROM`, `EXPERTE`, `CHIPERASE`, `BOOTLOADER`, `LOESCHEN`.

## Grundsätze

1. Originale sind unantastbar (SHA-256, vor jeder Nutzung geprüft).
2. Jeder Stand ist reproduzierbar (Basis + Änderungsliste in `stand.json`).
3. Prüfsummen werden immer geprüft und nie stillschweigend korrigiert – korrigiert wird nur auf Wunsch und
   immer in einen neuen Stand. Beim Experten-BIN-Weg schon **vor** dem Login.
4. Kein Schreiben ohne Rückweg (importiertes Flash-Original).
5. Der Bootbereich wird über OBD nie geschrieben (Ausnahme: Experte+ Chip-Erase).
6. Erst Trockenlauf, dann echt.
7. Jede Anfrage und Antwort landet in `werkstatt/<Gerät>/protokoll/`.

Dumps, EEPROMs und Protokolle enthalten Fahrgestellnummer, Wegfahrsperren-Daten und urheberrechtlich
geschützte Software – nie hochladen.

Lizenz: GPL-3.0-or-later.
