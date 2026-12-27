"""Bosch ME7.1.1 ST10F275 (z.B. 022906032LP) 95P08/95160-EEPROM-Helfer ueber K-Line (ohne Oeffnen, EXPERIMENTELL).

Alle Hardware-Fakten direkt aus ST10_LP_patched_intern.bin (832 KB) & 022_906_032_LP_FLASH.bin (1 MB) verifiziert:
  - Interner ST10-Bootloader (0x000000-0x0CFFFF) bleibt zu 100 % UNBERUEHRT!
  - Bootloader prueft 8-KB-ROMSYS ueber externen Flash (0x0DE4-0x0E2E) und ruft dann:
      0x0E46: CALLS 0x80, 0xE056
    Direkt nach Rueckkehr (RETS) prueft 0x0E4A:
      EXTP #0x003D, #1; MOVB RL1, 0x0000   (RAM[0x0F4000])
    Ist RAM[0x0F4000] != 0, setzt 0x0E54 [0x384000]=0x4444 und ruft 0x00:0x0C5A (ST10-Bootloader)!
  - EEPROM SPI Hardware (ST10 Bootloader 0x8476-0x8590 & 0x8BEE-0x8C50):
      Chip Select: P6.3 (BCLR 0xE6 bit 3 = 3E E6, BSET = 3F E6, DP6.3 = 3F E7)
      SSC Pins:    P3.8 MISO, P3.9 MOSI, P3.13 SCLK
      SSC Config:  SSCCON = 0x4637 (0xFFB2), SSCBR = 0x001F (0xF0B4), Handshake SSCRIC.7 (0xBA) + SSCCON.12
      Protokoll:   16-Bit-Adresse (2 Adressbytes: addr_hi, addr_lo) -> unterstuetzt ST95P08 (1 KB) & ST95160 (2 KB)!
  - Nur 2 externe 64-KB-Sektoren (0x800000 & 0x8F0000) aendern sich, 64/64 Multipoint-Summen & ST10-ROMSYS bleiben 100 % OK!
"""
import struct

from a2ecu.ecu.me7 import me7chk, me7eeprom

FLASH_BASE = 0x800000
FLASH_SIZE = 0x100000
ST10_EXT_ENTRY = 0x80E056     # CALLS 0x80, 0xE056 aus ST10 Bootloader 0x0E46
ST10_HELPER_OFF = 0x0400      # 0x800400..0x800D7F (fern von 8-KB-ROMSYS-Grenzen 0x800000/0x801FFE!)
ST10_STAY_BOOT_PAGE = 0x003D  # RAM 0x0F4000 -> != 0 bewirkt 0x0E54 -> CALLS 00:0C5A (Bootloader!)


