"""
Interne Pruefsummen der Images (das, was die Steuergeraete-Software selbst prueft).

4MV  : vollstaendig bekannt (Routine 0x50678 der Anwendung) -> wird korrigiert.
ME7/MED7: Mehrpunkt-/ROMSYS-Pruefsummen sind hier NICHT implementiert.
          Ein geaendertes Image vorher mit ME7Sum korrigieren; a2ecu verweigert
          das Flashen geaenderter MED7-Images, solange keine Bestaetigung vorliegt.
"""
import shutil
import struct
import subprocess

MV4_ROM = (0x4000, 0x80000)
MV4_CS, MV4_CS_INV = 0x7FFE8, 0x7FFEA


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


def me7sum_available():
    return shutil.which("ME7Sum") or shutil.which("me7sum")


def me7sum_fix(path_in, path_out):
    """Ruft ME7Sum auf, falls installiert. Gibt (ok, ausgabe) zurueck."""
    exe = me7sum_available()
    if not exe:
        return False, "ME7Sum nicht gefunden (im PATH als ME7Sum oder me7sum)"
    r = subprocess.run([exe, path_in, path_out], capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()
