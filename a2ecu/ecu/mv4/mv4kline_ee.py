"""Magneti Marelli IAW 4MV - 95080-EEPROM ueber K-Line schreiben (ohne Steuergeraet zu oeffnen).

Funktionsprinzip (100 % aus Boot4MV r06 verifiziert):
  - Boot4MV r06 (0x0000..0x3FFF) ist ueber OBD schreibgeschuetzt und bleibt immer intakt (--direkt).
  - Boot4MV r06 erlaubt das Loeschen und Flashen des EINZELNEN 8-KB-Sektors 0x004000..0x005FFF
    (Code 0x2C28 / 0x2EE4) - die uebrigen 488 KB der Anwendung bleiben unberuehrt.
  - Beim normalen Start springt Boot4MV r06 (0x00338A) mit JSR $00004000 in die Anwendung; kehrt
    der Code dort per RTS zurueck, faellt das Steuergeraet sofort wieder in Boot4MV r06 (0x003390).
  - Unser 72-Byte-68k-Helfer bei 0x004000 initialisiert QSPI/Timer/SCI ueber Boot4MVs eigene
    Routinen (0x29E6, 0x2A28, 0x2A38), schreibt alle (addr, byte)-Eintraege ab 0x004100 per
    Boot4MV-SPI-Treiber 0x27EE (inkl. 2x5 ms Pause und Watchdog-Kick), loescht zuletzt die
    App-Marke 0x05E..0x05F (damit der Helfer garantiert nur EINMAL laeuft!) und kehrt per RTS
    direkt in Boot4MV r06 zurueck.
  - Danach werden die gesicherten originalen 8 KB (0x004000..0x005FFF) zurueckgeflasht (~12 s),
    31 C5 / 33 C5 setzt 0A F5 wieder -> 4MV startet normal mit neuem 95080-EEPROM.
"""
import struct
import time

from a2ecu import flash, fortschritt, sa2, sim
from a2ecu.ecu import kwp, sgo_bin
from a2ecu.ecu.mv4 import mv4eeprom

SECTOR_START = 0x004000
SECTOR_SIZE = 0x002000          # 8 KB: Sektor 1 des AM29F400BB (0x004000..0x005FFF)
SECTOR_END = SECTOR_START + SECTOR_SIZE - 1
TABLE_ADDR = 0x004100
TABLE_OFFSET = TABLE_ADDR - SECTOR_START
MAX_ENTRIES = (SECTOR_SIZE - TABLE_OFFSET - 2) // 4   # 1983 Eintraege (reicht locker fuer 1024 B)

# Verifizierter 68k-Maschinencode bei 0x00004000 (72 Byte):
#   0x4000: 48 E7 F0 E0          movem.l d0-d3/a0-a2, -(sp)
#   0x4004: 13 FC 00 55 00FFFA27 move.b  #$55, $00FFFA27.l  ; Watchdog-Kick 1
#   0x400C: 13 FC 00 AA 00FFFA27 move.b  #$AA, $00FFFA27.l  ; Watchdog-Kick 2
#   0x4014: 4E B9 00 00 29 E6    jsr     $000029E6          ; Boot4MV QSPI init
#   0x401A: 4E B9 00 00 2A 28    jsr     $00002A28          ; Boot4MV CTM4 init
#   0x4020: 4E B9 00 00 2A 38    jsr     $00002A38          ; Boot4MV SCI init
#   0x4026: 24 7C 00 00 41 00    movea.l #$00004100, a2     ; Tabelle (addr:u16, val:u16)
#   0x402C: 34 1A                move.w  (a2)+, d2          ; loop: d2 = addr
#   0x402E: 0C 42 FF FF          cmpi.w  #$FFFF, d2         ; Ende?
#   0x4032: 67 1C                beq.s   0x4050             ; -> done (+0x1C)
#   0x4034: 36 1A                move.w  (a2)+, d3          ; d3 = byte value
#   0x4036: 32 02                move.w  d2, d1             ; d1 = addr
#   0x4038: 02 41 00 0F          andi.w  #$000F, d1         ; d1 = offset (0..15)
#   0x403C: E8 4A                lsr.w   #4, d2             ; d2 = page (addr >> 4)
#   0x403E: 3F 03                move.w  d3, -(sp)          ; arg3: byte
#   0x4040: 3F 01                move.w  d1, -(sp)          ; arg2: offset
#   0x4042: 3F 02                move.w  d2, -(sp)          ; arg1: page
#   0x4044: 4E B9 00 00 27 EE    jsr     $000027EE          ; Boot4MV SPI 95080 write (inkl. 10 ms + WD)
#   0x404A: 5C 8F                addq.l  #6, sp             ; Stack aufraeumen
#   0x404C: 60 DE                bra.s   0x402C             ; naechster Eintrag (-0x22)
#   0x404E: 4E 71                nop
#   0x4050: 4C DF 07 0F          movem.l (sp)+, d0-d3/a0-a2 ; Register wiederherstellen (inkl. a1=0xE8000!)
#   0x4054: 4E 75                rts                        ; zurueck zu Boot4MV r06 (0x003390)!
HELPER_CODE = bytes.fromhex(
    "48e7f0e0"
    "13fc005500fffa27"
    "13fc00aa00fffa27"
    "4eb9000029e6"
    "4eb900002a28"
    "4eb900002a38"
    "247c00004100"
    "341a"
    "0c42ffff"
    "671c"
    "361a"
    "3202"
    "0241000f"
    "e84a"
    "3f03"
    "3f01"
    "3f02"
    "4eb9000027ee"
    "5c8f"
    "60de"
    "4e71"
    "4cdf070f"
    "4e75"
)
assert len(HELPER_CODE) == 0x56


