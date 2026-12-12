"""
EEPROM 95040 der MED7.5.11: Flash-Status (0x1E8 Flags, 0x1E9 Logins, 0x1EA Programmierungen).

Der Status steht doppelt: Seite 30 (0x1E0-0x1EF) und Seite 31 (0x1F0-0x1FF), gleiche Record-ID 0x13,
je mit eigener Seiten-Pruefsumme in Byte 14/15 (Seitenlayout nach med7diag/NefMoto). Geaendert werden
immer beide Kopien, die Pruefsummen werden neu berechnet.
"""
import re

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
