"""Bosch EDC16 (EDC16U1 / EDC16U31 / EDC16U34, MPC555/562) - Profil & Plugin.

Status: EXPERIMENTELL (noch nicht am echten Steuergeraet getestet).
Hinweis: EDC16 nutzt einen PowerPC MPC555/562 (KEIN C167-Bootmode - Fallnetz ist BDM!).
Aeltere EDC16U1 sprechen noch K-Line (KWP2000/KWP1281), neuere EDC16U31/U34 zusaetzlich CAN TP2.0.
"""
from a2ecu.ecu.base import AnlernConfig, Capabilities, EcuPlugin, Profile
from a2ecu.ecu.edc16 import edc16chk, edc16ee

EDC16_CAPS = Capabilities(
    obd_read=False,
    obd_write=False,
    obd_write_experimental=True,
    bootmode_flash=False,          # MPC555/562 -> kein C167-ME7BootTool! (BDM-Schnittstelle)
    bootmode_eeprom=False,
    eeprom_obd_read=False,
    eeprom_virgin=False,
    eeprom_virgin_write_via="bdm",
    eeprom_fgn=False,
    eeprom_status_edit=False,
    bench_direct=False,
    kwp1281_diag=True,             # K-Line Diagnose bei EDC16U1/U31 (wenn K-Line bestueckt)
    wfs_anlernen=True,             # WFS3/WFS4-Vorbereitung (KWP1281 Kanal 50 bei WFS3-EDC16U1)
    sgo_builtin=False,
    chip_erase=False,
    abschluss_c5=False,
)

EDC16_ANLERNEN = AnlernConfig(
    unterstuetzt=True,
    adresse=0x01,
    kwp1281_bauds=(10400, 9600),
    kanal_wfs=50,
    kanal_lesewert_erwartet=32000,
    mwb_ident=81,
    mwb_wfs_status=91,
    braucht_login_bei_gebraucht=True,
    braucht_login_bei_virgin=False,
    wsc_standard=12345,
    zuendung_pause_s=60,
    hinweis="[EXPERIMENTELL] EDC16: KWP1281 Kanal 50 funktioniert nur bei EDC16U1 mit WFS3 und K-Line "
            "(z.B. fruehe Touran/Golf 5/T5/A3 8P). Neuere WFS4-EDC16U31/U34 nutzen CAN TP2.0 & CS/MAC.",
)

EDC16_PROFILE = Profile(
    key="edc16",
    title="Bosch EDC16U1 / U31 / U34 (TDI PD, MPC555/562)",
    hw_hint="03G906016x / 03G906021x, MPC555/562, Flash 1-2 MB, EEPROM ST95320 (4 KB)",
    image_base=0x000000,
    image_size=0x200000,
    endian="big",
    eeprom="ST95320 (4 KB)",
    sgo_format=0x11,
    protected=(0x000000, 0x03FFFF),
    obd_flash="experimentell - noch nicht am echten Steuergeraet getestet (K-Line / CAN TP2.0)",
    obd_read="experimentell - noch nicht am echten Steuergeraet getestet",
    kline_addresses=(0x01, 0x11),
    erase_fingerprint=False,
    transfer_chunk=128,
    bootmode="",                   # kein C167BootTool - BDM noetig
    rom_checksum="edc16",
    obd_write=False,
    obd_write_experimental=True,
    kline_bauds=(10400, 9600),
    experimental=True,
    experimental_note="EDC16: noch nicht am echten Steuergeraet getestet (MPC555/562, kein C167-Bootmode; 95320-Analyse & K-Line-Diagnose vorbereitet)",
    caps=EDC16_CAPS,
    anlernen=EDC16_ANLERNEN,
    notes=[
        "Bosch EDC16U1 (1 MB, AM29BL802CB) und EDC16U31/U34 (2 MB, M58BW016DB), EEPROM ST95320 (4 KB).",
        "WICHTIG: MPC555/562 PowerPC - ME7BootTool (C167) funktioniert hier NICHT; Fallnetz ist BDM.",
        "Status EXPERIMENTELL: erst nach Test an einem echten EDC16-Teststeuergeraet freigeben.",
    ],
)


class Edc16Plugin(EcuPlugin):
    profile = EDC16_PROFILE

    def check_checksum(self, img: bytes) -> dict:
        return edc16chk.check(img)

    def fix_checksum(self, img: bytes, boot: bool = False):
        return edc16chk.fix(img, boot=boot)

    def parse_eeprom(self, img: bytes) -> dict:
        return edc16ee.edc16_auswerten(img)

    def report_eeprom(self, img: bytes) -> list:
        return edc16ee.edc16_bericht(img)


PLUGIN = Edc16Plugin()
