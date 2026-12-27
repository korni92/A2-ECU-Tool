"""Bosch MED7.5.11 (Audi A2 1.6 FSI BAD) - Profil & Plugin."""
from a2ecu.ecu.base import AnlernConfig, Capabilities, EcuPlugin, Profile
from a2ecu.ecu.med7511 import med7511chk, med7511eeprom

MED7_CAPS = Capabilities(
    obd_read=True,
    obd_write=True,
    obd_write_experimental=False,
    bootmode_flash=True,
    bootmode_eeprom=True,
    eeprom_obd_read=True,
    eeprom_kline_write=True,
    eeprom_virgin=True,
    eeprom_virgin_write_via="kline-64k/bootmode",
    eeprom_fgn=True,
    eeprom_status_edit=True,
    bench_direct=False,
    kwp1281_diag=True,
    wfs_anlernen=True,
    sgo_builtin=True,
    chip_erase=True,
    abschluss_c5=True,
)

MED7_ANLERNEN = AnlernConfig(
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
    hinweis="MED7.5.11: Gebraucht -> Spender-PIN als KWP1281-Login (0x2B), Virgin -> direkt Kanal 50. "
            "Pruefung ueber MWB 081 (FIN + WFS-Kennung) und MWB 091 (WFS-Status).",
)

MED7_PROFILE = Profile(
    key="med7",
    title="Bosch MED7.5.11 (A2 1.6 FSI BAD)",
    hw_hint="036906013x, C167, Flash AM29F800BB 1 MB, EEPROM 95040",
    image_base=0x800000,
    image_size=0x100000,
    endian="little",
    eeprom="95040 (512 Byte)",
    sgo_format=0x11,
    protected=(0x800000, 0x80FFFF),
    obd_flash="belegt (Teststeuergeraet 036906013F 4628, 29.11.2026: SGO mit 2 Bloecken geflasht, "
              "Rueckleseprobe ueber OBD identisch, Steuergeraet startet)",
    obd_read="belegt (med7diag: Programmier-Session, Login, RequestUpload 0x35; Wegfahrsperre muss "
             "authentifiziert sein; setzt Flash-Flag und Zaehler im EEPROM 0x1E8/0x1E9)",
    kline_addresses=(0x11, 0x01),
    erase_fingerprint=True,
    transfer_chunk=128,
    bootmode="ME7BootTool",
    rom_checksum="me7",
    obd_write=True,
    obd_read_via="med7diag",
    sgo_layout=((0x810000, 0x81FFFF), (0x820000, 0x8FFFFF)),
    busy_nrcs=(0x21, 0x23),
    abschluss_c5=3,
    fast_chunk=250,
    fast_belegt=True,
    ident_bereich=(0x818000, 0x81818F),
    ident_sicherung=(0x80FC00, 0x80FD8F),
    boot_eeprom_cs=("Port4", "Pin7"),
    sektoren_obd=((0x810000, 0x81FFFF),) + tuple((a, a + 0xFFFF) for a in range(0x820000, 0x900000, 0x10000)),
    caps=MED7_CAPS,
    anlernen=MED7_ANLERNEN,
    notes=[
        "Bootmode lesen und schreiben am Teststeuergeraet erprobt (med7toolbox).",
        "OBD-Lesen per RequestUpload erprobt, byte-gleich zum Bootmode-Dump.",
        "Pruefsummen: 64+2 Multipoint (0x1FBDE), 2 MoF-Zusatz (0x142A6), Main ROM (0xFFFE0), "
        "Boot-Header (0x001E0) und ROMSYS (0x808000).",
        "Auslieferungszustand (Virgin): Werksseiten 1/2 (Status 0x04), 3/4 (PIN FF FF, Key 0), 11-16 (XXXXX) "
        "direkt aus dem MED7.5.11-ROM (0x02ED2E), per Bootmode schreibbar.",
        "Bootmode: ME7BootTool -readextflash / -writeextflash me7 (AM29F800BB, Bottom Boot).",
        "Seed/Key: SA2 wie ME7 (0x5FBD5DBD, 5 Runden) - Konstante im Bootbereich 0x443C/0x95F6.",
        "Chip-Erase am Geraet erprobt (12.12.2026): 4699 -> 5130 -> 4628 komplett ueber OBD.",
    ],
)


class Med7511Plugin(EcuPlugin):
    profile = MED7_PROFILE

    def check_checksum(self, img: bytes) -> dict:
        return med7511chk.check(img)

    def fix_checksum(self, img: bytes, boot: bool = False):
        return med7511chk.fix(img, boot=boot)

    def parse_eeprom(self, img: bytes) -> dict:
        return med7511eeprom.med7_immo_lesen(img)

    def report_eeprom(self, img: bytes) -> list:
        return med7511eeprom.med7_bericht(img)

    def virgin_eeprom(self, img: bytes, reset_flash_status: bool = False):
        return med7511eeprom.med7_virgin(img, reset_flash_status=reset_flash_status)


PLUGIN = Med7511Plugin()
