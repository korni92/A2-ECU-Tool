"""
Interne Pruefsummen der Flash-Images (das, was die Steuergeraete-Software selbst prueft).

Grundsatz: pruefen immer, korrigieren nie automatisch, sondern nur auf ausdruecklichen Wunsch.

4MV      : Alle 3 Pruefsummen (an 036906034GM 5159, 036906034CA 5949, 036906034DG 5953 belegt):
           1. App-ROM-Wortsumme 0x4000..0x7FFFF -> 0x7FFE8 / Komplement 0x7FFEA (App 0x50664/0x506EA)
           2. Gesamt-ROM-Wortsumme 0x0000..0x7FFFF inkl. Bootloader -> 0x7FFBE / Komplement 0x7FFC0
              (bei reinem SGO-Image ohne Bootbereich mit bekannter Boot4MV-r06-Summe 0xF923)
           3. Funktionsueberwachung / Sicherheits-Code (16-Bit-Bytesumme, Bereich dynamisch aus dem
              Code vor B8 79 00 07 FF EC gelesen, z.B. 0x18584..0x1C500) -> 0x7FFEC / Komplement 0x7FFEE
           Da alle drei als Komplementpaare (v, ~v) abgelegt sind (v + ~v = 0xFFFF konstant),
           beeinflussen sie sich nicht gegenseitig und konvergieren sauber in einem Durchgang.
MED7.5.11: Vollstaendige Pruefung/Korrektur aller Bosch-MED7.5.11-Tabellen (16-Bit-LE-Wortsumme +
           Komplement, dynamisch aus den Tabellen im Image gelesen, SW-unabhaengig):
           1. Boot-Header-Tabelle (2 Eintraege @ 0x001E0..0x001FF; Aenderung nur bei boot=True)
           2. Function Monitoring / MoF-Zusatztabelle (2 Eintraege @ 0x142A6..0x142C5)
           3. Main Program ROM (@ 0xFFFE0..0xFFFE7: 0x00000..Block3-Ende + 0x20000..0xFFFFF)
           4. Multipoint-Tabelle (64+2 Eintraege @ 0x1FBDE..0x1FFFD)
           5. ROMSYS (Bootloader-Code 0x73E4/0x729E, Kopf bei 0x808000): Kopfsumme + 8-KB-Seitensumme.
           Selbstenthaltende Bloecke (Block 07, MoF 01, Main ROM) nutzen die exakte Invariante
           sum16(v) + sum16(~v) == 0x1FFFE fuer sichere Konvergenz auch bei beschaedigten Bytes.
ME7      : Multipoint-Block ueber me7checksum.py (Fallback fuer reine ME7-Images wie 022906032LP).
           Ist ME7Sum installiert, wird es als zweite Meinung angeboten.
"""
import os
import re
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
MV4_FULL_HDR = 0x7FFB0          # Magic AA 55 CC 33 vor 0x7FFBE
MV4_FULL_CS, MV4_FULL_CS_INV = 0x7FFBE, 0x7FFC0
MV4_MOF_CS, MV4_MOF_CS_INV = 0x7FFEC, 0x7FFEE
MV4_BOOT_R06_SUM = 0xF923       # 16-Bit-BE-Wortsumme von MARELLI Boot4MV r06 (0x0000..0x3FFF)

# 68k-Muster der 4MV-Funktionsueberwachung (App 0x50706 bei 5159 / 0x5078E bei 5949/5953):
#   22 7C <start:4>  26 3C <end:4>  04 83 <start:4>  ...  B8 79 00 07 FF EC
_MV4_MOF_RE = re.compile(
    rb"\x22\|(.{4})\x26\x3c(.{4})\x04\x83\1.{1,96}\xb8\x79\x00\x07\xff\xec",
    re.DOTALL,
)


# --------------------------------------------------------------------------- 4MV

def _w(img, a):
    return struct.unpack_from(">H", img, a)[0]


def _wsum_be(img, start, end) -> int:
    n = (end - start) // 2
    return sum(struct.unpack_from(f">{n}H", img, start)) & 0xFFFF


