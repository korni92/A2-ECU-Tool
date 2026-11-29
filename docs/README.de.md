# a2ecu – Flash- und Versuchsstand-Werkzeug für die A2-Motorsteuergeräte (technische Doku, deutsch)

Für Marelli **4MV** (A2 1.4 BBY) und Bosch **MED7.5.11** (A2 1.6 FSI BAD); ME7.1.1 nur als Referenz.
Baut auf `med7diag.py` (K-Line, KWP2000, MED7 OBD-Lesen), `med7toolbox.py` (Diagnose, Bootmode lesen/schreiben)
und `me7checksum.py` (ME7/MED7-Multipoint-Prüfsummen) auf.
Diese beiden Dateien bleiben unverändert.

**Hardware-Stand:** MED7.5.11 am Teststeuergerät belegt (OBD lesen, SGO und BIN über OBD flashen,
Bootmode Flash und EEPROM). 4MV: aus dem Bootloader abgeleitet, Tests am Gerät stehen aus.
Erste Versuche nur am Teststeuergerät und mit geprüftem Rückweg.

Englische Anleitung und Download der Einzeldatei: [README.md](../README.md), [USER_GUIDE.md](USER_GUIDE.md).

## Windows / Sprache (Deutsch, English)

**Windows:** Python 3.11 oder neuer von python.org installieren (bei der Installation „tcl/tk“ und „Add python.exe to
PATH“ anhaken), dann im Programmordner `py -m pip install pyserial`. Für den Bootmode zusätzlich
`git clone https://github.com/EcuProg7/C167BootTool.git` in den Programmordner. Start per Doppelklick auf
`A2-ECU-Tool.bat`. Der Port heißt dort `COM3` o. ä. Wichtig für die K-Line mit FTDI-Kabel: Geräte-Manager →
Anschlüsse → COMx → Eigenschaften → Anschlusseinstellungen → Erweitert → Wartezeit (Latency Timer) = **1 ms**
(Standard 16 ms); „Umgebung“ zeigt den aktuellen Wert. `obd lesen --via23` (med7diag direkt) gibt es unter Windows nicht.

**Sprache:** Auswahl oben rechts in der GUI (Deutsch/English), gemerkt in `~/.a2ecu.json`; gilt auch für die
Kommandozeile (oder `A2ECU_SPRACHE=en`). Übersetzt werden Oberfläche und Ausgabe über das Wörterbuch
`a2ecu/sprache_en.py`; fehlt ein Eintrag, erscheint der deutsche Text. Neue Texte nur dort ergänzen.

**Windows (English):** install Python 3.11+ from python.org (tick "tcl/tk" and "Add python.exe to PATH"), run
`py -m pip install pyserial` in the program folder, for boot mode also clone C167BootTool into it, then start
`A2-ECU-Tool.bat`. Ports are `COMx`. For the FTDI K-Line cable set the Latency Timer to 1 ms (Device Manager →
Ports → COMx → Properties → Port Settings → Advanced). Language: selector at the top right of the GUI.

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
   aus anderen Images/SGOs oder eine komplette Datei), alles in `stand.json`.
3. **Prüfsummen: immer prüfen, nie automatisch korrigieren.** Geprüft wird bei Import, Lesen, jedem neuen Stand
   und unmittelbar vor jedem Schreiben. Korrigiert wird nur auf ausdrücklichen Wunsch (`stand korrigieren`,
   `pruefsumme korrigieren`, `sgo bauen --pruefsumme-korrigieren`) und immer in einen **neuen** Stand bzw. eine
   neue Datei. Schreiben mit falscher Prüfsumme nur nach Eingabe von `TROTZDEM`.
4. **Kein Schreiben ohne Rückweg**: Ohne importiertes Original wird nicht geflasht. `obd zurueck` spielt das
   Original wieder ein und baut dafür bei Bedarf den Stand `original` und seine SGO.
5. **Bootbereich**: 4MV 0x0000–0x3FFF, MED7 0x800000–0x80FFFF. Über OBD wird er nie gelöscht oder geschrieben,
   beim 4MV gar nicht. Bei MED7/ME7 schreibt der Bootmode immer den kompletten Flash; ein *geänderter* Bootbereich
   ist nur mit `--bootbereich` (Stand) bzw. einer kompletten Datei möglich und braucht vor dem Schreiben die
   Eingabe `BOOTLOADER`.
6. **Trockenlauf zuerst**: `--trocken` spielt den kompletten Ablauf gegen ein simuliertes Steuergerät durch.
7. **Alles wird protokolliert**: jede Anfrage und Antwort als JSONL in `protokoll/`, Verlauf in `verlauf.jsonl`,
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

