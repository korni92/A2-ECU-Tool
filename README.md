# A2 ECU Tool

Read, back up, modify and flash the engine control units of the **Audi A2** – over the OBD port (K-Line)
or in boot mode – with a workshop-style safety net: untouchable originals, reproducible versions,
checksums that are always checked, dry runs against a simulated ECU, and a logged way back.

| ECU | Car | Status | Diagnostics & Service | OBD Flash | EEPROM | Boot mode |
|---|---|---|---|---|---|---|
| **Bosch MED7.5.11** | A2 1.6 FSI (BAD) | **proven** | KWP2000 + KWP1281 + **Immo3 Ch. 50** | Read & write **proven** (SGO, BIN, chip erase `4628 ↔ 5130`) | OBD read + **K-Line write without opening** (C167 3-sector helper, Virgin & 95040 file) + boot mode | Flash + EEPROM, **proven** |
| **Magneti Marelli 4MV** | A2 1.4 (AUA/BBY) | **proven** | KWP2000 + KWP1281 + **Immo3 Ch. 50** | Read & write **proven** (`--direkt` bench, SGO/BIN, Expert+ Sector 0) | **OBD read (`2C/21`, PIN/Immo3) & K-Line write without opening** (8 KB helper, Virgin & 95080 file), **proven** | – (not needed) |
| **Bosch EDC15P+** | A2 1.2/1.4 TDI (`ANY/AMF/BHC/ATL`) | `[EXPERIMENTAL]` | KWP1281 + Immo3 Ch. 50 prepared | Structure check (512 KB `29F400BT`) | 24C04 (512 B) read-only analysis (PIN/VIN/Immo-ID) | C167 fallback |
| **Bosch EDC15V/VM+** | VAG 1.9 TDI VP37 | `[EXPERIMENTAL]` | KWP1281 + Immo3 Ch. 50 prepared | Structure check (512 KB `29F400BT`) | 24C04 (512 B) read-only analysis | C167 fallback |
| **Bosch EDC16U1/U31/U34** | VAG TDI PD (`MPC555/562`) | `[EXPERIMENTAL]` | K-Line diag / WFS3-U1 prepared | Structure check (1–2 MB) | ST95320 (4 KB) read-only analysis (VIN/Immo-ID) | BDM (no C167) |
| **Bosch ME7.1.1** | VAG 3.2 VR6 (`022906032LP`, ST10F275) | `[EXPERIMENTAL]` | KWP1281 + WFS3/WFS4a info | SGO `0x11` & 64× multipoint verified | **95P08 (1 KB) / 95160 (2 KB)** WFS3/WFS4a (MAC+CS+PIN) Virgin + **ST10 K-Line helper** (`P6.3`, 16-bit SPI, simulated) | ST10/C167 boot mode |

Experimental ECU profiles (`edc15p`, `edc15`, `edc16`, `me7`) carry an orange **`[EXPERIMENTAL]`** badge in the UI until verified on real hardware.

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
    and restores the active 8 KB afterwards with a guided countdown timer and automatic fallback.
- **MED7.5.11 & ME7.1.1 (ST10) EEPROM write over K-Line (no opening):**
  - **MED7.5.11 (`C167`, `95040`):** patches only the app entry inside 3 sectors (`0x81/0x8D/0x8F`, ~111 KB compressed, boot area `0x800000–0x80FFFF` untouched), writes changed 95040 pages via C167 SSC (`P4.7` CS) with idempotent read-back verification, jumps directly back into the MED7 bootloader (`0xE2BA=0x55 → 00:7880`), and restores the 3 original sectors in Phase 2. Works without opening in the car or on the bench once Immo3 is authorized (e.g. via a bench A2 cluster + matched transponder over CAN powertrain).
  - **ME7.1.1 (`ST10F275`, `022906032LP`, `[EXPERIMENTAL]`):** leaves the internal 832 KB ST10 bootloader completely untouched, patches only 2 external sectors (`0x800000` & `0x8F0000`, entry `0x80E056`), writes 16-bit-addressed `ST95P08` (1 KB) / `ST95160` (2 KB) via `P6.3` CS, sets `RAM[0x0F4000]=1` + `RETS` to re-enter the ST10 bootloader, and restores both sectors in Phase 2. Note: A3 8P `022906032LP` uses **Immo4a (WFS4a)** (`AUX…`, 4-byte MAC + 7-byte CS + 2-byte PIN).
