"""
EEPROM 95040 der MED7.5.11: Flash-Status (0x1E8 Flags, 0x1E9 Logins, 0x1EA Programmierungen).

Der Status steht doppelt: Seite 30 (0x1E0-0x1EF) und Seite 31 (0x1F0-0x1FF), gleiche Record-ID 0x13,
je mit eigener Seiten-Pruefsumme in Byte 14/15 (Seitenlayout nach med7diag/NefMoto). Geaendert werden
immer beide Kopien, die Pruefsummen werden neu berechnet.
"""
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