Nach dem Patch meldet `stand neu` die 4MV-ROM-Prüfsumme (0x7FFE8/0x7FFEA) als falsch. Korrigieren:
`a2tool stand korrigieren bby_test getr_dq` (fragt nach, legt `getr_dq_ks` an), dann damit weiterarbeiten.

### MED7 (A2 BAD), Bootmode

**Bootmode starten:** Steuergerät stromlos, Pin 24 des Flash über 1 kΩ auf Masse brücken, Strom einschalten
und die Brücke halten, bis der Bootmode läuft (erste Bootmode-Aktion verbunden). Danach kann die Brücke weg;
mehrere Bootmode-Aktionen (Flash lesen, EEPROM lesen/schreiben, Flash schreiben) gehen nacheinander, bis
das Steuergerät neu startet. Ein Bauteil muss dafür nicht entfernt werden.

```
a2tool geraet anlegen bad_test --profil med7
a2tool boot lesen bad_test --port /dev/ttyUSB0          # oder: a2tool obd lesen bad_test --port ... (med7diag)
a2tool stand neu bad_test versuch --basis o1 --patch 0x89xxxx=0x..
a2tool stand korrigieren bad_test versuch                # Multipoint-Prüfsummen, nach Rückfrage -> versuch_ks
a2tool boot schreiben bad_test versuch_ks --port /dev/ttyUSB0   # mit Rückleseprobe
a2tool boot schreiben bad_test --datei komplett.bin --port /dev/ttyUSB0   # beliebige 1-MB-BIN inkl. Bootbereich
```

MED7: Lesen über OBD (Bootloader-Login, RequestUpload) setzt EEPROM 0x1E8 Bit 7 und zählt 0x1E9 hoch; der
Flash-Inhalt bleibt gleich. Mit `a2tool obd lesen NAME --abschluss-erzwingen` (GUI: „Lesen: Bit 7 löschen“)
schließt a2tool danach ab: absichtlich falsche Prüfung über 2 Byte (Zähler auf 0), richtige Prüfung über
256 Byte des gerade gelesenen Abbilds, dann `33 C5` bis zum Abschluss. Bit 7 ist danach weg, 0x1EA zählt
dabei +1, obwohl nichts programmiert wurde. `--via23` liest weiter über med7diag (Hypothese, ohne Abschluss).
`--trocken` liest gegen die Simulation.
Schreiben über OBD ist gesperrt, nur Bootmode. Beim Schreiben im Bootmode bekommt ME7BootTool keine automatischen
Eingaben: jede Rückfrage (unbekannte Chip-ID, Dateigröße) führt zum Abbruch, bevor gelöscht wird.
**EEPROM im Bootmode** (95040 über SSC, Chip-Select Port4/Pin7 wie im med7toolbox):
```
a2tool boot eeprom-lesen bad_test --port /dev/ttyUSB0
a2tool boot eeprom-schreiben bad_test --flags 0x00 [--logins 6] [--programmierungen 4] --port /dev/ttyUSB0
a2tool boot eeprom-schreiben bad_test --datei sicherung.bin --port /dev/ttyUSB0
```
Vor dem Schreiben wird das EEPROM immer gelesen und als Original abgelegt (Sicherung), danach zurückgelesen
und byteweise verglichen. Der Flash-Status (0x1E8 Flags, 0x1E9 Logins, 0x1EA Programmierungen) steht doppelt
(Seite 30 und 31); beide Kopien und ihre Seiten-Prüfsummen werden gesetzt. Bestätigungswort `EEPROM`.
GUI: Bereich „Bootmode“, „EEPROM lesen“ / „EEPROM schreiben ...“.

Prüfsummen über `me7checksum.py` (nur Multipoint-Block); ME7Sum ist optional und wird, falls vorhanden, nur bei
`a2tool pruefsumme pruefen` als zweite Meinung gefragt.

### Experte: komplette BIN über OBD (MED7)

```
a2tool obd flashen bad_test --bin tune.bin --trocken
a2tool obd flashen bad_test --bin tune.bin --port /dev/ttyUSB0 [--pruefsumme korrigieren|ohne] [--ident original]
```
- Der Bootbereich wird über OBD nie geschrieben. Eine abweichende Bootloader-Version in der BIN bleibt außen vor.
- Ident-Bereich 0x818000–0x81818F (Seriennummer und Ident des Steuergeräts): Der Bootloader sichert ihn
  vor dem Löschen nach 0x80FC00 im Bootbereich und schreibt ihn danach zurück. a2tool liest ihn deshalb im
  selben Login aus dem Steuergerät (oder nimmt ihn mit `--ident original` aus dem Original-Dump) und setzt
  ihn in die BIN ein. Den Ident ändern geht nur im Bootmode (komplette BIN).
