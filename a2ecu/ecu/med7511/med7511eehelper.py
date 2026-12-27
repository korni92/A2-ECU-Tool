"""Bosch MED7.5.11 (Infineon C167) 95040-EEPROM-Helfer ueber K-Line (ohne Oeffnen / ohne Bootmode).

Prinzip (wie beim 4MV 8-KB-Helfer, aber direkt am Schreibtisch ohne --direkt-Timing-Trick):
  1. Phase 1: Nur der App-Einstiegs-Sektor (0x8D0000, plus Multipoint/Main-ROM-Summe in 0x81/0x8F)
     wird per normalem MED7-OBD-Flash mit einem kleinen C167-Helfer + 512-Byte-Ziel-EEPROM
     geflasht. Der Bootbereich 0x800000-0x80FFFF bleibt zu 100 % unberuehrt!
     Alle 71 Pruefsummen inkl. ROMSYS stimmen (med7511chk.check == True).
  2. Neustart (12 V aus/an): Bootloader prueft ROMSYS (ok) und springt ueber 0x808000 in unseren
     C167-Helfer. Der Helfer:
       - initialisiert P4.7 (95040 CS), P3.8/9/13 (SSC) & SSCCON=0x4637 / SSCBR=0x001F
         (exakt wie im MED7-Bootloader 0xCAE0-0xCB14),
       - vergleicht jede der 32 16-Byte-Seiten (0x000-0x1FF) per 95040-READ,
       - schreibt NUR abweichende Seiten (WREN 0x06 + WRITE 0x02/0x0A + WIP-Polling + Ruecklesetest),
       - setzt 0xE2BA = 0x55 und springt direkt via JMPS 00:7880 in den MED7-KWP2000-Bootloader!
     Idempotent: Bei erneutem Neustart vor Phase 2 stimmen alle 32 Seiten bereits -> 0 Schreibvorgaenge,
     direkter Sprung in den Bootloader.
  3. Phase 2: Original-Flash per normalem MED7-OBD-Flash zurueckspielen (nur die 3 geaenderten
     64-KB-Sektoren werden geschrieben) und abschliessen (33 C5 -> 0x1E8 = 0x00).

Hardware-Fakten (aus 036906013F 4628 & 5130 Bootloader verifiziert - 0x0000-0x7FFF & 0x8040-0xDAFF identisch):
  - Bootloader-Einstieg in App: 0x7844 liest 32-Bit-Zeiger aus 0x808000 (4628: 0x8D7AB0, 5130: 0x8DABD0)
  - Bootloader-Direkteintritt:  0xE2BA = 0x55, JMPS 0x00:0x7880 (identisch zu ROMSYS-Fehlerpfad 0x7574)
  - 95040 Chip Select:          P4.7 (BCLR 0xE4 / BSET 0xE4, DP4.7 = 0xE5)
  - C167 SSC SPI:               SSCCON = 0xFFB2 (SFR 0xD9), SSCTB = 0xF0B0, SSCRB = 0xF0B2, SSCBR = 0xF0B4
"""
import struct

from a2ecu.ecu.med7511 import med7511chk

FLASH_BASE = 0x800000
FLASH_SIZE = 0x100000
EEPROM_SIZE = 512
BOOT_END = 0x10000
BOOTLOADER_ENTRY_SEG = 0x00
BOOTLOADER_ENTRY_OFF = 0x7880
BOOTLOADER_FLAG_ADDR = 0xE2BA
BOOTLOADER_FLAG_STAY = 0x55


# --------------------------------------------------------------------------- C167 Mini-Assembler (nur verifizierte Opcodes)

