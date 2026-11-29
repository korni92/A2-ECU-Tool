# a2ecu – Flash- und Versuchsstand-Werkzeug für die A2-Motorsteuergeräte

Für Marelli **4MV** (A2 1.4 BBY) und Bosch **MED7.5.11** (A2 1.6 FSI BAD); ME7.1.1 nur als Referenz.
Baut auf `med7diag.py` (K-Line, KWP2000) und `med7toolbox.py` (Diagnose, Bootmode-Lesen) auf.
Diese beiden Dateien bleiben unverändert.

**Hardware-Stand: Die Abläufe sind an echten Dateien und gegen simulierte Steuergeräte geprüft,
an einem echten Steuergerät aber noch nicht.** Erste Versuche nur am Teststeuergerät und mit
geprüftem Rückweg.

## Installation

```
pip install pyserial
git clone https://github.com/EcuProg7/C167BootTool.git    # nur für Bootmode (MED7)
python3 a2tool.py selbsttest --dateien /pfad/zu/sgos      # optional mit echten SGOs
python3 -m unittest discover -s tests                     # Offline-Tests
```

Grafische Oberfläche (Tkinter, unter Debian/Ubuntu `sudo apt install python3-tk`):

```
python3 a2gui.py
```

Die Oberfläche prüft jede Eingabe, bevor etwas passiert: Name, Hex-Adressen, Byte-Werte,
Bereichsgrenzen, Bootbereich und Überschneidungen. Sie zeigt an, welche Programme fehlen
(Knopf „Umgebung“), sperrt Aktionen, für die etwas fehlt, und nennt den Grund. Flashen und Schreiben
muss man durch Eintippen von `FLASHEN` bzw. `SCHREIBEN` bestätigen. Ausgeführt wird alles über `a2tool.py`,
die Protokolle liegen also an derselben Stelle wie bei der Kommandozeile.

Ohne Oberfläche zeigt `python3 a2tool.py umgebung` dasselbe: was installiert ist und was fehlt.

Werkstatt-Ordner: `./werkstatt` (oder `A2ECU_WERKSTATT=/pfad`). Port: `--port` oder `A2ECU_PORT`.

## Grundsätze (Fallnetz)

1. **Originale sind unantastbar**: Import mit SHA-256, schreibgeschützt. Vor jeder Nutzung wird der Hash geprüft.
2. **Jeder Stand ist reproduzierbar**: Basis (Original oder Stand) plus Änderungsliste (Patches, Übernahmen
   aus anderen Images/SGOs) plus Prüfsummenkorrektur, alles in `stand.json`.
3. **Kein Schreiben ohne Rückweg**: Ohne importiertes Original wird nicht geflasht. `obd zurueck` spielt das
   Original wieder ein und baut dafür bei Bedarf den Stand `original` und seine SGO.
4. **Bootbereich ist gesperrt**: 4MV 0x0000–0x3FFF, MED7 0x800000–0x80FFFF. Weder Patches noch Lösch-/Schreibbefehle
   dürfen ihn berühren. Damit bleibt der Bootloader und damit OBD-Flashen immer erhalten.
5. **Trockenlauf zuerst**: `--trocken` spielt den kompletten Ablauf gegen ein simuliertes Steuergerät durch.
6. **Alles wird protokolliert**: jede Anfrage und Antwort als JSONL in `protokoll/`, Verlauf in `verlauf.jsonl`,
   und welcher Stand zuletzt erfolgreich im Steuergerät war. Bricht ein Versuch nach dem Löschbefehl ab, steht dort
   „UNSICHER“. Ein Abbruch davor (z.B. keine Verbindung, Login abgelehnt) lässt den Eintrag unverändert.

## Typische Abläufe

### 4MV (A2 BBY), OBD

```
a2tool geraet anlegen bby_test --profil 4mv --notiz "4MV vom Verwerter, EEPROM vom A2 geklont"
a2tool import bby_test 036906034CA_5949.sgo           # o1 = SGO, o2 = entpacktes Image
a2tool obd lesen bby_test --port /dev/ttyUSB0          # komplettes Flash inkl. Bootloader als Original
a2tool stand neu bby_test getr_dq --basis o2 --patch 0x57EB5=0x0B --notiz "Motor_2: Getriebe-Code DSG"
a2tool stand sgo bby_test getr_dq
a2tool obd flashen bby_test getr_dq --trocken
a2tool obd flashen bby_test getr_dq --port /dev/ttyUSB0 --pruefen
a2tool obd zurueck bby_test --port /dev/ttyUSB0       # Rückweg
```

