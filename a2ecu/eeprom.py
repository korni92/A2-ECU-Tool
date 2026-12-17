"""
EEPROM 95040 der MED7.5.11: Flash-Status (0x1E8 Flags, 0x1E9 Logins, 0x1EA Programmierungen).

Der Status steht doppelt: Seite 30 (0x1E0-0x1EF) und Seite 31 (0x1F0-0x1FF), gleiche Record-ID 0x13,
je mit eigener Seiten-Pruefsumme in Byte 14/15 (Seitenlayout nach med7diag/NefMoto). Geaendert werden
immer beide Kopien, die Pruefsummen werden neu berechnet.
"""
import re
import struct

import med7diag as d

SIZE = d.EEPROM_SIZE
STATUS_SEITEN = (30, 31)
OFF_FLAGS, OFF_LOGINS, OFF_PROG = 8, 9, 10      # innerhalb der Seite: 0x1E8/0x1E9/0x1EA


def status(img, seite=30):
    o = seite * d.PAGE_SIZE
    return img[o + OFF_FLAGS], img[o + OFF_LOGINS], img[o + OFF_PROG]


def kopien_gleich(img):
    a, b = (img[s * d.PAGE_SIZE:s * d.PAGE_SIZE + 14] for s in STATUS_SEITEN)
    return a == b


def pruefe(img):
    """(ok_seiten, falsche_seiten)"""
    if len(img) != SIZE:
        raise ValueError(f"EEPROM muss {SIZE} Byte haben, nicht {len(img)}")
    return d.check_eeprom(bytes(img))


def setze_status(img, flags=None, logins=None, prog=None):
    """Neue Bytes mit geaenderten Statuswerten (None = unveraendert) in BEIDEN Kopien,
    Seiten-Pruefsummen nachgezogen. Gibt (bytes, liste_der_aenderungen) zurueck."""
    out = bytearray(img)
    if len(out) != SIZE:
        raise ValueError(f"EEPROM muss {SIZE} Byte haben, nicht {len(out)}")
    neu = {OFF_FLAGS: flags, OFF_LOGINS: logins, OFF_PROG: prog}
    for k, v in neu.items():
        if v is not None and not 0 <= v <= 0xFF:
            raise ValueError(f"Wert {v} ausserhalb 0..255")
    for seite in STATUS_SEITEN:
        o = seite * d.PAGE_SIZE
        for k, v in neu.items():
            if v is not None:
                out[o + k] = v
        c = d.page_checksum(out[o:o + 16], seite, d.PAGE_DESCRIPTORS[seite])
        out[o + 14], out[o + 15] = c & 0xFF, (c >> 8) & 0xFF
    diff = [(i, img[i], out[i]) for i in range(SIZE) if img[i] != out[i]]
    return bytes(out), diff


# --------------------------------------------------------------------------- Fahrgestellnummer
# Aus zwei EEPROMs (Teststeuergeraet und Spender, je MED7.5.11) abgelesen, je doppelt (Kopie mit Bit 0x40):
#   Seite 11/12 (Record 08), Byte 5..9   : FGN Zeichen 1-5   ("WAUZZ")
#   Seite 13/14 (Record 09), Byte 0..11  : FGN Zeichen 6-17  ("Z8ZX3N000418")
#   Seite 13/14 (Record 09), Byte 12     : Wegfahrsperren-Kennung Zeichen 1  ("A")
#   Seite 15/16 (Record 0A), Byte 0..12  : Wegfahrsperren-Kennung Zeichen 2-14 ("UZ7Z0B2057759")
# Geaendert wird NUR die FGN (Seiten 11-14); Wegfahrsperren-Kennung, Seiten 3/4 (Immo-Daten) und alles
# andere bleiben unberuehrt. Die FGN ist nicht Teil der Wegfahrsperren-Pruefung.
FGN_TEILE = (((11, 12), 5, 5), ((13, 14), 0, 12))      # (Seiten, Startbyte, Anzahl Zeichen)
IMMO_TEILE = (((13, 14), 12, 1), ((15, 16), 0, 13))
FGN_MUSTER = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")       # ohne I, O, Q


def _text(img, teile, seite_index=0):
    out = bytearray()
    for seiten, start, n in teile:
        o = seiten[seite_index] * d.PAGE_SIZE + start
        out += img[o:o + n]
    return out.decode("latin-1")


def fgn_lesen(img):
    """(fgn, immo_kennung, kopien_gleich) - Texte so, wie sie im EEPROM stehen."""
    fgn, immo = _text(img, FGN_TEILE), _text(img, IMMO_TEILE)
    gleich = fgn == _text(img, FGN_TEILE, 1) and immo == _text(img, IMMO_TEILE, 1)
    return fgn, immo, gleich


# Bosch ME7.5 / MED7.5.11 WFS3-Daten im 95040 (je doppelt auf Seite 1/2 bzw. 3/4):
#   0x012 / 0x022: WFS-Status (0x01 = aktiv, 0x02 = deaktiviert)
#   0x032..0x033 / 0x042..0x043: 16-Bit Little-Endian PIN/SKC (5-stellig fuer VCDS)
MED7_WFS_STATUS_TEXT = {0x01: "aktiv (0x01)", 0x02: "deaktiviert (0x02)"}


