"""Bosch EDC15 / EDC15P+ EEPROM (24C04 = 512 Byte) - Auswertung (experimentell).

Dokumentiertes VAG-EDC15-24C04-Layout (wird gegen echte A2-TDI-Dumps final verifiziert):
  0x12E-0x12F : WFS3-PIN / Login (U16 LE, Kopie 1)
  0x160-0x161 : WFS3-PIN / Login (U16 LE, Kopie 2 / Spiegel)
  0x140-0x150 : Fahrgestellnummer / FIN (17 Zeichen ASCII)
  0x1B0 / 0x1DE: WFS-Status-Flag (nur lesend angezeigt - KEIN Immo-Off!)
  Immo-ID (14 Zeichen, z.B. AUZ.../VWZ...) im WFS-Block (ASCII-Suche)

Wichtig:
  - Keine Immo-Off-Funktion und keine km-Stand-Bearbeitung!
  - Auslieferungszustand (Virgin) wird erst freigeschaltet, sobald ein echtes
    EDC15P+/EDC15-24C04-Backup vom Teststeuergeraet vorliegt und alle Kopien/Pruefsummen
    daran 100 % verifiziert wurden.
"""
import re
import struct

EDC15_EE_SIZE = 512

OFF_PIN_1 = 0x12E
OFF_PIN_2 = 0x160
OFF_VIN = 0x140
OFF_IMMO_STAT_1 = 0x1B0
OFF_IMMO_STAT_2 = 0x1DE

_RE_VIN = re.compile(rb"(?:WAU|WVW|VSS|TMB|TRU|WUA)[A-HJ-NPR-Z0-9]{14}")
_RE_IMMO = re.compile(rb"(?<![A-Z0-9])(?:AUZ|VWZ|SEZ|SKZ)[0-9][0-9A-Z]{10}")
_RE_TN = re.compile(rb"0(?:45|38|3G)9060(?:19|12)[A-Z0-9 ]{0,4}")


def _ascii_clean(b: bytes) -> str:
    if not b or all(x in (0x00, 0xFF) for x in b):
        return ""
    if all(0x20 <= x <= 0x7E for x in b):
        return b.decode("ascii").strip()
    return ""


def ist_edc15_24c04(data: bytes) -> bool:
    """Heuristik zur Unterscheidung von EDC15 24C04 (512 B) vs. MED7 95040 (512 B)."""
    if len(data) != EDC15_EE_SIZE:
        return False
    # MED7 95040 hat 32 Seiten zu 16 Byte mit 16-Bit-Seitenpruefsummen am Seitenende (0x0E..0x0F)
    # und FIN gesplittet ueber Seiten 7/8 (nicht zusammenhaengend bei 0x140).
    if _RE_VIN.match(data[OFF_VIN:OFF_VIN + 17]):
        return True
    p1 = struct.unpack_from("<H", data, OFF_PIN_1)[0]
    p2 = struct.unpack_from("<H", data, OFF_PIN_2)[0]
    if p1 == p2 and 1 <= p1 <= 9999 and data[OFF_IMMO_STAT_1] == data[OFF_IMMO_STAT_2]:
        if data[OFF_IMMO_STAT_1] in (0x33, 0x60, 0x73, 0x53):
            return True
    return False


def edc15_auswerten(data: bytes) -> dict:
    """Wertet ein 512-Byte-EDC15/EDC15P+-24C04-EEPROM aus (nur lesend)."""
    if len(data) != EDC15_EE_SIZE:
        raise ValueError(f"EDC15-24C04-EEPROM muss {EDC15_EE_SIZE} Byte gross sein (gefunden: {len(data)} Byte)")

    pin1 = struct.unpack_from("<H", data, OFF_PIN_1)[0]
    pin2 = struct.unpack_from("<H", data, OFF_PIN_2)[0]
    pin_gleich = (pin1 == pin2)
    pin = pin1 if (pin_gleich and 1 <= pin1 <= 9999) else None

    fgn = _ascii_clean(data[OFF_VIN:OFF_VIN + 17])
    if not _RE_VIN.fullmatch(fgn.encode("ascii", "ignore")):
        m_v = _RE_VIN.search(data)
        fgn = m_v.group(0).decode("ascii") if m_v else fgn

    m_i = _RE_IMMO.search(data)
    immo_id = m_i.group(0).decode("ascii") if m_i else ""

    m_tn = _RE_TN.search(data)
    tn = m_tn.group(0).decode("ascii").strip() if m_tn else ""

    st1, st2 = data[OFF_IMMO_STAT_1], data[OFF_IMMO_STAT_2]
    st_gleich = (st1 == st2)
    if st1 in (0x33, 0x73, 0x53):
        st_text = f"aktiv (0x{st1:02X})"
    elif st1 == 0x60:
        st_text = "deaktiviert (0x60)"
    else:
        st_text = f"roh 0x{st1:02X} / Spiegel 0x{st2:02X}"

    return {
        "groesse": len(data),
        "teilenummer": tn,
        "fgn": fgn,
        "immo_id": immo_id,
        "pin": pin,
        "pin_text": f"{pin:05d}" if pin is not None else "",
        "pin_kopien_ok": pin_gleich,
        "pin_roh": (pin1, pin2),
        "immo_status_raw": (st1, st2),
        "immo_status_ok": st_gleich,
        "immo_status_text": st_text,
        "experimental": True,
    }


def edc15_bericht(data: bytes) -> list:
    """Menschenlesbarer Bericht fuer CLI und GUI."""
    i = edc15_auswerten(data)
    out = [
        "  [EXPERIMENTELL] Bosch EDC15 / EDC15P+ 24C04-EEPROM (512 Byte)",
    ]
    if i["teilenummer"]:
        out.append(f"  Teilenummer:      {i['teilenummer']}")
    out += [
        f"  Fahrgestellnummer: {i['fgn'] or '-'}",
        f"  WFS3-Kennung:      {i['immo_id'] or '-'}",
        f"  PIN / SKC (VCDS):  {i['pin_text'] or 'nicht erkannt'}"
        + ("  (0x12E == 0x160 ok)" if i["pin_kopien_ok"] and i["pin"] is not None
           else f"  (roh 0x12E={i['pin_roh'][0]:04X}, 0x160={i['pin_roh'][1]:04X})"),
        f"  WFS-Status (Info): {i['immo_status_text']}"
        + ("  (Spiegel 0x1B0 == 0x1DE ok)" if i["immo_status_ok"] else "  (Spiegel weicht ab!)"),
    ]
    return out
