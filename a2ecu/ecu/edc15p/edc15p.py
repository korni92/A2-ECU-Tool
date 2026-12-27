"""Bosch EDC15P+ (Audi A2 1.2 TDI ANY, 1.4 TDI AMF / BHC / ATL) - Profil & Plugin.

Status: EXPERIMENTELL (noch nicht am echten Steuergeraet getestet).
Sobald die Funktionen am echten A2-EDC15P+-Teststeuergeraet verifiziert sind,
genuegt es hier `experimental=False` (und die verifizierten Caps) umzuschalten.
"""
from a2ecu.ecu.base import AnlernConfig, Capabilities, EcuPlugin, Profile
from a2ecu.ecu.edc15p import edc15chk, edc15ee

EDC15P_CAPS = Capabilities(
    obd_read=False,
    obd_write=False,
    obd_write_experimental=True,
    bootmode_flash=True,           # C167 + AM29F400BT (ME7BootTool-Fallnetz kompatibel)
    bootmode_eeprom=False,
    eeprom_obd_read=False,         # KWP2000 24C04-Read folgt nach Test am echten STG
    eeprom_virgin=False,           # erst nach Gegenpruefung an echtem 24C04-Dump
    eeprom_virgin_write_via="obd",
    eeprom_fgn=False,
    eeprom_status_edit=False,
    bench_direct=False,
    kwp1281_diag=True,
    wfs_anlernen=True,             # KWP1281 Kanal 50 + MWB 081/091
    sgo_builtin=False,
    chip_erase=False,
    abschluss_c5=False,
)

EDC15P_ANLERNEN = AnlernConfig(
    unterstuetzt=True,
    adresse=0x01,
    kwp1281_bauds=(10400, 9600, 9800),
    kanal_wfs=50,
    kanal_lesewert_erwartet=32000,
    mwb_ident=81,
    mwb_wfs_status=91,
    braucht_login_bei_gebraucht=True,
    braucht_login_bei_virgin=False,
    wsc_standard=12345,
    zuendung_pause_s=60,
    hinweis="[EXPERIMENTELL] EDC15P+ (A2 1.2/1.4 TDI): KWP1281 Kanal 50 wie MED7/ME7. "
            "Gebraucht -> Spender-PIN als Login (0x2B), Virgin -> direkt Kanal 50. "
            "Pruefung ueber MWB 081 (FIN + WFS-ID) und MWB 091 (WFS-Status).",
)

EDC15P_PROFILE = Profile(
    key="edc15p",
    title="Bosch EDC15P+ (A2 1.2/1.4 TDI ANY/AMF/BHC/ATL)",
    hw_hint="045906019x / 038906019x, C167, Flash 512 KB (29F400BT), EEPROM 24C04",
    image_base=0x000000,
    image_size=0x080000,
    endian="little",
    eeprom="24C04 (512 B)",
    sgo_format=0x11,
    protected=(0x000000, 0x00FFFF),
    obd_flash="experimentell - noch nicht am echten Steuergeraet getestet",
    obd_read="experimentell - noch nicht am echten Steuergeraet getestet",
    kline_addresses=(0x01, 0x11),
    erase_fingerprint=False,
    transfer_chunk=128,
    bootmode="ME7BootTool",
    rom_checksum="edc15",
    obd_write=False,
    obd_write_experimental=True,
    kline_bauds=(10400, 9600, 9800),
    experimental=True,
    experimental_note="EDC15P+: noch nicht am echten Steuergeraet getestet (KWP1281-Diagnose, WFS3-Anlernen & 24C04-Analyse vorbereitet)",
    caps=EDC15P_CAPS,
    anlernen=EDC15P_ANLERNEN,
    notes=[
        "Deckt alle Audi A2 Dieselmotoren ab: 1.2 TDI (ANY), 1.4 TDI 75 PS (AMF, BHC) und 1.4 TDI 90 PS (ATL).",
        "Hardware: Infineon C167 + AM29F400BT (512 KB) + 24C04 EEPROM (512 B).",
        "Status EXPERIMENTELL: KWP1281-Diagnose, WFS3-Kanal-50 und 24C04-Auswertung bereit; "
        "OBD-Flash/EEPROM-Lesen & tdi41-Pruefsumme werden am echten Teststeuergeraet verifiziert.",
    ],
)


class Edc15pPlugin(EcuPlugin):
    profile = EDC15P_PROFILE

    def check_checksum(self, img: bytes) -> dict:
        return edc15chk.check(img)

    def fix_checksum(self, img: bytes, boot: bool = False):
        return edc15chk.fix(img, boot=boot)

    def parse_eeprom(self, img: bytes) -> dict:
        return edc15ee.edc15_auswerten(img)

    def report_eeprom(self, img: bytes) -> list:
        return edc15ee.edc15_bericht(img)


PLUGIN = Edc15pPlugin()