def mv4_rom_sum(img) -> int:
    return _wsum_be(img, *MV4_ROM)


def mv4_mof_range(img):
    """Findet den Bereich (start, end) der 4MV-Sicherheits-Bytesumme (0x7FFEC) im 68k-Code, oder None."""
    m = _MV4_MOF_RE.search(bytes(img))
    if not m:
        return None
    s = struct.unpack(">I", m.group(1))[0]
    e = struct.unpack(">I", m.group(2))[0]
    if 0x4000 <= s < e <= len(img):
        return s, e
    return None


def mv4_boot_sum(img):
    """Gibt (boot_sum, aus_image) fuer 0x0000..0x3FFF zurueck (bei reinem SGO-BIN mit FF: Boot4MV r06)."""
    if bytes(img[:0x4000]) == b"\xff" * 0x4000:
        return MV4_BOOT_R06_SUM, False
    return _wsum_be(img, 0, 0x4000), True


def mv4_has_full_cs(img) -> bool:
    return len(img) >= 0x80000 and bytes(img[MV4_FULL_HDR:MV4_FULL_HDR + 4]) == b"\xaa\x55\xcc\x33"


def mv4_details(img):
    """Prueft alle vorhandenen 4MV-Pruefsummen und liefert Liste von dicts."""
    if len(img) != 0x80000:
        raise ValueError(f"4MV erwartet 512 KB (0x80000 Byte), erhalten 0x{len(img):X}")
    bloecke = []

    # 1. App-ROM 0x04000..0x7FFFF -> 0x7FFE8 / 0x7FFEA
    app_calc = mv4_rom_sum(img)
    app_v, app_iv = _w(img, MV4_CS), _w(img, MV4_CS_INV)
    bloecke.append({
        "gruppe": "4mv-app",
        "name": "4MV App-ROM (0x04000-0x7FFFF)",
        "addr": MV4_CS,
        "ist": app_v,
        "ist_inv": app_iv,
        "soll": app_calc,
        "soll_inv": app_calc ^ 0xFFFF,
        "ok": app_calc == app_v and (app_v ^ app_iv) == 0xFFFF,
    })

    # 2. Gesamt-ROM 0x00000..0x7FFFF inkl. Bootloader -> 0x7FFBE / 0x7FFC0
    if mv4_has_full_cs(img):
        bsum, aus_img = mv4_boot_sum(img)
        full_calc = (bsum + app_calc) & 0xFFFF
        fv, fiv = _w(img, MV4_FULL_CS), _w(img, MV4_FULL_CS_INV)
        bloecke.append({
            "gruppe": "4mv-gesamt",
            "name": "4MV Gesamt-ROM (0x00000-0x7FFFF" + ("" if aus_img else ", Boot4MV r06") + ")",
            "addr": MV4_FULL_CS,
            "ist": fv,
            "ist_inv": fiv,
            "soll": full_calc,
            "soll_inv": full_calc ^ 0xFFFF,
            "ok": full_calc == fv and (fv ^ fiv) == 0xFFFF,
        })

    # 3. Funktionsueberwachung (16-Bit-Bytesumme) -> 0x7FFEC / 0x7FFEE
    mof = mv4_mof_range(img)
    if mof is not None:
        ms, me = mof
        mof_calc = sum(img[ms:me]) & 0xFFFF
        mv, miv = _w(img, MV4_MOF_CS), _w(img, MV4_MOF_CS_INV)
        bloecke.append({
            "gruppe": "4mv-mof",
            "name": f"4MV Ueberwachung (0x{ms:05X}-0x{me - 1:05X})",
            "addr": MV4_MOF_CS,
            "ist": mv,
            "ist_inv": miv,
            "soll": mof_calc,
            "soll_inv": mof_calc ^ 0xFFFF,
            "ok": mof_calc == mv and (mv ^ miv) == 0xFFFF,
        })

    return bloecke


def mv4_check(img) -> bool:
    return all(b["ok"] for b in mv4_details(img))


