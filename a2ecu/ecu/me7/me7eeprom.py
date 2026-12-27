"""Bosch ME7.1.1 EEPROM (ST95P08 = 1024 Byte / ST95160 = 2048 Byte) - Auswertung & Virgin.

Verifiziert gegen echtes Audi A3 3.2 BUB / 022906032LP ST95160-EEPROM (2048 Byte):
  Seiten 1-4   (0x010-0x04F) : WFS3-Status (0x012/0x022), PIN/SKC LE (0x032/0x042), WFS3-Schluessel
  Seiten 11-16 (0x0B0-0x10F) : FIN (17 Zeichen) & WFS3-Kennung (14 Zeichen), jeweils doppelt mit Seiten-CS
  Seiten 60-61 (0x3C0-0x3DF) : Flash-Status-Zaehler (ST10 ME7.1.1, doppelte Kopie mit Seiten-CS)

Seiten 1-16 nutzen exakt dasselbe Bosch-16-Byte-Seitenpruefsummenformat wie MED7.5.11!
Wichtig: KEIN Immo-Off und KEINE km-Stand-Bearbeitung!
"""
import struct

from a2ecu.ecu.med7511 import med7511eeprom as m7

ME7_EE_SIZES = (1024, 2048)  # ST95P08 (1 KB) oder ST95160 (2 KB)


def ist_me7_eeprom(data: bytes) -> bool:
    """Erkennt ein ME7.1.1 95P08 (1 KB) oder 95160 (2 KB) EEPROM anhand der Bosch-WFS3-Seiten 1-4 & 11-16."""
    if len(data) not in ME7_EE_SIZES:
        return False
    # Abgrenzung zu VDO-Tacho (2048 B, '8Z09xx' bei 0x718) und 4MV (1024 B, '0A F5' bei 0x05E)
    if len(data) == 2048 and data[0x718:0x71B] == b"8Z0":
        return False
    if len(data) == 1024 and data[0x05E:0x060] == b"\x0A\xF5":
        return False
    ok, _ = m7.pruefe(data[:512])
    ok_set = set(ok)
    # Mindestens WFS-Seiten 1-4 und FIN-Seiten 11-14 muessen gueltige Bosch-16-Byte-Summen haben
    return {1, 2, 3, 4, 11, 12, 13, 14}.issubset(ok_set)


def me7_auswerten(data: bytes) -> dict:
    """Wertet ein ME7.1.1 ST95P08 (1024 B) oder ST95160 (2048 B) EEPROM aus."""
    if len(data) not in ME7_EE_SIZES:
        raise ValueError(f"ME7.1.1-EEPROM muss 1024 B (95P08) oder 2048 B (95160) gross sein (gefunden: {len(data)} B)")
    immo = m7.med7_immo_lesen(data[:512])
    fgn, immo_id, fgn_ok = m7.fgn_lesen(data[:512])
    ok_lo, _ = m7.pruefe(data[:512])
    chip = "ST95160 (2048 Byte)" if len(data) == 2048 else "ST95P08 (1024 Byte)"
    # Flash-Status auf Seite 60/61 (0x3C0/0x3D0) pruefen
    fl_st = None
    if len(data) >= 0x3E0:
        p60, p61 = data[0x3C0:0x3CE], data[0x3D0:0x3DE]
        fl_st = {"gleich": (p60 == p61), "bytes": p60[:6].hex(" ").upper()}
    mac = data[0x014:0x018]
    cs7 = data[0x034:0x03B]
    ist_wfs4 = bool(
        (immo_id and len(immo_id) >= 3 and immo_id[2] == "X")
        or (mac[2:4] != b"\x00\x00" and immo["wfs_status"] != 0x04)
    )
    return {
        "groesse": len(data),
        "chip": chip,
        "wfs_generation": "WFS4a (Immo4a)" if ist_wfs4 else "WFS3",
        "mac_hex": mac.hex(" ").upper(),
        "cs7_hex": cs7.hex(" ").upper(),
        "wfs_status": immo["wfs_status"],
        "wfs_status_text": immo["wfs_status_text"],
        "wfs_status_gleich": immo["wfs_status_gleich"],
        "pin": immo["pin"],
        "pin_text": immo["pin_text"],
        "pin_gleich": immo["pin_gleich"],
        "fgn": fgn,
        "immo_id": immo_id,
        "fgn_gleich": fgn_ok,
        "wfs_seiten_ok": {1, 2, 3, 4, 11, 12, 13, 14, 15, 16}.issubset(set(ok_lo)),
        "flash_status_3c0": fl_st,
    }


def me7_bericht(data: bytes) -> list:
    """Menschenlesbarer Bericht fuer CLI & GUI."""
    i = me7_auswerten(data)
    out = [
        f"  [EXPERIMENTELL] Bosch ME7.1.1 EEPROM ({i['chip']}, {i['wfs_generation']})",
        f"  WFS-Seiten 1-16:     {'alle Pruefsummen ok' if i['wfs_seiten_ok'] else 'ABWEICHUNG in Seitenpruefsummen!'}",
        f"  WFS-Status (0x012):  {i['wfs_status_text']}"
        + ("" if i["wfs_status_gleich"] else "  (Kopie 0x022 weicht ab!)"),
        f"    PIN / SKC (VCDS):  {i['pin_text']}"
        + ("" if i["pin_gleich"] else "  (Kopie 0x042 weicht ab!)"),
        f"    Fahrgestellnummer: {i['fgn'] or '-'}",
        f"    WFS-Kennung:       {i['immo_id'] or '-'}"
        + ("" if i["fgn_gleich"] else "  (Kopie weicht ab!)"),
    ]
    if i["wfs_generation"].startswith("WFS4"):
        out.append(f"    WFS4 MAC (0x014):  {i['mac_hex']}   |   CS 7 B (0x034): {i['cs7_hex']}")
    if i["flash_status_3c0"]:
        fs = i["flash_status_3c0"]
        out.append(f"  Flash-Status 0x3C0:  {fs['bytes']}" + (" (Kopie 0x3D0 ok)" if fs["gleich"] else " (weicht ab)"))
    return out


def me7_virgin(data: bytes) -> tuple:
    """Versetzt die WFS3-Seiten (1-4 & 11-16) eines ME7.1.1-EEPROMs (1 KB / 2 KB) in den Auslieferungszustand (Virgin).

    Seiten >= 17 (inkl. 0x3C0 Flash-Status & 0x400-0x7FF bei 95160) bleiben unveraendert.
    KEIN Immo-Off: WFS3-Status wird auf 0x04 (Neuteil) gesetzt, PIN auf FFFF, FIN/WFS-ID auf 'X...'.
    """
    if len(data) not in ME7_EE_SIZES:
        raise ValueError(f"ME7.1.1-EEPROM muss 1024 B (95P08) oder 2048 B (95160) gross sein (gefunden: {len(data)} B)")
    out = bytearray(data)
    for seite, payload in m7._MED7_VIRGIN_PAGES.items():
        o = seite * 16
        out[o:o + 14] = payload
        m7._recalc_page(out, seite)
    ok_lo, bad_lo = m7.pruefe(bytes(out[:512]))
    bad_wfs = [s for s in m7._MED7_VIRGIN_PAGES if s in bad_lo or s not in ok_lo]
    if bad_wfs:
        raise ValueError(f"Seiten-Pruefsumme nach Virgin ungueltig auf WFS3-Seiten: {bad_wfs}")
    neu = bytes(out)
    diff = [(i, data[i], neu[i]) for i in range(len(data)) if data[i] != neu[i]]
    return neu, diff
