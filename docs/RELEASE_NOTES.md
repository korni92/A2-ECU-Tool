### unreleased (v2 / 0.2.0-dev)
- **Modular v2 architecture & GUI** (`a2ecu/ecu/` plugins, `a2ecu/gui/` tabs, `a2ecu/cluster/`): clean per-ECU modules, `[EXPERIMENTAL]` badges for hardware-untested profiles, and full DE/EN localization.
- **Magneti Marelli 4MV (A2 1.4 BBY) – proven on real hardware:**
  - OBD flash read (`--direkt` and normal KWP1281→KWP2000), SGO flashing (496 KB `GM 5159 → CA 5949`), all 3 checksums verified on hardware (`036906034CA 5950`, zero ROM/checksum DTCs), Sector 0 bootloader restore (`--sektor0`).
  - OBD EEPROM read (`0x2C/0x21`, 918 B RAM shadow) and **K-Line 95080 EEPROM write without opening** (8 KB helper, Virgin & full dump, proven on hardware).
  - KWP1281 diagnostics fixed & proven on hardware (`diag messen`, `diag anpassen`).
  - `036906034CA_5949.a2l` map definitions added under `docs/`.
- **Guided Immo3 Adaptation (KWP1281 Channel 50)** (`a2ecu/ecu/anlernen.py`, GUI tab *WFS3 Anlernen*): supports Virgin and donor ECUs (`4MV`, `MED7.5.11`, `EDC15P+`, `EDC15`, `ME7`) with offline vehicle basis EEPROM import (VDO cluster 93C86 or ECU EEPROM) and dry-run simulator.
- **MED7.5.11 & ME7.1.1 (ST10) K-Line EEPROM writing without opening:** C167 3-sector helper (`95040`) and ST10 2-sector helper (`95P08/95160`, incl. WFS4a MAC+CS+PIN Virgin), verified with full CPU + SPI-EEPROM self-checks.
- **Experimental Diesel/V6 profiles (`[EXPERIMENTAL]`):** `edc15p` (A2 TDI `ANY/AMF/BHC/ATL`), `edc15`, `edc16`, `me7` (ST10 `022906032LP`).
- **Audi A2 VDO Cluster (`8Z0 920` D03–D06, `93C86` 2 KB)** (`a2ecu/cluster/vdo_a2.py`, GUI tab *VDO Tacho (93C86)* & live simulator `tacho_sim.py`):
  - Read-only display of part number/SW, VIN, Immo3-ID, **Mode 4/6 Immo status** (`0x7AB–0x7AD`), PIN/SKC, **8-word 2-km mileage** (`0x042–0x051`) & `0x32A` patch slot.
  - Verified 1-click conversions: Petrol/FSI ↔ Diesel RPM, 34 L old ↔ 34 L 1.2 TDI inv. ↔ 42 L new inv. fuel curve, 240/200/150 mph speedo, 60–120 °C coolant temp plateau ↔ true linear, plus manual curve editors.
  - **Live 4-Gauge Cluster Simulator & VDO-Editor Curve Plotter** (original dashed vs. modified solid).
  - **SW7300 Staging Generator (hardware-proven on real Audi A2 petrol & diesel FIS clusters):**
    - *With factory patches (`kompakt`):* preserves **both** D04/D06 factory ROM patches in exact `100/100 B` (`0x6F51` opcode hook + ROM `$12E1` timer), freely editable **16-bit endpoint** (auto-calibrated per dump from VDO factory stepper calibration `0x118`/`0x0E0`), writes all 4 bytes (`$12D6/$12D7/$12DC/$12DD`) cleanly to target / `0x0000` (no idle-RPM overshoot or 200–300 /min hang on quick restart).
    - *Without factory patches (`alle4`):* 4 freely editable 16-bit endpoints (`RPM, Tank, Temp, Tacho`), auto-calibrated per dump.
    - Freely editable duration (`0.32–1.92 s`) and built-in 65C02 instruction-level self-check.
- **4MV: login lock handled** – after an earlier wrong key the Boot4MV bootloader answers `27 01` with
  `7F 27 37` and restarts the lock on every attempt. The tool now waits for the lock to run out (checked with
  `1A 9C`, session kept with `3E`) and only then logs in; it also stops before the login if the bootloader is
  not the verified `Boot4MV r06`. If the status byte (`1A 9C`, 6th byte) has bit 1 set, the bootloader would set
  the lock instead of giving a seed – the tool checks this before `10 85` and before `27 01` and stops. NRC texts for 0x35/0x36/0x37 and other ISO codes added.
- **MED7: VW unit as replacement proven** – a VW 036906013D (0261S01004, 5129) with the A2 software flashed by
  chip erase works in an A2 (coding ok, no faults). Same EEPROM layout, so *Enter VIN* works there too.
- **MED7: software version change over OBD proven in both directions** – chip erase plus complete BIN
  (4699 → 5130 and back 5130 → 4628 on the test ECU,
  ~22 min, finalized, flash status `00 01 01 00`; boot mode read-back byte-identical; EEPROM kept, immobilizer
  and coding unchanged). Needed because the boot area belongs to the software version
  (see TECHNICAL.md, "changing the software version").
- **MED7: SGO/stand flashing checks the software version against the boot area in the ECU** before the login.
  A 5130 SGO on a 4628 ECU (proven on hardware: the application does not start) is now refused with a pointer
  to the chip erase path.
