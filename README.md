# A2 ECU Tool

Read, back up, modify and flash the engine control units of the **Audi A2** – over the OBD port (K-Line)
or in boot mode – with a workshop-style safety net: untouchable originals, reproducible versions,
checksums that are always checked, dry runs against a simulated ECU, and a logged way back.

| ECU | Car | Diagnostics & Service | OBD Flash Read | OBD Flash Write | EEPROM | Boot mode |
|---|---|---|---|---|---|---|
| **Bosch MED7.5.11** | A2 1.6 FSI (BAD) | **proven** (KWP2000 + KWP1281) | **proven** | **proven on a test ECU** (SGO and complete BIN) | OBD read + boot mode read/write, **Virgin** | flash + EEPROM read/write, **proven** |
| **Magneti Marelli 4MV** | A2 1.4 (BBY) | **proven** (car & bench, KWP2000 + KWP1281) | **proven** (512 KB, `--direkt` on bench) | **proven on hardware** (496 KB SGO/BIN, e.g. `GM 5159` → `CA 5949`) | **OBD read (`2C/21`, PIN/Immo3) & K-Line write without opening** (8 KB helper, Virgin & 95080 dump), **proven** | – (not needed) |
| Bosch ME7.1.1 | reference only (SGO format) | – | – | – | – | – |

The user interface and all output are available in **English and German** (selector at the top right).

> ⚠️ **This writes to engine control units.** A wrong or interrupted write can leave the car undrivable.
> Start on a spare/bench ECU, keep a complete backup (flash **and** EEPROM), and know how to recover it
> before you flash anything in a car. No warranty – see [LICENSE](LICENSE).

---

## Download and start

Download the file for your system from the [latest release](../../releases/latest). It is a single file –
no Python, no installation. Everything (including the boot mode tool) is built in.