class _C167Asm:
    """Kleiner, deterministischer C167-Assembler fuer den 95040-Helfer (alle Opcodes gegen MED7-Binary geprueft)."""

    def __init__(self, base_off: int):
        self.base_off = base_off
        self.buf = bytearray()
        self.labels = {}
        self.fixups = []  # (pos, kind, label)

    @property
    def pc(self) -> int:
        return self.base_off + len(self.buf)

    def label(self, name: str):
        self.labels[name] = self.pc

    def emit(self, *bs):
        self.buf.extend(bs)

    def srvwdt(self):
        self.emit(0xA7, 0x58, 0xA7, 0xA7)

    def nop(self):
        self.emit(0xCC, 0x00)

    def bset(self, bitaddr: int, bitpos: int):
        self.emit((bitpos << 4) | 0x0F, bitaddr)

    def bclr(self, bitaddr: int, bitpos: int):
        self.emit((bitpos << 4) | 0x0E, bitaddr)

    def extr1(self):
        self.emit(0xD1, 0x80)

    def exts_rn_1(self, rn: int):
        self.emit(0xDC, rn & 0x0F)

    def mov_rn_imm4(self, rn: int, imm4: int):
        self.emit(0xE0, ((imm4 & 0x0F) << 4) | (rn & 0x0F))

    def mov_rn_imm16(self, rn: int, imm16: int):
        self.emit(0xE6, 0xF0 | (rn & 0x0F), imm16 & 0xFF, (imm16 >> 8) & 0xFF)

    def mov_rn_rm(self, dst: int, src: int):
        self.emit(0xF0, ((dst & 0x0F) << 4) | (src & 0x0F))

    def movbz_rn_rl(self, rn: int, rl_idx: int):
        # rl_idx: RL0=0, RL1=2, RL2=4, RL3=6, RL4=8, RL5=A, RL6=C, RL7=E
        self.emit(0xC0, ((rl_idx & 0x0F) << 4) | (rn & 0x0F))

    def movb_rl4_imm8(self, imm8: int):
        self.emit(0xE7, 0xF8, imm8 & 0xFF, 0x00)

    def mov_mem16_rn(self, addr16: int, rn: int):
        self.emit(0xF6, 0xF0 | (rn & 0x0F), addr16 & 0xFF, (addr16 >> 8) & 0xFF)

    def movb_mem16_rl4(self, addr16: int):
        self.emit(0xF7, 0xF8, addr16 & 0xFF, (addr16 >> 8) & 0xFF)

    def movb_rl4_mem16(self, addr16: int):
        self.emit(0xF3, 0xF8, addr16 & 0xFF, (addr16 >> 8) & 0xFF)

    def movb_rl_ind(self, rl_idx: int, ptr_rn: int):
        self.emit(0xA9, ((rl_idx & 0x0F) << 4) | (ptr_rn & 0x0F))

    def and_sfr_imm16(self, sfr_short: int, imm16: int):
        self.emit(0x66, sfr_short & 0xFF, imm16 & 0xFF, (imm16 >> 8) & 0xFF)

    def and_rn_imm4(self, rn: int, imm4: int):
        self.emit(0x68, ((rn & 0x0F) << 4) | (imm4 & 0x0F))

    def or_rn_imm4(self, rn: int, imm4: int):
        self.emit(0x78, ((rn & 0x0F) << 4) | (imm4 & 0x0F))

    def add_rn_imm4(self, rn: int, imm4: int):
        self.emit(0x08, ((rn & 0x0F) << 4) | (imm4 & 0x0F))

    def add_rn_imm16(self, rn: int, imm16: int):
        self.emit(0x06, 0xF0 | (rn & 0x0F), imm16 & 0xFF, (imm16 >> 8) & 0xFF)

    def add_rn_rm(self, dst: int, src: int):
        self.emit(0x00, ((dst & 0x0F) << 4) | (src & 0x0F))

    def shr_rn_imm4(self, rn: int, cnt: int):
        self.emit(0x7C, ((cnt & 0x0F) << 4) | (rn & 0x0F))

    def shl_rn_imm4(self, rn: int, cnt: int):
        self.emit(0x5C, ((cnt & 0x0F) << 4) | (rn & 0x0F))

    def cmp_rn_imm4(self, rn: int, imm4: int):
        self.emit(0x48, ((rn & 0x0F) << 4) | (imm4 & 0x0F))

    def cmp_rn_imm16(self, rn: int, imm16: int):
        self.emit(0x46, 0xF0 | (rn & 0x0F), imm16 & 0xFF, (imm16 >> 8) & 0xFF)

    def cmpb_rl4_rl5(self):
        self.emit(0x41, 0x8A)

    def jb(self, bitaddr: int, bitpos: int, label: str):
        pos = len(self.buf)
        self.emit(0x8A, bitaddr, 0x00, (bitpos << 4) & 0xF0)
        self.fixups.append((pos, "jbit", label))

    def jnb(self, bitaddr: int, bitpos: int, label: str):
        pos = len(self.buf)
        self.emit(0x9A, bitaddr, 0x00, (bitpos << 4) & 0xF0)
        self.fixups.append((pos, "jbit", label))

    def jmpr(self, cc: int, label: str):
        # cc: 0x0=UC, 0x2=EQ/Z, 0x3=NE/NZ, 0x8=ULT/C, 0x9=UGE/NC
        pos = len(self.buf)
        self.emit((cc << 4) | 0x0D, 0x00)
        self.fixups.append((pos, "jmpr", label))

    def calla(self, label: str):
        pos = len(self.buf)
        self.emit(0xCA, 0x00, 0x00, 0x00)
        self.fixups.append((pos, "abs16", label))

    def ret(self):
        self.emit(0xCB, 0x00)

    def jmps(self, seg: int, addr16: int):
        self.emit(0xFA, seg & 0xFF, addr16 & 0xFF, (addr16 >> 8) & 0xFF)

    def finish(self) -> bytes:
        for pos, kind, lbl in self.fixups:
            if lbl not in self.labels:
                raise KeyError(f"Unbekanntes C167-Label: {lbl}")
            target = self.labels[lbl]
            if kind == "jmpr":
                next_pc = self.base_off + pos + 2
                delta = (target - next_pc) // 2
                if not (-128 <= delta <= 127):
                    raise ValueError(f"JMPR-Distanz zu {lbl} ausserhalb [-128..127]: {delta}")
                self.buf[pos + 1] = delta & 0xFF
            elif kind == "jbit":
                next_pc = self.base_off + pos + 4
                delta = (target - next_pc) // 2
                if not (-128 <= delta <= 127):
                    raise ValueError(f"JB-Distanz zu {lbl} ausserhalb [-128..127]: {delta}")
                self.buf[pos + 2] = delta & 0xFF
            elif kind == "abs16":
                self.buf[pos + 2] = target & 0xFF
                self.buf[pos + 3] = (target >> 8) & 0xFF
        return bytes(self.buf)