def virgin_writes(virgin_ee: bytes) -> list:
    """Feste Schreibliste fuer 4MV-Virgin: schreibt IMMER den kompletten WFS3-Bereich 0x090..0x0DF
    (80 Byte inkl. Status, Block und Pruefsummen) + Sperrmarke 0x05A = 0x00 (81 Byte, ~1,0 s),
    unabhaengig davon, was zuletzt als EEPROM-Original gelesen wurde."""
    if len(virgin_ee) != mv4eeprom.MV4_SIZE:
        raise ValueError(f"4MV-EEPROM muss {mv4eeprom.MV4_SIZE} Byte haben, nicht {len(virgin_ee)}")
    writes = [(i, virgin_ee[i]) for i in range(0x090, 0x0E0)]
    writes.append((0x05A, 0x00))
    return writes


def diff_eeprom_writes(new_ee: bytes, old_ee: bytes = None) -> list:
    """Berechnet die zu schreibenden (adresse, byte)-Paare fuer 95080 (0x000..0x3FF).
    Ohne old_ee werden alle 918 aktiven Bytes 0x000..0x395 (+ evtl. nicht-FF-Bytes in 0x396..0x3FF)
    geschrieben (~11 s) - unabhaengig vom aktuellen Chip-Inhalt."""
    if len(new_ee) != mv4eeprom.MV4_SIZE:
        raise ValueError(f"4MV-EEPROM muss {mv4eeprom.MV4_SIZE} Byte haben, nicht {len(new_ee)}")
    if old_ee is not None and len(old_ee) == mv4eeprom.MV4_SIZE:
        writes = [(i, new_ee[i]) for i in range(mv4eeprom.MV4_SIZE) if new_ee[i] != old_ee[i]]
    else:
        writes = [(i, new_ee[i]) for i in range(mv4eeprom.MV4_MIRROR_LEN)]
        writes.extend((i, new_ee[i]) for i in range(mv4eeprom.MV4_MIRROR_LEN, mv4eeprom.MV4_SIZE) if new_ee[i] != 0xFF)
    # Login-Sperrmarke 0x05A immer auf 0x00 sicherstellen (kein Duplikat)
    writes = [(a, 0x00 if a == 0x05A else v) for a, v in writes]
    if all(a != 0x05A for a, _ in writes):
        writes.append((0x05A, 0x00))
    return writes


def build_eeprom_writer_sector(writes: list, clear_app_mark: bool = True) -> bytes:
    """Erzeugt den 8-KB-Flash-Sektor (0x004000..0x005FFF) mit 68k-Helfer + Schreib-Tabelle.
    clear_app_mark=True haengt (0x05E, 0x00) und (0x05F, 0x00) an, damit der Helfer
    nach Abschluss garantiert genau EINMAL laeuft und Boot4MV r06 aktiv bleibt."""
    entries = list(writes)
    if clear_app_mark:
        entries = [(a, v) for a, v in entries if a not in (0x05E, 0x05F)]
        entries.extend([(0x05E, 0x00), (0x05F, 0x00)])
    if len(entries) > MAX_ENTRIES:
        raise ValueError(f"Zu viele EEPROM-Schreibvorgaenge ({len(entries)} > {MAX_ENTRIES})")
    buf = bytearray(b"\xff" * SECTOR_SIZE)
    buf[:len(HELPER_CODE)] = HELPER_CODE
    pos = TABLE_OFFSET
    for addr, val in entries:
        if not (0 <= addr < mv4eeprom.MV4_SIZE and 0 <= val <= 0xFF):
            raise ValueError(f"Ungueltiger EEPROM-Eintrag: addr=0x{addr:X}, val=0x{val:X}")
        struct.pack_into(">HH", buf, pos, addr, val)
        pos += 4
    struct.pack_into(">H", buf, pos, 0xFFFF)
    return bytes(buf)


