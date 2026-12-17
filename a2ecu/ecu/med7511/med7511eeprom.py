"""Bosch MED7.5.11 - EEPROM 95040 (512 Byte): Flash-Status, FGN, WFS3/PIN & Auslieferungszustand (Virgin).

Seitenaufbau (je 16 Byte, Pruefsumme in Byte 14/15 via med7diag.page_checksum):
  - Seite  1/ 2 (0x010/0x020): WFS3-Status in Byte 2 (0x01 = angelernt, 0x02 = deaktiviert, 0x04 = Neuteil/Virgin)
  - Seite  3/ 4 (0x030/0x040): 16-Bit LE PIN/SKC in Byte 2..3 (FF FF im Neuteilzustand), 7-Byte-Key in Byte 4..10
  - Seite 11/12 (0x0B0/0x0C0): FGN Zeichen 1-5 (Byte 5..9)
  - Seite 13/14 (0x0D0/0x0E0): FGN Zeichen 6-17 (Byte 0..11) + WFS-ID Zeichen 1 (Byte 12)
  - Seite 15/16 (0x0F0/0x100): WFS-ID Zeichen 2-14 (Byte 0..12)
  - Seite 30/31 (0x1E0/0x1F0): Flash-Status (0x1E8 Flags, 0x1E9 Logins, 0x1EA Programmierungen)

Auslieferungszustand (WFS3-Neuteil / Virgin, KEIN Immo-Off):
  Direkt aus dem Werks-Default-EEPROM-Abbild im MED7.5.11-ROM (0x02ED2E..0x02EE8D) uebernommen.
  Laesst sich bei MED7.5.11 direkt per Bootmode (ME7BootTool) ins 95040-EEPROM zurueckschreiben.
"""
import re
import struct

import med7diag as d

SIZE = d.EEPROM_SIZE
STATUS_SEITEN = (30, 31)
OFF_FLAGS, OFF_LOGINS, OFF_PROG = 8, 9, 10

FGN_TEILE = (((11, 12), 5, 5), ((13, 14), 0, 12))
IMMO_TEILE = (((13, 14), 12, 1), ((15, 16), 0, 13))
FGN_MUSTER = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

MED7_WFS_STATUS_TEXT = {
    0x01: "aktiv / angelernt (0x01)",
    0x02: "deaktiviert (0x02)",
    0x04: "Auslieferungszustand / Neuteil (0x04)",
}

# Exakte 14-Byte-Werksseiten aus MED7.5.11-ROM 0x02ED2E..0x02EDDF (ohne 2-Byte-Seitenpruefsumme)
_MED7_VIRGIN_PAGES = {
    1:  bytes.fromhex("0501040001000000000000000000"),
    2:  bytes.fromhex("0501040001000000000000000000"),
    3:  bytes.fromhex("0401ffff00000000000000000000"),
    4:  bytes.fromhex("0401ffff00000000000000000000"),
    11: bytes.fromhex("0507000010585858585800000000"),
    12: bytes.fromhex("0507000010585858585800000000"),
    13: bytes.fromhex("5858585858585858585858585800"),
    14: bytes.fromhex("5858585858585858585858585800"),
    15: bytes.fromhex("5858585858585858585858585800"),
    16: bytes.fromhex("5858585858585858585858585800"),
}


def _recalc_page(buf: bytearray, seite: int):
    o = seite * d.PAGE_SIZE
    c = d.page_checksum(buf[o:o + 16], seite, d.PAGE_DESCRIPTORS[seite])
    buf[o + 14], buf[o + 15] = c & 0xFF, (c >> 8) & 0xFF


def status(img, seite=30):
    o = seite * d.PAGE_SIZE
    return img[o + OFF_FLAGS], img[o + OFF_LOGINS], img[o + OFF_PROG]


def kopien_gleich(img):
    a, b = (img[s * d.PAGE_SIZE:s * d.PAGE_SIZE + 14] for s in STATUS_SEITEN)
    return a == b


def pruefe(img):
    if len(img) != SIZE:
        raise ValueError(f"EEPROM muss {SIZE} Byte haben, nicht {len(img)}")
    return d.check_eeprom(bytes(img))