def build_helper_blob(helper_off: int, seg: int, target_eeprom: bytes) -> tuple:
    """Erzeugt (blob_bytes, table_off) fuer den C167-95040-Helfer ab (seg : helper_off)."""
    if len(target_eeprom) != EEPROM_SIZE:
        raise ValueError(f"MED7-95040-Ziel-EEPROM muss exakt {EEPROM_SIZE} Byte gross sein")
    # Tabelle beginnt exakt 384 Byte nach helper_off (gerade & reichlich Platz fuer ~304 B Code)
    code_slot = 0x180
    table_off = helper_off + code_slot

    a = _C167Asm(helper_off)
    a.srvwdt()

    # 1. Pins & SSC initialisieren (identisch zu MED7 Bootloader 0xCAE0-0xCB14)
    # P4.7 (CS) = 1, DP4.7 = 1 (Output)
    a.bset(0xE4, 7)
    a.bset(0xE5, 7)
    a.nop()
    # P3.8 (MRST/MISO) = 1, DP3.8 = 0 (Input), ODP3.8 = 1
    a.bset(0xE2, 8)
    a.bclr(0xE3, 8)
    a.extr1()
    a.bset(0xE3, 8)
    # P3.9 (MTSR/MOSI) = 1, DP3.9 = 1 (Output), ODP3.9 = 0
    a.bset(0xE2, 9)
    a.bset(0xE3, 9)
    a.extr1()
    a.bclr(0xE3, 9)
    # P3.13 (SCLK) = 1, DP3.13 = 1 (Output), ODP3.13 = 0
    a.bset(0xE2, 13)
    a.bset(0xE3, 13)
    a.extr1()
    a.bclr(0xE3, 13)
    # SSC Konfig: SCLK low, SSC aus, SSCCON = 0x4637, SSCBR = 0x001F (konservativ), SSC ein, SCLK high
    a.bclr(0xE2, 13)
    a.bclr(0xD9, 15)
    a.mov_rn_imm16(12, 0x4637)
    a.mov_mem16_rn(0xFFB2, 12)
    a.mov_rn_imm16(13, 0x001F)
    a.mov_mem16_rn(0xF0B4, 13)
    a.bset(0xD9, 15)
    a.bset(0xE2, 13)

    # 2. Schleife ueber alle 32 Seiten (R7 = 0, 16, ..., 496; R10 = Flash-Segment der Tabelle)
    a.mov_rn_imm16(10, seg)
    a.mov_rn_imm4(7, 0)

    a.label("page_loop")
    a.cmp_rn_imm16(7, EEPROM_SIZE)
    a.jmpr(0x9, "all_done")          # cc_UGE -> fertig!
    a.mov_rn_imm4(8, 0)              # R8 = Versuch 0..3

    a.label("try_loop")
    a.srvwdt()
    a.calla("wait_wip")

    # 2a. Seite R7 lesen und gegen Ziel-Tabelle pruefen (R11 = 0 wenn komplett gleich)
    a.mov_rn_imm4(11, 0)
    a.bclr(0xE4, 7)                  # CS = LOW
    # READ-Befehl: 0x03 | ((R7 >> 8) << 3)
    a.mov_rn_rm(12, 7)
    a.shr_rn_imm4(12, 8)
    a.shl_rn_imm4(12, 3)
    a.or_rn_imm4(12, 0x03)
    a.calla("spi_xfer")
    a.mov_rn_rm(12, 7)               # Low-Byte Adresse (R7 & 0xFF)
    a.calla("spi_xfer")
    # 16 Bytes vergleichen: R6 = table_off + R7, R9 = 0..15
    a.mov_rn_rm(6, 7)
    a.add_rn_imm16(6, table_off)
    a.mov_rn_imm4(9, 0)

    a.label("cmp_loop")
    a.mov_rn_imm4(12, 0)
    a.calla("spi_xfer")              # RL4 = gelesenes 95040-Byte
    a.exts_rn_1(10)
    a.movb_rl_ind(0xA, 6)            # RL5 = Ziel-Byte [seg:R6]
    a.cmpb_rl4_rl5()
    a.jmpr(0x2, "cmp_eq")            # cc_EQ -> gleich
    a.mov_rn_imm4(11, 1)             # Unterschied gefunden!
    a.label("cmp_eq")
    a.add_rn_imm4(6, 1)
    a.add_rn_imm4(9, 1)
    a.cmp_rn_imm16(9, 16)
    a.jmpr(0x8, "cmp_loop")          # cc_ULT -> weiter
    a.bset(0xE4, 7)                  # CS = HIGH

    # Falls Seite bereits 100 % identisch -> naechste Seite (0 Schreibvorgaenge!)
    a.cmp_rn_imm4(11, 0)
    a.jmpr(0x2, "next_page")
    a.cmp_rn_imm4(8, 4)              # max 4 Versuche pro Seite
    a.jmpr(0x9, "next_page")

    # 2b. Seite R7 schreiben: WREN (0x06), dann WRITE (0x02/0x0A) + 16 Bytes
    a.calla("wait_wip")
    a.bclr(0xE4, 7)                  # CS = LOW
    a.mov_rn_imm4(12, 0x06)          # WREN
    a.calla("spi_xfer")
    a.bset(0xE4, 7)                  # CS = HIGH
    a.nop()
    a.nop()

    a.bclr(0xE4, 7)                  # CS = LOW
    a.mov_rn_rm(12, 7)
    a.shr_rn_imm4(12, 8)
    a.shl_rn_imm4(12, 3)
    a.or_rn_imm4(12, 0x02)           # WRITE (0x02 / 0x0A)
    a.calla("spi_xfer")
    a.mov_rn_rm(12, 7)               # Low-Byte Adresse
    a.calla("spi_xfer")

    a.mov_rn_rm(6, 7)
    a.add_rn_imm16(6, table_off)
    a.mov_rn_imm4(9, 0)
    a.label("wr_loop")
    a.exts_rn_1(10)
    a.movb_rl_ind(0x8, 6)            # RL4 = Ziel-Byte [seg:R6]
    a.movbz_rn_rl(12, 0x8)           # R12 = zero_extend(RL4)
    a.calla("spi_xfer")
    a.add_rn_imm4(6, 1)
    a.add_rn_imm4(9, 1)
    a.cmp_rn_imm16(9, 16)
    a.jmpr(0x8, "wr_loop")
    a.bset(0xE4, 7)                  # CS = HIGH -> startet 95040-Internschreiben (~5 ms)

    a.calla("wait_wip")
    a.add_rn_imm4(8, 1)
    a.jmpr(0x0, "try_loop")          # Ruecklesetest!

    a.label("next_page")
    a.add_rn_imm16(7, 16)
    a.jmpr(0x0, "page_loop")

    # 3. Fertig -> SPI sauber aus, Bootloader-Flag 0xE2BA = 0x55, direkt in MED7-Bootloader 00:7880!
    a.label("all_done")
    a.bset(0xE4, 7)                  # CS = HIGH
    a.bclr(0xD9, 15)                 # SSC aus
    a.srvwdt()
    a.movb_rl4_imm8(BOOTLOADER_FLAG_STAY)
    a.movb_mem16_rl4(BOOTLOADER_FLAG_ADDR)
    a.jmps(BOOTLOADER_ENTRY_SEG, BOOTLOADER_ENTRY_OFF)

    # ---- Unterprogramm wait_wip: pollt 95040 RDSR (0x05) bis Bit 0 (WIP) == 0 ----
    a.label("wait_wip")
    a.srvwdt()
    a.bclr(0xE4, 7)
    a.mov_rn_imm4(12, 0x05)          # RDSR
    a.calla("spi_xfer")
    a.mov_rn_imm4(12, 0x00)
    a.calla("spi_xfer")              # RL4 = Statusregister
    a.bset(0xE4, 7)
    a.movbz_rn_rl(4, 0x8)
    a.and_rn_imm4(4, 0x01)
    a.cmp_rn_imm4(4, 0)
    a.jmpr(0x3, "wait_wip")          # cc_NE -> noch beschaeftigt
    a.ret()

    # ---- Unterprogramm spi_xfer: sendet R12 (Low-Byte) ueber SSC, liefert RX in RL4 ----
    a.label("spi_xfer")
    a.and_sfr_imm16(0xD9, 0xF0FF)    # Fehlerbits loeschen (SSCCON)
    a.bclr(0xBA, 7)                  # SSCRIC.7 (SSCRIR) loeschen vor Start
    a.bclr(0xBB, 7)                  # SSCEIC.7 (SSCEIR) loeschen
    a.mov_rn_rm(4, 12)
    a.movbz_rn_rl(4, 0x8)
    a.mov_mem16_rn(0xF0B0, 4)        # SSCTB = R4 -> startet 8-Bit-SPI-Transfer
    a.nop()
    a.nop()
    a.label("spi_rxwait")
    a.srvwdt()
    a.jnb(0xBA, 7, "spi_rxwait")     # warten bis SSCRIC.7 (RX komplett!) == 1
    a.label("spi_busy")
    a.srvwdt()
    a.jb(0xD9, 12, "spi_busy")       # zusaetzlich warten bis SSCCON.12 (SSCBSY) == 0
    a.movb_rl4_mem16(0xF0B2)         # RL4 = SSCRB
    a.ret()

    code = a.finish()
    if len(code) > code_slot:
        raise ValueError(f"C167-Helfercode zu gross ({len(code)} > {code_slot} Byte)")
    blob = code + (b"\xFF" * (code_slot - len(code))) + target_eeprom
    return blob, table_off