def mv4_fix(img: bytearray):
    """Korrigiert alle 4MV-Pruefsummen (Ueberwachung 0x7FFEC, App-ROM 0x7FFE8, Gesamt-ROM 0x7FFBE).
    Gibt (old_app, new_app) zurueck (kompatibel zur bisherigen Signatur)."""
    old = (_w(img, MV4_CS), _w(img, MV4_CS_INV))

    # 1. Funktionsueberwachung (falls vorhanden): zuerst, da 0x7FFEC innerhalb 0x4000..0x7FFFF liegt
    mof = mv4_mof_range(img)
    if mof is not None:
        ms, me = mof
        mc = sum(img[ms:me]) & 0xFFFF
        struct.pack_into(">HH", img, MV4_MOF_CS, mc, mc ^ 0xFFFF)

    # 2. App-ROM (0x7FFE8) und Gesamt-ROM (0x7FFBE) gleichzeitig per Invariante (v + ~v = 0xFFFF)
    if mv4_has_full_cs(img):
        rest = (mv4_rom_sum(img)
                - _w(img, MV4_CS) - _w(img, MV4_CS_INV)
                - _w(img, MV4_FULL_CS) - _w(img, MV4_FULL_CS_INV)) & 0xFFFF
        x = (rest - 2) & 0xFFFF
        bsum, _ = mv4_boot_sum(img)
        y = (bsum + x) & 0xFFFF
        struct.pack_into(">HH", img, MV4_CS, x, x ^ 0xFFFF)
        struct.pack_into(">HH", img, MV4_FULL_CS, y, y ^ 0xFFFF)
    else:
        rest = (mv4_rom_sum(img) - _w(img, MV4_CS) - _w(img, MV4_CS_INV)) & 0xFFFF
        x = (rest - 1) & 0xFFFF
        struct.pack_into(">HH", img, MV4_CS, x, x ^ 0xFFFF)

    assert mv4_check(img)
    return old, (x, x ^ 0xFFFF)


# --------------------------------------------------------------------------- ME7 / MED7.5.11

MED7_FLASH_SIZE = 0x100000
MED7_CPU_BASE = 0x800000
MED7_MP_TABLE_66 = 0x1FBDE
MED7_MP_TABLE_64 = 0x1FBFE
MED7_BOOT_TABLE = 0x001E0
MED7_MOF_TABLE = 0x142A6
MED7_MAIN_ROM = 0xFFFE0
_MED7_PAIR_CONST = 0x1FFFE   # sum16(v) + sum16(~v) == 0xFFFF + 0xFFFF


def _med7_sum16_ranges(data, ranges, all_fields):
    """16-Bit-LE-Wortsumme ueber inklusive [start, end]-Bereiche mit Invariante 0x1FFFE
    fuer alle darin liegenden (sum32, ~sum32)-Pruefsummenfelder."""
    total = 0
    for s, e in ranges:
        n = (e - s + 1) // 2
        total += sum(struct.unpack_from(f"<{n}H", data, s))
        for f in all_fields:
            if s <= f and f + 7 <= e:
                total += _MED7_PAIR_CONST - sum(struct.unpack_from("<4H", data, f))
    return total & 0xFFFFFFFF


def _med7_file_range(s, e):
    if MED7_CPU_BASE <= s < e < MED7_CPU_BASE + MED7_FLASH_SIZE and (e - s + 1) % 2 == 0:
        return s - MED7_CPU_BASE, e - MED7_CPU_BASE
    if 0 <= s < e < 0x10000 and (e - s + 1) % 2 == 0:
        return s, e
    return None