class _St10Asm:
    """Deterministischer ST10/C167-Assembler fuer den ME7.1.1 95P08/95160-Helfer."""

    def __init__(self, base_off: int):
        self.base_off = base_off
        self.buf = bytearray()
        self.labels = {}
        self.fixups = []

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

    def extp_imm_1(self, page: int):
        self.emit(0xD7, 0x40, page & 0xFF, (page >> 8) & 0xFF)

    def mov_rn_imm4(self, rn: int, imm4: int):
        self.emit(0xE0, ((imm4 & 0x0F) << 4) | (rn & 0x0F))

    def mov_rn_imm16(self, rn: int, imm16: int):
        self.emit(0xE6, 0xF0 | (rn & 0x0F), imm16 & 0xFF, (imm16 >> 8) & 0xFF)

    def mov_rn_rm(self, dst: int, src: int):
        self.emit(0xF0, ((dst & 0x0F) << 4) | (src & 0x0F))

    def movbz_rn_rl(self, rn: int, rl_idx: int):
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

    def add_rn_imm4(self, rn: int, imm4: int):
        self.emit(0x08, ((rn & 0x0F) << 4) | (imm4 & 0x0F))

    def add_rn_imm16(self, rn: int, imm16: int):
        self.emit(0x06, 0xF0 | (rn & 0x0F), imm16 & 0xFF, (imm16 >> 8) & 0xFF)

    def shr_rn_imm4(self, rn: int, cnt: int):
        self.emit(0x7C, ((cnt & 0x0F) << 4) | (rn & 0x0F))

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
        pos = len(self.buf)
        self.emit((cc << 4) | 0x0D, 0x00)
        self.fixups.append((pos, "jmpr", label))

    def calla(self, label: str):
        pos = len(self.buf)
        self.emit(0xCA, 0x00, 0x00, 0x00)
        self.fixups.append((pos, "abs16", label))

    def ret(self):
        self.emit(0xCB, 0x00)

    def rets(self):
        self.emit(0xDB, 0x00)

    def finish(self) -> bytes:
        for pos, kind, lbl in self.fixups:
            target = self.labels[lbl]
            if kind == "jmpr":
                delta = (target - (self.base_off + pos + 2)) // 2
                if not (-128 <= delta <= 127):
                    raise ValueError(f"JMPR-Distanz zu {lbl} ausserhalb [-128..127]: {delta}")
                self.buf[pos + 1] = delta & 0xFF
            elif kind == "jbit":
                delta = (target - (self.base_off + pos + 4)) // 2
                if not (-128 <= delta <= 127):
                    raise ValueError(f"JB/JNB-Distanz zu {lbl} ausserhalb [-128..127]: {delta}")
                self.buf[pos + 2] = delta & 0xFF
            elif kind == "abs16":
                self.buf[pos + 2] = target & 0xFF
                self.buf[pos + 3] = (target >> 8) & 0xFF
        return bytes(self.buf)


