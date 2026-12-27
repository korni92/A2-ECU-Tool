"""Bosch EDC15V / EDC15VM+ (VAG 1.9 TDI VP37, z.B. ALH/AHF/ASV/AFN) - Profil & Plugin.

Status: EXPERIMENTELL (noch nicht am echten Steuergeraet getestet).
Teilt sich das 24C04-EEPROM- & 512-KB-Flash-Basismodul mit `a2ecu.ecu.edc15p`.
"""
from a2ecu.ecu.base import AnlernConfig, Capabilities, EcuPlugin, Profile
from a2ecu.ecu.edc15p import edc15chk, edc15ee

EDC15_CAPS = Capabilities(
    obd_read=False,
    obd_write=False,
    obd_write_experimental=True,
    bootmode_flash=True,           # C167 + AM29F400BT
    bootmode_eeprom=False,
    eeprom_obd_read=False,
    eeprom_virgin=False,
    eeprom_virgin_write_via="obd",
    eeprom_fgn=False,
    eeprom_status_edit=False,
    bench_direct=False,
    kwp1281_diag=True,
    wfs_anlernen=True,             # KWP1281 Kanal 50 (ab WFS3 / EDC15VM+)
    sgo_builtin=False,
    chip_erase=False,
    abschluss_c5=False,
)

EDC15_ANLERNEN = AnlernConfig(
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
    hinweis="[EXPERIMENTELL] EDC15V / EDC15VM+: WFS3-Anlernen per KWP1281 Kanal 50 (nur WFS3-Steuergeraete; "
            "aeltere WFS2-EDC15V nutzen Kanal 00 ohne PIN). Pruefung ueber MWB 081/091.",
)

EDC15_PROFILE = Profile(
    key="edc15",
    title="Bosch EDC15V / EDC15VM+ (1.9 TDI VP37)",
    hw_hint="038906012x / 038906018x, C167, Flash 512 KB (29F400BT), EEPROM 24C04",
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
    experimental_note="EDC15V/VM+: noch nicht am echten Steuergeraet getestet (KWP1281-Diagnose, WFS3-Anlernen & 24C04-Analyse vorbereitet)",
    caps=EDC15_CAPS,
    anlernen=EDC15_ANLERNEN,
    notes=[
        "Bosch EDC15V / EDC15VM+ (Verteilereinspritzpumpe VP37, z.B. Golf 4 / A3 8L / Passat 3B 1.9 TDI).",
        "Hinweis: Aeltere EDC15V mit WFS2 nutzen Anpassungskanal 00 statt Kanal 50; ab EDC15VM+ (WFS3) Kanal 50.",
        "Status EXPERIMENTELL: erst nach Test an einem echten EDC15-Steuergeraet freigeben.",
    ],
)


class Edc15Plugin(EcuPlugin):
    profile = EDC15_PROFILE

    def check_checksum(self, img: bytes) -> dict:
        return edc15chk.check(img)

    def fix_checksum(self, img: bytes, boot: bool = False):
        return edc15chk.fix(img, boot=boot)

    def parse_eeprom(self, img: bytes) -> dict:
        return edc15ee.edc15_auswerten(img)

    def report_eeprom(self, img: bytes) -> list:
        return edc15ee.edc15_bericht(img)


PLUGIN = Edc15Plugin()
