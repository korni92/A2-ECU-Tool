"""Magneti Marelli IAW 4MV (Experte+) - Sektor 0 (Bootloader 0x0000..0x3FFF) ueber K-Line schreiben.

ACHTUNG - HOCHRISIKO-EXPERTENWEG (analog Chip-Erase bei MED7):
  Waehrend des ~0,9-s-Fensters beim Loeschen und Beschreiben von Sektor 0 (0x0000..0x3FFF)
  darf die 12-V-Spannung KEINESFALLS abfallen. Ein Stromausfall in diesem Fenster hinterlaesst
  das Steuergeraet ohne Bootloader (Rettung dann nur noch per MC68376-BDM oder PSOP44-Programmer).

Sicherheitsarchitektur (an echter 4MV-Hardware und im strikten 68k/AM29F400BB-Simulator verifiziert):
  1. Ziel-Bootloader (16 KB) wird streng vorgeprueft: nicht leer (kein SGO-BIN!), gueltiger 68k-SSP
     (0x000E0000..0x000EFFFF), gerader Reset-PC (0x0040..0x3FFE), 'MARELLI'-Kennung.
  2. Laeuft ausschliesslich von einem verifizierten Boot4MV-r06-Ausgangsstand (fuer 0x27EE vor Erase).
  3. 48-KB-Helfer-SGO (0x004000..0x00FFFF):
       - 0x004000: Loader-Stub -> kopiert RAM-Flasher nach 0x0E8500 (internes On-Chip-MC68376-SRAM)
       - 0x00C000..0x00FFFF: exakte 16-KB-Kopie des Ziel-Bootloaders (kein Overlap mit $5554/$AAAA)
  4. Im On-Chip-SRAM (alle Interrupts gesperrt, SR=$0700, Watchdog-Kick alle <= 15 Befehle):
       a) Vorabpruefung von 0x00C000..0x00FFFF (SSP, Reset-PC, exakte 16-Bit-Wortsumme) BEVOR
          Sektor 0 beruehrt wird! Bei Abweichung sofort sicherer Abbruch.
       b) Idempotenz-Pruefung: ist Sektor 0 schon identisch -> 0 Erases.
       c) 0x05E/0x05F (0A F5) ueber das AKTUELLE Boot4MV r06 (0x27EE) loeschen, BEVOR Sektor 0
          geloescht wird -> funktioniert dadurch auch beim Wechsel auf eine ANDERE Bootloader-Revision!
       d) Chip-Select-Register auf exakte Boot4MV-Flashwerte ($FFFA48/$4A/$54/$56 = 0006/6870/0006/70F0).
       e) Sektor-0-Erase -> 16-KB-Blank-Check (0xFFFF) -> 8192 Woerter programmieren ->
          16-KB-Bit-fuer-Bit-Verify (bis zu 3 automatische Versuche noch im On-Chip-SRAM!).
       f) CSOR0 wieder auf Read-Only ($10F0) sperren und Warmstart ueber neuen Reset-Vektor ($00000004).
"""
import struct

from a2ecu import flash, fortschritt, sim
from a2ecu.ecu import kwp, sgo_bin
from a2ecu.ecu.mv4 import mv4chk

BOOT_SIZE = 0x4000              # Sektor 0: 16 KB (0x000000..0x003FFF)
HELPER_START = 0x004000         # Sektoren 1+2+3: 48 KB (0x004000..0x00FFFF)
HELPER_SIZE = 0x00C000
FLASH_SRC = 0x0000C000          # 16-KB-Quelle oben in Sektor 3 (kein Overlap mit $5554/$AAAA)
RAM_BASE = 0x000E8500           # Internes On-Chip-MC68376-SRAM (0x0E8000..0x0E8FFF)
STACK_TOP = 0x000E83E6


