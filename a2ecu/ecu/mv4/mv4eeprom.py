"""Magneti Marelli IAW 4MV - EEPROM 95080 (1024 Byte): Auswertung & Auslieferungszustand (Virgin).

Aus dem disassemblierten 4MV-Anwendungscode (0x03D37E, 0x028242, 0x054E0E..0x054E5D) und Boot4MV r06:
  - RAM-Spiegel: 0x000E446C..0x000E4801 = EEPROM 0x000..0x395 (918 Byte, per KWP2000 0x2C/0x21 lesbar).
  - Pruefsumme (0x028242 / Boot 0x003A3E): (0x55AA - Summe der 16-Bit-BE-Woerter [- letztes Byte]) & 0xFFFF.
  - 0x050..0x05F: Bootloader-Bereich (0x05A = 0x55 Login-Sperrmarke, 0x05E..0x05F = 0A F5 gueltige App).
  - 0x092..0x095: WFS3-Status (0/1/2 unangelernt/Neuteil, 3 angelernt, 4 gesperrt) + Pruefsumme 0x094..0x095.
  - 0x096..0x0DD: 72-Byte-WFS3-Block (3 Kopien ab 0x096/0x0A2/0x0AE mit PIN bei +0x0A, 0x0BA..0x0C7 WFS-ID,
                  0x0C8..0x0D8 FGN, 0x0DC..0x0DD Pruefsumme).

Auslieferungszustand (WFS3-Neuteil / Virgin, KEIN Immo-Off):
  Entfernt sauber alle Spenderdaten (FGN, WFS-ID, PIN, Schluessel) anhand des originalen Werksblocks
  aus dem 4MV-ROM (0x054E0E..0x054E5D), sodass die ECU per VCDS Kanal 50 im Zielfahrzeug angelernt
  werden kann. Hinweis: Schreiben in den 95080 erfordert bei der 4MV einen externen SPI-Programmer.
"""
import re
import struct

MV4_SIZE = 1024
MV4_RAM_BASE = 0x0E446C
MV4_MIRROR_LEN = 0x396
MV4_PIN_OFFSETS = (0x0A0, 0x0AC, 0x0B8)
MV4_IMMO_STATUS_TEXT = {
    0: "unangelernt (0)",
    1: "unangelernt (1)",
    2: "unangelernt (2)",
    3: "angelernt (3, WFS3 aktiv)",
    4: "gesperrt (4)",
}
FGN_MUSTER = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

# Werks-Virgin-Block aus 4MV-ROM 0x054E16..0x054E5D (70 Byte Daten + 2 Byte Pruefsumme 0x77D5)
MV4_VIRGIN_WFS_BLOCK = (
    bytes.fromhex("00000000000000000000ffff") * 3
    + b"X" * 34
    + bytes.fromhex("77d5")
)


def mv4_checksum(data: bytes) -> int:
    """4MV-EEPROM-Blockpruefsumme (Anwendung 0x028242 / Bootloader 0x003A3E)."""
    s = 0x55AA
    n = len(data)
    for i in range(0, n - (n & 1), 2):
        s = (s - ((data[i] << 8) | data[i + 1])) & 0xFFFF
    if n & 1:
        s = (s - data[-1]) & 0xFFFF
    return s


def _ascii_sauber(b: bytes) -> str:
    return "".join(chr(c) if 32 <= c < 127 else "." for c in b).strip()


