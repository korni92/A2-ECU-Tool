"""Bosch ME7 (z.B. ME7.1.1 / ME7.5.10) - Multipoint-Pruefsummen via me7checksum.py + optional ME7Sum."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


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


def check(img: bytes) -> dict:
    cs = _me7()
    if cs is None:
        return {"verfahren": "me7-multipoint", "ok": None, "text": "me7checksum.py fehlt", "fehler": [], "bloecke": []}
    start, okl, bad = cs.verify(bytes(img))
    if start is None:
        return {"verfahren": "me7-multipoint", "ok": None, "text": "kein Multipoint-Block gefunden",
                "fehler": [], "bloecke": []}
    fehler = [f"Multipoint 0x{s:06X}-0x{e:06X}: gespeichert {v:08X}, berechnet {c:08X}" for _, s, e, v, c in bad]
    return {
        "verfahren": "me7-multipoint",
        "ok": not bad,
        "text": f"Multipoint bei 0x{start:05X}: {len(okl)} ok, {len(bad)} falsch",
        "fehler": fehler,
        "bloecke": [],
    }


def fix(img: bytes, boot: bool = False):
    cs = _me7()
    if cs is None:
        raise ValueError("me7checksum.py fehlt")
    out, n = cs.correct(bytes(img))
    return out, f"{n} Multipoint-Pruefsumme(n) korrigiert"