- **Boot mode (MED7/EDC15/ME7, ECU opened):** ECU without power, bridge **pin 24 of the flash chip to ground via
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
| **Flash** | Create versions (patches, ranges, complete file), fix checksums into a new version, build SGO (built-in templates for MED7, 4MV & ME7), dry run, flash via OBD (version or SGO file), restore original. Guided **K-Line EEPROM writing without opening** for **4MV** (8 KB helper), **MED7.5.11** (C167 3-sector helper) and **ME7.1.1 ST10** (`[EXPERIMENTAL]`, 2-sector helper) with countdown timer and emergency restore. Plus 4MV Expert+ Sector 0 bootloader, MED7 Expert BIN/chip-erase, and boot mode writing. |
| **Tools** | Offline standalone tools (no ECU needed): **SGO ↔ BIN** (unpack/build), **Checksums** (4MV, MED7.5.11, ME7, plus structure checks for EDC15/EDC16), and **EEPROM & Factory State (Virgin)** inspection/generation (4MV 95080, MED7 95040, ME7 95P08/95160 incl. WFS4a MAC/CS, EDC15 24C04, EDC16 95320). |
| **Immo3 Adaptation** | Guided **KWP1281 Channel 50** adaptation for Virgin and donor ECUs (`4MV`, `MED7.5.11`, `EDC15P+`, `EDC15`, `ME7`), with optional offline vehicle basis EEPROM import (VDO cluster 93C86 or old ECU EEPROM) and dry-run simulator. |
| **VDO Cluster (93C86)** | Offline Audi A2 `8Z0 920` (`D03–D06`, 2 KB; `931 B/G/D`, `930 N/P`, `900 M/N/T`) dump & patch suite: read-only display of part number, VIN, Immo3-ID, Mode 4/6 status, PIN, 8-word mileage & dual-block `0x32A–0x585` patch area; verified 1-click presets (Petrol/FSI ↔ Diesel RPM, 34 L old ↔ 34 L 1.2 TDI inv. ↔ 42 L new inv. fuel curve, 240/200/UK mph speedo, 60–120 °C coolant plateau ↔ linear); manual curve editors + **W-value / pointer K-value (`0x0B5–0x0C0`, auto `0x0B0` checksum) & GPS W-value calculator** + **radio-clock (`0x01D4` Bit 5)** + **small-FIS `L/100 km` (`0x0027` Bit 0)**; **Modular Dual-65C02 Patch Configurator** (`0x32A–0x585`, keeping **both** Block-1 FIS & Block-2 Main-MCU factory patches: VCDS Ch. 19 `0/1/2/3xxxx` staging with end pause & **IPC `0x0F` indicator-lamp sweep**, pointer/dial illumination + goodbye fade + warm-up dimmer + shift light, oil temp on coolant needle with `105 °C` safety net, **2-line custom FIS Bordcomputer pages** flipped via wiper stalk + **native 1-line FIS text** in bottom gear line / top radio field / small-FIS temp window via `obj 0x5B`, **GRA in original FIS MFA (`km/h`) or `SET`/`ON` (`CAN 0x288` Byte 4 `$1B4A × 1.28`)**, **fuel consumption `l/h` (`$4D/$4E`)**, CAN-Slot 11 IAT/Boost, plus read-only **FIS Coprocessor RPC Probe**); **Live Dual-65C02 4-Gauge + 2-LCD + FIS Simulator (with wiper stalk & lamp sweep) & 3D WebGL Cluster**. Full EEPROM/ROM/FIS reference in [docs/TECHNICAL.md](docs/TECHNICAL.md#audi-a2-vdo-sw7300-instrument-cluster--fis-coprocessor-micronas-cdc3207g). |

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
  cluster/
    vdo_a2.py        # Audi A2 VDO 93C86 (2 KB) cluster analyzer, presets, scale editor & SW7300 dual-block parser
    vdo_a2_patcher.py # Modular 65C02 patch configurator (578 B Block-2), live 65C02 cluster emulator & FIS RPC probe
  ecu/
    base.py          # Profile (incl. experimental flag), Capabilities, AnlernConfig, EcuPlugin base class
    kwp.py           # Shared K-Line transport, KWP2000, Boot4MV --direkt & VAG KWP1281 service
    anlernen.py      # Decentralized Immo3 Channel 50 adaptation engine + SimKwp1281Wfs dry-run simulator
    sgo_bin.py       # Shared SGO <-> BIN unpacker & builder (built-in 4MV, MED7 & ME7 templates)
    mv4/             # Magneti Marelli IAW 4MV (mv4.py, mv4chk.py, mv4eeprom.py, mv4kline_ee.py, mv4oneclick.py)
    med7511/         # Bosch MED7.5.11 (med7511.py, med7511chk.py, med7511eeprom.py, med7511eehelper.py, med7511oneclick.py)
    me7/             # Bosch ME7.1.1 [EXPERIMENTAL] (me7.py, me7chk.py, me7eeprom.py, me7eehelper.py)
    edc15p/          # Bosch EDC15P+ A2 TDI [EXPERIMENTAL] (edc15p.py, edc15ee.py, edc15chk.py)
    edc15/           # Bosch EDC15V/VM+ [EXPERIMENTAL] (edc15.py)
    edc16/           # Bosch EDC16U1/U31/U34 [EXPERIMENTAL] (edc16.py, edc16ee.py, edc16chk.py)
  gui/               # Modern Audi-Cockpit Tk/ttk UI (app.py, theme.py, icons.py, tab_*.py, tacho_sim.py, tacho_3d.py)
```

## Command line

The same file (or `python3 a2tool.py` from source) is the command line tool. Command names are German:

| Command | Meaning |
|---|---|
| `geraet anlegen NAME --profil 4mv\|med7\|edc15p\|edc15\|edc16\|me7` | create an ECU (workshop folder) |
| `import NAME FILE` | import a dump/SGO/EEPROM as read-only original |
| `diag ident\|fehler\|loeschen\|eeprom NAME --port P` | identification / read faults / clear faults / read EEPROM (MED7 & 4MV) |
| `diag messen\|codieren\|anpassen NAME --port P ...` | VAG KWP1281 service: measuring blocks, coding, adaptation (e.g. `--kanal 50 --wert PIN`) |
| `diag baudsuche NAME --port P [--bereich 8600:11400:200]` | find the K-Line baud rates (KWP1281 and KWP2000) |
| `anlernen status\|starten NAME --fahrzeug-pin PIN [--modus virgin\|gebraucht] [--basis-eeprom FILE] [--trocken]` | guided Immo3 Channel 50 adaptation (or `python3 -m a2ecu.ecu.anlernen`) |
| `tacho info\|umbauen IN.bin [OUT.bin] [--drehzahl ...] [--tank ...] [--tacho ...] [--staging]` | offline Audi A2 VDO 93C86 cluster analyzer & converter |
| `obd lesen NAME --port P [--direkt] [--abschluss-erzwingen]` | read the flash via OBD (`--direkt` for 4MV on bench) |
| `obd eeprom-schreiben NAME --virgin\|--datei F\|--nur-wiederherstellen --port P` | **4MV / MED7 / ME7 (ST10):** write EEPROM (Virgin or full file) or restore flash over K-Line without opening |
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