# --------------------------------------------------------------------------- Flash-Helfer-Image bauen

def _choose_helper_offset(entry_off: int) -> int:
    """Waehlt einen sicheren 0x300-Byte-Platz im selben 64-KB-Sektor, fern von entry_off und 8-KB-ROMSYS-Grenzen."""
    # Kandidaten liegen mittig in einer 8-KB-Seite (weit weg von xxx000 und xxxFFE):
    for cand in (0x0400, 0x2400, 0x4400, 0x6400, 0x8400, 0xA400, 0xC400, 0xE400):
        if not (cand - 0x10 <= entry_off <= cand + 0x320):
            return cand
    return 0x0400


def build_helper_image(orig_flash: bytes, target_eeprom: bytes) -> tuple:
    """Baut aus einem 1-MB-MED7.5.11-Original-Flash das 1-MB-Helfer-Flash-Image (mit 100 % korrekten Pruefsummen).

    Bootbereich 0x800000-0x80FFFF bleibt garantiert zu 100 % unveraendert!
    Rueckgabe: (helper_flash_bytes, meta_dict)
    """
    if len(orig_flash) != FLASH_SIZE:
        raise ValueError(f"MED7-Original-Flash muss {FLASH_SIZE} Byte (1 MB) gross sein (gefunden: {len(orig_flash)})")
    if len(target_eeprom) != EEPROM_SIZE:
        raise ValueError(f"MED7-95040-EEPROM muss {EEPROM_SIZE} Byte gross sein (gefunden: {len(target_eeprom)})")

    entry = struct.unpack_from("<I", orig_flash, 0x8000)[0]
    if not (0x810000 <= entry <= 0x8FFFF8):
        raise ValueError(f"Unerwarteter App-Einstieg in 0x808000: 0x{entry:06X}")
    entry_file = entry - FLASH_BASE
    seg = (entry >> 16) & 0xFF
    entry_off = entry & 0xFFFF
    helper_off = _choose_helper_offset(entry_off)
    helper_file = (entry_file & 0xF0000) + helper_off

    blob, table_off = build_helper_blob(helper_off, seg, target_eeprom)
    mod = bytearray(orig_flash)
    # 4-Byte-Sprung am App-Einstieg (0x8D7AB0 / 0x8DABD0 -> JMPS seg, helper_off)
    mod[entry_file:entry_file + 4] = bytes([0xFA, seg, helper_off & 0xFF, (helper_off >> 8) & 0xFF])
    mod[helper_file:helper_file + len(blob)] = blob

    fixed, fix_text = med7511chk.fix(bytes(mod), boot=False)
    if fixed[:BOOT_END] != orig_flash[:BOOT_END]:
        raise RuntimeError("Interner Fehler: Bootbereich 0x800000-0x80FFFF darf nicht veraendert werden!")
    cs = med7511chk.check(fixed)
    if cs["ok"] is not True:
        raise RuntimeError(f"Helfer-Image Pruefsumme fehlgeschlagen: {cs['text']}")

    changed_sectors = [
        FLASH_BASE + s for s in range(0, FLASH_SIZE, 0x10000)
        if fixed[s:s + 0x10000] != orig_flash[s:s + 0x10000]
    ]
    meta = {
        "entry": entry,
        "seg": seg,
        "helper_addr": (seg << 16) | helper_off,
        "table_addr": (seg << 16) | table_off,
        "blob_len": len(blob),
        "changed_sectors": changed_sectors,
        "fix_text": fix_text,
        "checksum_text": cs["text"],
    }
    return fixed, meta