def build_helper_blob(helper_off: int, seg: int, target_eeprom: bytes) -> tuple:
    """Erzeugt (blob_bytes, table_off) fuer den ST10 ME7.1.1 95P08/95160-Helfer (CS=P6.3, 16-Bit-SPI-Adresse)."""
    ee_size = len(target_eeprom)
    if ee_size not in me7eeprom.ME7_EE_SIZES:
        raise ValueError(f"ME7.1.1-Ziel-EEPROM muss 1024 B (95P08) oder 2048 B (95160) gross sein (gefunden: {ee_size})")
    code_slot = 0x180
    table_off = helper_off + code_slot

    a = _St10Asm(helper_off)
    a.srvwdt()

    # 1. Pins & SSC initialisieren (exakt wie ST10 Bootloader 0x8BEE-0x8C20!)
    # P6.3 (CS) = 1, DP6.3 = 1 (Output)
    a.bset(0xE6, 3)
    a.bset(0xE7, 3)
    a.nop()
    # P3.8 (MISO), P3.9 (MOSI), P3.13 (SCLK)
    a.bset(0xE2, 8)
    a.bclr(0xE3, 8)
    a.extr1()
    a.bset(0xE3, 8)
    a.bset(0xE2, 9)
    a.bset(0xE3, 9)
    a.extr1()
    a.bclr(0xE3, 9)
    a.bset(0xE2, 13)
    a.bset(0xE3, 13)
    a.extr1()
    a.bclr(0xE3, 13)
    # SSC Konfig: SSCCON = 0x4637, SSCBR = 0x001F (konservativ), SSCEN = 1
    a.bclr(0xE2, 13)
    a.bclr(0xD9, 15)
    a.mov_rn_imm16(12, 0x4637)
    a.mov_mem16_rn(0xFFB2, 12)
    a.mov_rn_imm16(13, 0x001F)
    a.mov_mem16_rn(0xF0B4, 13)
    a.bset(0xD9, 15)
    a.bset(0xE2, 13)

    # 2. Schleife ueber alle 16-Byte-Seiten (R7 = 0, 16, ..., ee_size-16; R10 = seg)
    a.mov_rn_imm16(10, seg)
    a.mov_rn_imm4(7, 0)

    a.label("page_loop")
    a.cmp_rn_imm16(7, ee_size)
    a.jmpr(0x9, "all_done")          # cc_UGE -> fertig!
    a.mov_rn_imm4(8, 0)              # R8 = Versuch 0..3

    a.label("try_loop")
    a.srvwdt()
    a.calla("wait_wip")

    # 2a. Seite R7 lesen (READ 0x03 + addr_hi + addr_lo) & gegen Ziel-Tabelle vergleichen
    a.mov_rn_imm4(11, 0)
    a.bclr(0xE6, 3)                  # CS (P6.3) = LOW
    a.mov_rn_imm4(12, 0x03)          # READ
    a.calla("spi_xfer")
    a.mov_rn_rm(12, 7)
    a.shr_rn_imm4(12, 8)             # addr_hi
    a.calla("spi_xfer")
    a.mov_rn_rm(12, 7)               # addr_lo
    a.calla("spi_xfer")

    a.mov_rn_rm(6, 7)
    a.add_rn_imm16(6, table_off)
    a.mov_rn_imm4(9, 0)
    a.label("cmp_loop")
    a.mov_rn_imm4(12, 0)
    a.calla("spi_xfer")              # RL4 = gelesenes Byte
    a.exts_rn_1(10)
    a.movb_rl_ind(0xA, 6)            # RL5 = Ziel-Byte [seg:R6]
    a.cmpb_rl4_rl5()
    a.jmpr(0x2, "cmp_eq")
    a.mov_rn_imm4(11, 1)
    a.label("cmp_eq")
    a.add_rn_imm4(6, 1)
    a.add_rn_imm4(9, 1)
    a.cmp_rn_imm16(9, 16)
    a.jmpr(0x8, "cmp_loop")
    a.bset(0xE6, 3)                  # CS (P6.3) = HIGH

    a.cmp_rn_imm4(11, 0)
    a.jmpr(0x2, "next_page")         # bereits identisch -> 0 Schreibvorgaenge!
    a.cmp_rn_imm4(8, 4)
    a.jmpr(0x9, "next_page")

    # 2b. Seite R7 schreiben: WREN (0x06), dann WRITE (0x02 + addr_hi + addr_lo) + 16 Bytes
    a.calla("wait_wip")
    a.bclr(0xE6, 3)
    a.mov_rn_imm4(12, 0x06)          # WREN
    a.calla("spi_xfer")
    a.bset(0xE6, 3)
    a.nop()
    a.nop()

    a.bclr(0xE6, 3)
    a.mov_rn_imm4(12, 0x02)          # WRITE (16-Bit-Adresse)
    a.calla("spi_xfer")
    a.mov_rn_rm(12, 7)
    a.shr_rn_imm4(12, 8)             # addr_hi
    a.calla("spi_xfer")
    a.mov_rn_rm(12, 7)               # addr_lo
    a.calla("spi_xfer")

    a.mov_rn_rm(6, 7)
    a.add_rn_imm16(6, table_off)
    a.mov_rn_imm4(9, 0)
    a.label("wr_loop")
    a.exts_rn_1(10)
    a.movb_rl_ind(0x8, 6)            # RL4 = Ziel-Byte [seg:R6]
    a.movbz_rn_rl(12, 0x8)
    a.calla("spi_xfer")
    a.add_rn_imm4(6, 1)
    a.add_rn_imm4(9, 1)
    a.cmp_rn_imm16(9, 16)
    a.jmpr(0x8, "wr_loop")
    a.bset(0xE6, 3)

    a.calla("wait_wip")
    a.add_rn_imm4(8, 1)
    a.jmpr(0x0, "try_loop")          # Ruecklesetest!

    a.label("next_page")
    a.add_rn_imm16(7, 16)
    a.jmpr(0x0, "page_loop")

    # 3. Fertig -> SPI aus, RAM[0x0F4000] = 1 setzen, RETS -> ST10 Bootloader 0x0E4A -> 0x00:0x0C5A!
    a.label("all_done")
    a.bset(0xE6, 3)
    a.bclr(0xD9, 15)
    a.srvwdt()
    a.movb_rl4_imm8(0x01)
    a.extp_imm_1(ST10_STAY_BOOT_PAGE)
    a.movb_mem16_rl4(0x0000)         # RAM[0x0F4000] = 0x01 -> Bootloader bleibt aktiv!
    a.rets()

    # ---- wait_wip: RDSR (0x05) bis Bit 0 == 0 ----
    a.label("wait_wip")
    a.srvwdt()
    a.bclr(0xE6, 3)
    a.mov_rn_imm4(12, 0x05)
    a.calla("spi_xfer")
    a.mov_rn_imm4(12, 0x00)
    a.calla("spi_xfer")
    a.bset(0xE6, 3)
    a.movbz_rn_rl(4, 0x8)
    a.and_rn_imm4(4, 0x01)
    a.cmp_rn_imm4(4, 0)
    a.jmpr(0x3, "wait_wip")
    a.ret()

    # ---- spi_xfer: 1 Byte ueber SSC mit SSCRIC.7 + SSCCON.12 Handshake ----
    a.label("spi_xfer")
    a.and_sfr_imm16(0xD9, 0xF0FF)
    a.bclr(0xBA, 7)
    a.bclr(0xBB, 7)
    a.mov_rn_rm(4, 12)
    a.movbz_rn_rl(4, 0x8)
    a.mov_mem16_rn(0xF0B0, 4)
    a.nop()
    a.nop()
    a.label("spi_rxwait")
    a.srvwdt()
    a.jnb(0xBA, 7, "spi_rxwait")
    a.label("spi_busy")
    a.srvwdt()
    a.jb(0xD9, 12, "spi_busy")
    a.movb_rl4_mem16(0xF0B2)
    a.ret()

    code = a.finish()
    if len(code) > code_slot:
        raise ValueError(f"ST10-Helfercode zu gross ({len(code)} > {code_slot} Byte)")
    blob = code + (b"\xFF" * (code_slot - len(code))) + target_eeprom
    return blob, table_off


