"""1-Klick-Workflows fuer Bosch MED7.5.11."""
from a2ecu.ecu import sgo_bin
from a2ecu.ecu.med7511 import med7511chk, med7511eeprom


def sgo_bauen(profile, flash_bin: bytes, template_sgo=None, fix_checksums: bool = False):
    """1-Klick: MED7.5.11-BIN (optional mit Pruefsummen-Korrektur) in fertige SGO verpacken."""
    data = bytes(flash_bin)
    cs = med7511chk.check(data)
    fix_text = ""
    if not cs["ok"] and fix_checksums:
        data, fix_text = med7511chk.fix(data, boot=False)
        cs = med7511chk.check(data)
    built, ist_eingebaut = sgo_bin.build_for_profile(profile, data, template=template_sgo)
    return built, ist_eingebaut, cs, fix_text


def virgin_erzeugen(eeprom_bytes: bytes, reset_flash_status: bool = False):
    """1-Klick: MED7.5.11-95040-EEPROM in den WFS3-Auslieferungszustand versetzen (bereit fuer Bootmode)."""
    neu, diff = med7511eeprom.med7_virgin(eeprom_bytes, reset_flash_status=reset_flash_status)
    return neu, diff, med7511eeprom.med7_bericht(neu)