# --------------------------------------------------------------------------- C167 + ST95040 Instruktions-Simulator (Selbstpruefung!)

class _Sim95040:
    """Zustandsautomat fuer ST95040 SPI-EEPROM (WREN, RDSR, READ, WRITE mit A8 in Bit 3)."""

    def __init__(self, initial: bytes):
        self.mem = bytearray(initial)
        self.cs = 1
        self.wel = False
        self.wip_polls = 0
        self.state = "IDLE"
        self.cmd = 0
        self.addr = 0
        self.page_writes = 0
        self.page_reads = 0

    def set_cs(self, val: int):
        prev = self.cs
        self.cs = val
        if prev == 1 and val == 0:
            self.state = "CMD"
        elif prev == 0 and val == 1:
            if self.state == "WRITE_DATA":
                self.wel = False
                self.wip_polls = 2   # simuliert ~5 ms internen Schreibzyklus (2x RDSR-Poll)
                self.page_writes += 1
            elif self.state == "READ_DATA":
                self.page_reads += 1
            self.state = "IDLE"

    def xfer(self, tx: int) -> int:
        tx &= 0xFF
        if self.cs != 0:
            return 0xFF
        if self.state == "CMD":
            self.cmd = tx
            if tx == 0x06:
                self.wel = True
                self.state = "DONE"
                return 0x00
            if tx == 0x05:
                self.state = "RDSR"
                return 0x00
            if tx in (0x03, 0x0B):
                self.addr = 0x100 if (tx & 0x08) else 0x000
                self.state = "READ_ADDR"
                return 0x00
            if tx in (0x02, 0x0A):
                self.addr = 0x100 if (tx & 0x08) else 0x000
                self.state = "WRITE_ADDR"
                return 0x00
            raise RuntimeError(f"Unbekannter 95040-SPI-Befehl: 0x{tx:02X}")
        if self.state == "RDSR":
            if self.wip_polls > 0:
                self.wip_polls -= 1
                return 0x01 | (0x02 if self.wel else 0x00)
            return 0x02 if self.wel else 0x00
        if self.state == "READ_ADDR":
            self.addr |= tx
            self.state = "READ_DATA"
            return 0x00
        if self.state == "READ_DATA":
            b = self.mem[self.addr % EEPROM_SIZE]
            self.addr = (self.addr + 1) % EEPROM_SIZE
            return b
        if self.state == "WRITE_ADDR":
            self.addr |= tx
            self.state = "WRITE_DATA"
            return 0x00
        if self.state == "WRITE_DATA":
            if not self.wel:
                raise RuntimeError("95040 WRITE ohne vorheriges WREN!")
            page_base = self.addr & ~0x0F
            self.mem[page_base | (self.addr & 0x0F)] = tx
            self.addr = page_base | ((self.addr + 1) & 0x0F)
            return 0x00
        return 0xFF


