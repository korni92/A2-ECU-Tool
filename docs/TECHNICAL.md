# Technical background

How the tool talks to the two A2 engine ECUs, what it does inside the bootloaders, and what is proven on
hardware. For using the tool see the [README](../README.md) and the [user guide](USER_GUIDE.md).

- [1. The two ECUs](#1-the-two-ecus)
- [2. K-Line connection](#2-k-line-connection)
- [3. Diagnostics](#3-diagnostics)
- [4. Reading and flashing over OBD](#4-reading-and-flashing-over-obd)
- [5. SGO files](#5-sgo-files)
- [6. Checksums](#6-checksums)
- [7. MED7: flash status in the EEPROM](#7-med7-flash-status-in-the-eeprom)
- [8. MED7: boot mode](#8-med7-boot-mode)
- [9. K-Line EEPROM writing without opening, WFS3/WFS4a & VDO A2 cluster](#9-k-line-eeprom-writing-without-opening-wfs3wfs4a--vdo-a2-cluster)
- [10. What is proven and what is open](#10-what-is-proven-and-what-is-open)

---

## 1. The two ECUs

| | Bosch MED7.5.11 | Magneti Marelli IAW 4MV |
|---|---|---|
| Car | A2 1.6 FSI (BAD) | A2 1.4 (BBY) |
| Part number | 036906013F (Audi, Bosch 0261S01009); 036906013D (VW, 0261S01004) works too | 036906034xx |
| CPU | Infineon C167 | Motorola 68k (CPU32) |
| Flash | AM29F800BB, 1 MB, CPU address 0x800000 | 29F400BB, 512 KB, address 0x000000 |
| Boot area (never written over OBD) | 0x800000–0x80FFFF | 0x000000–0x003FFF |
| EEPROM | 95040, 512 bytes | 95080, 1 KB |
| SGO format | 0x11 (compressed + encrypted) | 0x01 |
| Boot mode | yes (C167 bootstrap, ME7BootTool) | no |

Bosch ME7.1.1 (A3 3.2 DQ) is in the tool only as a reference for the SGO format.

## 2. K-Line connection

The K-Line is a single 12 V wire; tester and ECU send on the same wire, so the tester reads back everything
it sends (the echo: every `TX` in the log is followed by the same bytes as `RX`). Instrument cluster and
immobilizer share the line – that is why the cluster clicks, and why the tool should wait ~10 s after
ignition on.

### 5-baud init

```
line idle ≥ 300 ms (the tool waits 2.6 s)
tester → address 0x01 at 5 baud           10 bits × 200 ms = 2 s
ECU    → 55                                sync byte, already at the ECU's baud rate
ECU    → KB1 KB2                           key bytes: protocol and its rules
tester → ~KB2                              inverted, 25–50 ms later (the tool: 35 ms)
ECU    → ~address (KWP2000 only)           e.g. FE for 0x01 – the session is open
```

`0x55` is `01010101` on the wire: an official tester measures the bit time on it and follows the ECU's baud
rate. A USB FTDI cable cannot measure, so the tool sets the rate from the profile (or *Scan baud rate*).

### KWP1281 and KWP2000

- **KWP1281** (key bytes `01 8A`) is VW's own protocol from the 1990s (VAG 1551/1552). Every byte the ECU
  sends is acknowledged by the tester with its complement; data come in blocks (length, counter, title,
  data, `03`). Robust but slow (~20 ms per byte) and without flashing services.
- **KWP2000** (ISO 14230, key byte 2 always `8F`) sends whole messages with a checksum, has security access
  (`27`) and download/upload services (`34`/`35`/`36`/`37`) and runs at 10400 baud.

Both ECUs date from the transition period and speak both. On address 0x01 they answer **KWP1281 first**.
The tool reads the KWP1281 identification, lets that session end and initializes again – then the ECU
answers with KWP2000. With the engine running, the MED7 stays on KWP1281 (seen in a car).

### Key byte 1 of KWP2000

| Bit | Meaning | MED7 `EF` | 4MV `6B` |
|---|---|---|---|
| 0, 1 (AL0, AL1) | length in the format byte / as an extra byte | both | both |
| 2 (HB0) | header **without** addresses allowed | yes | **no** |
| 3 (HB1) | header **with** target and source address allowed | yes | yes |
| 4, 5 (TP0, TP1) | timing set | normal | normal |
| 7 | parity | | |

So the same request looks different:

```
MED7:  02 1A 9B cs            length only
4MV:   82 10 F1 1A 9B cs      0x80 | length, target 0x10 (engine), source F1 (tester)
```

The tool decides from the key bytes, not from the profile: with HB0 = 0 it uses the addressed header and
finds the target address with Tester Present (`3E`) – the 4MV ignores `0x01` and answers on `0x10`.

### MED7 and 4MV compared

| | MED7.5.11 | 4MV |
|---|---|---|
| KWP1281 baud rate | 10400 | **~9800** (clean between 9400 and 10200 in the car) |
| Switch to KWP2000 | next init after the KWP1281 session | next init **1–4 s** after the end of a KWP1281 session (timer in the application, 0x5B658/0x5B65A = 4000/1000 ms); otherwise KWP1281 again |
| KWP2000 baud rate | 10400 | 10400 (clean between 10000 and 10800) |
| KWP2000 key bytes | `EF 8F` | `6B 8F` |
| Header | without addresses | with addresses, target `0x10` |
| Gaps between response bytes | hardly any | several ms (within ISO P1max 20 ms) |
| Negative responses | `7F <service> <code>` | wrong format → always `7F 10 12`, whatever the service |

At 10400 baud the 4MV's KWP1281 answer `55 01 8A` arrives as garbage like `B5 01 0A` – 6 % off is more than
a UART tolerates. Devices with a fixed 10400 baud rate therefore cannot connect to a 4MV.

The 4MV profile tries the pair **9800/10400** (first init at 9800, second at 10400) and falls back to single
rates. *Diagnostics → Scan baud rate* (`diag baudsuche`) listens after each 5-baud init at a range of rates,
finds the KWP1281 and KWP2000 windows separately and remembers the centers per ECU. A single rate found by
chance (inside the 1–4 s window) is not remembered for the 4MV.

Linux: newer glibc versions reject the non-standard rate setting pyserial uses (`termios.error 22`); the tool
then sets the rate with `TCSETS2`. Windows: the FTDI latency timer must be 1 ms (16 ms breaks the init timing).

## 3. Diagnostics

Normal diagnostic session: no login, no counter in the EEPROM changes.

| | MED7.5.11 | 4MV |
|---|---|---|
| Identification `1A` | many options: VAG part number, software version, Bosch hardware/software number, `9C` flash status | only `9B` (part number, software version, `MARELLI 4MV`), `90` (VIN, empty), `9C` (`00 02 01 01`); all others NRC 0x12 |
| Read fault memory | `18 00 00 00` (NefMoto form) | `18 02 FF 00` (ISO form; `18 00 00 00` → `7F 10 12`) |
| Clear fault memory | `14 00 00` | `14 FF 00` (ISO form) |
| Fault code format | SAE: P0300 → `0x0300`, shown as `P0300 / VAG 16684` | VAG number in binary: 18043 → `0x467B`, shown as `VAG 18043 (P1635)` |

VAG number = 16384 + 1024 × second digit + last three digits (P0300 = 16684, P1570 = 17978, P1635 = 18043).
| EEPROM via OBD | development session, `23` from the mirror at 0x600000 | – (clip/programmer) |

The tool sends the MED7 forms to the MED7 and the ISO forms to ECUs with the addressed header; if a form is
refused or not answered, it tries the other.

## 4. Reading and flashing over OBD

Both bootloaders live in the boot area of the flash. The application jumps there on `10 85` (programming
session); the tool reconnects once if the ECU goes quiet during the switch.

### MED7 bootloader (from the code, proven on a test ECU)

| Step | Request | Notes |
|---|---|---|
| Session | `10 85` | |
| Login | `27 01` seed, `27 02` key | SA2 like ME7 (0x5FBD5DBD, 5 rounds). **Every login** sets EEPROM 0x1E8 bit 7 and counts 0x1E9 |
| Erase | `31 C4` start(3) end(3) fingerprint(6) | exactly 14 bytes; start/end+1 on sector boundaries; result `33 C4` (`7F 33 23` while busy). 0x810000–0x81FFFF and 0x820000–0x8FFFFF as separate jobs |
| Download | `34` addr(3) `11` size(3) → `74 FB` | `36` blocks carry the SGO stream; `7F 36 78` while writing; `37` at the end |
| Check | `31 C5` start(3) end(3) sum(2) | sum = low 16 bits of CRC32; result `33 C5` → `73 C5 00` |
| Read | `35` addr(3) `00` size(3) → `75 FB` | 250 bytes per `36` |

- **Ident area** 0x818000–0x81818F (serial number and ident of the unit): the bootloader saves it to 0x80FC00
  before erasing and writes it back – flashing never changes it (except chip erase, which takes the ident
  from the BIN).
- **The `36` stream parser** (state machine at 0x98A0): skips the text part up to `0x1A` without reading it
  (`[SOURCE]`, `[CHECKSUM]`, `[START_ADDRESS]` are ignored), requires version byte `01`, decrypts the BCB tokens
  with the key "GEHEIM", only decrypts the 24-bit sum of the end token (no check), and writes word by word:
  the address must be inside the `34` range and the flash word programmable (1 → 0 only). The real check is
  `31 C5`.
- **Finalizing:** after the third successful `33 C5` in a session the bootloader checks the ROMSYS checksum,
  sets 0x1E8 = 0 and counts 0x1EA. The tool resets this counter during a run (a deliberately wrong 2-byte
  check) so it finalizes exactly once, at the end. After a read it can finalize on request.
- **Changes only:** each 64 KB sector is compared with `31 C5` first; only differing sectors are erased and
  written (a small change: 1–2 min). Full flash: ~25 min (128 bytes per block) or ~17 min (250 bytes).
- The application only starts after the ROMSYS check of the bootloader passes; with a bad checksum the ECU
  stays in the bootloader and can be flashed again over OBD.
- **Chip erase** (special erase job `00E001`–`00E002`): erases the whole flash including the boot area; the
  programming routines keep running from RAM, so the complete 1 MB (three blocks: 0x800000, 0x810000,
  0x820000) can be written in the same session. Proven 12.12.2026 in both directions (4699 → 5130 and
  5130 → 4628, ~22 min each, finalized with the last check; boot mode read-back byte-identical to the file, boot area included). If the connection breaks after
  the erase, only boot mode helps.

### MED7: changing the software version (4628 → 5130)

The boot area is not identical between software versions. The last 32 KB sector 0x808000–0x80FFFF holds,
besides bootloader code, parts that were linked together with the program: the ROMSYS header (pointers into
the program and its target sums) and code that calls program functions directly. 4628 and 5130 differ there
in 24 bytes, for example:

| Place | 4628 | 5130 |
|---|---|---|
| header 0x808010 → table | 0x829E0E | 0x829E8A |
| header 0x808000 → function | 0x8D7AB0 | 0x8DABD0 |
| call at 0x80DE7E | `CALLS 82h, 37B2h` | `CALLS 82h, 37B6h` |
| data addresses at 0x80DB00 ff. | 0x812EEE … | 0x812EFE … |

An SGO (and the normal OBD path) only writes from 0x810000, so a 5130 program with the 4628 boot area would
jump to wrong addresses. Confirmed on 12.12.2026: after flashing a 5130 SGO onto a 4628 ECU, the boot mode dump
was exactly "4628 boot area + 5130 program" – multipoint wrong for 0x808000–0x80BFFF and 0x80C000–0x80FBFF,
ROMSYS page sum wrong, the application does not start (the bootloader stays reachable over OBD). The tool now
checks this before the login: it combines the boot area that is in the ECU (last flashed version, otherwise
the original) with the program of the version and refuses the SGO path if the checksums do not hold. Programming the boot sector without erasing does not help either (19 of the 24 bytes
need 0 → 1). A version change therefore needs the complete flash: boot mode, or OBD with **chip erase**
(*BIN over OBD → Expert+*).

**VW unit as replacement:** a VW 036906013D (Bosch 0261S01004, software 5129) was flashed with the A2 software
by chip erase and works in an A2: coding accepted, no faults (December 2026). Audi units carry Bosch hardware
number 0261S01009, VW units 0261S01004 – on the label. *Identification* shows the numbers stored in the
software (hardware and software number at 0x81918C, outside the ident area), so after the flash the VW unit
reports 0261S01009 as well. The EEPROM has the same layout (VW units carry a `VWZ…` immobilizer
ID; the one tested had the placeholder VIN `WAUZZZ8Z0N0000000`), so *Enter VIN* works there too; the
immobilizer still has to be adapted to the car.

The EEPROM layout is the same in 4628 and 5130 (identical page table, same EEPROM
driver). After the change on the test ECU the EEPROM was kept as it was: all page checksums valid, immobilizer,
VIN and coding unchanged, nothing reset to defaults; only operating data and the event log moved on. The same
after the way back to 4628. EEPROM page 28/29 holds the ident of the software that ran last (`4699`, later
`5130`). Under 5130 the bench ECU additionally reports P2205 (NOx sensor heater), which 4628 does not monitor.

### 4MV bootloader (Boot4MV r06, from the disassembly – not yet tested on hardware)

| Step | Request |
|---|---|
| Services | `10 1A 20 27 31 33 34 35 36 37 3E 81 82 83` (table at 0x3F7E) |
| Login | `27 01` → 4-byte seed, key by SA2 routine 0x1612, `27 02` → `67 02 34` |
| Erase | `31 C4` start(3) end(3) fingerprint(6, not all 0), range 0x4000–0x7FFFF, result `33 C4` |
| Download | `34` addr(3) `01` size(3) → `74 C8`; data = 8-byte key + encrypted |
| Check | `31 C5` start(3) end(3) sum(2), sum = 16-bit byte sum; `33 C5` → `73 C5 00` |
| Read | `35` addr(3) `00` size(3) → `75 3F`, 58 bytes per `36` |
| End | no ECU reset (`11`) in the bootloader: `82`, then ignition off/on |

**Login lock:** a wrong key writes `0x55` to EEPROM 0x5A and starts a lock time (0x1C timer ticks). While
the mark is set, the lock starts again every time the bootloader starts, and **every `27 01` during the lock
answers `7F 27 37` (requiredTimeDelayNotExpired) and restarts it**. When it runs out, the bootloader clears the
mark. The tool therefore reads `1A 9C` in the bootloader first (6th byte, bit 2 = lock running), keeps the
session with `3E` and only sends `27 01` when the lock is over. It also compares the bootloader ident (`1A 9B`)
with `MARELLI Boot4MV r06` – the version the SA2 was checked against – and stops before the login otherwise.
**Status bit 1 triggers the lock (immobilizer):** on `27 01` the bootloader first looks at a status byte the
application hands over (RAM 0xE8068, also the 6th byte of `1A 9C`). With **bit 1 set it gives no seed** – it sets
the lock and the mark and answers `7F 27 37`. Seen on a Polo 036906034GM 5159 on the bench (December 2026): `1A 9C`
before the attempt `00 FF FF 02`, after it `00 FF FF 06`. In the A2 car the byte was `01`. From the disassembled
application (`0x044CC6`), bit 1 is set when Immo3 is adapted (`EEPROM 0x093 == 3`) and the instrument cluster has
not authenticated (`a5[0x135C] == 2` and `a5[0x13A6] == 0`), or when `EEPROM 0x093 == 4`. The tool reads the byte
before `10 85` and again before `27 01` and stops if bit 1 is set.

**Bench bootloader direct entry (`--direkt`, `Boot4MV r06` `0x003AAA`):** right after power-on/reset (before
jumping to `0x004000`), the bootloader watches the K-Line for a LOW pulse, measures its width with CTM4 MCSM2
(`f_sys / 32`, divided by 8 -> `SCCR0`, so sending `0x80` = 8 bit-times LOW sets the exact baud rate), sends `0x55`
and waits for `0x4A 0x56` (`"JV"`). On match it stays directly in the bootloader loop (`0x0034F6`) with
`RAM[0xE8068] = 0x00` (bit 1 = 0, no immobilizer check) and accepts ISO 14230 Fast Init (`81` -> `C1 6B 8F`).

**4MV EEPROM (95080) over OBD (`0x2C` + `0x21`):** at startup (`0x03D37E`, `0x02832C/D2/76`) the application
mirrors active EEPROM blocks `0x000–0x395` into RAM `0x0E446C–0x0E4801`, including the 72-byte Immo3 block
`0x096–0x0DD` (RAM `0x0E4502–0x0E4549`: 3 redundant copies of the secret key and 16-bit big-endian PIN/SKC at
`0x0A0/0x0AC/0x0B8`, 14-byte Immo-ID at `0x0BA`, 17-byte VIN at `0x0C8`, checksum `0x55AA - sum` at `0x0DC`).
While KWP1281 (`0x006150`) blocks this Immo3 range, KWP2000 `0x2C 80 03` + `0x21 80` (`0x044D04`/`0x044EA8`) allows
reading all of `0x0E4000–0x0E78A5` without login or immobilizer authorization. Writing EEPROM over OBD is not
supported for the Immo3 area (no `0x3D` in KWP2000).

Open: which header the bootloader expects after `10 85` (the tool follows the key bytes after the reconnect),
and how long a timer tick is.

## 5. SGO files

An SGO is the container of official VAG updates: magic, index, ident (269 bytes, inverted), baud rate,
retry/timing values, SA2 login script, then the flash blocks with their check sums.

- For **our flasher** only the SA2 script and the blocks matter. The header fields are for VAS testers.
- **MED7 without an imported SGO:** the tool has a built-in template (header values and SA2 of Bosch MED7/ME7
  SGOs) and builds SGOs purely from your own files. The blocks and CRCs are identical to an SGO built from an
  original template; only the `[SOURCE]` text and two ident bytes differ – and the bootloader skips the text
  without reading it. An imported original SGO is still used as template when present.
- Block layout for self-built MED7 SGOs: 0x810000–0x81FFFF and 0x820000–0x8FFFFF (from the erase rules); for self-built 4MV SGOs: 0x004000–0x07FFFF (format 0x01, verified byte-for-byte against factory `036906034CA_5949.sgo`).
- `sgo info|entpacken|bauen` (and GUI tab **SGO & Pruefsummen**) works for any 4MV (format 0x01) or Bosch (0x11) SGO; without a template SGO it falls back to the built-in 4MV/MED7 template with a notice.

## 6. Checksums

| | MED7.5.11 | 4MV |
|---|---|---|
| Inside the image | 64+2 multipoint (`0x1FBDE`), 2 function monitoring / MoF (`0x142A6`), Main ROM (`0xFFFE0`), 2 boot header (`0x001E0`, boot-only), plus ROMSYS header/page sums (`0x808000`) | App ROM word sum (`0x7FFE8/0x7FFEA`), full 512 KB word sum incl. bootloader (`0x7FFBE/0x7FFC0`), and safety/MoF code byte sum (`0x7FFEC/0x7FFEE`, range read dynamically from code) |
| SGO block | low 16 bits of CRC32 | 16-bit byte sum |

Checked on import, after reading, for every new version and right before every write. Fixed only on request,
always into a new version. Expert BIN path: checked **before** the login (with the ROMSYS reference values of
the original dump) and again after the login with the values read from the ECU.

## 7. MED7: flash status in the EEPROM

Page 30 (0x1E0–0x1EF) with an identical copy on page 31 (0x1F0), each with a page checksum (bytes 14/15).

| Address | Meaning |
|---|---|
| 0x1E2 | 6-byte fingerprint from the last `31 C4` (the tool writes `A2ECU\x01`) |
| 0x1E8 | flags: bit 7 = bootloader login since the last completed programming, bit 0 = erase incomplete, bit 2 = programming incomplete, bit 1 = checksum wrong |
| 0x1E9 | bootloader logins (reading and flashing; stops at FF) |
| 0x1EA | completed programmings |

*Identification* reads them with `1A 9C` (4th byte: reasons that block the programming session). Boot mode
can set them (*Write EEPROM → change flash status*): both copies and their page checksums are updated.

### VIN and immobilizer ID

Read from two MED7.5.11 EEPROMs (test ECU and another unit); every record is stored twice (copy with bit 0x40):

| Pages | Bytes | Content |
|---|---|---|
| 11/12 (record 08) | 5–9 | VIN characters 1–5 (`WAUZZ`) |
| 13/14 (record 09) | 0–11 | VIN characters 6–17 |
| 13/14 (record 09) | 12 | immobilizer ID character 1 |
| 15/16 (record 0A) | 0–12 | immobilizer ID characters 2–14 |
| 3/4 (records 02/03) | | immobilizer data (secret) |

*Enter VIN* (boot mode, or offline on a file) changes only the VIN bytes on pages 11–14 and their page
checksums. The immobilizer ID and data stay as they are; the VIN is not part of the immobilizer check. Before
writing, the tool checks that a plausible VIN is at that place, otherwise it changes nothing.

## 8. MED7: boot mode

C167 bootstrap loader: pin 24 of the flash chip to ground via 1 kΩ while switching power on, held until the
first boot mode action has connected; afterwards several actions work in a row until the ECU restarts.

<img width="2759" height="2783" alt="med7_bootmode" src="https://github.com/user-attachments/assets/ebb657aa-fd8b-4e60-877f-628a5028d4f1" />

ME7BootTool (from C167BootTool, GPL-3.0, included) loads Minimon into RAM and then:

- reads/writes the external flash (`-readextflash` / `-writeextflash`, AM29F800BB bottom boot) – always the
  complete 1 MB including the boot area, read back and compared after writing;
- reads/writes the EEPROM 95040 over SSC (`-readeeprom` / `-writeeeprom`, chip select Port 4 pin 7).

Boot mode is the way back when the bootloader itself is damaged. The 4MV has no comparable path in this tool.

## 9. K-Line EEPROM writing without opening, WFS3/WFS4a & VDO A2 cluster

### MED7.5.11 C167 K-Line 95040 helper (`a2ecu/ecu/med7511/med7511eehelper.py`)
Verified from `036906013F` `4628` and `5130` dumps (`0x0000–0x7FFF` and `0x8040–0xDAFF` are 100 % byte-identical):
- **Bootloader app entry (`0x7844–0x7856`):** reads the 32-bit entry pointer at `0x808000` (`0x8D7AB0` on `4628`, `0x8DABD0` on `5130`) and jumps via `CALLS 0x00, 0x0F62`.
- **Helper placement:** 4-byte `JMPS 0x8D:0x0400` at the entry pointer + ~350 B C167 code + 512 B target 95040 at `0x8D0400` (well away from all 8 KB ROMSYS boundaries). Only 3 sectors (`0x810000`, `0x8D0000`, `0x8F0000` ≈ 111 KB BCB-compressed) change; boot area `0x800000–0x80FFFF` stays 100 % untouched and `med7511chk` reports `71/71 OK + ROMSYS OK`.
- **95040 SPI driver (from MED7 bootloader `0xCAE0–0xCB4E`):** CS = **`P4.7`** (`7E E4`/`7F E4`), SSC pins `P3.8/9/13`, `SSCCON = 0x4637`, `SSCBR = 0x001F`, synchronized via `SSCRIC.7` (`0xBA`) + `SSCCON.12` (`SSCBSY`) with continuous `SRVWDT`. Compares each 16-byte page via `READ (0x03/0x0B)` first and writes **only differing pages** (`WREN 0x06`, `WRITE 0x02/0x0A`, WIP poll, read-back retry) → **100 % idempotent** on repeated power cycles.
- **Automatic bootloader return:** disables SSC, sets `0xE2BA = 0x55`, and executes `JMPS 0x00, 0x7880` (the exact same path as a ROMSYS failure at `0x7574`), keeping the ECU directly in KWP2000 bootloader mode for Phase 2 sector restore (`33 C5` finalizes `0x1E8 = 0x00`).
- **Immo3 precondition on the bench:** MED7 rejects `10 85` if Immo3 is active and unauthenticated (`1A 9C` bit 1 = `0x02`). Without opening the ECU, either work in the target car (matched key), or connect a bench A2 cluster + transponder coil over **CAN powertrain** (adapt donor ECU via `diag eeprom` donor PIN → KWP1281 Ch. 50 to the bench cluster, cycle 12 V → `10 85` is open!).

### ME7.1.1 ST10F275 (`022906032LP`, `[EXPERIMENTAL]`: `me7eeprom.py` & `me7eehelper.py`)
Verified from real `022906032LP` external 1 MB flash (`AM29F800BB`), internal 832 KB ST10F275 flash (`0x000000–0x0CFFFF`), and `BUB` `ST95160` (2048 B) EEPROM:
- **Split flash architecture:** Reset vector, K-Line (`ASC0` `0xA5B8–0xBC82`) + TwinCAN KWP2000 bootloader, `"GEHEIM"` SGO `0x11` decoder (`0x008170`), SA2 constant `0x5FBD5DBD` (`0x00CEB4`), and `31 C4` 6-byte fingerprint check (`0xD21E`) all live in the **internal 832 KB ST10 flash** — untouched by OBD external-flash writes!
- **External entry & bootloader return (`0x0E46–0x0E64`):** after checking the 8 KB ROMSYS boundary sum (`0x800000–0x8DFFFE`), the ST10 bootloader executes `CALLS 0x80, 0xE056`. On `RETS`, `0x0E4A` checks `RAM[0x0F4000]` (`EXTP #0x003D, #1; MOVB RL1, 0x0000`): if non-zero, it sets `[0x384000] = 0x4444` and calls `0x00:0x0C5A` (ST10 bootloader). Patching `0x80E056` + helper at `0x800400` modifies only **2 external sectors** (`0x800000`, `0x8F0000`), passes 64/64 multipoint checksums, and leaves ST10 ROMSYS unchanged.
- **EEPROM hardware (`0x8476–0x8590`, `0x8BEE–0x8C50`):** CS = **`P6.3`** (`3E E6`/`3F E6`), `SSCCON = 0x4637`, **16-bit SPI addressing** (`addr_hi`, `addr_lo` supporting both 1 KB `ST95P08` and 2 KB `ST95160`).
- **Immo4a (WFS4a) on A3 8P MJ2004 (`022906032LP`):** Uses the same Bosch 16-byte page checksums on pages `1–4` & `11–16` as WFS3, with `AUX…` Immo-ID, **4-byte MAC** at `0x014–0x017` (WFS3 MED7 has `00 00` at `0x016–0x017`), **2-byte PIN** at `0x032–0x033`, and **7-byte Component Security (CS)** at `0x034–0x03A`. `me7_virgin()` resets all of them cleanly; vehicle adaptation on A3 8P requires CAN TP2.0 (VCDS over CAN for WFS4a Ch. 50; WFS4c ≥ MY07 requires CS/MAC transfer).

### Audi A2 VDO cluster (`a2ecu/cluster/vdo_a2.py`, `8Z0 920` `D03–D06`, `93C86` 2 KB)
Verified across **8 real A2 VDO EEPROM dumps** (`900 N`, `900 T`, `930 P`, `931 B` Mode 4 Virgin Diesel FIS, `931 D`, `931 G` D03 & D04, `950 J`), a live 192 KB `8Z0 920 931 G` (SW 73.00) 65C02 ROM dump, and **live hardware tests on real Audi A2 petrol & diesel FIS clusters**:
- **Offsets:** `0x042–0x051` 8-word mileage (2 km resolution, strictly read-only!), `0x0C4/0x0D4` 8-pt speedo (`240`/`200`/`150 mph`), `0x108/0x10C/0x10E/0x112` RPM & petrol/diesel flags (`+0x092/0x12A/0x136/0x145` FSI extras), `0x126/0x132` NTC coolant sensor (`470 Ω` pullup) & `0x13F/0x14B` 6-pt coolant gauge (`60–90–120 °C` dial: `80–100 °C` plateau on 1.4/TDI, `80–115 °C` on 1.6 FSI BAD map thermostat, optional true-linear `60–120 °C`), `0x158/0x15E/0x16E/0x180/0x190` 8-pt fuel curve (`34 L old`, `34 L 1.2 TDI inv.`, `42 L new inv.`), `0x718` part number/SW, `0x726` 3× Immo3-ID, `0x7AB–0x7AD` 3× Immo3 mode (`0x04` = Mode 4 Virgin/New, `0x06` = Mode 6 Adapted, read-only), `0x7B6` VIN, `0x7E2` 3× LE PIN.
- **Individual VDO factory stepper calibration & EU speedometer lead:**
  - Every A2 cluster was individually optically calibrated at the VDO end-of-line bench: zero-stop offsets (`0x112`, `0x0D4`, `0x14B`, `0x190`, typically `0..23` steps) and full-scale endpoints vary per physical unit (e.g. `931 G` D03: RPM `0 -> 3995`, Speedo `0 -> 3994`; `931 B` D04: RPM `12 -> 4012`, Speedo `14 -> 4015`). Therefore, scale conversions must only modify the curve points in the cluster's own EEPROM rather than flashing a foreign full dump.
  - Both large dials share the same 270° scale (`~4000` net steps). On the speedometer, the printed `240 km/h` (`200 km/h` / `150 mph`) mark is at **`0x0E0 = steps_8[6]`** (`231.2 km/h` real = `240 km/h` displayed due to ~3.8 % EU statutory speedometer lead, with the A2's 2:1 scale kink at `80 km/h` = 12 o'clock), while **`0x0E2 = steps_8[7]`** (`~4119–4141` steps) lies ~10 km/h *past* the printed scale end.
- **Stepper RAM registers (`$12D6–$12DD`) & VCDS Output Test (`0x232BF` / `0x233AE`):**
  - Hardware motor order verified in ROM (`0x8D31` / `0xBFE2`): **`$12D6:$12D7` = RPM**, **`$12D8:$12D9` = Fuel**, **`$12DA:$12DB` = Coolant Temp**, **`$12DC:$12DD` = Speedo**. ROM `0x7743` (`ADC #$15`) adds `+21` mechanical steps identically for normal driving and staging, so `$12D6–$12DD` use the exact same step coordinates as the EEPROM tables.
  - Analog-Indicator Output Test (Bank 4 `0x232BF` / `0x233AE`): Phase 1 (`0x8E`) sweeps raw steps from point 0 to the last table point (`0x118`, `0x0E2`, `0x155`, `0x19C`); Phase 2 (`0x8F`) holds fixed physical calibration targets **`100.0 km/h`** (`0x0640`), **`3000 /min`** (`0x0BB8`), **`90.0 °C`** (`0x02D0`), and **`(Min+Max)/2` fuel** (`1/2` tank).
- **Hardware ROM-patch engine (`0xAF60–0xB1BF`, registers `$1E64–$1E69`):** loads 2 chained records from EEPROM `0x32A–0x38D` (fixed 100 B before `0x38E: 7A 16 …`) 1:1 into RAM starting at `$1061`, verifying `B0 = sum(record[1:]) & 0xFF` (`^ 0xFF` if equal to `B1`), `B1 = 4*N + 2` (1..15 hardware patch bytes), even payload length (`93C86` 16-bit words), and 16-bit enable mask (`(1 << (N+1)) - 1`, e.g. `0x000F` for 3 slots, `0x007F` for 6 slots). Hardware comparators intercept **opcode fetches** (`0x6F51`, `0x8EC0`), not indirect jump-table data reads (`0x78E0`).
- **D04/D06 factory patches (`0x32A–0x35F`, 54 B):** Block 1 (`26 B`) is sent over IPC to the FIS/sub-MCU (patches `$85DA -> LDA $02AA; AND #$1B; JMP $85DD`); Block 2 (`28 B`) patches main-MCU `$8EC0` (`STZ $0CA7; LDA #$03; TSB $0CA8; RTS`) to skip the 6-cycle ADC 6/7 sensor autodetect loop.
- **SW7300 Staging Generator (`build_staging_slot` + `verify_staging_65c02`, live-proven on real A2 clusters):**
  - *Mode 1 (`kompakt`, with BOTH D04/D06 factory patches preserved in exact `100/100 B`):* `26 B` Block 1 untouched + `9 B` Factory Patch 2 + `35 B` 65C02 RPM/Speedo staging on opcode hook **`0x6F51`** (6 ROM slots `$8EC0` & `$6F51`, mask `00 7F`). Uses the ROM's built-in Kl.15-ON countdown timer **`$12E1`** (`0x1E = 30`, decremented every 4 ticks in `0x6F25–0x6F38`, automatically reloaded on every cold boot `0x7140` and quick S-contact restart `0x7180`). Supports a **freely configurable 16-bit endpoint** (auto-calibrated per dump from `(0x118 + 0x0E0) / 2`) and writes **all 4 bytes** (`$12D6`, `$12D7`, `$12DC`, `$12DD`) on both sweep-up and return to `0x0000` (preventing idle-RPM low-byte overshoot and 200–300 /min hang during fast restarts).
  - *Mode 2 (`alle4`, without factory patches):* 4 freely configurable 16-bit endpoints (`RPM, Tank, Temp, Tacho`), auto-calibrated per dump via `calc_a2_staging_targets()` from `0x118`, `0x19C`, `0x155`, `0x0E0`.
  - Both modes support freely editable duration (`0.32–1.92 s`), built-in 65C02 instruction-level self-check (including simulated live-idle quick restart `0x01E5`), and a live Tkinter Canvas 4-gauge simulator + VDO-Editor dual-curve plotter (`a2ecu/gui/tacho_sim.py`).

### Experimental Diesel ECU profiles (`edc15p`, `edc15`, `edc16`)
- `edc15p` covers all Audi A2 TDI engines (`ANY`, `AMF`, `BHC`, `ATL`: `045906019x`, C167 + `AM29F400BT` 512 KB + `24C04` 512 B); `edc15` covers VP37 `1.9 TDI`; `edc16` covers `EDC16U1/U31/U34` (`MPC555/562`, 1–2 MB + `ST95320` 4 KB, BDM fallback). All are marked `experimental=True` until tested against real bench hardware.

## 10. What is proven and what is open

| Topic | MED7.5.11 | 4MV | ME7.1.1 (ST10) / EDC15P+ / EDC16 |
|---|---|---|---|
| K-Line connection (KWP1281 → KWP2000) | **proven** (bench & car) | **proven** (bench & car, `--direkt`) | `[EXPERIMENTAL]` |
| Identification, fault memory, KWP1281 service | **proven** | **proven** | `[EXPERIMENTAL]` |
| Immo3 Channel 50 adaptation (`anlernen.py`) | implemented + simulated | implemented + simulated | `[EXPERIMENTAL]` (note: WFS4a A3 8P uses CAN TP2.0) |
| EEPROM via OBD (read) | **proven** (`0x23` + RAM shadow) | **proven** (`0x2C/0x21`, 918 B, PIN/Immo3) | Offline analysis: ME7 `95P08/95160` (WFS4a verified), EDC15 `24C04`, EDC16 `95320` |
| EEPROM via K-Line (write without opening) | **C167 3-sector helper** (verified on `4628`/`5130` dumps + C167/SimBosch sim, bench test pending) | **proven on hardware** (8 KB helper, Virgin & full 95080 dump) | **ME7 ST10 2-sector helper** (verified on `LP` dumps + ST10/SimBosch sim, `[EXPERIMENTAL]`) |
| Read flash over OBD | **proven** | **proven** (512 KB via `--direkt`) | `[EXPERIMENTAL]` |
| Flash SGO / BIN over OBD | **proven** (incl. chip erase `4628 ↔ 5130` & VW `036906013D`) | **proven** (496 KB `GM 5159 → CA 5949` + Sector 0 boot restore) | ME7 SGO & 64× multipoint verified; OBD write `[EXPERIMENTAL]` |
| Boot mode flash + EEPROM | **proven** | – (not needed) | C167 boot mode (EDC15/ME7 C167); BDM (EDC16) |

Every request and response of every run is in `werkstatt/<ECU>/protokoll/*.jsonl`.

---

## Audi A2 VDO SW7300 Instrument Cluster & FIS Coprocessor (Micronas CDC3207G)

Verified directly against 7 real Audi A2 VDO 93C86 dumps (`8Z0 920 900 N/T`, `930 P`, `931 B/D/G`, `950 J`, SW `D04–D06`) and the 192 KB mask-ROM dump `8Z0 920 931 G` (SW 73.00, 65C02 core + 6 hardware ROM patch cells).

### 1. Complete 93C86 EEPROM Map (`0x000–0x7FF`, 2048 Bytes, 16-bit Little-Endian)

| Offset | Size | Content & Format | Access / Notes |
|---|---|---|---|
| `0x020–0x021` | 2 B | **VCDS Coding** (`U16 LE`, 5-digit decimal: e.g. `08084` FSI, `10084` 1.4, `02070` 1.2 TDI, `16060` 1.4 TDI) | Selects active W-value pair (`0x0B5/B9/BD`) |
| `0x027` | 1 B | **Small-FIS consumption / BC flag:** `0x34` = small FIS without `L/100 km`, `0x35` (Bit 0 = `1`) = enables `L/100 km` line under outside temp (`900 M` D06) / full FIS | Editable (`set_kleines_fis_verbrauch`) |
| `0x042–0x051` | 16 B | **Odometer (`km`):** 8 × inverted `U16 LE` (`~w`), 16 km/step, 2 km fine resolution across the 8 words | **Read-only** in A2-ECU-Tool |
| `0x092–0x093` | 2 B | Engine variant / coding auxiliary word (`00 00` on TDI `931 B`) | Modified on Petrol ↔ Diesel conversion |
| `0x0B0` | 1 B | **Calibration block checksum:** `(~sum(eeprom[0x0B1:0x105])) & 0xFF` (84 B, 100 % verified across all 7 real A2 dumps!) | Auto-updated on W-value & speedo edits |
| `0x0B1–0x0C0` | 16 B | **W-value & pointer K-value (pulses/km):** 4 pairs `(W, Pointer)` as `U16 LE`. Audi A2 factory pairs @ `0x0B5–0x0C0`: `(3673, 3619)`, `(3729, 3674)`, `(3857, 3800)` | Editable via `set_w_wert()` (2000..9999, ±5 % pointer) |
| `0x0C4–0x0D3` | 16 B | **Speedometer X-axis:** 8 × `U16 LE` in `1/16 km/h` (point 0 = `0`, points 1–7 @ `0x0C6–0x0D3`, e.g. `240 km/h` EU / `200 km/h` 1.2 TDI / `150 mph` UK) | Preset & manual editor |
| `0x0D4–0x0E3` | 16 B | **Speedometer Y-axis:** 8 × `U16 LE` stepper steps. **`0x0E0` (`steps_8[6]`)** = printed dial end (`240/200/150`, e.g. `3994–4015`), **`0x0E2` (`steps_8[7]`)** = EU lead end (~`4120–4140`) | Individually factory-calibrated per cluster! |
| `0x108` | 1 B | **Engine type flag:** `0x01` = Petrol, `0x03` = Diesel | Petrol ↔ Diesel preset |
| `0x10C` | 1 B | **Tachometer ID byte:** `0x20` = Petrol, `0x1E` = Diesel | Petrol ↔ Diesel preset |
| `0x10E–0x111` | 4 B | **Tachometer X-axis:** 2 × `U16 LE` RPM breakpoints (`TDI: 2975/4955`, `1.4: 3966/6935`, `1.6 FSI: 3966/7925`) | Petrol ↔ Diesel preset |
| `0x112–0x119` | 8 B | **Tachometer Y-axis:** 4 × `U16 LE` stepper steps (`0x112–0x117` curve points, **`0x118`** = individual dial end, e.g. `3988–4012`) | Individually factory-calibrated per cluster |
| `0x126–0x13D` | 24 B | **Coolant sensor curve:** `0x126–0x131` (6 × `U16 LE` ADC) → `0x132–0x13D` (6 × `U16 LE` `°C × 8`); plus FSI special bytes `0x12A–0x12B`, `0x136`, `0x145` (`FSI: E4 00 / 98 / 98`, else `28 01 / 20 / 20`) | Read/preset |
| `0x13F–0x14A` | 12 B | **Coolant display X-axis:** 6 × `U16 LE` in `°C × 8` (`30, 60, 80, 100/115, 122, 130 °C` OEM plateau; `30, 60, 75, 90, 105, 120 °C` linear) | Plateau ↔ Linear preset & manual editor |
| `0x14B–0x156` | 12 B | **Coolant display Y-axis:** 6 × `U16 LE` stepper steps (**`0x155`** = individual `120 °C` hot end, e.g. `1447–1482`) | Individually factory-calibrated per cluster |
| `0x158–0x15B` | 4 B | **Fuel tank volume / reserve constants:** `34 L: 20 14 00 1C`, `42 L: 20 28 00 30` | Tank preset |
| `0x15E–0x16D` | 16 B | **Fuel sender ADC / Ohm breakpoints:** 8 × `U16 LE` | Tank preset & manual editor |
| `0x16E–0x17D` | 16 B | **Fuel sender → volume (`1/8 L`):** 8 × `U16 LE` (MJ00–02 `34 L` rising `0..160`; MJ03+ `42 L` & `1.2 TDI 34 L` inverted/falling `336..0` / `160..0`) | Tank preset & manual editor |
| `0x180–0x18F` | 16 B | **Fuel volume (`1/8 L`) → gauge X-axis:** 8 × `U16 LE` (`34 L: 0..160`, `42 L: 0..336`) | Tank preset & manual editor |
| `0x190–0x19F` | 16 B | **Fuel gauge Y-axis:** 8 × `U16 LE` stepper steps (**`0x19C`** = individual `Full` end, e.g. `1463–1501`) | Individually factory-calibrated per cluster |
| `0x1D4–0x1D5` | 2 B | **Configuration word / Radio clock (Funkuhr):** Bit 5 (`0x20`) in `0x1D4` enables the DCF77 radio clock software (`0x42` off → `0x62` on; requires receiver hardware) | Editable (`set_funkuhr`) |
| `0x1DE` | 1 B | **VCDS Adaptation Channel 19 (`?xxxx`):** copied to RAM `$0862`. Bits 6 (`0x40`) and 3 (`0x08`) are **completely unused** in the entire 192 KB A2 ROM → used for live VCDS switching (`0xxxx` Off / `1xxxx` 2-needle / `2xxxx` 4-needle / `3xxxx` 4-needle + illumination) | Editable (`set_kanal19_mode`) |
| `0x32A–0x585` | 604 B | **SW7300 Dual-Block ROM-Patch Window** (`B1:$AF5D–$B1BF`, ROM payload limit `0x0254` = 596 B → RAM `$1061–$12BC`, right below `$12BD/$12BE` status flags). See Section 2 below! | **Block 1** = FIS Coprocessor patch (`0x32A–0x343`, 26 B on D04/D06); **Block 2** = Main MCU patch (`0x344–0x585`, up to 578 B) |
| `0x38E–0x681` | 756 B | Identical across all 7 verified A2 dumps (D04–D06, Petrol/Diesel, FIS/no-FIS); `0x360–0x585` is freely usable by Block 2 up to `0x585`, while `0x586–0x681` stays untouched | Keep `0x586+` untouched |
| `0x682–0x70F` | 142 B | Cluster-specific counters, service/adaptation & runtime data | Untouched |
| `0x718–0x724` | 13 B | **Part number + SW version** (ASCII without `920`, e.g. `8Z0931G W1D04`) | Read-only |
| `0x726–0x74F` | 42 B | **Immo3-ID** (`AUZ7Z0…`, 3 × 14 bytes identical) | **Read-only** |
| `0x750–0x7AA` | 91 B | **Immo3 key table & key count** | **Read-only** |
| `0x7AB–0x7AD` | 3 B | **Immo3 status mode** (3 × identical byte, 11 B before VIN: `0x04` = New / Mode 4, `0x06` = Adapted / Mode 6) | **Read-only** |
| `0x7B6–0x7C6` | 17 B | **VIN (`FIN`, 17 ASCII chars)** | **Read-only** |
| `0x7E2–0x7E7` | 6 B | **WFS3 PIN / SKC (Login):** 3 × `U16 LE` identical (e.g. `0D 09` = `02317`) | **Read-only** |

### 2. Dual-Block SW7300 ROM-Patch Engine (`0x32A–0x585` → RAM `$1061–$12BC`)

Disassembly of Bank 1 (`$AF5D–$B1BF`) proved that `0x32A` is **not** a single flat buffer, but a **two-block container** serving **both** 65C02 MCUs inside the cluster:

1. **Block 1 — FIS Coprocessor Patch (starts at `0x32A`, loaded into RAM `$1061–$112C`):**
   - Bank 1 `$AF5D` reads the 4-byte header from EEPROM `0x32A` (word addr `0x0195`) into `$1061–$1064`, validates/loads Block 1 via `$B0AB` into `$1065–$112C` (max. 200 B), and **`$B028` transmits it over UART0 to the FIS Coprocessor via `obj 0x51` (4 B header) + `obj 0x52–0x5B` (up to `10 × 20 B`)**!
   - On all A2 `D04/D06` dumps (`931G`, `930P`, `931D`, `931B`, `900T`), Block 1 (`0x32A–0x343`, 26 B) contains **Factory Patch 1** — genuine **65C02 code** proving that the FIS Coprocessor itself is also a 65C02 Micronas MCU with the identical SW7300 ROM-patch engine:
     ```
     C9 0E 08 00  AD AA 02 29 1B 4C DD 85  00 85 DA 4C  00 85 DB DC  00 85 DC 11  00 0F
     -> FIS ROM 0x00:85DA patched to JMP $11DC: LDA $02AA; AND #$1B; JMP $85DD (3 cells)
     ```
   - On `D05` clusters without FIS (`900N`, `950J`), `0x32A–0x32D` is `00 00 00 00` (empty Block 1, length 0).
2. **Block 2 — Main MCU (`CDC3207G`) Patch (starts immediately after Block 1: `0x344` on D04/D06, or `0x32E` if Block 1 is empty):**
   - Loaded into Main MCU RAM starting at `$1061 + len(Block 1)` (`$107B` on D04/D06, `$1065` without Block 1), up to `0x585` (`$12BC`).
   - Bank 1 `$B052` programs up to **6 hardware ROM-patch comparator cells** via `$1E66/$1E68/$1E69` (each cell replaces 1 single byte in mask ROM!).
   - On `D04/D06`, Block 2 (`0x344–0x35F`, 28 B) contains **Factory Patch 2** (`3 cells`: `0x00:8EC0 -> JMP $107F`: `STZ $0CA7; LDA #$03; TSB $0CA8; RTS`).
   - **Record binary format (identical for Block 1 & Block 2):**
     `[B0: checksum] [B1: (num_cells << 2) | 2] [code_len_lo] [code_len_hi] [code (even len)] [num_cells × (bank, addr_hi, addr_lo, val)] [enable_mask_hi] [enable_mask_lo]`,
     where `B0 = sum(bytes[1:]) & 0xFF` (XOR `0xFF` if equal to `B1`) and `enable_mask = (1 << (num_cells + 1)) - 1` (`0x000F` for 3 cells, `0x003F` for 5 cells, `0x007F` for 6 cells, written to `$1E69/$1E68` by `B1:$B09A`).
   - **Native FIS Text Pipe via Block 1 + `obj 0x5B` (`Main MCU $1119–$112C` → `FIS Coprocessor $1290–$12A3`):**
     - `obj 0x5B` (the last 20-byte chunk of the FIS patch transfer) acts as a native UART0 text tunnel (`LDA #$5B; JSR $37BD`) supporting both **1-line overlays** (`~C<8 chars>\0` @ `$1119–$1123`: `FIS unten`, `FIS oben`, `Kleines FIS`) and **2-line custom Bordcomputer pages** (`~P0208<10 chars>\0` @ `$1119–$1129` + Y-coord `$112B` = `0x33` top / `0x3F` bottom + BC page `$112C` = `5..7` behind OEM BC pages `0..4`, flipped with the wiper stalk `$023B`!).
     - Supported Block-1 variants: **`931 B / G / D / P` (D04)** (preserves Factory Patch 1 `B0:$85DA`), **`930 N` (D06)** (preserves `930 N` Factory Patch 1 `B0:$DAA8/$D97E`), and **`900 M` (D06)** (`B3:$5BDE=00` + optional `B1:$83C7=$1263` for `L/100 km` redraw). All preserve red/yellow FIS warning priority.
   - **1-Cell High-Byte Hooks in `vdo_a2_patcher.py`** (keeping all 3 cells of Factory Patch 2 intact → max. `6/6` hardware cells!):
     - `0x7297 -> 0x11` (**1 cell**): `JSR $7733` → `JSR $1133` (4-needle staging, Kanal 19, end pause, Oil temp on coolant needle)
     - `0xA6AF -> 0x11` (**1 cell**): `JSR $AA4B` → `JSR $114B` (Trip-LCD / FIS text / 2-line BC pages, illumination/fade/warmup/shift-light, GRA `tgr:` MFA `$0C8C/$0C87`, indicator-lamp sweep via IPC `ch=2 cmd=0x0F [0x95, 0xFF, 0xFF]`, or FIS-RPC-Probe)
     - `0x4004 -> 0x70 / 0xB1` (**1 cell, optional**): remaps unused AWD CAN-Slot 11 (`0x58`) to `0x380` IAT (`0x70`) or `0x588` Boost (`0xB1`).

### 3. Stepper Calibration, Motor Ordering & Verified Main-MCU RAM / FullCAN Map

- **Stepper hardware register order (`$12D6–$12DD`, 4 × `U16 LE`, ROM `$7743` adds `+0x15` = +21 zero offset):**
  - Motor 0 (`$12D6`): **RPM** (factory dial end @ EEPROM `0x118`, e.g. `3988–4012`)
  - Motor 1 (`$12D8`): **Fuel** (factory dial end @ EEPROM `0x19C`, e.g. `1463–1501`)
  - Motor 2 (`$12DA`): **Coolant temp** (factory dial end @ EEPROM `0x155`, e.g. `1447–1482`)
  - Motor 3 (`$12DC`): **Speed** (factory printed dial end @ EEPROM `0x0E0`, e.g. `3988–4015`; `0x0E2` lies ~10 km/h past dial end due to EU speedometer lead).
- **Kl.15-ON restart safety (`$12E1`):** ROM `$7140/$7180` loads `$12E1 = 0x1E` (30 ticks) on every Kl.15 transition (`0 -> 1`). Using `$12E1` prevents needle overshoot during fast S-contact engine restarts.
- **Verified Main-MCU RAM & FullCAN Mailboxes:**
  - `$63` Bit 6 (`$40`): Kl.15 ignition ON; `$0287` Bit 2 (`$04`): trip-reset button
  - `$9C/$9D/$9E/$9F`: 4-digit right trip 7-segment LCD (`0–9`, `A`=blank, `B`=`-`, `C`=`A`, `D`=`E`, `E`=`F`, `F`=`P`, `$9F` Bit 2 = decimal point)
  - `$0862`: VCDS Channel 19 mirror (from EEPROM `0x01DE`)
  - `$0CD4/$1F50` & `$0CD6/$1F51`: pointer & dial backlight PWM (OEM dimmer Kl.58d `$0F83` / `$0CD6` always takes priority)
  - `$0CD8`: oil temp (`raw - 60 °C`); `$0AEE`: real coolant temp (`raw × 0.75 - 48 °C`, CAN `0x288` B1); `$0A9F` bits 0–6: fuel liters; `$0C85`/`$0F16`: outside temp (`raw / 2 - 50.0 °C`, FIS max `+77.5 °C`)
  - **FullCAN Mailboxes (ROM `B1:$0196` loads `$3FF9..$4007` in reverse order `$0A1C = 16 - $0A1B` into `$1B20..$1BD0`):**
    - Mailbox `$1B30` (`CAN 0x280`, `mMotor_1`): data `$1B36–$1B3D` → **`$1B3B`** = Byte 5 pedal position (`raw × 100 / 250 %`)
    - Mailbox `$1B40` (`CAN 0x288`, `mMotor_2`): data `$1B46–$1B4D` → **`$1B4A`** = Byte 4 `MO2_GRA_Soll` (`raw × 1.28125 km/h`), plus `$0AEF`/`$1B48` Bits 6–7 (`MO2_Sta_GRA`) & `$0AFF` Bit 4 (`0x10`) timeout flag!
  - `$0C8C/$0C8D` + `$0C87` Bit 1 (`0x02`): native FIS MFA numeric speed & `km/h` unit flag (used by `tgr:` for native GRA speed in full FIS with 0 extra ROM cells; fallback `JMP $A406` restores outside temp `$0C85`)
  - `$4D/$4E`: 16-bit cumulative fuel consumption counter (delta over 147 ticks ≈ 1.15 s divided by 32 yields `0.0–25.4 l/h`)
  - `$0AF1`: engine load (`%`, CAN `0x280` B1); `$0AF3`: RPM high byte (`× 64 /min`); `$0328/$0338`: real/displayed speed (`× 1/16 km/h`)
  - `$0AEB`: CAN-Slot 11 (after `0x4004` remap: IAT `0x380` or Boost `0x588`); `$0AFF`: CAN timeout flags.

### 4. ROM Banking (`$1F0F`)

| File Offset | Bank | CPU Address | Main Contents |
|---|---|---|---|
| `0x00000–0x07FFF` | 0 (fixed) | `$2000–$7FFF` | Stepper task (`$6F51`, `$7297`/`$7733`), UART0 ISR & IPC RPC TX/RX (`$38FA`, `$3D59`, `$3E92`), FullCAN RX (`$31F5`) |
| `0x08000–0x0FFFF` | 1 | `$8000–$FFFF` | Dual-block EEPROM patch loader (`$AF5D–$B1BF`: Block 1 `0x32A` -> FIS `$1061`, Block 2 -> Main MCU + `$1E66/$1E68/$1E69` cells) |
| `0x10000–0x17FFF` | 2 | `$8000–$FFFF` | FIS UART0 sync driver (`$A290–$A780`), 92-object table (`$D441`), VDO IPC RPC slave dispatcher (`$D9AD`), factory RPC caller (`$A7AD`) |
| `0x18000–0x1FFFF` | 3 | `$8000–$FFFF` | KWP1281 diagnostic stack (no passthrough to UART0 / FIS IPC) |

### 5. FIS Inter-Processor Link (Hardware UART0 `$1F64–$1F68`)

- The Main MCU (`CDC3207G`) communicates with the separate FIS graphic coprocessor over dedicated hardware **UART0** (`$1F64–$1F68`, baud divisor `0x0019` active / `0x0AAB` standby). K-Line runs on separate timer-compare registers (`$1F6E/$1F72`).
- **KWP1281 has zero passthrough** to UART0 / `$8C/$8D` — `kw1281test` can only read the Main MCU's RAM/ROM/EEPROM directly, never the FIS coprocessor.
- **92-Object FIS Sync Table (`$D441`, 8 B/entry, queued via `JSR $37BD`):**
  - **12 cyclic Main->FIS telemetry objects (`B2:$A290–$A780`):**
    `0x20` (`$0EFF`, master flags), `0x24` (`$0F32`, chimes/events), `0x30` (`$0F55`, trip/status), `0x31` (`$0F5E`, speed `$0338/$0339` & MFA), `0x32` (`$0F67`, consumption/RPM), `0x33` (`$0F70`, clock/date/service), `0x34` (`$0F79`, gear/3L), `0x38` (`$0F1D`, MFA switches), `0x3B` (`$0F43`, check-control), `0x3C` (`$0F08`, fuel/range), `0x4C` (`$0FB0`, Comfort-CAN doors from `0x541/0x543/0x545`), `0x4F` (`$0F11`, outside temp at `$0F16` <- `$0C85`, `raw/2 - 50.0 °C`).
  - **17 boot calibration objects (`B2:$C5EE–$C634`):** `0x40–0x50` (`$06EC`, `$0F8F`, `$09DA`, `$0705`, `$0858–$0937`).
  - **FIS Coprocessor Patch Loader (`0x51–0x5B`, `$1061–$112C`):** Bank 1 `$AF5D` loads EEPROM `0x32A` Block 1 into `$1061–$112C`, and `$B028` forwards `obj 0x51` (4-byte header) + `obj 0x52–0x5B` (up to `10 × 20 B = 200 B`) over UART0 to the FIS coprocessor.
  - **Radio/Navi 2×8 top-line ASCII text (`CAN 0x261/0x263/0x661` / 3LB):** None of the 92 Main-MCU UART0 objects carry ASCII text lines — the upper radio/navi text lines, pixel framebuffer, fonts, and warning icons are owned directly by the FIS coprocessor.

### 6. VDO IPC RPC Engine (`$8C/$8D`) & Read-Only FIS Probe Patch

- Asynchronous RPC descriptor (10 bytes, queued atomically into `$8C/$8D` with IRQ mask `$6B/$1F20 = $1B -> $1F`):
  `+0 state (01=TX ready, 02=waiting RX, 04=OK, 05=ERR)`, `+1 err/NRC`, `+2 cmd (0x00..0x0F)`, `+3 chan (0x02 = FIS coprocessor, verified via B2:$A7AD)`, `+4 tx_len -> rx_len`, `+5 max_rx`, `+6..+7 tx_ptr`, `+8..+9 rx_ptr`.
- Verified VDO IPC command table (`B2:$D9AD`): `0x00` Ident (TX 0 B -> 6 B), `0x04` ReadMem24 (`[len, bank, addr_hi, addr_lo]`), `0x08` ReadMem16 (`[len, addr_hi, addr_lo]`), `0x05/0x09` WriteMem, `0x0F` control/lamp test (`Sub 0x95`: TX `[0x95, lo, hi]` lights indicator-lamp bitmask during needle sweep via `JSR $6EB5`/`$6EAD`, TX `[0x95]` releases back to normal).
- `vdo_a2_patcher.build_fis_rpc_probe_patch()` builds a 65C02-verified, strictly read-only SW7300 Block-2 probe (preserving both A2 factory ROM patches via 1-cell hook `0xA6AF -> 0x11`) that executes 4 probes on channel `0x02` (`cmd 0x00`, `cmd 0x04 @ $00:2000`, `cmd 0x04 @ $00:0000`, `cmd 0x08 @ $0000`) and stores the 68-byte result block at RAM `$1270–$12B3` (`"FIS"` + count + 4 × 16 B slots) for readout via `kw1281test /dev/ttyUSB0 10400 17 DumpMem 0x1270 68`.
