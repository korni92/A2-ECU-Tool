# User guide

Step by step through the common jobs with the graphical interface. Button names are those of the English
interface (language selector at the top right). The command line equivalent is given where useful.
How things work inside (K-Line, bootloaders, MED7 vs 4MV): [TECHNICAL.md](TECHNICAL.md).

**State per ECU:** MED7.5.11 – everything below is proven on a test ECU. 4MV – identification and fault memory
are proven in a car; reading and flashing over OBD are implemented but **not yet tested** – only try them on a
spare ECU with a clip backup of flash and EEPROM.

- [1. First start](#1-first-start)
- [2. Identification and fault memory](#2-identification-and-fault-memory)
- [3. Complete backup](#3-complete-backup)
- [4. Change something and flash it (workshop path)](#4-change-something-and-flash-it-workshop-path)
- [5. Restore the original](#5-restore-the-original)
- [6. Expert: complete BIN via OBD](#6-expert-complete-bin-via-obd)
- [7. Boot mode: write flash or EEPROM](#7-boot-mode-write-flash-or-eeprom)
- [8. Flash status explained (MED7)](#8-flash-status-explained-med7)
- [9. Troubleshooting](#9-troubleshooting)
- [10. Files and folders](#10-files-and-folders)

---

## 1. First start

1. Start `A2-ECU-Tool.exe` (Windows) or `A2-ECU-Tool-linux` (Linux).
2. Plug in the KKL cable. Choose it under **Port** (`COM3`, `/dev/ttyUSB0`, …). **Rescan** if it is missing.
3. Click **Environment ...**. Everything needed should be *ok*. On Windows check *FTDI latency* – it must be 1 ms
   (see the [README](../README.md#download-and-start)).
4. **New ...** → name (letters, digits, `_ . -`), profile:
   - `med7` – Bosch MED7.5.11, A2 1.6 FSI (BAD)
   - `4mv` – Magneti Marelli 4MV, A2 1.4 (BBY)

   One entry per physical ECU. Its folder `werkstatt/<name>/` keeps everything about this unit.

The status lines below the toolbar tell you what is possible right now and why a button is disabled
(e.g. *no port selected*, *NO way back*).

## 2. Identification and fault memory

Tab **Diagnostics** – ignition on. These use the normal diagnostic session: no bootloader login, no counters.

Connecting takes about 10 s: both ECUs first answer with the old KWP1281 protocol (the tool reads its
identification on the way), then the tool initializes again and gets KWP2000.

- **Identification**: part number and software version.
  - MED7: e.g. `036906013F  4628 | MED7.5.11`, Bosch hardware and software number and the
    [flash status](#8-flash-status-explained-med7).
  - 4MV: e.g. `036906034CA 5949 | MARELLI 4MV`, VIN (empty) and flash status `[00 02 01 01]`. The other lines
    show *not supported* – the 4MV only knows these three.
- **Read fault memory** / **Clear fault memory ...** (shows the entries before and after; faults that come back
  immediately are currently present). Codes are shown as SAE code plus VAG number, e.g. `P0300 / VAG 16684`
  (MED7) or `VAG 18043 (P1635)` (4MV, which reports the VAG number directly).
- **Read EEPROM (OBD)** (MED7): reads the EEPROM mirror without login. Pages the ECU refuses are filled from its RAM
  copy when their checksum is valid. Complete and authoritative is only the boot mode read.

## 3. Complete backup

Do this **before anything else**. A complete backup is always the flash **and** the EEPROM – the status line shows
`Backup: flash oN, EEPROM oM` in green only when both are there. (Some newer ME7.1.1 ECUs also have flash inside
the CPU. It is normally never touched; this tool does not read it.)

Boot mode writing (*Expert → write version/BIN in boot mode*) also keeps the ECU's ident by default: it is
taken from the first flash original and stored as a new version (`--ident datei` writes the file as it is).

**MED7 – best: boot mode** (ECU opened, see [Hardware](../README.md#hardware) and the
[photo of the bridge](TECHNICAL.md#8-med7-boot-mode)):
1. Tab **Read / Back up** → *In boot mode*: **Read flash**, then **Read EEPROM** (same boot mode session).
2. Both are imported as originals (`o1`, `o2`, …) with checksum check. The flash original is your **way back**.

**MED7 – via OBD (no opening):**
1. **Read flash** under *Via OBD* (≈ 17 min). Reading logs into the bootloader: EEPROM 0x1E8 bit 7 gets set and the
   login counter goes up. Tick **then finalize: clear bit 7** to finalize afterwards (completed programmings +1).
2. **Read EEPROM (OBD)** in *Diagnostics* for the EEPROM (may miss pages, see above).

**4MV:** read flash and EEPROM (95080) with a clip/programmer and import both with **Import ...** (flash as
flash original, EEPROM as EEPROM original). **Read flash** via OBD is implemented but not yet tested on a 4MV.

Keep a copy of the files from `werkstatt/<name>/original/` somewhere safe – but never upload them.

**Export / remove:** select an original or a version → **Export ...** (a BIN, an SGO unchanged or unpacked to a BIN,
a version as BIN or SGO) or **Remove ...**. Removing asks for confirmation; it is refused while versions are based
on the file, and removing the *only* flash or EEPROM original needs the word `LOESCHEN`. Numbers (`o5`, `s7`) are
never reused.

## 4. Change something and flash it (workshop path)

Tab **Versions & Flashing (OBD)**. Everything here goes as an SGO (the format of official update files); the
boot area is never touched. Proven on the MED7; on the 4MV not yet tested.

1. **New version ...**
   - *Base*: the flash original (`o1`) or an existing version.
   - *Changes*: address and bytes in hex, e.g. `0x810B7C` = `34 36 39 39`.
   - Or *take over a range from another image/SGO*, or a *complete file*.
   - Checksums are checked and shown but **not changed**.
2. If the checksum is wrong: select the version → **Fix checksum ...** → creates a new version (`..._ks`).
3. Select the version → **Build SGO**. MED7 needs no imported SGO for this: the tool has a built-in template
   (header and SA2 login of Bosch MED7/ME7 SGOs) and builds the SGO purely from your own files. An imported
   original SGO is still used as template if present.
4. **Dry run** – the whole procedure against a simulated ECU. Must end with *memory = version: True*.
5. Ignition on, engine off, charger on → **Flash selected version ...**, type `FLASHEN`.
   - *Mode*: `sicher` (safe, 128 bytes per block, ≈ 25 min) or `schnell` (fast, 250 bytes, ≈ 17 min). Both proven.
   - *read back afterwards*: optional check, costs another bootloader login.
6. When it says *Flashing completed*: ignition off, wait 10 s, ignition on → **Identification**.
   Flags should be `0x00` and *completed programmings* one higher.

A finished SGO file can be flashed directly with **Flash SGO file ...**.

## 5. Restore the original

**Restore original ...** builds (if needed) the SGO of the imported original and flashes it like any version.
If a flash was interrupted after erasing, the ECU stays in its bootloader and still answers on OBD – just flash
again or restore the original. Only if the bootloader itself is gone (expert chip erase) boot mode is needed.

## 6. Expert: complete BIN via OBD

Tab **Expert** → **BIN via OBD ...** (MED7). For tuning files and other complete 1 MB images.

- **Ident area** 0x818000–0x81818F (serial number/ident of this ECU): the bootloader always restores it from its
  backup. By default the tool reads it from the ECU in the same login, or takes it from the original dump.
- **Writing**:
  - *changes only* (default): every 64 KB sector is first compared in the ECU; only different sectors are erased and
    written. A small change takes 1–2 minutes.
  - *write everything*: force full write (≈ 25 min).
  - *finalize even if nothing was written*: clears bit 7 when all sectors were equal.
- **Checksum** (multipoint and ROMSYS):
  - *abort* (default): checked **before** the login – a wrong file never touches the ECU.
  - *fix*: the tool corrects the checksums.
  - *flash without fixing*: your responsibility; the application may not start (the ECU then stays in the
    bootloader and can be flashed again).
- **Expert+: chip erase** – erases everything, then writes the complete BIN including bootloader and boot area.
  This is the OBD way to **change the software version** (e.g. MED7 4628 → 5130, proven, ~22 min): the boot
  area belongs to the software version, so the normal path is not enough. If the connection breaks after the
  erase, **only boot mode** can recover the ECU – use it on the bench with boot mode ready.
- **Ident area** (serial number/ident, 0x818000–0x81818F): by default the ECU **keeps its own ident** on every
  path – read from the ECU in the same login, or taken from the original dump. With chip erase you can choose
  *take from the BIN* instead. The tool also updates the bootloader's ident backup (0x80FC00) so a later normal
  flash does not bring back another ident. Neither area is part of any checksum.

**Dry run** first, then **Flash ...** and type `EXPERTE` (`CHIPERASE` for Expert+). Every BIN is stored as a
version before anything is erased.

## 7. Boot mode: write flash or EEPROM

Tab **Expert** → *Write in boot mode* (MED7, ECU opened, boot mode entered as described in the
[README](../README.md#hardware)). Several actions can follow each other without restarting.

- **Write selected version ...** / **Write BIN file ...**: erases and writes the complete flash including the boot
  area, then reads it back and compares. A changed boot area needs the extra word `BOOTLOADER`.
- **Write EEPROM ...**:
  - *Change flash status*: set flags, logins and/or programmings (empty = unchanged). The EEPROM is read first and
    stored as backup; only these bytes and their page checksums change (both copies, page 30 and 31).
  - *Enter VIN*: e.g. after fitting a **donor EEPROM**. Only the VIN changes (pages 11–14, both copies, page
    checksums); the immobilizer data and the immobilizer ID stay untouched. Command line:
    `a2tool boot eeprom-schreiben NAME --fgn WAUZZZ8Z…`.
  - *Complete EEPROM file*: e.g. restore a backup.
  - Type `EEPROM`. Afterwards it is read back and compared byte by byte.

**EEPROM file without the ECU** (e.g. donor EEPROM on a programmer/clip): `a2tool eeprom zeige FILE` shows flash
status, VIN and immobilizer ID; `a2tool eeprom fgn FILE VIN` writes a new file with the VIN changed (the source
file is never overwritten). MED7 (95040, 512 bytes) only.

## 8. Flash status explained (MED7)

*Identification* → `Flash status (raw) [00 06 04 00]`:

| Byte | Meaning |
|---|---|
| 1 – flags (0x1E8) | `00` = everything finalized. Bit 7 (`0x80`) = bootloader login since the last completed programming. `0x01` erase not completed, `0x04` programming not completed, `0x02` checksum wrong during programming. |
| 2 – logins (0x1E9) | number of bootloader logins (reading, flashing) |
| 3 – programmings (0x1EA) | number of completed programmings |
| 4 | reasons that would block the programming session |

The bootloader finalizes a programming after the third successful check result in a row: it verifies the
ROMSYS checksum, then sets the flags to `00` and counts the programming. The tool does this at the end of every
flash, prevents it in the middle of a run, and can force it after a read.

## 9. Troubleshooting

| Problem | What to check |
|---|---|
| *No sync byte 0x55 on address …* | Ignition on (wait ~10 s after switching on – the immobilizer check uses the line)? Cable on the right port? FTDI latency 1 ms? Right profile (`4mv` searches several baud rates, `med7` uses 10400)? A rate can be forced under **Connection → K-Line baud rate**. With **log every byte (-v)**: no `RX` at all = the ECU does not answer; other bytes than `55` = wrong baud rate. |
| 4MV: connection fails although the MED7 works | The 4MV needs two inits: KWP1281 at ~9800 baud, then KWP2000 at 10400 within 1–4 s. Leave **K-Line baud rate** on *automatic*. If it still fails: **Scan baud rate (K-Line, raw)** in *Diagnostics* – it measures both rates in your car and remembers them. |
| 4MV: `Ziel 0x01: keine Antwort` (target 0x01: no answer) in the byte log | Normal: the 4MV only answers on target address `0x10`; the tool tries both. |
| *Echo does not match* | K-Line wiring/cable, another program using the port. |
| Login rejected / programming session blocked | Engine running? Look at the 4th flash status byte. |
| Flash aborted during erase/write | Don't panic: the bootloader is intact. Flash again or **Restore original ...**. The log is in `protokoll/`. |
| Checksum wrong before flashing | Use **Fix checksum ...** (workshop path) or *fix* (expert BIN). |
| After flashing the ECU stays in the bootloader, flags `0x80` | The ROMSYS check failed at finalizing – wrong checksum in the file. Flash a correct file or the original. |
| Environment shows something missing | The single-file release has everything built in; from source install `pyserial` and `tkinter` (the boot mode tool is included). |

For a K-Line problem, tick **Connection → log every byte (-v)** and keep the output.

## 10. Files and folders

```
A2-ECU-Tool(.exe)
werkstatt/
  <ECU name>/
    geraet.json            profile, originals, what is in the ECU
    original/              imported dumps, SGOs, EEPROMs (read-only, SHA-256)
    staende/<nr>_<name>/   versions: stand.json (base + changes), image.bin, SGO
    protokoll/             every request/response (*.jsonl), reads, backups, verlauf.jsonl
~/.a2ecu.json              language setting
```

To move to another computer, copy the program and the `werkstatt` folder.