def _run_c167_once(helper_flash: bytes, sim_ee: _Sim95040, max_steps: int = 200000) -> dict:
    """Fuehrt den assemblierten C167-Helfer ab 0x808000 instruktionsgenau gegen _Sim95040 aus."""
    entry = struct.unpack_from("<I", helper_flash, 0x8000)[0]
    seg = (entry >> 16) & 0xFF
    pc = entry & 0xFFFF
    regs = [0] * 16
    stack = []
    mem_x = {}      # 0xE2BA etc.
    sfr = {0xFFB2: 0, 0xF0B4: 0, 0xF0B0: 0, 0xF0B2: 0, 0xFF74: 0, 0xFF76: 0}
    p4_7 = 1
    z_flag = False
    c_flag = False
    ext_seg = None
    ext_cnt = 0
    wdt_hits = 0
    steps = 0

    def get_rl(idx):
        return regs[idx >> 1] & 0xFF if (idx & 1) == 0 else (regs[idx >> 1] >> 8) & 0xFF

    def set_rl(idx, val):
        r = idx >> 1
        if (idx & 1) == 0:
            regs[r] = (regs[r] & 0xFF00) | (val & 0xFF)
        else:
            regs[r] = (regs[r] & 0x00FF) | ((val & 0xFF) << 8)

    def rd_flash(s, off):
        a = ((s << 16) | off) - FLASH_BASE
        return helper_flash[a]

    while steps < max_steps:
        steps += 1
        op = rd_flash(seg, pc)
        b1 = rd_flash(seg, pc + 1)

        cur_ext = ext_seg if ext_cnt > 0 else None
        if ext_cnt > 0:
            ext_cnt -= 1

        if op == 0xFA:  # JMPS seg, addr16
            t_seg = b1
            t_off = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            if t_seg == BOOTLOADER_ENTRY_SEG and t_off == BOOTLOADER_ENTRY_OFF:
                return {
                    "steps": steps,
                    "wdt_hits": wdt_hits,
                    "flag_e2ba": mem_x.get(BOOTLOADER_FLAG_ADDR, 0),
                    "cs_final": p4_7,
                    "ssccon_final": sfr[0xFFB2],
                    "sscbr": sfr[0xF0B4],
                    "page_writes": sim_ee.page_writes,
                    "page_reads": sim_ee.page_reads,
                    "eeprom": bytes(sim_ee.mem),
                }
            seg, pc = t_seg, t_off
        elif op == 0xA7 and b1 == 0x58:  # SRVWDT
            wdt_hits += 1
            pc += 4
        elif op == 0xCC and b1 == 0x00:  # NOP
            pc += 2
        elif op == 0xD1:  # EXTR
            pc += 2
        elif op == 0xDC:  # EXTS Rn, #1
            ext_seg = regs[b1 & 0x0F] & 0xFF
            ext_cnt = 1
            pc += 2
        elif (op & 0x0F) == 0x0F:  # BSET bitaddr.bitpos
            bitpos = op >> 4
            if b1 == 0xE4 and bitpos == 7:
                p4_7 = 1
                sim_ee.set_cs(1)
            elif b1 == 0xD9:
                sfr[0xFFB2] |= (1 << bitpos)
            pc += 2
        elif (op & 0x0F) == 0x0E:  # BCLR bitaddr.bitpos
            bitpos = op >> 4
            if b1 == 0xE4 and bitpos == 7:
                p4_7 = 0
                sim_ee.set_cs(0)
            elif b1 == 0xD9:
                sfr[0xFFB2] &= ~(1 << bitpos)
            elif b1 == 0xBA:
                sfr[0xFF74] &= ~(1 << bitpos)
            elif b1 == 0xBB:
                sfr[0xFF76] &= ~(1 << bitpos)
            pc += 2
        elif op == 0xE0:  # MOV Rn, #imm4
            regs[b1 & 0x0F] = (b1 >> 4) & 0x0F
            pc += 2
        elif op == 0xE6:  # MOV Rn, #imm16
            imm = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            regs[b1 & 0x0F] = imm
            pc += 4
        elif op == 0xE7:  # MOVB RLx, #imm8
            imm = rd_flash(seg, pc + 2)
            set_rl(b1 & 0x0F, imm)
            pc += 4
        elif op == 0xF0:  # MOV Rn, Rm
            regs[b1 >> 4] = regs[b1 & 0x0F]
            pc += 2
        elif op == 0xC0:  # MOVBZ Rn, RLx
            regs[b1 & 0x0F] = get_rl(b1 >> 4)
            pc += 2
        elif op == 0xF6:  # MOV mem16, Rn
            adr = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            val = regs[b1 & 0x0F]
            if adr == 0xF0B0:  # SSCTB -> SPI-Transfer
                sfr[0xF0B0] = val
                sfr[0xF0B2] = sim_ee.xfer(val & 0xFF)
                sfr[0xFFB2] &= ~(1 << 12)  # BSY fertig
                sfr[0xFF74] |= (1 << 7)    # SSCRIC.7 (SSCRIR) = 1 (Byte empfangen!)
            else:
                sfr[adr] = val
            pc += 4
        elif op == 0xF7:  # MOVB mem16, RLx
            adr = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            mem_x[adr] = get_rl(b1 & 0x0F)
            pc += 4
        elif op == 0xF3:  # MOVB RLx, mem16
            adr = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            set_rl(b1 & 0x0F, sfr.get(adr, 0) & 0xFF)
            pc += 4
        elif op == 0xA9:  # MOVB RLx, [Rn]
            s_use = cur_ext if cur_ext is not None else seg
            set_rl(b1 >> 4, rd_flash(s_use, regs[b1 & 0x0F]))
            pc += 2
        elif op == 0x66:  # AND sfr, #imm16
            imm = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            if b1 == 0xD9:
                sfr[0xFFB2] &= imm
            pc += 4
        elif op == 0x68:  # AND Rn, #imm4
            r = b1 >> 4
            regs[r] &= (b1 & 0x0F)
            z_flag = (regs[r] == 0)
            pc += 2
        elif op == 0x78:  # OR Rn, #imm4
            r = b1 >> 4
            regs[r] |= (b1 & 0x0F)
            pc += 2
        elif op == 0x08:  # ADD Rn, #imm4
            r = b1 >> 4
            regs[r] = (regs[r] + (b1 & 0x0F)) & 0xFFFF
            pc += 2
        elif op == 0x06:  # ADD Rn, #imm16
            imm = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            r = b1 & 0x0F
            regs[r] = (regs[r] + imm) & 0xFFFF
            pc += 4
        elif op == 0x7C:  # SHR Rn, #cnt
            r = b1 & 0x0F
            regs[r] = (regs[r] >> (b1 >> 4)) & 0xFFFF
            pc += 2
        elif op == 0x5C:  # SHL Rn, #cnt
            r = b1 & 0x0F
            regs[r] = (regs[r] << (b1 >> 4)) & 0xFFFF
            pc += 2
        elif op == 0x48:  # CMP Rn, #imm4
            a_v, b_v = regs[b1 >> 4], (b1 & 0x0F)
            z_flag = (a_v == b_v)
            c_flag = (a_v < b_v)
            pc += 2
        elif op == 0x46:  # CMP Rn, #imm16
            imm = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            a_v = regs[b1 & 0x0F]
            z_flag = (a_v == imm)
            c_flag = (a_v < imm)
            pc += 4
        elif op == 0x41:  # CMPB RLx, RLy
            a_v, b_v = get_rl(b1 >> 4), get_rl(b1 & 0x0F)
            z_flag = (a_v == b_v)
            c_flag = (a_v < b_v)
            pc += 2
        elif op in (0x8A, 0x9A):  # JB / JNB bitaddr, rel, bitpos
            rel = rd_flash(seg, pc + 2)
            rel = rel - 256 if rel >= 128 else rel
            bitpos = rd_flash(seg, pc + 3) >> 4
            sfr_adr = {0xD9: 0xFFB2, 0xBA: 0xFF74, 0xBB: 0xFF76}.get(b1)
            bit_val = ((sfr[sfr_adr] >> bitpos) & 1) if sfr_adr else 0
            take = (bit_val == 1) if op == 0x8A else (bit_val == 0)
            pc = (pc + 4 + (rel * 2 if take else 0)) & 0xFFFF
        elif (op & 0x0F) == 0x0D:  # JMPR cc, rel
            cc = op >> 4
            rel = b1 - 256 if b1 >= 128 else b1
            take = (
                cc == 0x0
                or (cc == 0x2 and z_flag)
                or (cc == 0x3 and not z_flag)
                or (cc == 0x8 and c_flag)
                or (cc == 0x9 and not c_flag)
            )
            pc = (pc + 2 + (rel * 2 if take else 0)) & 0xFFFF
        elif op == 0xCA and b1 == 0x00:  # CALLA cc_UC, addr16
            target = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            stack.append(pc + 4)
            pc = target
        elif op == 0xCB and b1 == 0x00:  # RET
            pc = stack.pop()
        else:
            raise RuntimeError(f"Nicht emulierter C167-Opcode 0x{op:02X} 0x{b1:02X} @ 0x{seg:02X}:{pc:04X}")

    raise RuntimeError(f"C167-Simulator ueberschritt {max_steps} Schritte (Endlosschleife?)")


