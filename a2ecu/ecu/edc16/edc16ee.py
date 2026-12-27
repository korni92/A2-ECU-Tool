"""Bosch EDC16 (EDC16U1 / U31 / U34) EEPROM (ST95320 = 4096 Byte) - Auswertung (experimentell).

Liest offline sicher (nur lesend):
  - Fahrgestellnummer / FIN (17 Zeichen ASCII)
  - WFS-Kennung / Immo-ID (14 Zeichen ASCII, z.B. VWZ.../AUZ...)
  - VAG-Teilenummer / Bosch-Kennung (falls im Dump vorhanden)
  - Sicherheitsblock-Uebersicht (0x000-0x17F)

Wichtig:
  - KEIN Immo-Off, KEINE km-Stand-Bearbeitung!
  - PIN/CS & 16-Bit-Blockpruefsummen-Schreiben werden erst aktiviert, nachdem
    echte EDC16U1/U31/U34-95320-Dumps geprueft wurden (Offsets variieren nach SW-Stand).
"""
import re

EDC16_EE_SIZE = 4096

_RE_VIN = re.compile(rb"(?:WAU|WVW|VSS|TMB|TRU|WUA)[A-HJ-NPR-Z0-9]{14}")
_RE_IMMO = re.compile(rb"(?<![A-Z0-9])(?:AUZ|VWZ|SEZ|SKZ)[0-9][0-9A-Z]{10}")
_RE_TN = re.compile(rb"03[G8]9060(?:16|21)[A-Z0-9 ]{0,4}")


def edc16_auswerten(data: bytes) -> dict:
    """Wertet ein 4096-Byte-EDC16-95320-EEPROM aus (nur lesend)."""
    if len(data) != EDC16_EE_SIZE:
        raise ValueError(f"EDC16-95320-EEPROM muss {EDC16_EE_SIZE} Byte gross sein (gefunden: {len(data)} Byte)")

    vins = sorted({m.group(0).decode("ascii") for m in _RE_VIN.finditer(data)})
    immos = sorted({m.group(0).decode("ascii") for m in _RE_IMMO.finditer(data)})
    tns = sorted({m.group(0).decode("ascii").strip() for m in _RE_TN.finditer(data)})

    sec_nz = sum(1 for b in data[:0x180] if b not in (0x00, 0xFF))
    return {
        "groesse": len(data),
        "teilenummer": tns[0] if tns else "",
        "fgn": vins[0] if vins else "",
        "fgn_anzahl": len(list(_RE_VIN.finditer(data))),
        "immo_id": immos[0] if immos else "",
        "pin": None,
        "pin_text": "",
        "sec_belegt_bytes": sec_nz,
        "experimental": True,
    }


def edc16_bericht(data: bytes) -> list:
    """Menschenlesbarer Bericht fuer CLI und GUI."""
    i = edc16_auswerten(data)
    out = [
        "  [EXPERIMENTELL] Bosch EDC16 ST95320-EEPROM (4096 Byte)",
    ]
    if i["teilenummer"]:
        out.append(f"  Teilenummer:      {i['teilenummer']}")
    out += [
        f"  Fahrgestellnummer: {i['fgn'] or '-'}"
        + (f"  ({i['fgn_anzahl']}x im Dump)" if i["fgn_anzahl"] > 1 else ""),
        f"  WFS-Kennung:       {i['immo_id'] or '-'}",
        f"  Sicherheitsblock:  0x000-0x17F ({i['sec_belegt_bytes']} von 384 Bytes belegt)",
        "  Hinweis:           PIN/CS & Blockpruefsummen-Bearbeitung erst nach Test an echtem EDC16-Dump aktiv.",
    ]
    return out