def med7511_collect(data):
    """Sammelt alle MED7.5.11-Pruefsummenbloecke (Boot-Header, MoF, Main ROM, 64+2 Multipoint).
    Gibt Liste von dicts zurueck oder None, wenn es kein MED7.5.11-Layout bei 0x1FBFE ist."""
    if len(data) != MED7_FLASH_SIZE:
        return None
    mp64 = []
    for i in range(64):
        off = MED7_MP_TABLE_64 + i * 16
        s, e, _, _ = struct.unpack_from("<IIII", data, off)
        if not (MED7_CPU_BASE <= s < e < MED7_CPU_BASE + MED7_FLASH_SIZE) or (e - s + 1) % 2 != 0:
            return None
        fs, fe = s - MED7_CPU_BASE, e - MED7_CPU_BASE
        mp64.append({
            "gruppe": "multipoint",
            "name": f"Multipoint {i:02d} (0x{fs:05X}-0x{fe:05X})",
            "ranges": [(fs, fe)],
            "store": off + 8,
            "order": 20 if i == 7 else 10,
            "boot_only": False,
        })

    blocks = []

    # 2 Boot-Spiegel-Eintraege direkt vor 0x1FBFE (@ 0x1FBDE, 0x1FBEE)
    for idx, off in enumerate((MED7_MP_TABLE_66, MED7_MP_TABLE_66 + 16)):
        s, e, _, _ = struct.unpack_from("<IIII", data, off)
        rng = _med7_file_range(s, e)
        if rng is not None:
            fs, fe = rng
            blocks.append({
                "gruppe": "multipoint-boot",
                "name": f"Boot-Spiegel {idx:02d} (0x{fs:05X}-0x{fe:05X})",
                "ranges": [(fs, fe)],
                "store": off + 8,
                "order": 10,
                "boot_only": False,
            })

    # 2 Boot-Header-Eintraege @ 0x001E0, 0x001F0 (im geschuetzten Bootbereich!)
    for idx, off in enumerate((MED7_BOOT_TABLE, MED7_BOOT_TABLE + 16)):
        s, e, _, _ = struct.unpack_from("<IIII", data, off)
        rng = _med7_file_range(s, e)
        if rng is not None and rng[0] == idx * 0x4000 and rng[1] == (idx + 1) * 0x4000 - 1:
            fs, fe = rng
            blocks.append({
                "gruppe": "boot-header",
                "name": f"Boot-Header {idx:02d} (0x{fs:05X}-0x{fe:05X})",
                "ranges": [(fs, fe)],
                "store": off + 8,
                "order": 5,
                "boot_only": True,
            })

    # 2 Function-Monitoring (MoF / Zusatz) Eintraege @ 0x142A6, 0x142B6
    for idx, off in enumerate((MED7_MOF_TABLE, MED7_MOF_TABLE + 16)):
        s, e, _, _ = struct.unpack_from("<IIII", data, off)
        if MED7_CPU_BASE <= s < e < MED7_CPU_BASE + MED7_FLASH_SIZE and (e - s + 1) % 2 == 0:
            fs, fe = s - MED7_CPU_BASE, e - MED7_CPU_BASE
            blocks.append({
                "gruppe": "mof",
                "name": f"MoF-Zusatz {idx:02d} (0x{fs:05X}-0x{fe:05X})",
                "ranges": [(fs, fe)],
                "store": off + 8,
                "order": 8,
                "boot_only": False,
            })

    blocks.extend(mp64)

    # Main Program ROM @ 0xFFFE0 (vor Block 63, da 0xFFFE0 in Block 63 liegt)
    if bytes(data[MED7_MAIN_ROM:MED7_MAIN_ROM + 8]) != b"\xff" * 8:
        b3_end = mp64[3]["ranges"][0][1]
        blocks.append({
            "gruppe": "main-rom",
            "name": f"Main ROM (0x00000-0x{b3_end:05X} + 0x20000-0xFFFFF)",
            "ranges": [(0x00000, b3_end), (0x20000, 0xFFFFF)],
            "store": MED7_MAIN_ROM,
            "order": 7,
            "boot_only": False,
        })

    blocks.sort(key=lambda b: (b["order"], b["store"]))
    return blocks


def med7511_verify(data):
    """Prueft alle MED7.5.11-Bloecke. Gibt Liste von dicts zurueck oder None (kein MED7.5.11-Layout)."""
    blocks = med7511_collect(data)
    if blocks is None:
        return None
    all_fields = [b["store"] for b in blocks]
    out = []
    for blk in blocks:
        store = blk["store"]
        ist, ist_inv = struct.unpack_from("<II", data, store)
        soll = _med7_sum16_ranges(data, blk["ranges"], all_fields)
        soll_inv = soll ^ 0xFFFFFFFF
        out.append({
            "gruppe": blk["gruppe"],
            "name": blk["name"],
            "addr": store,
            "ist": ist,
            "ist_inv": ist_inv,
            "soll": soll,
            "soll_inv": soll_inv,
            "ok": ist == soll and ist_inv == soll_inv,
            "boot_only": blk["boot_only"],
        })
    return out