- Prüfsummen: zuerst **vor dem Login** (jeder Login zählt EEPROM 0x1E9 hoch und setzt 0x1E8 Bit 7) mit
  den ROMSYS-Sollwerten aus dem Bootbereich des Original-Dumps, ohne Original aus der BIN. Ist sie falsch
  und `--pruefsumme abbrechen` gewählt, bleibt das Steuergerät samt EEPROM unberührt. Nach dem Login wird
  noch einmal mit den Sollwerten **des Steuergeräts** geprüft (Kopf bei 0x808000, im selben Login gelesen). Standard: abbrechen vor dem Löschen; `--pruefsumme korrigieren`
  gleicht die ROMSYS-Seitensumme über ein freies Wort an einer 8-KB-Seitengrenze aus (nie im Bootbereich)
  und korrigiert danach Multipoint; `--pruefsumme ohne` flasht unverändert.
- Jede BIN wird als Stand abgelegt (Image mit eingesetztem Ident, SGO, Korrekturen), bevor gelöscht wird.

**Schreiben** (wie „Just changes“ / „Force full write“ bei MPPS): `--schreiben aenderungen` (Standard)
vergleicht jeden 64-KB-Sektor vorher per 31 C5 mit der BIN und schreibt nur abweichende – eine
Kennfeldänderung dauert so 1–2 Minuten. `--schreiben alles` löscht und schreibt alles. Damit der Bootloader
nicht mitten im Ablauf „abschließt“ (dritte erfolgreiche Prüfung in Folge, zählt EEPROM 0x1EA hoch), setzt
a2tool seinen Zähler bei Bedarf mit einer absichtlich falschen Prüfung über 2 Byte zurück. Abgeschlossen
wird genau einmal am Ende; ist nichts geschrieben worden, gar nicht – Bit 7 vom Login bleibt dann stehen.
`--abschluss-erzwingen` (GUI: „auch abschließen, wenn nichts geschrieben wurde“) schließt auch dann ab
(Bit 7 weg, 0x1EA +1).

**Experte+: Ident überschreiben** (`--chiperase`): Chip-Erase (31 C4 00E001–00E002) löscht den GANZEN Flash
inklusive Bootloader und Ident-Sicherung; danach wird die BIN komplett geschrieben, mit ihrem Ident (die
Sicherung bei 0x80FC00 wird dabei an den Ident angeglichen). Bricht die Verbindung danach ab, ist das
Steuergerät nur noch im Bootmode zu retten. Bestätigungswort `CHIPERASE`.

### Diagnose

```
a2tool diag ident bad_test --port /dev/ttyUSB0      # Ident inkl. Flash-Status (0x1E8 Flags, Logins, Programmierungen)
a2tool diag fehler bad_test --port /dev/ttyUSB0
a2tool diag loeschen bad_test --port /dev/ttyUSB0   # zeigt vorher und nachher
a2tool diag eeprom bad_test --port /dev/ttyUSB0     # MED7: EEPROM 95040 über den Spiegel 0x600000
```
EEPROM lesen (MED7/ME7): Development-Session, kein Login, kein Zählerschritt. Seiten, die das Steuergerät
verweigert, ergänzt a2tool aus dem EEPROM-Schatten im RAM (nur mit gültiger Seiten-Prüfsumme, sonst 0xFF;
`--ohne-schatten` schaltet das ab). Das Abbild wird als EEPROM-Original importiert; vollständig und
verbindlich ist nur das EEPROM aus dem Bootmode.
Normale Diagnose-Sitzung: kein Login, kein Zählerschritt im EEPROM. In der GUI: Bereich „Diagnose“.

### Fortschritt

Lesen und Schreiben zeigen einen Ablaufplan wie ein Werkstatt-Tester (z. B. „Schritt 7/10: Block 2/2:
Übertragen 896 KB“), dazu Gesamtfortschritt und Restzeit. Die GUI zeigt die Schritte als Liste
(✓ erledigt, ▶ läuft, ✗ abgebrochen) und einen Fortschrittsbalken.

### Daten aus verwandten Steuergeräten

- `a2tool sgo info|entpacken DATEI` für jede 4MV- oder Bosch-SGO (Format 0x01/0x11).
- `stand neu ... --uebernahme andere.bin:0x57EB0-0x57EBF` kopiert einen Bereich aus einem anderen Image oder einer SGO.
- `stand diff GERAET A B` vergleicht Originale und Stände (o1, s2, …).

## Was belegt ist und was offen

