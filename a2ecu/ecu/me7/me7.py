"""Bosch ME7.1.1 / ME7.5.10 - Profil & Plugin."""
from a2ecu.ecu.base import AnlernConfig, Capabilities, EcuPlugin, Profile
from a2ecu.ecu.me7 import me7chk, me7eeprom

ME7_CAPS = Capabilities(
    obd_read=False,
    obd_write=False,
    obd_write_experimental=True,
    bootmode_flash=True,
    bootmode_eeprom=False,
    eeprom_obd_read=False,
    eeprom_kline_write=True,
    eeprom_virgin=True,
    eeprom_virgin_write_via="kline-st10/bootmode",
    bench_direct=False,
    kwp1281_diag=True,
    wfs_anlernen=True,
    sgo_builtin=False,
)

ME7_ANLERNEN = AnlernConfig(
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
    hinweis="ME7: Gebraucht -> Spender-PIN als KWP1281-Login (0x2B), Virgin -> direkt Kanal 50. "
            "Pruefung ueber MWB 081 (FIN + WFS-Kennung) und MWB 091 (WFS-Status).",
)

ME7_PROFILE = Profile(
    key="me7",
    title="Bosch ME7.1.1 (Referenz A3 3.2 DQ)",
    hw_hint="022906032x, ST10F275/C167, ext. Flash 1 MB, EEPROM 95P08/95160",
    image_base=0x800000,
    image_size=0x100000,
    endian="little",
    eeprom="95P08 (1 KB) / 95160 (2 KB)",
    sgo_format=0x11,
    protected=(0x800000, 0x80FFFF),
    obd_flash="SGO-Format belegt (022906032LP); OBD-Zugriff noch nicht am echten Geraet getestet",
    obd_read="nicht geprueft",
    kline_addresses=(0x11, 0x01),
    erase_fingerprint=True,
    transfer_chunk=128,
    bootmode="ME7BootTool",
    rom_checksum="me7",
    obd_write=False,
    obd_write_experimental=True,
    busy_nrcs=(0x21, 0x23),
    sektoren_obd=tuple((a, a + 0xFFFF) for a in range(0x800000, 0x900000, 0x10000)),
    experimental=True,
    experimental_note="ME7.1.1: SGO, 64x Multipoint, 95P08/95160-Virgin & ST10-K-Line-Helfer belegt/simuliert - noch nicht am echten Geraet getestet",
    caps=ME7_CAPS,
    anlernen=ME7_ANLERNEN,
    notes=[
        "SGO-Roundtrip (0x11, BCB+GEHEIM, 2 Bloecke) byte-genau bestaetigt.",
        "Multipoint-Pruefsummen (64 Deskriptoren) bestaetigt.",
        "ST10F275 (022906032LP): K-Line Bootloader im internen 832-KB-Flash, 95160/95P08 CS=P6.3 (16-Bit-SPI-Adresse).",
    ],
)


class Me7Plugin(EcuPlugin):
    profile = ME7_PROFILE

    def check_checksum(self, img: bytes) -> dict:
        return me7chk.check(img)

    def fix_checksum(self, img: bytes, boot: bool = False):
        return me7chk.fix(img, boot=boot)

    def parse_eeprom(self, img: bytes) -> dict:
        return me7eeprom.me7_auswerten(img)

    def report_eeprom(self, img: bytes) -> list:
        return me7eeprom.me7_bericht(img)

    def virgin_eeprom(self, img: bytes, **kwargs):
        return me7eeprom.me7_virgin(img)


PLUGIN = Me7Plugin()