def setze_status(img, flags=None, logins=None, prog=None):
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
        _recalc_page(out, seite)
    diff = [(i, img[i], out[i]) for i in range(SIZE) if img[i] != out[i]]
    return bytes(out), diff


def _text(img, teile, seite_index=0):
    out = bytearray()
    for seiten, start, n in teile:
        o = seiten[seite_index] * d.PAGE_SIZE + start
        out += img[o:o + n]
    return out.decode("latin-1")


def fgn_lesen(img):
    fgn, immo = _text(img, FGN_TEILE), _text(img, IMMO_TEILE)
    gleich = fgn == _text(img, FGN_TEILE, 1) and immo == _text(img, IMMO_TEILE, 1)
    return fgn, immo, gleich


def fgn_plausibel(fgn):
    return bool(FGN_MUSTER.match(fgn or ""))


def med7_immo_lesen(img):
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
        "pin_text": f"{p1:05d}" if p_ok else ("unangelernt (FFFF)" if p1 == 0xFFFF else f"unbekannt (0x{p1:04X})"),
        "pin_gleich": p1 == p2,
        "pin_kopie": p2,
    }


def med7_bericht(img: bytes) -> list:
    ok_s, bad_s = pruefe(img)
    fl, lg, pr = status(img)
    fgn, immo_id, gl = fgn_lesen(img)
    immo = med7_immo_lesen(img)
    return [
        f"Seiten-Pruefsummen: {len(ok_s)} ok, {len(bad_s)} falsch"
        + (f" ({bad_s})" if bad_s else ""),
        f"WFS3-Status (0x012/0x022): {immo['wfs_status_text']}"
        + ("" if immo["wfs_status_gleich"] else "  (Kopien weichen ab!)"),
        f"  PIN / SKC (VCDS):  {immo['pin_text']}"
        + ("" if immo["pin_gleich"] else f"  (Kopie 0x042: {immo['pin_kopie']:05d})"),
        f"  Fahrgestellnummer: {fgn}" + ("" if gl else "  (Kopien weichen ab!)"),
        f"  WFS-Kennung:       {immo_id}",
        f"Flash-Status (0x1E8-0x1EA): Flags 0x{fl:02X}, Logins {lg}, Programmierungen {pr}"
        + ("" if kopien_gleich(img) else "  (Seite 30/31 weichen ab!)"),
    ]


def setze_fgn(img, fgn):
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
        _recalc_page(out, seite)
    diff = [(i, img[i], out[i]) for i in range(SIZE) if img[i] != out[i]]
    return bytes(out), diff


def med7_virgin(img: bytes, reset_flash_status: bool = False) -> tuple:
    """Versetzt ein MED7.5.11-95040-EEPROM in den WFS3-Auslieferungszustand (Neuteil, KEIN Immo-Off).
    Schreibt die exakten Werksseiten 1/2 (Status 0x04), 3/4 (PIN FF FF, Key 0), 11..16 (XXXXX)
    aus dem MED7.5.11-ROM (0x02ED2E..0x02EDDF) und zieht alle Seitenpruefsummen nach.
    Hardware-/Kalibrierseiten (0, 5..10, 17..29) bleiben erhalten.
    Gibt (neue_bytes, diff_liste) zurueck."""
    if len(img) != SIZE:
        raise ValueError(f"EEPROM muss {SIZE} Byte haben, nicht {len(img)}")
    out = bytearray(img)
    for seite, payload in _MED7_VIRGIN_PAGES.items():
        o = seite * d.PAGE_SIZE
        out[o:o + 14] = payload
        _recalc_page(out, seite)
    if reset_flash_status:
        for seite in STATUS_SEITEN:
            o = seite * d.PAGE_SIZE
            out[o + 2:o + 14] = b"\x00" * 12
            _recalc_page(out, seite)
    _, bad = pruefe(bytes(out))
    if bad:
        raise ValueError(f"Seiten-Pruefsumme nach Virgin ungueltig: {bad}")
    diff = [(i, img[i], out[i]) for i in range(SIZE) if img[i] != out[i]]
    return bytes(out), diff