def st10_romsys_sum(ext_flash: bytes) -> int:
    """Berechnet die 8-KB-Grenzwort-Summe des externen 1-MB-Flashs (ST10 Bootloader 0x0DE4-0x0E22)."""
    s = 0
    for a in range(0, 0xE0000, 0x2000):
        s = (s + struct.unpack_from("<H", ext_flash, a)[0] + struct.unpack_from("<H", ext_flash, a + 0x1FFE)[0]) & 0xFFFFFFFF
    return s


def build_helper_image(orig_ext_flash: bytes, target_eeprom: bytes, entry_addr: int = ST10_EXT_ENTRY) -> tuple:
    """Baut das externe 1-MB-Helfer-Flash-Image fuer ST10F275 ME7.1.1 (interner ST10-Bootloader bleibt 100 % unberuehrt)."""
    if len(orig_ext_flash) != FLASH_SIZE:
        raise ValueError(f"ME7.1.1 externer Flash muss {FLASH_SIZE} Byte (1 MB) gross sein (gefunden: {len(orig_ext_flash)})")
    if orig_ext_flash[:2] == b"\xFA\x00":
        raise ValueError("Dump beginnt mit C167-Reset-Vektor (FA 00) - das ist keine ST10F275-ME7.1.1!")
    if len(target_eeprom) not in me7eeprom.ME7_EE_SIZES:
        raise ValueError(f"ME7.1.1-EEPROM muss 1024 B (95P08) oder 2048 B (95160) gross sein (gefunden: {len(target_eeprom)})")

    entry_file = entry_addr - FLASH_BASE
    seg = (entry_addr >> 16) & 0xFF
    helper_off = ST10_HELPER_OFF
    helper_file = (entry_file & 0xF0000) + helper_off
    romsys_before = st10_romsys_sum(orig_ext_flash)

    blob, table_off = build_helper_blob(helper_off, seg, target_eeprom)
    mod = bytearray(orig_ext_flash)
    mod[entry_file:entry_file + 4] = bytes([0xFA, seg, helper_off & 0xFF, (helper_off >> 8) & 0xFF])
    mod[helper_file:helper_file + len(blob)] = blob

    fixed, fix_text = me7chk.fix(bytes(mod), boot=False)
    cs = me7chk.check(fixed)
    if cs["ok"] is not True:
        raise RuntimeError(f"ME7.1.1 Helfer-Flash Pruefsumme fehlgeschlagen: {cs['text']}")
    if st10_romsys_sum(fixed) != romsys_before:
        raise RuntimeError("Interner Fehler: ST10-ROMSYS-Grenzwortsumme wurde veraendert!")

    changed_sectors = [
        FLASH_BASE + s for s in range(0, FLASH_SIZE, 0x10000)
        if fixed[s:s + 0x10000] != orig_ext_flash[s:s + 0x10000]
    ]
    meta = {
        "entry": entry_addr,
        "seg": seg,
        "helper_addr": (seg << 16) | helper_off,
        "table_addr": (seg << 16) | table_off,
        "blob_len": len(blob),
        "eeprom_size": len(target_eeprom),
        "changed_sectors": changed_sectors,
        "fix_text": fix_text,
        "checksum_text": cs["text"],
    }
    return fixed, meta