| Thema | 4MV | MED7.5.11 |
|---|---|---|
| SGO-Format | 0x01, byte-genau | 0x11 (BCB + GEHEIM), byte-genau an ME7.1.1-SGO |
| Blockprüfsumme | 16-Bit-Bytesumme | untere 16 Bit CRC32 |
| Seed/Key | SA2 = Bootloader-Routine 0x1612 | SA2 = med7diag compute_key, Konstante im Bootbereich (erprobt beim Lesen) |
| Löschen/Prüfen | 31 C4 / 31 C5, Formate aus dem Bootloader | aus dem Bootloader-Code: C4 = 14 Byte mit 6 Byte Kennung, Sektorgrenzen, 33 C4 → 7F 23 solange es läuft; C5 = CRC32 (untere 16 Bit) |
| Download | 34 Adr 01 Größe → 74 C8, Strom = SGO | aus dem Code: 34 Adr 11 Größe → 74 FB, Strom = SGO (Text, 01, BCB XOR GEHEIM) |
| Lesen über OBD | 35 im Bootloader, 58 Byte je Block | med7diag RequestUpload, funktioniert (setzt Flag) |
| Schreiben über OBD | SGO | **belegt** am Teststeuergerät (29.11.2026): 2 Blöcke, ~25 min, Rückleseprobe identisch |
| Blockaufteilung | aus Original-SGO | aus den Löschregeln: 0x810000–0x81FFFF und 0x820000–0x8FFFFF (keine Original-SGO) |
| Interne Prüfsumme | ROM-Wortsumme, eingebaut | Multipoint (me7checksum.py) und ROMSYS Kopf/Seiten (eingebaut, am Dump bestätigt) |
| Bootmode | – | ME7BootTool lesen/schreiben (kompletter Flash), mit Rückleseprobe |

Offen und erst am Steuergerät zu klären:
- Springt die 4MV-Anwendung bei `10 85` sauber in den Bootloader? `a2tool` baut die Verbindung bei Bedarf einmal neu auf.
- Erwartet der Bootloader KWP-Header mit Adressen? Standard ist der kurze Header, sonst `--adressiert` (0x10/0xF1).
- MED7: Schnelleres Flashen mit `--blockgroesse 250` (Bootloader meldet 74 FB) ist noch nicht am Gerät erprobt.

### MED7: SGO aus einem Dump bauen und über OBD flashen

```
a2tool import bad_test flash_obd_full.bin             # o1
a2tool import bad_test 022906032LP_2569.sgo           # Bosch-SGO nur als Vorlage (Kopf, SA2)
a2tool stand neu bad_test obd_original --basis o1
a2tool stand sgo bad_test obd_original
a2tool obd flashen bad_test obd_original --trocken
a2tool obd flashen bad_test obd_original --port /dev/ttyUSB0
a2tool obd lesen bad_test --port /dev/ttyUSB0          # danach zuruecklesen und vergleichen
```

Eine fertige SGO-Datei geht auch direkt: `a2tool obd flashen bad_test --sgo datei.sgo --port ...`
(GUI: „SGO-Datei …“). Sie wird unverändert abgelegt, als Stand über das Flash-Original gelegt und vor dem
Schreiben wie jeder Stand geprüft (Rückweg, Blockprüfsummen, interne Prüfsumme).

Modus (`--modus`, GUI-Auswahl neben „danach zurücklesen“): **sicher** = 128 Byte je TransferData (~25 min),
**schnell** = 250 Byte (der Bootloader meldet 74 FB, am Gerät erprobt). Die Pausen halten sich in beiden
Modi an die Norm (P3min 55 ms). Die Baudrate bleibt 10400: der MED7-Bootloader kennt nur 10,4 kBaud.

Die Rückleseprobe (`--pruefen`, GUI-Haken „danach zurücklesen“) ist optional und standardmäßig aus:
jeder Login im MED7-Bootloader – Lesen wie Flashen – zählt EEPROM 0x1E9 hoch und setzt 0x1E8 Bit 7.
Sinnvoll ist sie vor allem, wenn eine SGO aus einem anderen Softwarestand gebaut wurde.

Abschluss wie ein offizieller Tester: Der MED7-Bootloader schließt eine Programmierung bei der dritten
erfolgreichen Ergebnisabfrage `33 C5` einer Sitzung ab (ROMSYS-Prüfung, dann EEPROM 0x1E8 = 00 und
Zähler 0x1EA + 1). a2tool sendet nach dem letzten Block die fehlende Abfrage automatisch
(abschaltbar mit `--ohne-abschluss`). Ein späterer Login – auch zum Lesen – setzt 0x1E8 Bit 7 wieder.

Der Bootloader schreibt beim Löschen eine 6-Byte-Kennung (a2tool: `A2ECU\x01`) ins EEPROM und führt
Flash-Flag/Zähler. Vorher EEPROM sichern, wenn es unberührt bleiben soll.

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
- `a2ecu/checksums.py`: Prüfen/Korrigieren (4MV-ROM, ME7-Multipoint über me7checksum.py), ME7Sum optional
- `me7checksum.py`, `me7boot_linux.py`, `med7diag.py`, `med7toolbox.py`: Basisskripte

Lizenz: GPL-3.0-or-later (wie med7diag, NefMotoOpenSource, C167BootTool).
