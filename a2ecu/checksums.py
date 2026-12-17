"""Einheitlicher Pruefsummen-Dispatcher -> delegiert an a2ecu/ecu/<ecu>/<ecu>chk.py."""
from a2ecu.ecu import PLUGINS
from a2ecu.ecu.me7.me7chk import me7_available, me7sum_available, me7sum_second_opinion
from a2ecu.ecu.med7511.med7511chk import (
    MED7_BOOT_TABLE, MED7_CPU_BASE, MED7_FLASH_SIZE, MED7_MAIN_ROM, MED7_MOF_TABLE,
    MED7_MP_TABLE_64, MED7_MP_TABLE_66, ROMSYS_BASE, ROMSYS_HDR,
    collect as med7511_collect, fix_blocks as med7511_fix,
    romsys, romsys_ausgleich, romsys_layout, romsys_seiten_adressen,
    verify_blocks as med7511_verify,
)
from a2ecu.ecu.mv4.mv4chk import (
    MV4_BOOT_R06_SUM, MV4_CS, MV4_CS_INV, MV4_FULL_CS, MV4_FULL_CS_INV,
    MV4_FULL_HDR, MV4_MOF_CS, MV4_MOF_CS_INV, MV4_ROM,
    mv4_boot_sum, mv4_check, mv4_details, mv4_fix, mv4_has_full_cs,
    mv4_mof_range, mv4_rom_sum,
)


def check(profile_key: str, img: bytes) -> dict:
    pl = PLUGINS.get(profile_key)
    if pl is None:
        return {"verfahren": "", "ok": None, "text": "kein Verfahren fuer dieses Profil", "fehler": [], "bloecke": []}
    return pl.check_checksum(img)


def fix(profile_key: str, img: bytes, boot: bool = False):
    pl = PLUGINS.get(profile_key)
    if pl is None:
        raise ValueError("kein Korrekturverfahren fuer dieses Profil")
    return pl.fix_checksum(img, boot=boot)