# --------------------------------------------------------------------------- ST10 + ST95160/95P08 Instruktions-Simulator

class _SimSpi16Eeprom:
    """Zustandsautomat fuer ST95P08 (1 KB) / ST95160 (2 KB) mit 16-Bit-SPI-Adresse (2 Adressbytes)."""

    def __init__(self, initial: bytes):
        self.mem = bytearray(initial)
        self.size = len(initial)
        self.cs = 1
        self.wel = False
        self.wip_polls = 0
        self.state = "IDLE"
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
                self.wip_polls = 2
                self.page_writes += 1
            elif self.state == "READ_DATA":
                self.page_reads += 1
            self.state = "IDLE"

    def xfer(self, tx: int) -> int:
        tx &= 0xFF
        if self.cs != 0:
            return 0xFF
        if self.state == "CMD":
            if tx == 0x06:
                self.wel = True
                self.state = "DONE"
                return 0x00
            if tx == 0x05:
                self.state = "RDSR"
                return 0x00
            if tx == 0x03:
                self.state = "READ_HI"
                return 0x00
            if tx == 0x02:
                self.state = "WRITE_HI"
                return 0x00
            raise RuntimeError(f"Unbekannter 95P08/95160-SPI-Befehl: 0x{tx:02X}")
        if self.state == "RDSR":
            if self.wip_polls > 0:
                self.wip_polls -= 1
                return 0x01 | (0x02 if self.wel else 0x00)
            return 0x02 if self.wel else 0x00
        if self.state == "READ_HI":
            self.addr = tx << 8
            self.state = "READ_LO"
            return 0x00
        if self.state == "READ_LO":
            self.addr |= tx
            self.state = "READ_DATA"
            return 0x00
        if self.state == "READ_DATA":
            b = self.mem[self.addr % self.size]
            self.addr = (self.addr + 1) % self.size
            return b
        if self.state == "WRITE_HI":
            self.addr = tx << 8
            self.state = "WRITE_LO"
            return 0x00
        if self.state == "WRITE_LO":
            self.addr |= tx
            self.state = "WRITE_DATA"
            return 0x00
        if self.state == "WRITE_DATA":
            if not self.wel:
                raise RuntimeError("95P08/95160 WRITE ohne vorheriges WREN!")
            page_base = self.addr & ~0x0F
            self.mem[page_base | (self.addr & 0x0F)] = tx
            self.addr = page_base | ((self.addr + 1) & 0x0F)
            return 0x00
        return 0xFF


