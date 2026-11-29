"""
Interne Pruefsummen der Flash-Images (das, was die Steuergeraete-Software selbst prueft).

Grundsatz: pruefen immer, korrigieren nie automatisch, sondern nur auf ausdruecklichen Wunsch.

4MV      : ROM-Wortsumme 0x4000..0x7FFFF = Wort bei 0x7FFE8, 0x7FFEA = Komplement
           (Pruefroutine 0x50678 der Anwendung) - vollstaendig bekannt.
ME7/MED7 : Multipoint-Block ueber me7checksum.py (Algorithmus nach ME7Sum: 16-Bit-
           Wortsummen je Bereich, Deskriptor start/end/v/~v). An zwei Images (MED7.5.11
           036906013F, ME7.1.1 022906032LP) alle 64 Deskriptoren bestaetigt.
           Dazu ROMSYS (MED7.5.11, aus dem Bootloader-Code 0x73E4/0x729E gelesen und am Dump
           bestaetigt), Kopf bei 0x808000:
             Kopf-Summe  : Wort[0x808000] + Wort[0x80FFFE] = DWort[Kopf + DWort[0x80800C]]
             Seitensumme : Summe aus erstem und letztem Wort jeder 8-KB-Seite von 0x800000 bis
                           unter den Datensektor und von dessen Ende+2 bis DWort[0x808014]
                           = DWort[Kopf + DWort[0x80800C] + 4]
           Beide Sollwerte liegen im Bootbereich. Ueber OBD wird er nicht geschrieben, deshalb
           korrigiert a2ecu die Seitensumme ueber ein Ausgleichswort im Programm (eine 8-KB-
           Seitengrenze mit FFFF), nie im Bootbereich.
           Ist ME7Sum installiert, wird es als zweite Meinung angeboten.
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


# --------------------------------------------------------------------------- ROMSYS (MED7)

ROMSYS_BASE = 0x800000
ROMSYS_HDR = 0x808000


def _lw(img, a):
    return struct.unpack_from("<H", img, a - ROMSYS_BASE)[0]


def _ld(img, a):
    return struct.unpack_from("<I", img, a - ROMSYS_BASE)[0]


def romsys_layout(img):
    """Liest den ROMSYS-Kopf. Gibt dict oder None (kein MED7-Kopf erkannt)."""
    if len(img) != 0x100000:
        return None
    h = ROMSYS_HDR
    tab_off, cs_off, end = _ld(img, h + 8), _ld(img, h + 0xC), _ld(img, h + 0x14)
    if not (0 < tab_off < 0x7F00 and 0 < cs_off < 0x7F00 and not tab_off & 1 and not cs_off & 1):
        return None
    if not (0x800000 < end <= 0x8FFFFF):
        return None
    tab, csp = h + tab_off, h + cs_off
    win_a, win_e = _ld(img, tab + 0x10), _ld(img, tab + 0x14) & ~1
    if not (0x800000 <= win_a < win_e <= 0x8FFFFF):
        return None
    return {"tab": tab, "csp": csp, "end": end, "fenster": (win_a, win_e),
            "ident": (_ld(img, tab), _ld(img, tab + 4) & ~1)}


def romsys_seiten_adressen(lay):
    a = ROMSYS_BASE
    while a < lay["fenster"][0]:
        yield a
        yield a + 0x1FFE
        a += 0x2000
    a = lay["fenster"][1] + 2
    while a <= lay["end"]:
        yield a
        yield a + 0x1FFE
        a += 0x2000


def romsys(img):
    """Prueft Kopf- und Seitensumme. Gibt dict(kopf_ok, seiten_ok, seiten_ist, seiten_soll, ...) oder None."""
    lay = romsys_layout(img)
    if lay is None:
        return None
    ist = sum(_lw(img, a) for a in romsys_seiten_adressen(lay)) & 0xFFFFFFFF
    soll = _ld(img, lay["csp"] + 4)
    kopf_ist = (_lw(img, ROMSYS_HDR) + _lw(img, 0x80FFFE)) & 0xFFFFFFFF
    kopf_soll = _ld(img, lay["csp"])
    return {**lay, "seiten_ist": ist, "seiten_soll": soll, "seiten_ok": ist == soll,
            "kopf_ist": kopf_ist, "kopf_soll": kopf_soll, "kopf_ok": kopf_ist == kopf_soll}


def romsys_ausgleich(img):
    """Gleicht die Seitensumme ueber FFFF-Woerter an Seitengrenzen im Programm aus (nicht im
    Bootbereich, nicht im Datensektor). Gibt (neues_image, [(adresse, alt, neu)]) zurueck."""
    r = romsys(img)
    if r is None or r["seiten_ok"]:
        return bytes(img), []
    delta = (r["seiten_soll"] - r["seiten_ist"]) & 0xFFFFFFFF
    if delta >= 0x80000000:
        delta -= 0x100000000
    out = bytearray(img)
    kand = [a for a in romsys_seiten_adressen(r) if a >= r["fenster"][1] + 2 and _lw(out, a) == 0xFFFF]
    kand.reverse()                       # hinten anfangen (dort liegt meist ungenutzter Flash)
    changes = []
    for a in kand:
        if delta == 0:
            break
        if delta < 0:
            step = max(delta, -0xFFFF)
            new = 0xFFFF + step
            struct.pack_into("<H", out, a - ROMSYS_BASE, new)
            changes.append((a, 0xFFFF, new))
            delta -= step
    if delta != 0:
        raise ValueError(f"ROMSYS-Seitensumme laesst sich nicht ausgleichen (Rest {delta:+d}): "
                         "Sollwert liegt im Bootbereich, an den Seitengrenzen fehlen freie Woerter")
    assert romsys(out)["seiten_ok"]
    return bytes(out), changes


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
        teile, fehler, oks = [], [], []
        if cs is None:
            teile.append("me7checksum.py fehlt")
            oks.append(None)
        else:
            start, okl, bad = cs.verify(bytes(img))
            if start is None:
                teile.append("kein Multipoint-Block gefunden")
                oks.append(None)
            else:
                fehler += [f"Multipoint 0x{s:06X}-0x{e:06X}: gespeichert {v:08X}, berechnet {c:08X}"
                           for _, s, e, v, c in bad]
                teile.append(f"Multipoint bei 0x{start:05X}: {len(okl)} ok, {len(bad)} falsch")
                oks.append(not bad)
        r = romsys(img) if profile_key == "med7" else None
        if r is not None:
            teile.append(f"ROMSYS Seiten {'ok' if r['seiten_ok'] else 'FALSCH'}, Kopf {'ok' if r['kopf_ok'] else 'FALSCH'}")
            if not r["seiten_ok"]:
                fehler.append(f"ROMSYS-Seitensumme: Soll {r['seiten_soll']:08X} (Bootbereich), ist {r['seiten_ist']:08X}")
            if not r["kopf_ok"]:
                fehler.append(f"ROMSYS-Kopfsumme: Soll {r['kopf_soll']:08X}, ist {r['kopf_ist']:08X} "
                              "(nur im Bootbereich zu aendern)")
            oks.append(r["seiten_ok"] and r["kopf_ok"])
        ok = False if False in oks else (None if None in oks else True)
        return {"verfahren": "me7-multipoint" + ("+romsys" if r is not None else ""), "ok": ok,
                "text": "; ".join(teile), "fehler": fehler}
    return {"verfahren": "", "ok": None, "text": "kein Verfahren fuer dieses Profil", "fehler": []}


def fix(profile_key, img, boot=False):
    """Korrigiert und gibt (neues_image, text) zurueck. Nur auf ausdruecklichen Wunsch aufrufen.
    boot=True (MED7, nur wenn der Bootbereich mitgeschrieben wird: Bootmode, Chip-Erase): die
    ROMSYS-Sollwerte im Bootbereich werden angepasst statt eines Ausgleichsworts im Programm."""
    if profile_key == "4mv":
        out = bytearray(img)
        old, new = mv4_fix(out)
        return bytes(out), f"4MV-ROM-Summe {old[0]:04X}/{old[1]:04X} -> {new[0]:04X}/{new[1]:04X}"
    if profile_key in ("med7", "me7"):
        cs = _me7()
        if cs is None:
            raise ValueError("me7checksum.py fehlt")
        texte = []
        out = bytes(img)
        if profile_key == "med7" and boot:
            r = romsys(out)
            if r is not None and not (r["kopf_ok"] and r["seiten_ok"]):
                b = bytearray(out)
                struct.pack_into("<II", b, r["csp"] - ROMSYS_BASE, r["kopf_ist"], r["seiten_ist"])
                out = bytes(b)
                texte.append(f"ROMSYS-Sollwerte im Bootbereich gesetzt (0x{r['csp']:06X}: Kopf {r['kopf_ist']:08X}, "
                             f"Seiten {r['seiten_ist']:08X})")
        elif profile_key == "med7":
            r = romsys(out)
            if r is not None and not r["kopf_ok"]:
                raise ValueError("ROMSYS-Kopfsumme falsch: Bootbereich veraendert - nur im Bootmode und von Hand "
                                 "zu korrigieren")
            out, ch = romsys_ausgleich(out)
            if ch:
                texte.append("ROMSYS-Seitensumme ausgeglichen: " +
                             ", ".join(f"0x{a:06X} {o:04X}->{n:04X}" for a, o, n in ch))
        out, n = cs.correct(out)
        texte.append(f"{n} Multipoint-Pruefsumme(n) korrigiert")
        return out, "; ".join(texte)
    raise ValueError("kein Korrekturverfahren fuer dieses Profil")