def verify_helper_selfcheck(helper_flash: bytes, initial_eeprom: bytes, target_eeprom: bytes) -> dict:
    """Fuehrt 2 volle C167+95040-Simulationen durch:
      Lauf 1: schreibt alle abweichenden Seiten -> 100 % bit-identisch zu target_eeprom + Sprung 00:7880
      Lauf 2: Idempotenz-Check (zweiter Neustart) -> 0 Schreibvorgaenge + Sprung 00:7880.
    """
    sim = _Sim95040(initial_eeprom)
    r1 = _run_c167_once(helper_flash, sim)
    if r1["eeprom"] != target_eeprom:
        raise RuntimeError("C167-Selbstpruefung fehlgeschlagen: geschriebenes 95040 weicht vom Ziel ab!")
    if r1["flag_e2ba"] != BOOTLOADER_FLAG_STAY:
        raise RuntimeError(f"C167-Selbstpruefung: Bootloader-Flag 0xE2BA={r1['flag_e2ba']:02X} != 0x55")
    if r1["cs_final"] != 1 or (r1["ssccon_final"] & 0x8000):
        raise RuntimeError("C167-Selbstpruefung: SPI-Bus am Ende nicht sauber inaktiv")

    # Lauf 2: simuliert zweiten Neustart -> darf 0 Seiten schreiben!
    sim.page_writes = 0
    r2 = _run_c167_once(helper_flash, sim)
    if r2["page_writes"] != 0 or r2["eeprom"] != target_eeprom:
        raise RuntimeError(f"C167-Idempotenz fehlgeschlagen: {r2['page_writes']} unerwartete Schreibvorgaenge")
    return {
        "ok": True,
        "seiten_geschrieben": r1["page_writes"],
        "schritte_lauf1": r1["steps"],
        "schritte_lauf2": r2["steps"],
        "wdt_bedient": r1["wdt_hits"],
    }