def _run_st10_once(helper_flash: bytes, sim_ee: _SimSpi16Eeprom, entry_addr: int = ST10_EXT_ENTRY,
                   max_steps: int = 800000) -> dict:
    """Fuehrt den assemblierten ST10-Helfer ab entry_addr instruktionsgenau gegen _SimSpi16Eeprom aus."""
    seg = (entry_addr >> 16) & 0xFF
    pc = entry_addr & 0xFFFF
    regs = [0] * 16
    stack = []
    ext_ram = {}    # (page, off) -> val
    sfr = {0xFFB2: 0, 0xF0B4: 0, 0xF0B0: 0, 0xF0B2: 0, 0xFF74: 0, 0xFF76: 0}
    p6_3 = 1
    z_flag = False
    c_flag = False
    ext_seg = None
    ext_page = None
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
        return helper_flash[((s << 16) | off) - FLASH_BASE]

    while steps < max_steps:
        steps += 1
        op = rd_flash(seg, pc)
        b1 = rd_flash(seg, pc + 1)

        cur_seg = ext_seg if ext_cnt > 0 else None
        cur_page = ext_page if ext_cnt > 0 else None
        if ext_cnt > 0:
            ext_cnt -= 1
            if ext_cnt == 0:
                ext_seg = None
                ext_page = None

        if op == 0xDB and b1 == 0x00:  # RETS -> Rueckkehr an ST10 Bootloader 0x0E4A!
            return {
                "steps": steps,
                "wdt_hits": wdt_hits,
                "stay_boot_flag": ext_ram.get((ST10_STAY_BOOT_PAGE, 0x0000), 0),
                "cs_final": p6_3,
                "ssccon_final": sfr[0xFFB2],
                "sscbr": sfr[0xF0B4],
                "page_writes": sim_ee.page_writes,
                "page_reads": sim_ee.page_reads,
                "eeprom": bytes(sim_ee.mem),
            }
        elif op == 0xFA:
            seg = b1
            pc = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
        elif op == 0xA7 and b1 == 0x58:
            wdt_hits += 1
            pc += 4
        elif op == 0xCC and b1 == 0x00:
            pc += 2
        elif op == 0xD1:
            pc += 2
        elif op == 0xDC:
            ext_seg = regs[b1 & 0x0F] & 0xFF
            ext_page = None
            ext_cnt = 1
            pc += 2
        elif op == 0xD7 and b1 == 0x40:
            ext_page = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            ext_seg = None
            ext_cnt = 1
            pc += 4
        elif (op & 0x0F) == 0x0F:
            bitpos = op >> 4
            if b1 == 0xE6 and bitpos == 3:
                p6_3 = 1
                sim_ee.set_cs(1)
            elif b1 == 0xD9:
                sfr[0xFFB2] |= (1 << bitpos)
            pc += 2
        elif (op & 0x0F) == 0x0E:
            bitpos = op >> 4
            if b1 == 0xE6 and bitpos == 3:
                p6_3 = 0
                sim_ee.set_cs(0)
            elif b1 == 0xD9:
                sfr[0xFFB2] &= ~(1 << bitpos)
            elif b1 == 0xBA:
                sfr[0xFF74] &= ~(1 << bitpos)
            elif b1 == 0xBB:
                sfr[0xFF76] &= ~(1 << bitpos)
            pc += 2
        elif op == 0xE0:
            regs[b1 & 0x0F] = (b1 >> 4) & 0x0F
            pc += 2
        elif op == 0xE6:
            regs[b1 & 0x0F] = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            pc += 4
        elif op == 0xE7:
            set_rl(b1 & 0x0F, rd_flash(seg, pc + 2))
            pc += 4
        elif op == 0xF0:
            regs[b1 >> 4] = regs[b1 & 0x0F]
            pc += 2
        elif op == 0xC0:
            regs[b1 & 0x0F] = get_rl(b1 >> 4)
            pc += 2
        elif op == 0xF6:
            adr = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            val = regs[b1 & 0x0F]
            if adr == 0xF0B0:
                sfr[0xF0B0] = val
                sfr[0xF0B2] = sim_ee.xfer(val & 0xFF)
                sfr[0xFFB2] &= ~(1 << 12)
                sfr[0xFF74] |= (1 << 7)
            else:
                sfr[adr] = val
            pc += 4
        elif op == 0xF7:
            adr = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            ext_ram[(cur_page, adr)] = get_rl(b1 & 0x0F)
            pc += 4
        elif op == 0xF3:
            adr = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            set_rl(b1 & 0x0F, sfr.get(adr, 0) & 0xFF)
            pc += 4
        elif op == 0xA9:
            s_use = cur_seg if cur_seg is not None else seg
            set_rl(b1 >> 4, rd_flash(s_use, regs[b1 & 0x0F]))
            pc += 2
        elif op == 0x66:
            imm = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            if b1 == 0xD9:
                sfr[0xFFB2] &= imm
            pc += 4
        elif op == 0x68:
            r = b1 >> 4
            regs[r] &= (b1 & 0x0F)
            z_flag = (regs[r] == 0)
            pc += 2
        elif op == 0x08:
            r = b1 >> 4
            regs[r] = (regs[r] + (b1 & 0x0F)) & 0xFFFF
            pc += 2
        elif op == 0x06:
            imm = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            r = b1 & 0x0F
            regs[r] = (regs[r] + imm) & 0xFFFF
            pc += 4
        elif op == 0x7C:
            r = b1 & 0x0F
            regs[r] = (regs[r] >> (b1 >> 4)) & 0xFFFF
            pc += 2
        elif op == 0x48:
            a_v, b_v = regs[b1 >> 4], (b1 & 0x0F)
            z_flag = (a_v == b_v)
            c_flag = (a_v < b_v)
            pc += 2
        elif op == 0x46:
            imm = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            a_v = regs[b1 & 0x0F]
            z_flag = (a_v == imm)
            c_flag = (a_v < imm)
            pc += 4
        elif op == 0x41:
            a_v, b_v = get_rl(b1 >> 4), get_rl(b1 & 0x0F)
            z_flag = (a_v == b_v)
            c_flag = (a_v < b_v)
            pc += 2
        elif op in (0x8A, 0x9A):
            rel = rd_flash(seg, pc + 2)
            rel = rel - 256 if rel >= 128 else rel
            bitpos = rd_flash(seg, pc + 3) >> 4
            sfr_adr = {0xD9: 0xFFB2, 0xBA: 0xFF74, 0xBB: 0xFF76}.get(b1)
            bit_val = ((sfr[sfr_adr] >> bitpos) & 1) if sfr_adr else 0
            take = (bit_val == 1) if op == 0x8A else (bit_val == 0)
            pc = (pc + 4 + (rel * 2 if take else 0)) & 0xFFFF
        elif (op & 0x0F) == 0x0D:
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
        elif op == 0xCA and b1 == 0x00:
            target = rd_flash(seg, pc + 2) | (rd_flash(seg, pc + 3) << 8)
            stack.append(pc + 4)
            pc = target
        elif op == 0xCB and b1 == 0x00:
            pc = stack.pop()
        else:
            raise RuntimeError(f"Nicht emulierter ST10-Opcode 0x{op:02X} 0x{b1:02X} @ 0x{seg:02X}:{pc:04X}")

    raise RuntimeError(f"ST10-Simulator ueberschritt {max_steps} Schritte")


