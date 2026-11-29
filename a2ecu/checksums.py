"""
Interne Pruefsummen der Flash-Images (das, was die Steuergeraete-Software selbst prueft).

Grundsatz: pruefen immer, korrigieren nie automatisch, sondern nur auf ausdruecklichen Wunsch.

4MV      : ROM-Wortsumme 0x4000..0x7FFFF = Wort bei 0x7FFE8, 0x7FFEA = Komplement
           (Pruefroutine 0x50678 der Anwendung) - vollstaendig bekannt.
ME7/MED7 : Multipoint-Block ueber me7checksum.py (Algorithmus nach ME7Sum: 16-Bit-
           Wortsummen je Bereich, Deskriptor start/end/v/~v). An zwei Images (MED7.5.11
           036906013F, ME7.1.1 022906032LP) alle 64 Deskriptoren bestaetigt.
           NICHT abgedeckt: weitere ME7-Pruefsummen (z.B. Haupt-/ROMSYS-Summen), die
           ME7Sum zusaetzlich kennt. Ist ME7Sum installiert, wird es als zweite Meinung
           angeboten.
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MV4_ROM = (0x4000, 0x80000)
MV4_CS, MV4_CS_INV = 0x7FFE8, 0x7FFEA


# --------------------------------------------------------------------------- 4MV

def _w(img, a):
    return struct.unpack_from(">H", img, a)[0]


def mv4_rom_sum(img) -> int:
    return sum(_w(img, a) for a in range(*MV4_ROM, 2)) & 0xFFFF


def mv4_check(img) -> bool:
    return mv4_rom_sum(img) == _w(img, MV4_CS) and _w(img, MV4_CS) ^ _w(img, MV4_CS_INV) == 0xFFFF


def mv4_fix(img: bytearray):
    """Setzt 0x7FFE8/0x7FFEA so, dass die Wortsumme 0x4000..0x7FFFF = Wort bei 0x7FFE8 ist."""
    rest = (mv4_rom_sum(img) - _w(img, MV4_CS) - _w(img, MV4_CS_INV)) & 0xFFFF
    x = (rest - 1) & 0xFFFF
    old = (_w(img, MV4_CS), _w(img, MV4_CS_INV))
    struct.pack_into(">HH", img, MV4_CS, x, x ^ 0xFFFF)
    assert mv4_check(img)
    return old, (x, x ^ 0xFFFF)


# --------------------------------------------------------------------------- ME7/MED7

def _me7():
    try:
        import me7checksum
        return me7checksum
    except ImportError:
        return None


def me7_available():
    return _me7() is not None


def me7sum_available():
    return shutil.which("ME7Sum") or shutil.which("me7sum")


def me7sum_second_opinion(img: bytes):
    """Optional: ME7Sum (falls installiert) nur pruefen lassen. Gibt (ok|None, text) zurueck."""
    exe = me7sum_available()
    if not exe:
        return None, "ME7Sum nicht installiert (optional)"
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, "in.bin"), os.path.join(d, "out.bin")
        with open(src, "wb") as f:
            f.write(img)
        r = subprocess.run([exe, src, dst], capture_output=True, text=True)
        out = (r.stdout + r.stderr).strip()
        changed = os.path.exists(dst) and open(dst, "rb").read() != img
        return (not changed and r.returncode == 0), out[-1500:]


# --------------------------------------------------------------------------- einheitlich

def check(profile_key, img):
    """Gibt dict(verfahren, ok, text, fehler=[...]) zurueck. ok=None: nicht pruefbar."""
    if profile_key == "4mv":
        ok = mv4_check(img)
        txt = (f"4MV-ROM-Summe {mv4_rom_sum(img):04X}, gespeichert {_w(img, MV4_CS):04X}/"
               f"{_w(img, MV4_CS_INV):04X}")
        return {"verfahren": "4mv-rom", "ok": ok, "text": txt, "fehler": [] if ok else [txt]}
    if profile_key in ("med7", "me7"):
        cs = _me7()
        if cs is None:
            return {"verfahren": "me7-multipoint", "ok": None, "text": "me7checksum.py fehlt", "fehler": []}
        start, okl, bad = cs.verify(bytes(img))
        if start is None:
            return {"verfahren": "me7-multipoint", "ok": None, "text": "kein Multipoint-Block gefunden", "fehler": []}
        fehler = [f"0x{s:06X}-0x{e:06X}: gespeichert {v:08X}, berechnet {c:08X}" for _, s, e, v, c in bad]
        txt = f"Multipoint-Block bei 0x{start:05X}: {len(okl)} ok, {len(bad)} falsch (nur Multipoint geprueft)"
        return {"verfahren": "me7-multipoint", "ok": not bad, "text": txt, "fehler": fehler}
    return {"verfahren": "", "ok": None, "text": "kein Verfahren fuer dieses Profil", "fehler": []}


def fix(profile_key, img):
    """Korrigiert und gibt (neues_image, text) zurueck. Nur auf ausdruecklichen Wunsch aufrufen."""
    if profile_key == "4mv":
        out = bytearray(img)
        old, new = mv4_fix(out)
        return bytes(out), f"4MV-ROM-Summe {old[0]:04X}/{old[1]:04X} -> {new[0]:04X}/{new[1]:04X}"
    if profile_key in ("med7", "me7"):
        cs = _me7()
        if cs is None:
            raise ValueError("me7checksum.py fehlt")
        out, n = cs.correct(bytes(img))
        return out, f"{n} Multipoint-Pruefsumme(n) korrigiert"
    raise ValueError("kein Korrekturverfahren fuer dieses Profil")