def mv4_auswerten(img: bytes) -> dict:
    """Liest WFS3-Daten (Status, PIN/SKC, FGN, WFS-Kennung) und Bootloader-Status aus einem 4MV-95080-Abbild."""
    if len(img) != MV4_SIZE:
        raise ValueError(f"4MV-EEPROM muss {MV4_SIZE} Byte haben, nicht {len(img)}")
    st = img[0x093]
    st_cs_ok = mv4_checksum(img[0x092:0x094]) == struct.unpack_from(">H", img, 0x094)[0]
    immo_cs_ok = mv4_checksum(img[0x096:0x0DC]) == struct.unpack_from(">H", img, 0x0DC)[0]
    pins = [struct.unpack_from(">H", img, o)[0] for o in MV4_PIN_OFFSETS]
    pin = pins[0]
    pin_gleich = len(set(pins)) == 1
    immo_id = _ascii_sauber(img[0x0BA:0x0C8])
    fgn = _ascii_sauber(img[0x0C8:0x0D9])
    fp = bytes(img[0x050:0x056])
    fp_cs_ok = mv4_checksum(fp) == struct.unpack_from(">H", img, 0x056)[0]
    return {
        "wfs_status": st,
        "wfs_status_text": MV4_IMMO_STATUS_TEXT.get(st, f"unbekannt (0x{st:02X})"),
        "wfs_status_cs_ok": st_cs_ok,
        "wfs_block_cs_ok": immo_cs_ok,
        "pin": None if pin == 0xFFFF else pin,
        "pin_text": f"{pin:05d}" if pin != 0xFFFF else "unangelernt (FFFF)",
        "pin_kopien_gleich": pin_gleich,
        "pins": pins,
        "immo_id": immo_id,
        "fgn": fgn,
        "fgn_plausibel": bool(FGN_MUSTER.match(fgn or "")),
        "sperrmarke": img[0x05A] == 0x55,
        "sperrmarke_roh": img[0x05A],
        "flags": img[0x05B],
        "logins": img[0x05C],
        "prog": img[0x05D],
        "app_gueltig": img[0x05E:0x060] == b"\x0a\xf5",
        "kennung": fp,
        "kennung_cs_ok": fp_cs_ok,
    }


def mv4_bericht(img: bytes) -> list:
    """Lesbare Zusammenfassung eines 4MV-95080-EEPROMs (WFS3, PIN/SKC, FGN, Bootloader)."""
    info = mv4_auswerten(img)
    return [
        f"WFS3-Status (0x093): {info['wfs_status_text']}  (Pruefsumme {'ok' if info['wfs_status_cs_ok'] else 'FALSCH'})",
        f"WFS3-Block (0x096-0x0DD): Pruefsumme {'ok' if info['wfs_block_cs_ok'] else 'FALSCH'}",
        f"  PIN / SKC (VCDS): {info['pin_text']}"
        + ("" if info["pin_kopien_gleich"] else f"  (Kopien abweichend: {', '.join(f'{p:05d}' for p in info['pins'])})"),
        f"  Fahrgestellnummer: {info['fgn'] or '-'}",
        f"  WFS-Kennung:       {info['immo_id'] or '-'}",
        f"Bootloader (0x050-0x05F): Flags 0x{info['flags']:02X}, Logins {info['logins']}, "
        f"Programmierungen {info['prog']}, App-Marke {'ok (0A F5)' if info['app_gueltig'] else 'FEHLT'}"
        + (", Login-Sperrmarke 0x55 AKTIV!" if info["sperrmarke"] else ""),
    ]


def mv4_virgin(img: bytes, status_code: int = 0) -> tuple:
    """Versetzt ein 4MV-95080-EEPROM in den WFS3-Auslieferungszustand (Neuteil, KEIN Immo-Off).
    Setzt WFS3-Status (0x092..0x095), WFS3-Block (0x096..0x0DD = Werksblock aus ROM 0x054E16)
    und loescht eine eventuelle Login-Sperrmarke (0x05A = 0x00).
    Gibt (neue_bytes, diff_liste) zurueck."""
    if len(img) != MV4_SIZE:
        raise ValueError(f"4MV-EEPROM muss {MV4_SIZE} Byte haben, nicht {len(img)}")
    if status_code not in (0, 1, 2):
        raise ValueError("status_code fuer 4MV-Auslieferungszustand muss 0, 1 oder 2 sein")
    out = bytearray(img)
    # 1. Login-Sperrmarke loeschen
    out[0x05A] = 0x00
    # 2. WFS3-Status 0x092..0x095
    out[0x092] = 0x00
    out[0x093] = status_code
    struct.pack_into(">H", out, 0x094, mv4_checksum(bytes(out[0x092:0x094])))
    # 3. WFS3-Block 0x096..0x0DD (Werks-Virgin-Block inkl. Pruefsumme 0x77D5)
    out[0x096:0x0DE] = MV4_VIRGIN_WFS_BLOCK
    info = mv4_auswerten(bytes(out))
    assert info["wfs_status_cs_ok"] and info["wfs_block_cs_ok"] and info["wfs_status"] == status_code
    diff = [(i, img[i], out[i]) for i in range(MV4_SIZE) if img[i] != out[i]]
    return bytes(out), diff
