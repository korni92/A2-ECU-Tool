"""1-Klick-Workflows fuer Magneti Marelli IAW 4MV."""
from a2ecu.ecu import sgo_bin
from a2ecu.ecu.mv4 import mv4chk, mv4eeprom


def merge_mit_bootbereich(spender_flash: bytes, ziel_bin: bytes) -> bytes:
    """Kombiniert Bootloader 0x0000..0x3FFF der Spender-ECU mit Programm/Daten 0x4000..0x7FFFF."""
    if len(spender_flash) != 0x80000 or len(ziel_bin) != 0x80000:
        raise ValueError("Beide 4MV-Dateien muessen genau 512 KB (524288 Byte) gross sein")
    return bytes(spender_flash[:0x4000]) + bytes(ziel_bin[0x4000:])


def sgo_bauen(profile, flash_bin: bytes, template_sgo=None, fix_checksums: bool = False):
    """1-Klick: 4MV-BIN (optional mit Pruefsummen-Korrektur) in fertige SGO verpacken."""
    data = bytes(flash_bin)
    if b"AMERLL IoBtoM4" in data:
        data = bytes(b for i in range(0, len(data), 2) for b in (data[i + 1], data[i]))
    cs = mv4chk.check(data)
    fix_text = ""
    if not cs["ok"] and fix_checksums:
        data, fix_text = mv4chk.fix(data)
        cs = mv4chk.check(data)
    built, ist_eingebaut = sgo_bin.build_for_profile(profile, data, template=template_sgo)
    return built, ist_eingebaut, cs, fix_text


def virgin_erzeugen(eeprom_bytes: bytes, status_code: int = 0):
    """1-Klick: 4MV-95080-EEPROM in den WFS3-Auslieferungszustand versetzen (fuer SPI-Programmer)."""
    neu, diff = mv4eeprom.mv4_virgin(eeprom_bytes, status_code=status_code)
    return neu, diff, mv4eeprom.mv4_bericht(neu)