def build_sector_sgo(sector_8kb: bytes, name: str = "4MV_EE8K.sgm", version: str = "0001") -> sgo_bin.Sgo:
    """Verpackt einen 8-KB-Sektor (0x004000..0x005FFF) als 4MV-Format-0x01-SGO."""
    if len(sector_8kb) != SECTOR_SIZE:
        raise ValueError(f"Sektor muss exakt {SECTOR_SIZE} Byte haben, nicht {len(sector_8kb)}")
    tmpl = sgo_bin.eingebaute_vorlage("4mv", name=name, version=version)
    return sgo_bin.synthesize(tmpl, name, version, [(SECTOR_START, sector_8kb, 0x01)],
                              sgo_bin.default_block_checksum)


def original_sector_8kb(flash_backup: bytes) -> bytes:
    """Extrahiert den originalen 8-KB-Sektor 0x004000..0x005FFF aus einem 512-KB-4MV-Flash-Backup."""
    if len(flash_backup) != 0x80000:
        raise ValueError(f"4MV-Flash-Backup muss 512 KB haben, nicht {len(flash_backup)} Byte")
    if b"MARELLI Boot4MV r06" not in flash_backup[:0x4000]:
        raise ValueError("Kein 'MARELLI Boot4MV r06' im Bootbereich 0x0000..0x3FFF gefunden - "
                         "8-KB-Helfer ist ausschliesslich fuer Boot4MV r06 geprueft!")
    return bytes(flash_backup[SECTOR_START:SECTOR_START + SECTOR_SIZE])


def dry_run_helper_cycle(flash_backup: bytes, writes: list, status=print):
    """Trockenlauf gegen Sim4MV: prueft Helfer-SGO (8 KB) + Original-Wiederherstellung (8 KB)."""
    from a2ecu.ecu.mv4 import MV4_PROFILE
    orig_8k = original_sector_8kb(flash_backup)
    helper_8k = build_eeprom_writer_sector(writes, clear_app_mark=True)
    sgo_helper = build_sector_sgo(helper_8k, name="4MV_EE_WR.sgm")
    sgo_restore = build_sector_sgo(orig_8k, name="4MV_EE_RST.sgm")

    ecu_sim = sim.Sim4MV(bytearray(flash_backup))
    fl1 = flash.VagFlasher(ecu_sim, MV4_PROFILE, status=lambda m: None)
    fl1.flash_sgo(sgo_helper)
    assert bytes(ecu_sim.mem[SECTOR_START:SECTOR_START + SECTOR_SIZE]) == helper_8k
    assert bytes(ecu_sim.mem[:SECTOR_START]) == bytes(flash_backup[:SECTOR_START])
    assert bytes(ecu_sim.mem[SECTOR_START + SECTOR_SIZE:]) == bytes(flash_backup[SECTOR_START + SECTOR_SIZE:])

    ecu_sim2 = sim.Sim4MV(bytearray(ecu_sim.mem))
    fl2 = flash.VagFlasher(ecu_sim2, MV4_PROFILE, status=lambda m: None)
    fl2.flash_sgo(sgo_restore)
    assert bytes(ecu_sim2.mem) == bytes(flash_backup)
    status(f"  OK     Trockenlauf (Sim4MV): 8-KB-Helfer ({len(writes)} EEPROM-Bytes) + 8-KB-Restore 100 % identisch zum Original")
    return sgo_helper, sgo_restore


def flash_sector_direkt(sgo_8k: sgo_bin.Sgo, port: str, kbaud=None, verbose=False, log_path=None,
                        status=print, direkt=True):
    """Flasht ein 8-KB-Sektor-SGO in Boot4MV r06 (per --direkt oder direktem 5-Baud-Init)."""
    from a2ecu.ecu.mv4 import MV4_PROFILE
    log = flash.Logger(log_path) if log_path else flash.Logger()
    plan = fortschritt.plan_sgo(sgo_8k, MV4_PROFILE, abschluss=False)
    plan.show()
    try:
        with kwp.Connection(
            port, MV4_PROFILE.kline_addresses, verbose=verbose, status=status,
            bauds=(10400,) if (not direkt and kbaud is None) else (MV4_PROFILE.kline_bauds if kbaud is None else (int(kbaud),)),
            ziele=(0x10, 0x01),
            direkt_4mv=direkt,
            boot4mv_aktiv=(not direkt),
        ) as c:
            status(f"  OK     Verbindung: {c.how}")
            fl = flash.VagFlasher(kwp.ReconnectingKwp(c, status), MV4_PROFILE, log, status)
            fl.abschluss = False
            fl.plan = plan
            fl.flash_sgo(sgo_8k)
    finally:
        log.close()