def verify_helper_selfcheck(helper_flash: bytes, initial_eeprom: bytes, target_eeprom: bytes,
                            entry_addr: int = ST10_EXT_ENTRY) -> dict:
    """Fuehrt 2 volle ST10+95P08/95160-Simulationen durch (Lauf 1 Schreiben + Lauf 2 Idempotenz = 0 Writes)."""
    sim = _SimSpi16Eeprom(initial_eeprom)
    r1 = _run_st10_once(helper_flash, sim, entry_addr=entry_addr)
    if r1["eeprom"] != target_eeprom:
        raise RuntimeError("ST10-Selbstpruefung fehlgeschlagen: geschriebenes EEPROM weicht vom Ziel ab!")
    if r1["stay_boot_flag"] != 0x01:
        raise RuntimeError(f"ST10-Selbstpruefung: RAM[0x0F4000]={r1['stay_boot_flag']} != 1")
    if r1["cs_final"] != 1 or (r1["ssccon_final"] & 0x8000):
        raise RuntimeError("ST10-Selbstpruefung: SPI-Bus am Ende nicht sauber inaktiv")

    sim.page_writes = 0
    r2 = _run_st10_once(helper_flash, sim, entry_addr=entry_addr)
    if r2["page_writes"] != 0 or r2["eeprom"] != target_eeprom:
        raise RuntimeError(f"ST10-Idempotenz fehlgeschlagen: {r2['page_writes']} unerwartete Schreibvorgaenge")
    return {
        "ok": True,
        "seiten_geschrieben": r1["page_writes"],
        "schritte_lauf1": r1["steps"],
        "schritte_lauf2": r2["steps"],
        "wdt_bedient": r1["wdt_hits"],
    }