Die 4MV-ROM-Prüfsumme (0x7FFE8/0x7FFEA) wird bei jedem Stand automatisch korrigiert.

### MED7 (A2 BAD), Bootmode

```
a2tool geraet anlegen bad_test --profil med7
a2tool boot lesen bad_test --port /dev/ttyUSB0          # oder vorhandenen Dump importieren
a2tool stand neu bad_test kopie --basis o1
a2tool boot schreiben bad_test kopie --port /dev/ttyUSB0   # mit Rückleseprobe
```

Geänderte MED7-Stände: interne Prüfsummen zuerst mit **ME7Sum** korrigieren, dann mit `--me7sum-ok` bestätigen
(oder bewusst `--ohne-pruefsumme`). Beim Schreiben im Bootmode bekommt ME7BootTool keine automatischen Eingaben.
Jede Rückfrage (unbekannte Chip-ID, Dateigröße) führt zum Abbruch, bevor gelöscht wird.

### Daten aus verwandten Steuergeräten

- `a2tool sgo info|entpacken DATEI` für jede 4MV- oder Bosch-SGO (Format 0x01/0x11).
- `stand neu ... --uebernahme andere.bin:0x57EB0-0x57EBF` kopiert einen Bereich aus einem anderen Image oder einer SGO.
- `stand diff GERAET A B` vergleicht Originale und Stände (o1, s2, …).

## Was belegt ist und was offen

| Thema | 4MV | MED7.5.11 |
|---|---|---|
| SGO-Format | 0x01, byte-genau | 0x11 (BCB + GEHEIM), byte-genau an ME7.1.1-SGO |
| Blockprüfsumme | 16-Bit-Bytesumme | untere 16 Bit CRC32 |
| Seed/Key | SA2 = Bootloader-Routine 0x1612 | SA2 = med7diag compute_key, Konstante im Bootbereich |
| Löschen/Prüfen | 31 C4 / 31 C5, Formate aus dem Bootloader | C4/C5 im Bootbereich gefunden, Parameter angenommen |
| Download | 34 Adr 01 Größe → 74 C8, Strom = SGO | Format 0x11 angenommen |
| Lesen über OBD | 35 im Bootloader, 58 Byte je Block | laut med7diag nur im Auto |
| Blockaufteilung | aus Original-SGO | **offen**: SGO wird mit `--experimentell` neu erzeugt |
| Interne Prüfsumme | eingebaut | ME7Sum (extern) |
| Bootmode | – | ME7BootTool, mit Rückleseprobe |

Offen und erst am Steuergerät zu klären:
- Springt die 4MV-Anwendung bei `10 85` sauber in den Bootloader? `a2tool` baut die Verbindung bei Bedarf einmal neu auf.
- Erwartet der Bootloader KWP-Header mit Adressen? Standard ist der kurze Header, sonst `--adressiert` (0x10/0xF1).
- MED7: Blockaufteilung, Parameter von C4/C5, Verhalten der Wegfahrsperre in der Programmier-Session.

## Dateien

- `a2tool.py`: Kommandozeile
- `a2gui.py`: grafische Oberfläche (ruft a2tool.py auf)
- `a2ecu/umgebung.py`: Prüfung der Umgebung (fehlende Programme, Ports, Rechte)
- `a2ecu/sgo.py`: SGO lesen, schreiben, neu erzeugen; Formate 0x00/0x01/0x11
- `a2ecu/sa2.py`: SA2-Interpreter (nur gegengeprüfte Befehle) mit Referenzen
- `a2ecu/flash.py`: VAG-KWP2000-Ablauf (Session, Login, Löschen, Download, Prüfung, Upload)
- `a2ecu/sim.py`: simulierte Bootloader für Trockenläufe
- `a2ecu/kline.py`: Anbindung an med7diag (adressierte Header, Wiederverbinden nur beim Sessionwechsel)
- `a2ecu/werkstatt.py`: Ablage, Originale, Stände, Verlauf, Rückweg
- `a2ecu/boot.py`: Bootmode über ME7BootTool
- `a2ecu/profiles.py`: Steuergeräte-Profile mit Belegstellen
- `a2ecu/checksums.py`: 4MV-ROM-Prüfsumme, ME7Sum-Aufruf

Lizenz: GPL-3.0-or-later (wie med7diag, NefMotoOpenSource, C167BootTool).