def med7511_fix(data, boot=False):
    """Korrigiert alle MED7.5.11-Bloecke in Abhaengigkeitsreihenfolge (2 Durchlaeufe).
    boot=False: Boot-Header 0x001E0 bleibt unberuehrt (OBD-sicher).
    Gibt (neue_bytes, anzahl_geaendert) zurueck."""
    buf = bytearray(data)
    blocks = med7511_collect(buf)
    if blocks is None:
        raise ValueError("Kein MED7.5.11-Pruefsummenlayout bei 0x1FBFE gefunden")
    all_fields = [b["store"] for b in blocks]
    changed_total = 0
    for _ in range(2):
        changed = 0
        for blk in blocks:
            if blk["boot_only"] and not boot:
                continue
            store = blk["store"]
            ist, ist_inv = struct.unpack_from("<II", buf, store)
            soll = _med7_sum16_ranges(buf, blk["ranges"], all_fields)
            soll_inv = soll ^ 0xFFFFFFFF
            if ist != soll or ist_inv != soll_inv:
                struct.pack_into("<II", buf, store, soll, soll_inv)
                changed += 1
        changed_total += changed
        if changed == 0:
            break
    return bytes(buf), changed_total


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
    """Gibt dict(verfahren, ok, text, fehler=[...], bloecke=[...]) zurueck. ok=None: nicht pruefbar."""
    if profile_key == "4mv":
        bloecke = mv4_details(img)
        ok = all(b["ok"] for b in bloecke)
        teile, fehler = [], []
        for b in bloecke:
            if b["gruppe"] == "4mv-app":
                teile.append(f"4MV-ROM-Summe {b['soll']:04X}, gespeichert {b['ist']:04X}/{b['ist_inv']:04X}")
            elif b["gruppe"] == "4mv-gesamt":
                st = "ok" if b["ok"] else f"Soll {b['soll']:04X}"
                teile.append(f"Gesamt {b['ist']:04X}/{b['ist_inv']:04X} ({st})")
            elif b["gruppe"] == "4mv-mof":
                st = "ok" if b["ok"] else f"Soll {b['soll']:04X}"
                teile.append(f"Ueberwachung {b['ist']:04X}/{b['ist_inv']:04X} ({st})")
            if not b["ok"]:
                fehler.append(
                    f"{b['name']} @ 0x{b['addr']:05X}: gespeichert {b['ist']:04X}/{b['ist_inv']:04X}, "
                    f"berechnet {b['soll']:04X}/{b['soll_inv']:04X}"
                )
        return {"verfahren": "4mv-rom", "ok": ok, "text": "; ".join(teile), "fehler": fehler, "bloecke": bloecke}

    if profile_key in ("med7", "me7"):
        teile, fehler, oks, bloecke = [], [], [], []
        med_bl = med7511_verify(img) if profile_key == "med7" else None
        if med_bl is not None:
            bloecke.extend(med_bl)
            ok_n = sum(1 for b in med_bl if b["ok"])
            bad = [b for b in med_bl if not b["ok"]]
            # Kompakte Gruppenzusammenfassung (MoF, Main ROM, Multipoint, Boot)
            mp_n = sum(1 for b in med_bl if b["gruppe"].startswith("multipoint"))
            mof_n = sum(1 for b in med_bl if b["gruppe"] == "mof")
            rom_n = sum(1 for b in med_bl if b["gruppe"] == "main-rom")
            extra = []
            if mof_n:
                extra.append(f"{mof_n} MoF")
            if rom_n:
                extra.append("Main-ROM")
            teile.append(f"MED7.5.11 ({mp_n} Multipoint" + (", " + ", ".join(extra) if extra else "")
                         + f"): {ok_n} ok, {len(bad)} falsch")
            for b in bad:
                fehler.append(
                    f"{b['name']} @ 0x{b['addr']:05X}: gespeichert {b['ist']:08X}/{b['ist_inv']:08X}, "
                    f"berechnet {b['soll']:08X}/{b['soll_inv']:08X}"
                )
            oks.append(not bad)
            verf = "med7.5.11-full"
        else:
            cs = _me7()
            verf = "me7-multipoint"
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
            bloecke.append({
                "gruppe": "romsys",
                "name": "ROMSYS Seitensumme (8-KB-Grenzen)",
                "addr": r["csp"] + 4 - ROMSYS_BASE,
                "ist": r["seiten_ist"],
                "soll": r["seiten_soll"],
                "ok": r["seiten_ok"],
            })
            bloecke.append({
                "gruppe": "romsys",
                "name": "ROMSYS Kopfsumme (0x808000)",
                "addr": r["csp"] - ROMSYS_BASE,
                "ist": r["kopf_ist"],
                "soll": r["kopf_soll"],
                "ok": r["kopf_ok"],
            })
            teile.append(f"ROMSYS Seiten {'ok' if r['seiten_ok'] else 'FALSCH'}, Kopf {'ok' if r['kopf_ok'] else 'FALSCH'}")
            if not r["seiten_ok"]:
                fehler.append(f"ROMSYS-Seitensumme: Soll {r['seiten_soll']:08X} (Bootbereich), ist {r['seiten_ist']:08X}")
            if not r["kopf_ok"]:
                fehler.append(f"ROMSYS-Kopfsumme: Soll {r['kopf_soll']:08X}, ist {r['kopf_ist']:08X} "
                              "(nur im Bootbereich zu aendern)")
            oks.append(r["seiten_ok"] and r["kopf_ok"])
        ok = False if False in oks else (None if None in oks else True)
        return {"verfahren": verf + ("+romsys" if r is not None else ""), "ok": ok,
                "text": "; ".join(teile), "fehler": fehler, "bloecke": bloecke}
    return {"verfahren": "", "ok": None, "text": "kein Verfahren fuer dieses Profil", "fehler": [], "bloecke": []}