**Windows** – `A2-ECU-Tool.exe`
1. Put it in its own folder (e.g. `C:\A2-ECU-Tool\`). Your data is stored next to it in `werkstatt\`.
2. Double-click. Windows SmartScreen may warn about an unknown publisher: *More info → Run anyway*.
3. Set the FTDI latency timer of your K-Line cable to **1 ms** (once): Device Manager → Ports (COM & LPT) →
   *USB Serial Port (COMx)* → Properties → Port Settings → Advanced → Latency Timer = 1.
   The default of 16 ms makes the 5-baud init and 4MV bench sync unreliable. *Environment* in the tool shows the current value.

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
- **Power:** ignition on, engine off, battery charger connected while flashing (4MV full flash ≈ 9–10 min,
  MED7 full flash ≈ 17–25 min).
- **4MV without opening the ECU (`Boot4MV r06`):**
  - **OBD EEPROM read (`0x2C/0x21`):** reads the active 95080 RAM mirror (`0x000–0x395`) including Immo3 status,
    **PIN/SKC**, VIN, Immo-ID and bootloader counters without login.
  - **Bench bootloader direct entry (`--direkt`):** enters `Boot4MV r06` directly on power-on (`0x80 → 0x55 → 'JV'`)
    without needing an immobilizer/cluster on the bench (prevents triggering the 31-minute login lock timer).
  - **95080 EEPROM write over K-Line (no opening):** temporarily flashes an 8 KB helper into sector 1
    (`0x004000–0x005FFF`), writes the Virgin block or a full 95080 dump via `Boot4MV r06`'s native SPI routine,
    and restores the active 8 KB afterwards with a guided countdown timer and automatic fallback. Sector 0
    (`Boot4MV r06`, `0x0000–0x3FFF`) is hardware write-protected.
- **Boot mode (MED7 only, ECU opened):** ECU without power, bridge **pin 24 of the flash chip to ground via
  1 kΩ**, switch power on and keep the bridge until the first boot mode action has connected. The bridge can
  then be removed; several boot mode actions (read flash, read/write EEPROM, write flash) work one after another
  until the ECU restarts. Nothing has to be desoldered.
  Photo of the bridge: [TECHNICAL.md → MED7: boot mode](docs/TECHNICAL.md#8-med7-boot-mode).

## The interface at a glance

Top: ECU, serial port, *Connection* options (KWP header, byte log, K-Line baud rate), language (`DE`/`EN`),
*Environment* (what is installed, what is missing). The K-Line baud rate is found automatically where the profile
allows it (4MV: KWP1281 at ~9800 baud, then KWP2000 at 10400; *Diagnostics → Scan baud rate* if that fails) and
remembered per ECU.
Below: the selected ECU, whether a **way back** exists (an original flash), and what was flashed last.
Profile-specific controls (e.g. MED7 boot mode / chip erase vs. 4MV K-Line EEPROM) are shown automatically based
on the selected ECU profile.

| Tab | What it is for |
|---|---|
| **Diagnostics & Service** | Identification (part number, SW version, flash status, 4MV lock timer), read/clear fault memory, read EEPROM via OBD (MED7 & 4MV incl. PIN/Immo3), scan baud rate. Plus **VAG KWP1281 Service** for any address (`0x01`, `0x17`, …): login, measuring blocks, coding, and adaptation (e.g. Ch. 50 Immo3 / Ch. 60 throttle body). |
| **Backup / EEPROM** | Read flash via OBD (MED7 & 4MV with `--direkt` bench mode) or MED7 boot mode, read MED7 EEPROM in boot mode, import/inspect/export/remove read-only *originals* (BIN, SGO, EEPROM with PIN/Immo3 decoding). |
| **Flash** | Create versions (patches, ranges, complete file), fix checksums into a new version, build SGO (built-in templates for both MED7 and 4MV), dry run, flash via OBD (version or SGO file), restore original. For **4MV**: guided K-Line 95080 EEPROM write (*Write Virgin*, *Write 95080 file*, *8 KB emergency restore*) with countdown timer. For **MED7**: Expert BIN via OBD, chip erase, and boot mode writing. |
| **Tools** | Offline standalone tools (no ECU needed) for 4MV and MED7.5.11: **SGO ↔ BIN** (unpack/build with optional template SGO or built-in template), **Checksums** (verify & fix all 3 4MV sums / all 71+2 MED7.5.11 sums), and **EEPROM & Factory State (Virgin)** inspection/generation. |

Every action shows a step list with ✓/▶/✗, an overall progress bar and the full log. Every write must be
confirmed by typing a word (`FLASHEN`, `EEPROM`, `EXPERTE`, …) – the words are the same in both languages.

**Step-by-step instructions for all common jobs: [docs/USER_GUIDE.md](docs/USER_GUIDE.md).**
**How it works inside (protocols, bootloaders, MED7 vs 4MV): [docs/TECHNICAL.md](docs/TECHNICAL.md).**

## Safety concepts

1. **Originals are untouchable.** Imported with SHA-256 and checked before every use.
2. **Versions are reproducible.** Base (original or version) plus a list of changes, stored in `stand.json`.
3. **Checksums are always checked, never silently fixed.** Full coverage for both **4MV** (App-ROM `0x7FFE8`,
   Full-ROM `0x7FFBE`, Safety/MoF `0x7FFEC`) and **MED7.5.11** (64+2 Multipoint `0x1FBDE`, 2 MoF `0x142A6`,
   Main-ROM `0xFFFE0`, 2 Boot-Header `0x001E0`, ROMSYS `0x808000`). Fixing only on request and always into a
   *new* version/file.
4. **No write without a way back.** Flashing is blocked until an original flash of this ECU is imported.
5. **The boot area is protected.** OBD never erases or writes it (exception: MED7 expert chip erase).
6. **Dry run first.** `Dry run` plays the complete procedure against a simulated ECU (`Sim4MV` / `SimBosch`).
7. **Everything is logged.** Every request and response as JSONL in `werkstatt/<ECU>/protokoll/`.
8. **Factory Virgin instead of Immo-Off.** Both 4MV and MED7.5.11 support resetting spare ECUs to the OEM
   unadapted Immo3 factory state (*Virgin*, PIN `FFFF`, VIN `XXXX...`) so they can be properly adapted to the
   target vehicle's cluster via channel 50 while keeping the immobilizer intact.

### MED7 & 4MV flash status

* **MED7 (EEPROM `0x1E8–0x1EA`):** *Identification* shows flags (`0x1E8`), bootloader logins (`0x1E9`) and
  completed programmings (`0x1EA`). Bit 7 is set on every bootloader login and cleared on finalizing.
* **4MV (`1A 9C` & `1A D0`):** *Identification* shows `Boot4MV r06`, the flash status byte (`0x00` = ready,
  `0x02` = Immo3 active / use `--direkt` on the bench, `0x04` = login lock active), and reads the remaining
  login lock time from RAM (`0x0E5F50`).

## Architecture (modular ECU plugins)

The codebase is organized around decentralized ECU plugins and shared protocol modules:

```
a2ecu/
  ecu/
    base.py          # Profile, Capabilities, EcuPlugin base class
    kwp.py           # Shared K-Line transport, KWP2000, Boot4MV --direkt & VAG KWP1281 service
    sgo_bin.py       # Shared SGO <-> BIN unpacker & builder (with built-in 4MV & MED7 templates)
    mv4/             # Magneti Marelli IAW 4MV (mv4.py, mv4chk.py, mv4eeprom.py, mv4kline_ee.py, mv4oneclick.py)
    med7511/         # Bosch MED7.5.11 (med7511.py, med7511chk.py, med7511eeprom.py, med7511oneclick.py)
    me7/             # Bosch ME7.1.1 reference (me7.py, me7chk.py)
  gui/               # Capability-driven modular Tk/ttk UI (app.py, dialogs.py, tab_*.py)
```

## Command line

The same file (or `python3 a2tool.py` from source) is the command line tool. Command names are German:

| Command | Meaning |
|---|---|
| `geraet anlegen NAME --profil med7\|4mv` | create an ECU (workshop folder) |
| `import NAME FILE` | import a dump/SGO/EEPROM as read-only original |
| `diag ident\|fehler\|loeschen\|eeprom NAME --port P` | identification / read faults / clear faults / read EEPROM (MED7 & 4MV) |
| `diag messen\|codieren\|anpassen NAME --port P ...` | VAG KWP1281 service: measuring blocks, coding, adaptation (e.g. `--kanal 50 --wert PIN`) |
| `diag baudsuche NAME --port P [--bereich 8600:11400:200]` | find the K-Line baud rates (KWP1281 and KWP2000) |
| `obd lesen NAME --port P [--direkt] [--abschluss-erzwingen]` | read the flash via OBD (`--direkt` for 4MV on bench) |
| `obd eeprom-schreiben NAME --virgin\|--datei F\|--nur-wiederherstellen --port P` | **4MV:** write 95080 EEPROM (Virgin / 1024 B file) or 8 KB emergency restore over K-Line without opening |
| `obd boot-schreiben NAME --bin FILE.bin [--nur-boot] --port P` | **4MV Expert+:** write full 512 KB BIN incl. Sector 0 bootloader (e.g. AUA ↔ BBY, requires `BOOTLOADER` confirmation) |
| `stand neu NAME VERSION --basis o1 --patch 0x810B7C=0x34,0x36` | new version with patches |
| `stand korrigieren NAME VERSION` | fix checksums into a new version |
| `stand sgo NAME VERSION` | build the SGO for OBD flashing (built-in templates for 4MV & MED7) |
| `obd flashen NAME VERSION --port P [--trocken] [--direkt] [--modus schnell]` | flash a version via OBD (`--trocken` = dry run) |
| `obd flashen NAME --sgo FILE.sgo --port P` | flash a finished SGO file |
| `obd flashen NAME --bin FILE.bin --port P [--schreiben aenderungen\|alles] [--pruefsumme abbrechen\|korrigieren\|ohne]` | expert (MED7): complete BIN via OBD |
| `obd zurueck NAME --port P` | restore the original |
| `boot lesen\|schreiben NAME ...` | MED7 boot mode: read / write complete flash |
| `boot eeprom-lesen\|eeprom-schreiben NAME ...` | MED7 boot mode: read / write 95040 EEPROM (`--flags`, `--fgn`, or `--datei`) |
| `export NAME oN\|sN FILE [--als bin\|sgo\|original]` | save an original or version as BIN / SGO |
| `entfernen NAME oN\|sN` | remove an original or version (with confirmation) |
| `stand liste\|zeige\|diff NAME ...` | list / show / compare originals and versions |
| `sgo info\|entpacken\|bauen FILE ...` | inspect / unpack / build any 4MV or MED7 SGO offline |
| `pruefsumme pruefen\|korrigieren FILE` | check / fix checksums of any 4MV or MED7 file |
| `eeprom zeige\|fgn\|virgin FILE ...` | inspect 4MV/MED7 EEPROM (PIN/Immo3/VIN), set VIN (MED7), or create Virgin EEPROM offline |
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