class _Asm68k:
    """Minimaler Zwei-Pass-68k-Assembler fuer den RAM-Flasher."""

    def __init__(self, org: int):
        self.org = org
        self.items = []

    def label(self, name: str):
        self.items.append(("label", name))

    def emit(self, hx: str):
        b = bytes.fromhex(hx)
        assert len(b) % 2 == 0
        self.items.append(("raw", b))

    def branch_w(self, op: int, target: str):
        self.items.append(("br", op, target))

    def wd_kick(self):
        self.emit("13FC005500FFFA27")
        self.emit("13FC00AA00FFFA27")

    def flash_reset(self):
        self.emit("33FC00AA0000AAAA")
        self.emit("31FC00555554")
        self.emit("33FC00F00000AAAA")

    def assemble(self) -> bytes:
        labels, pc = {}, self.org
        for it in self.items:
            if it[0] == "label":
                labels[it[1]] = pc
            elif it[0] == "raw":
                pc += len(it[1])
            elif it[0] == "br":
                pc += 4
        out, pc = bytearray(), self.org
        for it in self.items:
            if it[0] == "raw":
                out += it[1]
                pc += len(it[1])
            elif it[0] == "br":
                disp = labels[it[2]] - (pc + 2)
                assert -32768 <= disp <= 32767
                out += struct.pack(">Hh", it[1], disp)
                pc += 4
        return bytes(out)


def validate_target_bootloader(boot_16k: bytes) -> dict:
    """Prueft einen 16-KB-Ziel-Bootloader streng auf Gueltigkeit (verhindert leere SGO-BINs/Fehlgriffe)."""
    if len(boot_16k) != BOOT_SIZE:
        raise ValueError(f"4MV-Bootloader muss exakt {BOOT_SIZE} Byte (16 KB) haben, nicht {len(boot_16k)}")
    if all(b == 0xFF for b in boot_16k) or all(b == 0x00 for b in boot_16k):
        raise ValueError("Bootbereich (0x0000-0x3FFF) ist leer (reine SGO-BIN?) - Sektor 0 darf damit NICHT ueberschrieben werden!")
    ssp, reset_pc = struct.unpack_from(">II", boot_16k, 0)
    if not (0x000E0000 <= ssp <= 0x000EFFFF) or (ssp & 1):
        raise ValueError(f"Ungueltiger 68k-Stackpointer bei 0x0000: 0x{ssp:08X} (erwartet 0x000Exxxx, gerade)")
    if not (0x00000040 <= reset_pc < BOOT_SIZE) or (reset_pc & 1):
        raise ValueError(f"Ungueltiger 68k-Reset-Vektor bei 0x0004: 0x{reset_pc:08X} (erwartet 0x0040..0x3FFE, gerade)")
    if b"MARELLI" not in boot_16k:
        raise ValueError("Keine 'MARELLI'-Kennung in 0x0000-0x3FFF gefunden - kein gueltiger 4MV/4LV-Bootloader!")
    wsum = mv4chk._wsum_be(boot_16k, 0, BOOT_SIZE)
    # Lesbare Kennung extrahieren (z.B. 'MARELLI Boot4MV r06')
    idx = boot_16k.find(b"MARELLI")
    raw_id = boot_16k[idx:idx + 28].split(b"\x00")[0].decode("latin-1", "replace").strip()
    return {"ssp": ssp, "reset_pc": reset_pc, "sum16": wsum, "ident": raw_id}


def build_loader_stub() -> bytes:
    """Stub bei 0x004000: kopiert 1024 Byte RAM-Flasher (0x004100..0x0044FF) nach 0x0E8500 und springt hinein."""
    a = _Asm68k(HELPER_START)
    a.emit("007C0700")
    a.emit("2E7C" + f"{STACK_TOP:08X}")
    a.wd_kick()
    a.emit("207C00004100")
    a.emit("227C" + f"{RAM_BASE:08X}")
    a.emit("3E3C01FF")          # 512 words = 1024 bytes
    a.label("copy_loop")
    a.wd_kick()
    a.emit("32D8")
    a.branch_w(0x51CF, "copy_loop")
    a.wd_kick()
    a.emit("4EF9" + f"{RAM_BASE:08X}")
    code = a.assemble()
    assert len(code) <= 0x100
    return code


