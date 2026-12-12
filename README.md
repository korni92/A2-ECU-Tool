# A2 ECU Tool

Read, back up, modify and flash the engine control units of the **Audi A2** – over the OBD port (K-Line)
or in boot mode – with a workshop-style safety net: untouchable originals, reproducible versions,
checksums that are always checked, dry runs against a simulated ECU, and a logged way back.

| ECU | Car | Diagnostics | OBD read | OBD flash | Boot mode |
|---|---|---|---|---|---|
| **Bosch MED7.5.11** | A2 1.6 FSI (BAD) | **proven** | **proven** | **proven on a test ECU** (SGO and complete BIN) | flash + EEPROM read/write, **proven** |
| **Magneti Marelli 4MV** | A2 1.4 (BBY) | **proven in a car** | implemented, untested | implemented from the disassembled bootloader, untested | – |
| Bosch ME7.1.1 | reference only (SGO format) | – | – | – | – |

The user interface and all output are available in **English and German** (selector at the top right).

> ⚠️ **This writes to engine control units.** A wrong or interrupted write can leave the car undrivable.
> Start on a spare/bench ECU, keep a complete backup (flash **and** EEPROM), and know how to recover it
> in boot mode before you flash anything in a car. No warranty – see [LICENSE](LICENSE).

---

## Download and start

Download the file for your system from the [latest release](../../releases/latest). It is a single file –
no Python, no installation. Everything (including the boot mode tool) is built in.

