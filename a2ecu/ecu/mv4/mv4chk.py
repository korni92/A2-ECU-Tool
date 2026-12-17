"""Magneti Marelli IAW 4MV (MC68376, 512 KB Flash AM29F400BB) - alle 3 Flash-Pruefsummen.

An 036906034GM 5159, 036906034CA 5949 und 036906034DG 5953 belegt:
  1. App-ROM-Wortsumme (0x04000..0x7FFFF)  -> 0x7FFE8 / Komplement 0x7FFEA (App 0x50664 / 0x506EA)
  2. Gesamt-ROM-Wortsumme (0x00000..0x7FFFF inkl. Bootloader) -> 0x7FFBE / Komplement 0x7FFC0
     (bei reinem SGO-Image mit 0x0000..0x3FFF=FF mit bekannter Boot4MV-r06-Summe 0xF923)
  3. Funktionsueberwachung / Sicherheits-Code (16-Bit-Bytesumme, Bereich dynamisch aus dem
     68k-Code vor B8 79 00 07 FF EC gelesen) -> 0x7FFEC / Komplement 0x7FFEE

Da alle 3 als Komplementpaare (v, ~v) abgelegt sind (v + ~v = 0xFFFF konstant), stoeren sie
sich gegenseitig nicht und konvergieren beim Korrigieren sauber in einem Durchlauf.
"""
import re
import struct

MV4_ROM = (0x4000, 0x80000)
MV4_CS, MV4_CS_INV = 0x7FFE8, 0x7FFEA
MV4_FULL_HDR = 0x7FFB0          # Magic AA 55 CC 33 vor 0x7FFBE
MV4_FULL_CS, MV4_FULL_CS_INV = 0x7FFBE, 0x7FFC0
MV4_MOF_CS, MV4_MOF_CS_INV = 0x7FFEC, 0x7FFEE
MV4_BOOT_R06_SUM = 0xF923       # 16-Bit-BE-Wortsumme von MARELLI Boot4MV r06 (0x0000..0x3FFF)

_MV4_MOF_RE = re.compile(
    rb"\x22\|(.{4})\x26\x3c(.{4})\x04\x83\1.{1,96}\xb8\x79\x00\x07\xff\xec",
    re.DOTALL,
)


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


def mv4_details(img) -> list:
    if len(img) != 0x80000:
        raise ValueError(f"4MV erwartet 512 KB (0x80000 Byte), erhalten 0x{len(img):X}")
    bloecke = []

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
    """Korrigiert alle 4MV-Pruefsummen in-place. Gibt (old_app, new_app) zurueck."""
    old = (_w(img, MV4_CS), _w(img, MV4_CS_INV))

    mof = mv4_mof_range(img)
    if mof is not None:
        ms, me = mof
        mc = sum(img[ms:me]) & 0xFFFF
        struct.pack_into(">HH", img, MV4_MOF_CS, mc, mc ^ 0xFFFF)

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


def check(img: bytes) -> dict:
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


def fix(img: bytes, boot: bool = False):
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