def fix(profile_key, img, boot=False):
    """Korrigiert und gibt (neues_image, text) zurueck. Nur auf ausdruecklichen Wunsch aufrufen.
    boot=True (MED7, nur wenn der Bootbereich mitgeschrieben wird: Bootmode, Chip-Erase): die
    ROMSYS-Sollwerte und Boot-Header-Summen im Bootbereich werden angepasst statt Ausgleichswort."""
    if profile_key == "4mv":
        out = bytearray(img)
        vorher = {b["gruppe"]: (b["ist"], b["ist_inv"]) for b in mv4_details(out)}
        old, new = mv4_fix(out)
        nachher = {b["gruppe"]: (b["ist"], b["ist_inv"]) for b in mv4_details(out)}
        teile = [f"4MV-ROM-Summe {old[0]:04X}/{old[1]:04X} -> {new[0]:04X}/{new[1]:04X}"]
        for g, label in (("4mv-gesamt", "Gesamt"), ("4mv-mof", "Ueberwachung")):
            if g in nachher and vorher.get(g) != nachher[g]:
                o, n = vorher[g], nachher[g]
                teile.append(f"{label} {o[0]:04X}/{o[1]:04X} -> {n[0]:04X}/{n[1]:04X}")
        return bytes(out), "; ".join(teile)
    if profile_key in ("med7", "me7"):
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
        if profile_key == "med7" and med7511_collect(out) is not None:
            out, n = med7511_fix(out, boot=boot)
            texte.append(f"{n} MED7.5.11-Pruefsumme(n) korrigiert (MoF/Main-ROM/Multipoint)")
            return out, "; ".join(texte)
        cs = _me7()
        if cs is None:
            raise ValueError("me7checksum.py fehlt")
        out, n = cs.correct(out)
        texte.append(f"{n} Multipoint-Pruefsumme(n) korrigiert")
        return out, "; ".join(texte)
    raise ValueError("kein Korrekturverfahren fuer dieses Profil")