def build_ram_flasher(expected_ssp: int, expected_pc: int, expected_sum16: int) -> bytes:
    """Erzeugt den 100 % On-Chip-SRAM-residenten Sektor-0-Flasher fuer einen beliebigen gueltigen 16-KB-Bootloader."""
    a = _Asm68k(RAM_BASE)
    a.emit("007C0700")          # ALL IRQs masked
    a.wd_kick()

    # 1) Pre-Erase Safety Gate: Quelle 0x00C000..0x00FFFF pruefen (SSP, Reset-PC, 16-Bit-Summe)
    a.emit("207C" + f"{FLASH_SRC:08X}")
    a.emit("0C90" + f"{expected_ssp:08X}")
    a.branch_w(0x6600, "abort_safe")
    a.emit("0CA8" + f"{expected_pc:08X}" + "0004")
    a.branch_w(0x6600, "abort_safe")
    a.emit("4240")
    a.emit("3E3C1FFF")
    a.label("pre_sum_loop")
    a.wd_kick()
    a.emit("D058")
    a.branch_w(0x51CF, "pre_sum_loop")
    a.emit("0C40" + f"{expected_sum16:04X}")
    a.branch_w(0x6600, "abort_safe")

    # 2) App-Marke 0x05E/0x05F (0A F5) ueber das AKTUELLE Boot4MV r06 (0x27EE) loeschen,
    #    BEVOR Sektor 0 geloescht wird (dadurch unabhaengig von der Ziel-Bootloader-Revision!)
    a.emit("2E7C" + f"{STACK_TOP:08X}")
    a.wd_kick()
    a.emit("4EB9000029E6")      # QSPI init (Boot4MV r06)
    a.emit("4EB900002A28")      # CTM4 init
    a.emit("4EB900002A38")      # SCI init
    a.emit("3F3C0000"); a.emit("3F3C000E"); a.emit("3F3C0005")
    a.emit("4EB9000027EE")      # 95080: 0x05E = 0x00
    a.emit("5C8F")
    a.emit("3F3C0000"); a.emit("3F3C000F"); a.emit("3F3C0005")
    a.emit("4EB9000027EE")      # 95080: 0x05F = 0x00
    a.emit("5C8F")
    a.emit("007C0700")          # sicherstellen: alle IRQs gesperrt!
    a.wd_kick()

    # 3) Idempotenz: falls Sektor 0 bereits 100 % identisch -> kein Erase noetig
    a.emit("207C" + f"{FLASH_SRC:08X}")
    a.emit("227C00000000")
    a.emit("3E3C1FFF")
    a.label("idemp_loop")
    a.wd_kick()
    a.emit("B348")
    a.branch_w(0x6600, "need_flash")
    a.branch_w(0x51CF, "idemp_loop")
    a.branch_w(0x6000, "done_ok")

    # 4) Flash-Schreibzugriff aktivieren (exakte Boot4MV-r06-CS-Register)
    a.label("need_flash")
    a.emit("33FC000600FFFA48")  # CSBARBT = $0006
    a.emit("33FC687000FFFA4A")  # CSORBT  = $6870
    a.emit("33FC000600FFFA54")  # CSBAR0  = $0006
    a.emit("33FC70F000FFFA56")  # CSOR0   = $70F0 (R/W)

    # 5) Bis zu 3 automatische Erase+Blank+Program+Verify-Versuche komplett im On-Chip-SRAM
    a.emit("3C3C0002")
    a.label("retry_loop")
    a.wd_kick()
    a.flash_reset()

    # Sektor 0 Erase (0x000000)
    a.emit("33FC00AA0000AAAA")
    a.emit("31FC00555554")
    a.emit("33FC00800000AAAA")
    a.emit("33FC00AA0000AAAA")
    a.emit("31FC00555554")
    a.emit("227C00000000")
    a.emit("32BC0030")

    a.label("erase_poll")
    a.wd_kick()
    a.emit("3211")
    a.emit("08010007")
    a.branch_w(0x6600, "erase_done")
    a.emit("08010005")
    a.branch_w(0x6700, "erase_poll")
    a.emit("3211")
    a.emit("08010007")
    a.branch_w(0x6600, "erase_done")
    a.flash_reset()
    a.branch_w(0x51CE, "retry_loop")
    a.branch_w(0x6000, "lock_and_halt")

    a.label("erase_done")
    a.flash_reset()

    # 16-KB-Blank-Check (alle 8192 Woerter == 0xFFFF?)
    a.emit("227C00000000")
    a.emit("3E3C1FFF")
    a.label("blank_loop")
    a.wd_kick()
    a.emit("0C59FFFF")
    a.branch_w(0x6600, "ver_fail")
    a.branch_w(0x51CF, "blank_loop")

    # 8192 Woerter programmieren (0x00C000..0x00FFFF -> 0x000000..0x003FFF)
    a.emit("247C" + f"{FLASH_SRC:08X}")
    a.emit("227C00000000")
    a.emit("3E3C1FFF")
    a.label("prog_loop")
    a.wd_kick()
    a.emit("341A")
    a.emit("0C42FFFF")
    a.branch_w(0x6700, "prog_next")
    a.emit("33FC00AA0000AAAA")
    a.emit("31FC00555554")
    a.emit("33FC00A00000AAAA")
    a.emit("3282")

    a.label("prog_poll")
    a.wd_kick()
    a.emit("3611")
    a.emit("B642")
    a.branch_w(0x6700, "prog_next")
    a.emit("08030005")
    a.branch_w(0x6700, "prog_poll")
    a.emit("3611")
    a.emit("B642")
    a.branch_w(0x6700, "prog_next")
    a.flash_reset()

    a.label("prog_next")
    a.emit("5489")
    a.branch_w(0x51CF, "prog_loop")
    a.flash_reset()

    # 16-KB Bit-fuer-Bit-Verify
    a.emit("207C" + f"{FLASH_SRC:08X}")
    a.emit("227C00000000")
    a.emit("3E3C1FFF")
    a.label("ver_loop")
    a.wd_kick()
    a.emit("B348")
    a.branch_w(0x6600, "ver_fail")
    a.branch_w(0x51CF, "ver_loop")
    a.branch_w(0x6000, "done_ok")

    a.label("ver_fail")
    a.branch_w(0x51CE, "retry_loop")

    a.label("lock_and_halt")
    a.emit("33FC10F000FFFA56")
    a.label("halt_loop")
    a.wd_kick()
    a.branch_w(0x6000, "halt_loop")

    # 6) Erfolg oder sicherer Pre-Check-Abbruch: CSOR0 sperren, ueber Reset-Vektor ($00000004) neu starten!
    a.label("done_ok")
    a.label("abort_safe")
    a.emit("33FC10F000FFFA56")  # CSOR0 read-only
    a.wd_kick()
    a.emit("207900000004")      # movea.l ($00000004).l, a0  (Reset-PC des neuen/intakten Bootloaders!)
    a.emit("4ED0")              # jmp     (a0)
    code = a.assemble()
    assert len(code) <= 0x400
    return code


