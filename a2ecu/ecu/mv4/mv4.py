"""Magneti Marelli IAW 4MV (Audi A2 1.4 BBY) - Profil & Plugin."""
from a2ecu.ecu.base import AnlernConfig, Capabilities, EcuPlugin, Profile
from a2ecu.ecu.mv4 import mv4chk, mv4eeprom

MV4_CAPS = Capabilities(
    obd_read=True,
    obd_write=True,
    obd_write_experimental=False,
    bootmode_flash=False,
    bootmode_eeprom=False,
    eeprom_obd_read=True,
    eeprom_kline_write=True,
    eeprom_virgin=True,
    eeprom_virgin_write_via="kline-8k",
    eeprom_fgn=False,
    eeprom_status_edit=False,
    bench_direct=True,
    kwp1281_diag=True,
    wfs_anlernen=True,
    sgo_builtin=True,
    chip_erase=False,
    abschluss_c5=False,
)

MV4_ANLERNEN = AnlernConfig(
    unterstuetzt=True,
    adresse=0x01,
    kwp1281_bauds=(9800, 10400, 9600),
    kanal_wfs=50,
    kanal_lesewert_erwartet=32000,
    mwb_ident=81,
    mwb_wfs_status=0,
    braucht_login_bei_gebraucht=True,
    braucht_login_bei_virgin=False,
    wsc_standard=12345,
    zuendung_pause_s=60,
    hinweis="4MV: Gebraucht -> Spender-PIN als KWP1281-Login (0x2B), Virgin -> direkt Kanal 50. "
            "Pruefung ueber MWB 081 (FIN + WFS-Kennung).",
)

MV4_PROFILE = Profile(
    key="4mv",
    title="Magneti Marelli IAW 4MV (A2 1.4 BBY)",
    hw_hint="036906034xx, 68k CPU32, Flash 29F400BB 512 KB, EEPROM 95080",
    image_base=0x000000,
    image_size=0x80000,
    endian="big",
    eeprom="95080 (1 KB)",
    sgo_format=0x01,
    protected=(0x000000, 0x003FFF),
    obd_flash="belegt (036906034GM 5159 -> 036906034CA 5949, 496 KB + 8-KB-EEPROM-Helfer am Geraet belegt)",
    obd_read="belegt (036906034GM 5159 am Tisch per --direkt: 512 KB mit gueltiger Pruefsumme 0CD7/F328)",
    obd_write=True,
    obd_write_experimental=False,
    kline_addresses=(0x01, 0x11),
    kline_bauds=((9800, 10400), 10400, 9800, 10000),
    login_sperre_bit=0x04,
    login_verbot_bit=0x02,
    bootloader_kennung=b"MARELLI Boot4MV r06",
    erase_fingerprint=True,
    transfer_chunk=128,
    sgo_layout=((0x004000, 0x07FFFF),),
    bootmode="",
    rom_checksum="4mv",
    caps=MV4_CAPS,
    anlernen=MV4_ANLERNEN,
    notes=[
        "Bootloader-Dienste: 10 1A 20 27 31 33 34 35 36 37 3E 81 82 83 (Tabelle 0x3F7E).",
        "Login: 27 01 -> 4-Byte-Seed, Key per SA2 (Routine 0x1612), 27 02 Key -> 67 02 34.",
        "Loeschen: 31 C4 Start(3) Ende(3) Kennung(6, nicht alle 0); Bereich 0x4000..0x7FFFF; Ergebnis 33 C4.",
        "Download: 34 Adr(3) 01 Groesse(3) -> 74 C8; Daten = 8 Byte Schluessel + verschluesselt.",
        "Pruefung: 31 C5 Start(3) Ende(3) Summe(2); Ergebnis 33 C5 -> 73 C5 00.",
        "Lesen nach Login: 35 Adr(3) 00 Groesse(3) -> 75 3F; 36 liefert je 58 Byte (am Geraet belegt).",
        "EEPROM 95080 ueber OBD: RAM-Spiegel 0x0E446C..0x0E4801 (= EEPROM 0x000..0x395 inkl. WFS3/PIN) "
        "per KWP2000 0x2C 80 03 + 0x21 80 ohne Login lesbar (am Geraet belegt).",
        "Tisch-Bootloader (--direkt): Boot4MV r06 0x003AAA (0x80 -> 0x55 -> 'JV' -> 5-Baud 0x01 @ 10400 Baud), "
        "P3max = 250 ms (am Geraet belegt).",
        "Pruefsummen: App-ROM (0x7FFE8), Gesamt-ROM inkl. Bootloader (0x7FFBE), Ueberwachung (0x7FFEC).",
        "Auslieferungszustand (Virgin): Werks-WFS3-Block aus ROM 0x054E0E..0x054E5D (Schreiben in 95080 per SPI-Programmer).",
    ],
)


class Mv4Plugin(EcuPlugin):
    profile = MV4_PROFILE

    def check_checksum(self, img: bytes) -> dict:
        return mv4chk.check(img)

    def fix_checksum(self, img: bytes, boot: bool = False):
        return mv4chk.fix(img, boot=boot)

    def parse_eeprom(self, img: bytes) -> dict:
        return mv4eeprom.mv4_auswerten(img)

    def report_eeprom(self, img: bytes) -> list:
        return mv4eeprom.mv4_bericht(img)

    def virgin_eeprom(self, img: bytes, status_code: int = 0):
        return mv4eeprom.mv4_virgin(img, status_code=status_code)


PLUGIN = Mv4Plugin()
