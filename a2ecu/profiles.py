"""
Steuergeraete-Profile. Jede Angabe ist als belegt (aus Code/Dateien bestaetigt)
oder offen gekennzeichnet; offene Punkte fuehren im Flash-Ablauf zu Rueckfragen.
"""
from dataclasses import dataclass, field


@dataclass
class Profile:
    key: str
    title: str
    hw_hint: str
    image_base: int            # CPU-Adresse von Offset 0 im Image
    image_size: int
    endian: str                # Wortreihenfolge der Software (fuer Hinweise)
    eeprom: str
    sgo_format: int
    protected: tuple           # (start, ende) Bootbereich, wird nie geloescht/geschrieben
    obd_flash: str             # "belegt" | "teilweise belegt" | "offen"
    obd_read: str
    kline_addresses: tuple
    erase_fingerprint: bool    # 4MV: 6 Byte (nicht alle 0) hinter Start/Ende bei 31 C4
    transfer_chunk: int        # Nutzdaten je 0x36
    bootmode: str              # Werkzeug fuer Bootmode oder ""
    rom_checksum: str          # "4mv" | "me7" | ""
    obd_write: bool = True     # SGO-Flashen ueber OBD erlaubt
    obd_read_via: str = "vag"  # "vag" (a2ecu.flash) | "med7diag"
    notes: list = field(default_factory=list)


PROFILES = {
    "4mv": Profile(
        key="4mv", title="Magneti Marelli IAW 4MV (A2 1.4 BBY)",
        hw_hint="036906034xx, 68k CPU32, Flash 29F400BB 512 KB, EEPROM 95080",
        image_base=0x000000, image_size=0x80000, endian="big",
        eeprom="95080 (1 KB)", sgo_format=0x01,
        protected=(0x000000, 0x003FFF),
        obd_flash="belegt (Bootloader Boot4MV r06 disassembliert)",
        obd_read="belegt (RequestUpload 0x35 im Bootloader, Adressen bis 0x7FFFF)",
        kline_addresses=(0x01, 0x11),
        erase_fingerprint=True, transfer_chunk=128,
        bootmode="", rom_checksum="4mv",
        notes=[
            "Bootloader-Dienste: 10 1A 20 27 31 33 34 35 36 37 3E 81 82 83 (Tabelle 0x3F7E).",
            "Login: 27 01 -> 4-Byte-Seed, Key per SA2 (Routine 0x1612), 27 02 Key -> 67 02 34.",
            "Loeschen: 31 C4 Start(3) Ende(3) Kennung(6, nicht alle 0); Bereich 0x4000..0x7FFFF; Ergebnis 33 C4.",
            "Download: 34 Adr(3) 01 Groesse(3) -> 74 C8; Daten = 8 Byte Schluessel + verschluesselt.",
            "Pruefung: 31 C5 Start(3) Ende(3) Summe(2); Ergebnis 33 C5 -> 73 C5 00.",
            "Lesen nach Login: 35 Adr(3) 00 Groesse(3) -> 75 3F; 36 liefert je 58 Byte.",
            "Kein ECUReset (0x11) im Bootloader: Ende ueber 82 und Zuendung aus/an.",
        ]),
    "med7": Profile(
        key="med7", title="Bosch MED7.5.11 (A2 1.6 FSI BAD)",
        hw_hint="036906013x, C167, Flash AM29F800BB 1 MB, EEPROM 95040",
        image_base=0x800000, image_size=0x100000, endian="little",
        eeprom="95040 (512 Byte)", sgo_format=0x11,
        protected=(0x800000, 0x80FFFF),
        obd_flash="nicht vorgesehen - Schreiben nur im Bootmode",
        obd_read="belegt (med7diag: Programmier-Session, Login, RequestUpload 0x35; Wegfahrsperre muss "
                 "authentifiziert sein; setzt Flash-Flag und Zaehler im EEPROM 0x1E8/0x1E9)",
        kline_addresses=(0x11, 0x01),
        erase_fingerprint=False, transfer_chunk=128,
        bootmode="ME7BootTool", rom_checksum="me7", obd_write=False, obd_read_via="med7diag",
        notes=[
            "Bootmode lesen und schreiben am Teststeuergeraet erprobt (med7toolbox).",
            "OBD-Lesen per RequestUpload erprobt, byte-gleich zum Bootmode-Dump.",
            "Pruefsummen: Multipoint-Block per me7checksum.py (an 2 Images bestaetigt).",
            "Bootmode: ME7BootTool -readextflash / -writeextflash me7 (AM29F800BB, Bottom Boot).",
            "Seed/Key: SA2 wie ME7 (0x5FBD5DBD, 5 Runden) - Konstante im Bootbereich 0x443C/0x95F6.",
            "Routinen C4/C5 werden im Bootbereich verglichen (0xA2EE/0xA2F4).",
            "Ohne echte MED7-SGO ist die Blockaufteilung nicht belegt; OBD-Flashen ist gesperrt.",
        ]),
    "me7": Profile(
        key="me7", title="Bosch ME7.1.1 (Referenz A3 3.2 DQ)",
        hw_hint="022906032xx, C167, Flash 1 MB",
        image_base=0x800000, image_size=0x100000, endian="little",
        eeprom="95040", sgo_format=0x11,
        protected=(0x800000, 0x80FFFF),
        obd_flash="offen (nur Dateiformat belegt)",
        obd_read="offen",
        kline_addresses=(0x11, 0x01),
        erase_fingerprint=False, transfer_chunk=128,
        bootmode="ME7BootTool", rom_checksum="me7", obd_write=False, obd_read_via="med7diag",
        notes=["Nur als Referenz fuer SGO-Format und DSG-Software."]),
}


def get(key) -> Profile:
    try:
        return PROFILES[key]
    except KeyError:
        raise KeyError(f"Unbekanntes Profil {key!r}; bekannt: {', '.join(PROFILES)}")


def guess_from_sgo(sgo) -> str:
    if any(b.fmt == 0x01 for b in sgo.blocks):
        return "4mv"
    if sgo.name.startswith("036906013"):
        return "med7"
    return "me7"


def guess_from_image(img: bytes) -> str:
    if b"MARELLI Boot4MV" in img or b"AMERLL IoBtoM4" in img:
        return "4mv"
    if b"MED7" in img:
        return "med7"
    if b"ME7" in img:
        return "me7"
    return ""
