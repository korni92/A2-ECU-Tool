"""Bosch MED7.5.11 (Infineon C167, 1 MB Flash AM29F800BB) - alle Flash-Pruefsummen + ROMSYS.

Abgedeckt (dynamisch aus den Tabellen im Image gelesen, SW-unabhaengig fuer 4628, 5129, 5130, PBV1 ...):
  1. Boot-Header-Tabelle (2 Eintraege @ 0x001E0..0x001FF; Aenderung nur bei boot=True)
  2. Function Monitoring / MoF-Zusatztabelle (2 Eintraege @ 0x142A6..0x142C5)
  3. Main Program ROM (@ 0xFFFE0..0xFFFE7: 0x00000..Block3-Ende + 0x20000..0xFFFFF)
  4. Multipoint-Tabelle (64+2 Eintraege @ 0x1FBDE..0x1FFFD)
  5. ROMSYS (Bootloader-Code 0x73E4/0x729E, Kopf bei 0x808000): Kopfsumme + 8-KB-Seitensumme.
"""
import struct

MED7_FLASH_SIZE = 0x100000
MED7_CPU_BASE = 0x800000
MED7_MP_TABLE_66 = 0x1FBDE
MED7_MP_TABLE_64 = 0x1FBFE
MED7_BOOT_TABLE = 0x001E0
MED7_MOF_TABLE = 0x142A6
MED7_MAIN_ROM = 0xFFFE0
_PAIR_CONST = 0x1FFFE   # sum16(v) + sum16(~v) == 0xFFFF + 0xFFFF

ROMSYS_BASE = 0x800000
ROMSYS_HDR = 0x808000


def _sum16_ranges(data, ranges, all_fields):
    total = 0
    for s, e in ranges:
        n = (e - s + 1) // 2
        total += sum(struct.unpack_from(f"<{n}H", data, s))
        for f in all_fields:
            if s <= f and f + 7 <= e:
                total += _PAIR_CONST - sum(struct.unpack_from("<4H", data, f))
    return total & 0xFFFFFFFF


def _file_range(s, e):
    if MED7_CPU_BASE <= s < e < MED7_CPU_BASE + MED7_FLASH_SIZE and (e - s + 1) % 2 == 0:
        return s - MED7_CPU_BASE, e - MED7_CPU_BASE
    if 0 <= s < e < 0x10000 and (e - s + 1) % 2 == 0:
        return s, e
    return None


def collect(data):
    """Sammelt alle MED7.5.11-Bloecke (Boot-Header, MoF, Main ROM, 64+2 Multipoint) oder None."""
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

    for idx, off in enumerate((MED7_MP_TABLE_66, MED7_MP_TABLE_66 + 16)):
        s, e, _, _ = struct.unpack_from("<IIII", data, off)
        rng = _file_range(s, e)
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

    for idx, off in enumerate((MED7_BOOT_TABLE, MED7_BOOT_TABLE + 16)):
        s, e, _, _ = struct.unpack_from("<IIII", data, off)
        rng = _file_range(s, e)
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


def verify_blocks(data):
    blocks = collect(data)
    if blocks is None:
        return None
    all_fields = [b["store"] for b in blocks]
    out = []
    for blk in blocks:
        store = blk["store"]
        ist, ist_inv = struct.unpack_from("<II", data, store)
        soll = _sum16_ranges(data, blk["ranges"], all_fields)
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


def fix_blocks(data, boot=False):
    buf = bytearray(data)
    blocks = collect(buf)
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
            soll = _sum16_ranges(buf, blk["ranges"], all_fields)
            soll_inv = soll ^ 0xFFFFFFFF
            if ist != soll or ist_inv != soll_inv:
                struct.pack_into("<II", buf, store, soll, soll_inv)
                changed += 1
        changed_total += changed
        if changed == 0:
            break
    return bytes(buf), changed_total


# --------------------------------------------------------------------------- ROMSYS

def _lw(img, a):
    return struct.unpack_from("<H", img, a - ROMSYS_BASE)[0]


def _ld(img, a):
    return struct.unpack_from("<I", img, a - ROMSYS_BASE)[0]


def romsys_layout(img):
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
    r = romsys(img)
    if r is None or r["seiten_ok"]:
        return bytes(img), []
    delta = (r["seiten_soll"] - r["seiten_ist"]) & 0xFFFFFFFF
    if delta >= 0x80000000:
        delta -= 0x100000000
    out = bytearray(img)
    kand = [a for a in romsys_seiten_adressen(r) if a >= r["fenster"][1] + 2 and _lw(out, a) == 0xFFFF]
    kand.reverse()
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


# --------------------------------------------------------------------------- Einheitliche Pruefung/Korrektur

def check(img: bytes) -> dict:
    from a2ecu.ecu.me7 import me7chk
    teile, fehler, oks, bloecke = [], [], [], []
    med_bl = verify_blocks(img)
    if med_bl is not None:
        bloecke.extend(med_bl)
        ok_n = sum(1 for b in med_bl if b["ok"])
        bad = [b for b in med_bl if not b["ok"]]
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
        fb = me7chk.check(img)
        teile.append(fb["text"])
        fehler.extend(fb["fehler"])
        oks.append(fb["ok"])
        verf = fb["verfahren"]

    r = romsys(img)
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


def fix(img: bytes, boot: bool = False):
    from a2ecu.ecu.me7 import me7chk
    texte = []
    out = bytes(img)
    if boot:
        r = romsys(out)
        if r is not None and not (r["kopf_ok"] and r["seiten_ok"]):
            b = bytearray(out)
            struct.pack_into("<II", b, r["csp"] - ROMSYS_BASE, r["kopf_ist"], r["seiten_ist"])
            out = bytes(b)
            texte.append(f"ROMSYS-Sollwerte im Bootbereich gesetzt (0x{r['csp']:06X}: Kopf {r['kopf_ist']:08X}, "
                         f"Seiten {r['seiten_ist']:08X})")
    else:
        r = romsys(out)
        if r is not None and not r["kopf_ok"]:
            raise ValueError("ROMSYS-Kopfsumme falsch: Bootbereich veraendert - nur im Bootmode und von Hand "
                             "zu korrigieren")
        out, ch = romsys_ausgleich(out)
        if ch:
            texte.append("ROMSYS-Seitensumme ausgeglichen: " +
                         ", ".join(f"0x{a:06X} {o:04X}->{n:04X}" for a, o, n in ch))
    if collect(out) is not None:
        out, n = fix_blocks(out, boot=boot)
        texte.append(f"{n} MED7.5.11-Pruefsumme(n) korrigiert (MoF/Main-ROM/Multipoint)")
        return out, "; ".join(texte)
    out, txt = me7chk.fix(out)
    texte.append(txt)
    return out, "; ".join(texte)