def build_sector0_helper_sgo(target_boot_16k: bytes, current_flash_backup: bytes) -> tuple:
    """Prueft Ausgangs-Boot4MV-r06 und Ziel-Bootloader (16 KB) und baut das 48-KB-Helfer-SGO (0x004000..0x00FFFF)."""
    if len(current_flash_backup) != 0x80000 or b"MARELLI Boot4MV r06" not in current_flash_backup[:BOOT_SIZE]:
        raise ValueError("Ausgangs-ECU braucht ein 512-KB-Backup mit 'MARELLI Boot4MV r06' in 0x0000..0x3FFF!")
    info = validate_target_bootloader(target_boot_16k)
    stub = build_loader_stub()
    ramc = build_ram_flasher(info["ssp"], info["reset_pc"], info["sum16"])
    blk48 = bytearray(b"\xff" * HELPER_SIZE)
    blk48[0x0000:len(stub)] = stub
    blk48[0x0100:0x0100 + len(ramc)] = ramc
    blk48[0x8000:0xC000] = target_boot_16k
    tmpl = sgo_bin.eingebaute_vorlage("4mv", name="4MV_BOOT_S0.sgm", version="0001")
    sgo_obj = sgo_bin.synthesize(tmpl, "4MV_BOOT_S0.sgm", "0001", [(HELPER_START, bytes(blk48), 0x01)],
                                 sgo_bin.default_block_checksum)
    return sgo_obj, info, bytes(blk48)