- **Ident stays on every full write:** chip erase over OBD now keeps the ECU's ident by default (read from the
  ECU before erasing, or `--ident original`; `--ident bin` takes the file's ident). Boot mode writing takes the
  ident from the first flash original by default (`--ident datei` to write the file as it is). The ident backup
  in the boot area (0x80FC00) is updated with it. Ident and backup are in no checksum.
- **MED7 EEPROM: enter VIN** (e.g. donor EEPROM) – boot mode *Write EEPROM → Enter VIN* (`--fgn`) or offline on a
  file (`a2tool eeprom fgn FILE VIN`). Only the VIN pages 11–14 and their checksums change; immobilizer data
  and immobilizer ID stay untouched. VIN and immobilizer ID are now shown whenever an EEPROM is read.
- **Fault codes: VAG numbers for P1/P2/P3 codes fixed** (MED7). Before, P1635 was shown as VAG 18019 instead of
  18043 (the 4MV already showed 18043). P0 codes were correct.
- Console: status messages no longer stick to the end of the progress line.

### 0.1.2
- **Magneti Marelli 4MV: diagnostics work** – proven in a car (A2 1.4 BBY, 036906034CA 5949): identification,
  read and clear fault memory. What the 4MV needed (found in its application code and car logs):
  - K-Line: it answers the first init with KWP1281 (keys `01 8A`, ~9800 baud) and only switches to KWP2000
    (keys `6B 8F`, 10400 baud) when the next init comes 1–4 s after a KWP1281 session. The tool does this
    automatically; *Diagnostics → Scan baud rate* measures both rates if a car behaves differently.
  - KWP2000 header with target/source address (keys `6B 8F`), target address `0x10`.
  - Gaps between response bytes (long answers were cut off before).
  - ISO forms of the fault memory services: `18 02 FF 00` (read) and `14 FF 00` (clear). Negative responses
    carry a wrong service number; they are now accepted.
  - Fault codes are the 5-digit VAG numbers (e.g. `VAG 18043 (P1635)`), no longer shown as SAE "C…" codes.
- MED7 unchanged (same requests as before; the new forms are only tried when the old ones fail).
- Linux single file: fontconfig warnings at start fixed, headings in the normal font.
- **4MV flash read/write over OBD: still to be tested** (test ECU on its way).

### 0.1.1
- **Linux single file:** opening the K-Line port failed with `termios.error: (22, 'Invalid argument')` on newer
  distributions (the 10400 baud rate was rejected). The port is now opened at 9600 baud and switched to 10400
  directly via `TCSETS2` when that happens. Proven in a car with a MED7.5.11 (identification, KWP1281 → KWP2000
  with the engine running).
- Boot mode tool (C167BootTool, GPL-3.0) now included in the repository (`third_party/`); running from source
  needs no extra clone.
- Port errors are shown as a message instead of a traceback.
- **Remove and export** originals and versions in the GUI (with confirmation; refused while other versions depend
  on them). Numbers are never reused.
- **MED7 without an imported SGO:** built-in SGO template (header and SA2 login of Bosch MED7/ME7 SGOs) – SGOs are
  built purely from your own files. Blocks are identical to those built from an original SGO (checked); flashing
  an SGO with the built-in header on hardware is still to be confirmed.
- Status line shows whether the backup is complete (flash **and** EEPROM).
- **K-Line baud rate search (4MV):** after the 5-baud address the tool listens at 10400, 9600, 4800, 2400 and
  1200 baud until the ECU answers; the rate found is remembered per ECU and tried first next time. MED7 stays at
  10400. A rate can be forced under *Connection → K-Line baud rate* (`--kline-baud`). Not yet proven on a 4MV.

### 0.1.0
First release of the A2 ECU Tool as a **single file** for Windows and Linux – no Python or installation needed,
boot mode tool (ME7BootTool, GPL-3.0) included.

**Download:** `A2-ECU-Tool.exe` (Windows 10/11) or `A2-ECU-Tool-linux` (x86-64, glibc 2.35+, e.g. Ubuntu 22.04,
Debian 12, Mint 21). Verify with `SHA256SUMS.txt`. Getting started: [README](https://github.com/korni92/A2-ECU-Tool#readme),
step by step: [User guide](https://github.com/korni92/A2-ECU-Tool/blob/main/docs/USER_GUIDE.md).

### What works
- **Bosch MED7.5.11 (A2 1.6 FSI BAD)** – proven on a test ECU:
  - read flash via OBD (optionally finalize afterwards to clear the bootloader login flag)
  - flash via OBD as SGO (safe ≈ 25 min / fast ≈ 17 min), finalizing like an official tester
  - expert: complete BIN via OBD, *changes only* (sector compare, 1–2 min for a small change) or *everything*,
    checksum check before login, fix or flash without fixing, ident kept from the ECU
  - boot mode: read/write complete flash, read/write EEPROM incl. setting the flash status counters
  - identification with flash status, read/clear fault memory, read EEPROM via OBD
- **Magneti Marelli 4MV (A2 1.4 BBY)** – read and flash via OBD implemented from the disassembled bootloader;
  **hardware tests pending**.
- Workshop safety net: read-only originals, reproducible versions, checksums always checked and never silently
  fixed, dry run against a simulated ECU, no write without a way back, full logs.
- Interface and output in English and German.

### Known limitations
- Windows support is new – please report K-Line problems with *Connection → log every byte (-v)* output.
- Set the FTDI latency timer to 1 ms on Windows (see README).
- Experimental `obd lesen --via23` (reading via med7diag directly) does not work on Windows.

⚠️ This software writes to engine control units. Use a bench ECU first and keep a complete backup.
