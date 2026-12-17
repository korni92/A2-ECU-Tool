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
- [9. What is proven and what is open](#9-what-is-proven-and-what-is-open)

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

## 9. What is proven and what is open

| Topic | MED7.5.11 | 4MV |
|---|---|---|
| K-Line connection (KWP1281 → KWP2000) | proven (bench and car) | **proven in a car** (30.11.2026) |
| Identification, fault memory read/clear | proven | **proven in a car** |
| EEPROM via OBD | proven (pages may be refused) | – |
| Read flash over OBD | proven (identical to boot mode dump) | implemented, untested |
| Flash SGO over OBD | proven (safe and fast mode) | implemented, untested |
| Complete BIN over OBD (changes only / all) | proven | – |
| Complete BIN over OBD with chip erase (incl. boot area, version change 4699 → 5130 → 4628) | **proven** (12.12.2026) | – |
| VW 036906013D (0261S01004) with A2 software in an A2 | **proven** (coding ok, no faults) | – |
| SGO with the built-in template | blocks identical to the original-template SGO; flashing still to be confirmed | – |
| Boot mode flash + EEPROM read/write | proven | – |
| Finalizing / forced finalizing after read | proven | – |

Every request and response of every run is in `werkstatt/<ECU>/protokoll/*.jsonl`.