def med7_immo_lesen(img):
    """Liest WFS-Status (0x012/0x022) und PIN/SKC (0x032/0x042, LE) aus einem MED7-95040-Abbild."""
    if len(img) != SIZE:
        raise ValueError(f"EEPROM muss {SIZE} Byte haben, nicht {len(img)}")
    st1, st2 = img[0x12], img[0x22]
    p1, p2 = struct.unpack_from("<H", img, 0x32)[0], struct.unpack_from("<H", img, 0x42)[0]
    p_ok = p1 != 0xFFFF and p1 <= 9999
    return {
        "wfs_status": st1,
        "wfs_status_text": MED7_WFS_STATUS_TEXT.get(st1, f"0x{st1:02X}"),
        "wfs_status_gleich": st1 == st2,
        "pin": p1 if p_ok else None,
        "pin_text": f"{p1:05d}" if p_ok else f"unbekannt (0x{p1:04X})",
        "pin_gleich": p1 == p2,
        "pin_kopie": p2,
    }


def fgn_plausibel(fgn):
    return bool(FGN_MUSTER.match(fgn or ""))


def setze_fgn(img, fgn):
    """Neue Bytes mit geaenderter Fahrgestellnummer in beiden Kopien, Seiten-Pruefsummen nachgezogen.
    Gibt (bytes, liste_der_aenderungen) zurueck."""
    fgn = (fgn or "").strip().upper()
    if not fgn_plausibel(fgn):
        raise ValueError(f"Fahrgestellnummer {fgn!r}: 17 Zeichen A-Z/0-9 ohne I, O, Q erwartet")
    out = bytearray(img)
    if len(out) != SIZE:
        raise ValueError(f"EEPROM muss {SIZE} Byte haben, nicht {len(out)}")
    alt, _, _ = fgn_lesen(img)
    if not fgn_plausibel(alt):
        raise ValueError(f"An der erwarteten Stelle steht keine Fahrgestellnummer ({alt!r}) - anderes "
                         "EEPROM-Layout? Nichts geaendert")
    pos, seiten_neu = 0, set()
    for seiten, start, n in FGN_TEILE:
        for seite in seiten:
            o = seite * d.PAGE_SIZE + start
            out[o:o + n] = fgn[pos:pos + n].encode("ascii")
            seiten_neu.add(seite)
        pos += n
    for seite in sorted(seiten_neu):
        o = seite * d.PAGE_SIZE
        c = d.page_checksum(out[o:o + 16], seite, d.PAGE_DESCRIPTORS[seite])
        out[o + 14], out[o + 15] = c & 0xFF, (c >> 8) & 0xFF
    diff = [(i, img[i], out[i]) for i in range(SIZE) if img[i] != out[i]]
    return bytes(out), diff


# --------------------------------------------------------------------------- 4MV EEPROM (95080, 1 KB)
# Aus dem disassemblierten 4MV-Anwendungscode (0x03D37E, 0x028242, 0x02F0E4..0x02F8A0) und Boot4MV r06:
#   RAM-Spiegel: 0x000E446C..0x000E4801 = EEPROM 0x000..0x395 (918 Byte, lesbar per KWP2000 0x2C + 0x21).
#   Pruefsumme (0x028242): (0x55AA - Summe der 16-Bit-Big-Endian-Woerter [- letztes Byte]) & 0xFFFF.
#   0x050..0x05F: Bootloader-Bereich (0x050..0x055 Kennung + 0x056 Pruefsumme; 0x05A = 0x55 Login-Sperrmarke;
#                 0x05B Flags, 0x05C Logins, 0x05D Programmierungen, 0x05E..0x05F = 0A F5 gueltige App).
#   0x092..0x095: WFS3-Status (0x093: 0/1/2 unangelernt, 3 angelernt, 4 gesperrt) + Pruefsumme 0x094..0x095.
#   0x096..0x0DD: 72-Byte-WFS3-Block (3 Kopien ab 0x096/0x0A2/0x0AE, darin PIN/SKC bei +0x0A..+0x0B;
#                 0x0BA..0x0C7 WFS-Kennung 14 Zeichen; 0x0C8..0x0D8 FGN 17 Zeichen; 0x0DC..0x0DD Pruefsumme).
MV4_SIZE = 1024
MV4_RAM_BASE = 0x0E446C
MV4_MIRROR_LEN = 0x396                  # EEPROM 0x000..0x395 (0x396..0x3FF ungenutzt)
MV4_PIN_OFFSETS = (0x0A0, 0x0AC, 0x0B8)
MV4_IMMO_STATUS_TEXT = {
    0: "unangelernt (0)",
    1: "unangelernt (1)",
    2: "unangelernt (2)",
    3: "angelernt (3, WFS3 aktiv)",
    4: "gesperrt (4)",
}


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
        "fgn_plausibel": fgn_plausibel(fgn),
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
    out = [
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
    return out