**Windows** – `A2-ECU-Tool.exe`
1. Put it in its own folder (e.g. `C:\A2-ECU-Tool\`). Your data is stored next to it in `werkstatt\`.
2. Double-click. Windows SmartScreen may warn about an unknown publisher: *More info → Run anyway*.
3. Set the FTDI latency timer of your K-Line cable to **1 ms** (once): Device Manager → Ports (COM & LPT) →
   *USB Serial Port (COMx)* → Properties → Port Settings → Advanced → Latency Timer = 1.
   The default of 16 ms makes the 5-baud init unreliable. *Environment* in the tool shows the current value.

**Linux** – `A2-ECU-Tool-linux`
```
chmod +x A2-ECU-Tool-linux
sudo usermod -aG dialout $USER      # serial port access, then log out and in again
./A2-ECU-Tool-linux
```
The FTDI latency timer is set automatically if allowed; otherwise *Environment* shows the command.

Without arguments the file opens the graphical interface. With arguments it is the command line tool
(see [Command line](#command-line)). Check the downloaded file against `SHA256SUMS.txt` from the release.

## Hardware

- **K-Line:** a KKL / "VAG-COM" USB cable with an FTDI chip (FT232R). Dongles like OBDeleven/OBD11 do not work –
  the tool needs raw access to the K-Line.
- **Power:** ignition on, engine off, battery charger connected while flashing (MED7 full flash ≈ 17–25 min).
- **4MV EEPROM:** only with a clip/programmer for now (95080); import the file as EEPROM original.
- **Boot mode (MED7 only, ECU opened):** ECU without power, bridge **pin 24 of the flash chip to ground via
  1 kΩ**, switch power on and keep the bridge until the first boot mode action has connected. The bridge can
  then be removed; several boot mode actions (read flash, read/write EEPROM, write flash) work one after another
  until the ECU restarts. Nothing has to be desoldered.
  Photo of the bridge: [TECHNICAL.md → MED7: boot mode](docs/TECHNICAL.md#8-med7-boot-mode).

## The interface at a glance

Top: ECU, serial port, *Connection* options (KWP header, byte log, K-Line baud rate), language, *Environment*
(what is installed, what is missing). The K-Line baud rate is found automatically where the profile allows it
(4MV: KWP1281 at ~9800 baud, then KWP2000 at 10400; *Diagnostics → Scan baud rate* if that fails) and remembered
per ECU.
Below: the selected ECU, whether a **way back** exists (an original flash), and what was flashed last.

| Tab | What it is for |
|---|---|
| **Diagnostics** | Identification (part number, software version, flash status), read/clear fault memory, read EEPROM via OBD (MED7), find the K-Line baud rate. Normal session: no login, no counters touched. |
| **Read / Back up** | Read the flash via OBD or boot mode, read the EEPROM in boot mode, import files (BIN, SGO, EEPROM). Imported files become read-only *originals*; export (BIN/SGO) or remove them with confirmation. A complete backup = flash **and** EEPROM. |
| **Versions & Flashing (OBD)** | Create versions (patches, ranges from other files, complete file), fix checksums into a new version, build the SGO, dry run, flash via OBD, restore the original. |
| **Expert** | Complete BIN via OBD (changes only / everything, checksum abort / fix / none), software version change via chip erase (the ECU keeps its ident), write flash and EEPROM in boot mode. |

Every action shows a step list with ✓/▶/✗, an overall progress bar and the full log. Every write must be
confirmed by typing a word (`FLASHEN`, `EEPROM`, `EXPERTE`, …) – the words are the same in both languages.

**Step-by-step instructions for all common jobs: [docs/USER_GUIDE.md](docs/USER_GUIDE.md).**
**How it works inside (protocols, bootloaders, MED7 vs 4MV): [docs/TECHNICAL.md](docs/TECHNICAL.md).**

## Safety concepts

1. **Originals are untouchable.** Imported with SHA-256 and checked before every use.
2. **Versions are reproducible.** Base (original or version) plus a list of changes, stored in `stand.json`.
3. **Checksums are always checked, never silently fixed.** On import, read, every new version and right before
   every write. Fixing only on request and always into a *new* version/file. In the expert BIN path you choose:
   abort (default, before the ECU is even logged in), fix, or flash without fixing.
4. **No write without a way back.** Flashing is blocked until an original flash of this ECU is imported.
5. **The boot area is protected.** OBD never erases or writes it (exception: expert chip erase). Boot mode writes
   the complete flash; a changed boot area needs the extra confirmation `BOOTLOADER`.
6. **Dry run first.** `Dry run` plays the complete procedure against a simulated ECU.
7. **Everything is logged.** Every request and response as JSONL in `werkstatt/<ECU>/protokoll/`. If an attempt
   breaks off after the erase command, the ECU state is marked "UNSICHER" (uncertain).

### MED7 flash status (EEPROM 0x1E8–0x1EA)

*Identification* shows the bootloader's bookkeeping: **flags** (0x1E8), **bootloader logins** (0x1E9) and
**completed programmings** (0x1EA). Bit 7 of the flags is set by every bootloader login (reading included) and
cleared when a programming is finalized – like an official tester, the tool sends the finalizing check at the end.
Reading via OBD can optionally finalize as well (*then finalize: clear bit 7*), and the counters can be set in
boot mode (*Expert → Write EEPROM*).

## Command line

The same file (or `python a2tool.py` from source) is the command line tool. Command names are German:

| Command | Meaning |
|---|---|
| `geraet anlegen NAME --profil med7\|4mv` | create an ECU (workshop folder) |
| `import NAME FILE` | import a dump/SGO/EEPROM as read-only original |
| `diag ident\|fehler\|loeschen\|eeprom NAME --port P` | identification / read faults / clear faults / read EEPROM (MED7) |
| `diag baudsuche NAME --port P [--bereich 8600:11400:200]` | find the K-Line baud rates (KWP1281 and KWP2000) |
| `obd lesen NAME --port P [--abschluss-erzwingen]` | read the flash via OBD |
| `stand neu NAME VERSION --basis o1 --patch 0x810B7C=0x34,0x36` | new version with patches |
| `stand korrigieren NAME VERSION` | fix checksums into a new version |
| `stand sgo NAME VERSION` | build the SGO for OBD flashing |
| `obd flashen NAME VERSION --port P [--trocken] [--modus schnell]` | flash a version via OBD (`--trocken` = dry run) |
| `obd flashen NAME --sgo FILE.sgo --port P` | flash a finished SGO file |
| `obd flashen NAME --bin FILE.bin --port P [--schreiben aenderungen\|alles] [--pruefsumme abbrechen\|korrigieren\|ohne]` | expert: complete BIN via OBD |
| `obd zurueck NAME --port P` | restore the original |
| `boot lesen\|schreiben NAME ...` | boot mode: read / write complete flash |
| `boot eeprom-lesen\|eeprom-schreiben NAME ...` | boot mode: read / write EEPROM (`--flags 0x00 --logins N --programmierungen N` or `--datei`) |
| `export NAME oN\|sN FILE [--als bin\|sgo\|original]` | save an original or version as BIN / SGO |
| `entfernen NAME oN\|sN` | remove an original or version (with confirmation) |
| `stand liste\|zeige\|diff NAME ...` | list / show / compare originals and versions |
| `sgo info\|entpacken FILE` | show / unpack any 4MV or Bosch SGO |
| `pruefsumme pruefen\|korrigieren FILE` | check / fix checksums of any file |
| `eeprom zeige\|fgn FILE [VIN]` | MED7 EEPROM file: show status/VIN, write a copy with a new VIN (offline) |
| `umgebung` | show what is installed and missing |

`--help` after any command lists all options. Port: `--port COM3` / `--port /dev/ttyUSB0` or `A2ECU_PORT`.
Workshop folder: next to the program, or `A2ECU_WERKSTATT`. Language: GUI setting (stored in `~/.a2ecu.json`)
or `A2ECU_SPRACHE=en`.

## Your data

The `werkstatt` folder contains your dumps, EEPROMs and logs. They include the **VIN, immobilizer data and
copyrighted firmware** – never upload them (the repository's `.gitignore` excludes them). Be careful when you
share logs: they contain the data that was transferred.

## Running from source / building

```
pip install pyserial                 # Python 3.11+ recommended; Linux GUI: sudo apt install python3-tk
python3 a2gui.py                     # GUI      (Windows: A2-ECU-Tool.bat)
python3 a2tool.py --help             # command line
python3 -m unittest discover -s tests
pip install pyinstaller && python3 tools/build_release.py   # single file into dist/
```

The boot mode tool is included in `third_party/C167BootTool/` (unmodified, GPL-3.0); a folder `C167BootTool/`
next to the program takes precedence if you want another version.
Releases are built by GitHub Actions (`.github/workflows/release.yml`) on Windows and Linux when a tag `v*`
is pushed. Translations live in `a2ecu/sprache_en.py`; a missing entry simply shows the German text.
Technical background (K-Line handshake, MED7 vs 4MV, bootloaders, SGO, checksums, what is proven):
[docs/TECHNICAL.md](docs/TECHNICAL.md). A short German overview: [docs/README.de.md](docs/README.de.md).

## License and credits

GPL-3.0-or-later ([LICENSE](LICENSE)). Built on and inspired by
[C167BootTool / ME7BootTool](https://github.com/EcuProg7/C167BootTool) (GPL-3.0, included in `third_party/` and the release files),
NefMoto ME7 open source, and ME7Sum. Not affiliated with Audi, Volkswagen, Bosch or Magneti Marelli.