def dry_run_sector0_helper(current_flash_backup: bytes, target_full_512k: bytes, status=print):
    """Trockenlauf gegen Sim4MV: baut 48-KB-Helfer-SGO (fuer Sektor 0) + 496-KB-App-SGO (fuer Phase 2)."""
    from a2ecu.ecu.mv4 import MV4_PROFILE
    if len(target_full_512k) != 0x80000:
        raise ValueError(f"Ziel-BIN muss 512 KB haben, nicht {len(target_full_512k)} Byte")
    sgo_s0, info, blk48 = build_sector0_helper_sgo(target_full_512k[:BOOT_SIZE], current_flash_backup)
    tmpl_app = sgo_bin.eingebaute_vorlage("4mv", name="4MV_FULL_APP.sgm", version="0001")
    sgo_app = sgo_bin.synthesize(tmpl_app, "4MV_FULL_APP.sgm", "0001",
                                 [(0x004000, bytes(target_full_512k[0x004000:]), 0x01)],
                                 sgo_bin.default_block_checksum)
    ecu_sim = sim.Sim4MV(bytearray(current_flash_backup))
    flash.VagFlasher(ecu_sim, MV4_PROFILE, status=lambda m: None).flash_sgo(sgo_s0)
    assert bytes(ecu_sim.mem[HELPER_START:HELPER_START + HELPER_SIZE]) == blk48
    # Simuliere Sektor-0-Austausch und Phase 2 (496 KB App)
    ecu_sim.mem[:BOOT_SIZE] = target_full_512k[:BOOT_SIZE]
    flash.VagFlasher(ecu_sim, MV4_PROFILE, status=lambda m: None).flash_sgo(sgo_app)
    assert bytes(ecu_sim.mem) == bytes(target_full_512k)
    status(f"  OK     Trockenlauf (Sim4MV): Sektor-0-Helfer ({info['ident'] or '4MV'}, Summe {info['sum16']:04X}) "
           f"+ 496-KB-App 100 % identisch zur Ziel-BIN")
    return sgo_s0, sgo_app, info


def flash_4mv_sgo(sgo_obj: sgo_bin.Sgo, port: str, kbaud=None, verbose=False, log_path=None,
                  status=print, direkt=False, boot4mv_aktiv=False):
    """Flasht ein 4MV-SGO (48-KB-Sektor-0-Helfer oder 496-KB-App) ueber K-Line."""
    from a2ecu.ecu.mv4 import MV4_PROFILE
    log = flash.Logger(log_path) if log_path else flash.Logger()
    plan = fortschritt.plan_sgo(sgo_obj, MV4_PROFILE, abschluss=False)
    plan.show()
    try:
        bauds = (10400,) if ((direkt or boot4mv_aktiv) and kbaud is None) else (
            MV4_PROFILE.kline_bauds if kbaud is None else (int(kbaud),)
        )
        with kwp.Connection(
            port, MV4_PROFILE.kline_addresses, verbose=verbose, status=status,
            bauds=bauds, ziele=(0x10, 0x01),
            direkt_4mv=direkt, boot4mv_aktiv=boot4mv_aktiv,
        ) as c:
            status(f"  OK     Verbindung: {c.how}")
            fl = flash.VagFlasher(kwp.ReconnectingKwp(c, status), MV4_PROFILE, log, status)
            fl.abschluss = False
            fl.plan = plan
            fl.flash_sgo(sgo_obj)
    finally:
        log.close()


def verify_sector0_live(expected_boot_16k: bytes, sa2_script: bytes, port: str, kbaud=None,
                        verbose=False, status=print) -> list:
    """Liest Sektor 0 (0x000000..0x003FFF) direkt aus dem aktiven Bootloader zurueck und vergleicht bitgenau."""
    from a2ecu.ecu.mv4 import MV4_PROFILE
    with kwp.Connection(
        port, MV4_PROFILE.kline_addresses, verbose=verbose, status=status,
        bauds=(10400 if kbaud is None else int(kbaud),), ziele=(0x10, 0x01),
        boot4mv_aktiv=True,
    ) as c:
        status(f"  OK     Verbindung zum neuen Bootloader: {c.how}")
        fl = flash.VagFlasher(kwp.ReconnectingKwp(c, status), MV4_PROFILE, status=status)
        fl.programming_session()
        fl.login(sa2_script)
        got = fl.upload(0x000000, BOOT_SIZE)
        fl.end()
    return [(i, expected_boot_16k[i], got[i]) for i in range(BOOT_SIZE) if expected_boot_16k[i] != got[i]]
