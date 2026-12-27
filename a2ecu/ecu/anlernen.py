#!/usr/bin/env python3
"""Dezentrales WFS3-Anlernen (KWP1281 Kanal 50) fuer gebrauchte und Virgin-Motorsteuergeraete.

Die steuergeraetespezifischen Parameter (Adresse, KWP1281-Baudraten, Kanal 50,
MWB 081/091, Login-Regeln) liegen dezentral als `AnlernConfig` im jeweiligen
ECU-Modul (z.B. `a2ecu/ecu/mv4/mv4.py`, `a2ecu/ecu/med7511/med7511.py`, `a2ecu/ecu/me7/me7.py`).

Dieses Modul enthaelt:
  - Offline-Auswertung einer vorhandenen Fahrzeug-Basis-Datei (VDO-Tacho-EEPROM 93C86 2 KB
    oder Backup-EEPROM eines alten Motorsteuergeraets 512 B / 1 KB) fuer Ziel-FIN, WFS-ID & PIN
  - Statuspruefung (Ident, MWB 081 FIN/WFS-ID, optional MWB 091 WFS-Status)
  - Gefuehrter KWP1281-Kanal-50-Ablauf (Gebraucht mit Spender-PIN-Login 0x2B oder Virgin direkt)
  - Offline-Simulator (`SimKwp1281Wfs`) fuer risikolosen Trockenlauf (`--trocken`) und Tests
  - Direkt ausfuehrbare CLI: `python3 -m a2ecu.ecu.anlernen --help`
"""
import argparse
import os
import re
import struct
import sys
import time

from a2ecu import fortschritt
from a2ecu.ecu import kwp as kwp_mod
from a2ecu.ecu.base import AnlernConfig, Profile


# --------------------------------------------------------------------------- PIN-Helfer

def parse_pin(text) -> int:
    """Parst eine 4- oder 5-stellige VCDS-PIN (z.B. '02994' oder '2994') -> int 1..65535."""
    if isinstance(text, int):
        val = text
    else:
        s = str(text or "").strip()
        if not s:
            raise ValueError("PIN fehlt")
        if s.lower().startswith("0x"):
            val = int(s, 16)
        else:
            if not s.isdigit():
                raise ValueError(f"Ungueltige PIN '{s}' - bitte 4- oder 5-stellige Zahl eingeben (z.B. 02994)")
            val = int(s, 10)
    if not (1 <= val <= 0xFFFE):
        raise ValueError(f"PIN {val} ausserhalb des gueltigen Bereichs (00001..65534)")
    return val


def format_pin(pin: int) -> str:
    return f"{int(pin):05d}"


# --------------------------------------------------------------------------- Offline-Basis (Tacho- / Alt-STG-EEPROM)

_RE_VIN = re.compile(rb"(?:WAU|WVW|VSS|TMB|TRU|WUA)[A-HJ-NPR-Z0-9]{14}")
_RE_IMMO = re.compile(rb"(?:AUZ|VWZ|SEZ|SKZ)[0-9A-Z]{11}")
_RE_VDO_TN = re.compile(rb"[0-9][A-Z][0-9]920[0-9]{3}[A-Z0-9 ]{0,2}")

def _vdo_tacho_auswerten(data: bytes) -> dict:
    """Wertet ein offline geladenes VDO-Kombiinstrument-EEPROM (93C86, 2048 Byte) ueber a2ecu.cluster.vdo_a2 aus."""
    from a2ecu.cluster import vdo_a2
    info = vdo_a2.analyze(data)
    klartext = info["klartext"]
    pin = info["pin"]
    if not klartext:
        hinweis = ("VDO-Tacho-Dump ohne Klartext-FIN/WFS-ID (moeglicherweise verschluesseltes Crypto-Layout "
                   "oder anderes Format) - Fahrzeug-PIN bitte manuell eingeben.")
    elif pin is None:
        hinweis = ("FIN/WFS-ID aus Tacho-EEPROM gelesen, aber PIN-Drilling nicht eindeutig an Standard-Offsets "
                   "(0x7E2/0x0CC/0x0DC/0x110) - Fahrzeug-PIN bitte manuell eingeben.")
    else:
        hinweis = (f"Unverschluesselter VDO-93C86-Dump erkannt (PIN-Drilling @ {info['pin_quelle']}). "
                   "Bitte PIN vor dem Start gegenpruefen.")
    return {
        "quelle": "VDO Tacho-EEPROM (93C86, 2 KB)",
        "groesse": len(data),
        "teilenummer": info["teilenummer"],
        "fgn": info["fgn"],
        "immo_id": info["immo_id"],
        "pin": pin,
        "pin_text": info["pin_text"],
        "klartext": klartext,
        "hinweis": hinweis,
    }


def basis_eeprom_lesen(path_or_bytes) -> dict:
    """Liest offline eine Fahrzeug-Basis-Datei (VDO-Tacho 2048 B, MED7 95040 512 B oder 4MV 95080 1024 B).
    Gibt dict mit quelle, teilenummer, fgn, immo_id, pin, pin_text, hinweis zurueck."""
    if isinstance(path_or_bytes, (bytes, bytearray)):
        data = bytes(path_or_bytes)
        datei = ""
    else:
        datei = str(path_or_bytes)
        with open(datei, "rb") as f:
            data = f.read()

    if len(data) == 2048:
        from a2ecu.ecu.me7 import me7eeprom
        if me7eeprom.ist_me7_eeprom(data):
            info = me7eeprom.me7_auswerten(data)
            pin = info["pin"] if info["pin"] not in (None, 0, 0xFFFF) else None
            res = {
                "quelle": "ME7.1.1 Alt-STG-EEPROM (ST95160, 2 KB, EXPERIMENTELL)",
                "groesse": 2048,
                "teilenummer": "",
                "fgn": info["fgn"] if info["fgn"] and set(info["fgn"]) != {"X"} else "",
                "immo_id": info["immo_id"] if info["immo_id"] and set(info["immo_id"]) != {"X"} else "",
                "pin": pin,
                "pin_text": format_pin(pin) if pin is not None else "",
                "klartext": True,
                "hinweis": "Aus altem ME7.1.1-ST95160-EEPROM uebernommen"
                           + ("" if pin is not None else " (keine angelernte PIN gefunden - ggf. Virgin)."),
            }
        else:
            res = _vdo_tacho_auswerten(data)
    elif len(data) == 4096:
        from a2ecu.ecu.edc16 import edc16ee
        info = edc16ee.edc16_auswerten(data)
        res = {
            "quelle": "EDC16 Alt-STG-EEPROM (ST95320, 4 KB, EXPERIMENTELL)",
            "groesse": 4096,
            "teilenummer": info["teilenummer"],
            "fgn": info["fgn"],
            "immo_id": info["immo_id"],
            "pin": None,
            "pin_text": "",
            "klartext": bool(info["fgn"] or info["immo_id"]),
            "hinweis": "FIN/WFS-ID aus EDC16-95320 gelesen - Fahrzeug-PIN bitte manuell eingeben.",
        }
    elif len(data) == 512:
        from a2ecu.ecu.edc15p import edc15ee
        if edc15ee.ist_edc15_24c04(data):
            info = edc15ee.edc15_auswerten(data)
            pin = info["pin"]
            res = {
                "quelle": "EDC15 / EDC15P+ Alt-STG-EEPROM (24C04, 512 Byte, EXPERIMENTELL)",
                "groesse": 512,
                "teilenummer": info["teilenummer"],
                "fgn": info["fgn"],
                "immo_id": info["immo_id"],
                "pin": pin,
                "pin_text": format_pin(pin) if pin is not None else "",
                "klartext": True,
                "hinweis": "Aus EDC15-24C04-EEPROM uebernommen"
                           + ("" if pin is not None else " (PIN nicht eindeutig - bitte manuell eingeben)."),
            }
        else:
            from a2ecu.ecu.med7511 import med7511eeprom
            info = med7511eeprom.med7_immo_lesen(data)
            pin = info["pin"] if info["pin"] not in (None, 0, 0xFFFF) else None
            res = {
                "quelle": "MED7.5.11 Alt-STG-EEPROM (95040, 512 Byte)",
                "groesse": 512,
                "teilenummer": "",
                "fgn": info["fgn"] if info["fgn"] and set(info["fgn"]) != {"X"} else "",
                "immo_id": info["immo_id"] if info["immo_id"] and set(info["immo_id"]) != {"X"} else "",
                "pin": pin,
                "pin_text": format_pin(pin) if pin is not None else "",
                "klartext": True,
                "hinweis": "Aus altem MED7.5.11-EEPROM uebernommen"
                           + ("" if pin is not None else " (keine angelernte PIN gefunden - ggf. Virgin)."),
            }
    elif len(data) == 1024:
        from a2ecu.ecu.me7 import me7eeprom
        if me7eeprom.ist_me7_eeprom(data):
            info = me7eeprom.me7_auswerten(data)
            pin = info["pin"] if info["pin"] not in (None, 0, 0xFFFF) else None
            res = {
                "quelle": "ME7.1.1 Alt-STG-EEPROM (ST95P08, 1 KB, EXPERIMENTELL)",
                "groesse": 1024,
                "teilenummer": "",
                "fgn": info["fgn"] if info["fgn"] and set(info["fgn"]) != {"X"} else "",
                "immo_id": info["immo_id"] if info["immo_id"] and set(info["immo_id"]) != {"X"} else "",
                "pin": pin,
                "pin_text": format_pin(pin) if pin is not None else "",
                "klartext": True,
                "hinweis": "Aus altem ME7.1.1-ST95P08-EEPROM uebernommen"
                           + ("" if pin is not None else " (keine angelernte PIN gefunden - ggf. Virgin)."),
            }
        else:
            from a2ecu.ecu.mv4 import mv4eeprom
            info = mv4eeprom.mv4_auswerten(data)
            pin = info["pin"] if info["pin"] not in (None, 0, 0xFFFF) else None
            res = {
                "quelle": "4MV Alt-STG-EEPROM (95080, 1 KB)",
                "groesse": 1024,
                "teilenummer": "",
                "fgn": info["fgn"] if info["fgn"] and set(info["fgn"]) != {"X"} else "",
                "immo_id": info["immo_id"] if info["immo_id"] and set(info["immo_id"]) != {"X"} else "",
                "pin": pin,
                "pin_text": format_pin(pin) if pin is not None else "",
                "klartext": True,
                "hinweis": "Aus altem 4MV-EEPROM uebernommen"
                           + ("" if pin is not None else " (keine angelernte PIN gefunden - ggf. Virgin)."),
            }
    else:
        raise ValueError(
            f"Unbekannte EEPROM-Groesse ({len(data)} Byte) - erwartet: "
            "2048 B (VDO Tacho 93C86), 4096 B (EDC16 95320), 1024 B (4MV 95080) oder 512 B (MED7 95040 / EDC15 24C04)"
        )
    res["datei"] = datei
    return res


def spender_pin_aus_werkstatt(geraet) -> dict:
    """Liest die Spender-PIN aus dem neuesten EEPROM-Original eines Werkstatt-Geraets (oder None)."""
    ee_origs = [o for o in geraet.meta.get("originale", []) if o.get("art") == "eeprom"]
    if not ee_origs:
        return None
    raw = geraet.read_original(ee_origs[-1]["id"])
    info = basis_eeprom_lesen(raw)
    info["original_id"] = ee_origs[-1]["id"]
    return info


# --------------------------------------------------------------------------- MWB-Auswertung

def _parse_mwb081(text: str) -> tuple:
    """Zerlegt MWB-081-ASCII-Text in (fgn, immo_id)."""
    s = (text or "").strip()
    m_v = re.search(r"[A-Z0-9X]{17}", s)
    fgn = m_v.group(0) if m_v else ""
    rest = s.replace(fgn, "", 1).strip() if fgn else s
    m_i = re.search(r"[A-Z0-9X]{14}", rest)
    immo = m_i.group(0) if m_i else ""
    return fgn, immo


def _format_mwb091(cells: list) -> str:
    """Formatiert Bosch MED7/ME7 MWB 091 (WFS3-Status in Zelle 4)."""
    if not cells:
        return ""
    status_map = {
        0: "0 (unangelernt / Virgin)",
        1: "1 (im Anlernmodus)",
        2: "2 (Kommunikation gestört)",
        3: "3 (WFS blockiert / falscher Schluessel)",
        4: "4 (angelernt / WFS3 freigegeben)",
    }
    raw_vals = [b for _, _, b in cells]
    st = raw_vals[3] if len(raw_vals) >= 4 else raw_vals[0]
    return status_map.get(st, f"{st} (roh: {raw_vals})")


# --------------------------------------------------------------------------- Trockenlauf-Simulator (ohne Hardware)

class SimKwp1281Wfs:
    """Realistischer Offline-Simulator fuer KWP1281 Kanal-50-WFS3-Anpassung (Trockenlauf & Tests)."""

    def __init__(self, cfg: AnlernConfig, modus="virgin", spender_pin=2994,
                 target_pin=1234, target_fgn="WAUZZZ8Z03N012345", target_immo="AUZ7Z0B1234567",
                 ecu_ident="036906034CA  MARELLI 4MV       5949"):
        self.cfg = cfg
        self.modus = modus
        self.spender_pin = spender_pin
        self.target_pin = target_pin
        self.target_fgn = target_fgn or "WAUZZZ8Z03N012345"
        self.target_immo = target_immo or "AUZ7Z0B1234567"
        self.ident = [ecu_ident, "Coding 00071", "WSC 02138"]
        self.logged_in = (modus == "virgin")
        self.adapted = False
        if modus == "virgin":
            self.fgn = "X" * 17
            self.immo = "X" * 14
            self.wfs_state = 0
        else:
            self.fgn = "VSSZZZ6LZ4R227278"
            self.immo = "SEZ7Z0D2541393"
            self.wfs_state = 3
        self.calls = []

    def login(self, code: int, wsc: int = 0) -> bool:
        self.calls.append(("login", code, wsc))
        if self.modus == "gebraucht" and code == self.spender_pin:
            self.logged_in = True
            return True
        if self.modus == "virgin":
            return True
        return False

    def read_mwb_ascii(self, group: int) -> str:
        self.calls.append(("mwb_ascii", group))
        if group == self.cfg.mwb_ident:
            return f"{self.fgn} {self.immo}"
        return ""

    def read_group(self, group: int) -> list:
        self.calls.append(("mwb_group", group))
        if group == self.cfg.mwb_wfs_status and group > 0:
            return [(0x25, 0, 0), (0x25, 0, 0), (0x25, 0, 0), (0x25, 0, self.wfs_state)]
        return []

    def read_adaptation(self, channel: int) -> int:
        self.calls.append(("adapt_read", channel))
        if channel != self.cfg.kanal_wfs:
            raise ValueError(f"Unbekannter Kanal {channel}")
        if self.modus == "gebraucht" and not self.logged_in:
            raise RuntimeError(f"Anpassungskanal {channel:02d} gesperrt - Login erforderlich (NACK)")
        return self.cfg.kanal_lesewert_erwartet

    def test_adaptation(self, channel: int, value: int) -> int:
        self.calls.append(("adapt_test", channel, value))
        if channel != self.cfg.kanal_wfs:
            raise ValueError(f"Unbekannter Kanal {channel}")
        if self.modus == "gebraucht" and not self.logged_in:
            raise RuntimeError(f"Anpassung testen K{channel:02d} gesperrt (NACK)")
        if value != self.target_pin:
            raise RuntimeError(f"Anpassung testen K{channel:02d}={value:05d} vom Kombiinstrument abgelehnt (NACK)")
        return value

    def save_adaptation(self, channel: int, value: int, wsc: int = 0) -> int:
        self.calls.append(("adapt_save", channel, value, wsc))
        if value != self.target_pin:
            raise RuntimeError(f"Anpassung speichern K{channel:02d}={value:05d} abgelehnt (NACK)")
        self.fgn = self.target_fgn
        self.immo = self.target_immo
        self.wfs_state = 4
        self.adapted = True
        return value

    def end(self):
        self.calls.append(("end",))


class _SimSession:
    def __init__(self, sim_kwp: SimKwp1281Wfs, baud=9800):
        self.kwp = sim_kwp
        self.ident = list(sim_kwp.ident)
        self.baud = baud

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.kwp.end()


# --------------------------------------------------------------------------- Haupt-Prozeduren (Status & Kanal 50)

def _open_session(cfg: AnlernConfig, port: str, bauds=None, verbose=False, status=print,
                  trocken=False, sim_kwp=None):
    if trocken:
        return _SimSession(sim_kwp, baud=(bauds[0] if bauds else cfg.kwp1281_bauds[0]))
    if not port:
        raise ValueError("Kein serieller Port angegeben (--port)")
    return kwp_mod.Kwp1281Session(
        port, address=cfg.adresse, bauds=tuple(bauds) if bauds else cfg.kwp1281_bauds,
        verbose=verbose, status=status,
    )


def _read_ecu_wfs_state(kwp, cfg: AnlernConfig, status=print) -> dict:
    """Liest MWB 081 (FIN/WFS-ID) und optional MWB 091 (WFS-Status)."""
    out = {"mwb081_roh": "", "fgn": "", "immo_id": "", "mwb091_text": ""}
    if cfg.mwb_ident:
        try:
            txt = kwp.read_mwb_ascii(cfg.mwb_ident)
            fgn, immo = _parse_mwb081(txt)
            out["mwb081_roh"] = txt
            out["fgn"] = fgn
            out["immo_id"] = immo
            status(f"  MWB {cfg.mwb_ident:03d}: FIN={fgn or '-'}  |  WFS-Kennung={immo or '-'}  (roh: '{txt}')")
        except Exception as e:
            status(f"  WARN   MWB {cfg.mwb_ident:03d} nicht lesbar: {e}")
    if cfg.mwb_wfs_status:
        try:
            cells = kwp.read_group(cfg.mwb_wfs_status)
            st_txt = _format_mwb091(cells)
            out["mwb091_text"] = st_txt
            status(f"  MWB {cfg.mwb_wfs_status:03d} (WFS3-Status): {st_txt}")
        except Exception as e:
            status(f"  WARN   MWB {cfg.mwb_wfs_status:03d} nicht lesbar: {e}")
    return out


def _plan_out(status):
    """Adapter fuer fortschritt.Plan (ruft out(text, end=...) auf), auch wenn status nur 1 Argument akzeptiert."""
    def _emit(s, end="\n"):
        if status is print:
            print(s, end=end, flush=True)
        else:
            status(s.lstrip("\r"))
    return _emit


def wfs3_status_lesen(profile: Profile, port: str, bauds=None, verbose=False,
                      status=print, trocken=False, modus="virgin") -> dict:
    """Nur-Lese-Pruefung des Motorsteuergeraets (Ident, MWB 081, optional MWB 091)."""
    cfg = profile.anlernen
    if not cfg.unterstuetzt:
        raise ValueError(f"{profile.key}: WFS3-Anlernen fuer dieses Profil noch nicht konfiguriert")
    sim_kwp = SimKwp1281Wfs(cfg, modus=modus) if trocken else None
    p = fortschritt.Plan([
        (f"KWP1281-Verbindung zu 0x{cfg.adresse:02X} ({profile.key})", 1),
        (f"WFS3-Ident & Status lesen (MWB {cfg.mwb_ident:03d})", 1),
    ], out=_plan_out(status))
    p.show()
    p.start(0)
    with _open_session(cfg, port, bauds=bauds, verbose=verbose, status=status,
                       trocken=trocken, sim_kwp=sim_kwp) as s:
        status(f"  OK     KWP1281 verbunden (Adresse 0x{cfg.adresse:02X}, {s.baud} Baud"
               + (", TROCKENLAUF" if trocken else "") + ")")
        for z in s.ident:
            status(f"  Ident: {z}")
        p.start(1)
        st = _read_ecu_wfs_state(s.kwp, cfg, status=status)
        st["ident"] = list(s.ident)
        st["baud"] = s.baud
    p.finish(True, "WFS3-Status gelesen")
    return st


def wfs3_anlernen(profile: Profile, port: str, fahrzeug_pin, modus: str = "virgin",
                  spender_pin=None, wsc: int = None, basis: dict = None, bauds=None,
                  verbose: bool = False, trocken: bool = False, status=print) -> dict:
    """Fuehrt das komplette VAG-WFS3-Anlernen (KWP1281 Kanal 50) fuer ein Motorsteuergeraet aus.

    modus:
      - 'virgin'   : Steuergeraet im Auslieferungszustand -> direkt Kanal 50 ohne Login
      - 'gebraucht': Gebrauchtes Spender-STG -> erst Login (0x2B) mit spender_pin, dann Kanal 50
    fahrzeug_pin: 5-stellige PIN/SKC des Zielfahrzeugs (Kombiinstrument).
    basis       : optionales dict aus basis_eeprom_lesen(...) zum Vorher-/Nachher-Abgleich von FIN & WFS-ID.
    """
    cfg = profile.anlernen
    if not cfg.unterstuetzt:
        raise ValueError(f"{profile.key}: WFS3-Anlernen fuer dieses Profil noch nicht konfiguriert")
    if modus not in ("virgin", "gebraucht"):
        raise ValueError(f"Unbekannter Modus '{modus}' (erwartet: 'virgin' oder 'gebraucht')")

    car_pin = parse_pin(fahrzeug_pin)
    need_login = (cfg.braucht_login_bei_gebraucht if modus == "gebraucht" else cfg.braucht_login_bei_virgin)
    donor_pin = parse_pin(spender_pin) if need_login else None
    use_wsc = cfg.wsc_standard if wsc is None else int(wsc)

    schritte = [
        (f"KWP1281-Verbindung zu 0x{cfg.adresse:02X} ({profile.key})", 1),
        (f"Ausgangszustand lesen (MWB {cfg.mwb_ident:03d})", 1),
        ("Login mit Spender-PIN (0x2B)" if need_login else "Virgin-Modus (kein Login noetig)", 1),
        (f"Kanal {cfg.kanal_wfs:02d} lesen (0x21)", 1),
        (f"Kanal {cfg.kanal_wfs:02d} testen & speichern mit Fahrzeug-PIN (0x22/0x2A)", 2),
        (f"Ergebnis pruefen (MWB {cfg.mwb_ident:03d})", 1),
    ]
    plan = fortschritt.Plan(schritte, out=_plan_out(status))
    plan.show()

    sim_kwp = None
    if trocken:
        sim_kwp = SimKwp1281Wfs(
            cfg,
            modus=modus,
            spender_pin=donor_pin if donor_pin is not None else 2994,
            target_pin=car_pin,
            target_fgn=(basis or {}).get("fgn") or "WAUZZZ8Z03N012345",
            target_immo=(basis or {}).get("immo_id") or "AUZ7Z0B1234567",
            ecu_ident=f"{profile.title} (Simulation)",
        )

    ergebnis = {"ok": False, "modus": modus, "trocken": trocken, "fahrzeug_pin": format_pin(car_pin)}
    try:
        plan.start(0)
        with _open_session(cfg, port, bauds=bauds, verbose=verbose, status=status,
                           trocken=trocken, sim_kwp=sim_kwp) as s:
            status(f"  OK     KWP1281 verbunden (Adresse 0x{cfg.adresse:02X}, {s.baud} Baud"
                   + (", TROCKENLAUF" if trocken else "") + ")")
            for z in s.ident:
                status(f"  Ident: {z}")
            ergebnis["ident"] = list(s.ident)

            plan.start(1)
            vorher = _read_ecu_wfs_state(s.kwp, cfg, status=status)
            ergebnis["vorher"] = vorher

            plan.start(2)
            if need_login:
                status(f"  Sende KWP1281-Login (0x2B) mit Spender-PIN {format_pin(donor_pin)} (WSC {use_wsc:05d}) ...")
                if not s.kwp.login(donor_pin, wsc=use_wsc):
                    raise RuntimeError(
                        f"Login mit Spender-PIN {format_pin(donor_pin)} abgelehnt (NACK)! "
                        "Abbruch zum Schutz vor Sperrzeit - Spender-PIN pruefen (oder Virgin-Modus waehlen)."
                    )
                status(f"  OK     Spender-PIN {format_pin(donor_pin)} akzeptiert (ACK)")
            else:
                status("  Virgin-Modus: ueberspringe Spender-Login, gehe direkt zu Kanal 50.")

            plan.start(3)
            cur_val = s.kwp.read_adaptation(cfg.kanal_wfs)
            status(f"  Kanal {cfg.kanal_wfs:02d} aktueller Wert: {cur_val} (0x{cur_val:04X})")
            if cfg.kanal_lesewert_erwartet and cur_val != cfg.kanal_lesewert_erwartet:
                status(f"  WARN   Erwarteter Standardwert auf Kanal {cfg.kanal_wfs:02d} ist "
                       f"{cfg.kanal_lesewert_erwartet}, Steuergeraet meldete {cur_val}")
            ergebnis["kanal_vorher"] = cur_val

            plan.start(4)
            status(f"  Teste Kanal {cfg.kanal_wfs:02d} mit Fahrzeug-PIN {format_pin(car_pin)} (0x22) ...")
            tested = s.kwp.test_adaptation(cfg.kanal_wfs, car_pin)
            status(f"  OK     Test bestaetigt (Rueckwert {tested:05d}) -> speichere Kanal {cfg.kanal_wfs:02d} (0x2A) ...")
            saved = s.kwp.save_adaptation(cfg.kanal_wfs, car_pin, wsc=use_wsc)
            status(f"  OK     Kanal {cfg.kanal_wfs:02d} gespeichert (Rueckwert {saved:05d}, WSC {use_wsc:05d})")
            ergebnis["kanal_gespeichert"] = saved

            if not trocken:
                time.sleep(0.5)

            plan.start(5)
            nachher = _read_ecu_wfs_state(s.kwp, cfg, status=status)
            ergebnis["nachher"] = nachher

            # Abgleich mit hochgeladener Tacho-/Alt-STG-Basis (falls vorhanden)
            if basis:
                if basis.get("fgn") and nachher.get("fgn"):
                    if basis["fgn"] == nachher["fgn"]:
                        status(f"  OK     FIN stimmt mit Fahrzeug-Basis ueberein: {nachher['fgn']}")
                    else:
                        status(f"  WARN   FIN weicht noch ab (ECU: {nachher['fgn']}, Basis: {basis['fgn']}) - "
                               "wird oft erst nach Zuendung AUS/EIN aktualisiert")
                if basis.get("immo_id") and nachher.get("immo_id"):
                    if basis["immo_id"] == nachher["immo_id"]:
                        status(f"  OK     WFS-Kennung stimmt mit Fahrzeug-Basis ueberein: {nachher['immo_id']}")
                    else:
                        status(f"  WARN   WFS-Kennung weicht noch ab (ECU: {nachher['immo_id']}, Basis: {basis['immo_id']})")

        ergebnis["ok"] = True
        plan.finish(True, "WFS3-Anlernen abgeschlossen")
        status(f"  WICHTIG: Zuendung jetzt fuer mindestens {cfg.zuendung_pause_s} s AUSSCHALTEN, "
               "dann wieder einschalten und Motorstart / Fehlerspeicher pruefen.")
        return ergebnis
    except Exception as e:
        plan.finish(False, str(e))
        raise


# --------------------------------------------------------------------------- Eigenstaendige CLI (python3 -m a2ecu.ecu.anlernen)

def _build_cli():
    from a2ecu import profiles
    ap = argparse.ArgumentParser(
        prog="a2ecu.ecu.anlernen",
        description="WFS3-Motorsteuergeraet ueber KWP1281 Kanal 50 anlernen (4MV, MED7.5.11, ME7)",
    )
    ap.add_argument("--profil", required=True, choices=list(profiles.PROFILES), help="ECU-Profil (4mv, med7, me7)")
    ap.add_argument("--port", help="Serieller Port (z.B. /dev/ttyUSB0 oder COM3)")
    ap.add_argument("--modus", choices=["virgin", "gebraucht"], default="virgin",
                    help="virgin (Auslieferungszustand, Standard) oder gebraucht (mit Spender-PIN)")
    ap.add_argument("--fahrzeug-pin", help="5-stellige Fahrzeug-PIN (Tacho/Schluesselanhaenger)")
    ap.add_argument("--spender-pin", help="5-stellige Spender-PIN (nur bei --modus gebraucht)")
    ap.add_argument("--basis-eeprom", help="Optional: Tacho-EEPROM (2 KB) oder Alt-STG-EEPROM (512 B / 1 KB)")
    ap.add_argument("--wsc", type=int, default=None, help="Werkstattcode (Standard aus ECU-Profil)")
    ap.add_argument("--nur-status", action="store_true", help="Nur Ident & MWB 081/091 lesen, nichts schreiben")
    ap.add_argument("--trocken", action="store_true", help="Offline-Trockenlauf im Simulator ohne Hardware")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap


def main(argv=None) -> int:
    from a2ecu import profiles
    a = _build_cli().parse_args(argv)
    prof = profiles.get(a.profil)
    basis = None
    if a.basis_eeprom:
        basis = basis_eeprom_lesen(a.basis_eeprom)
        print(f"  Basis: {basis['quelle']} | FIN={basis['fgn'] or '-'} | WFS={basis['immo_id'] or '-'} | "
              f"PIN={basis['pin_text'] or '-'}")
        if basis.get("hinweis"):
            print(f"  Hinweis: {basis['hinweis']}")
    if a.nur_status:
        wfs3_status_lesen(prof, a.port, verbose=a.verbose, trocken=a.trocken, modus=a.modus)
        return 0
    car_pin = a.fahrzeug_pin or (basis["pin_text"] if basis and basis.get("pin_text") else None)
    if not car_pin:
        print("  FEHLER Fahrzeug-PIN fehlt (--fahrzeug-pin oder gueltige --basis-eeprom angeben)", file=sys.stderr)
        return 1
    wfs3_anlernen(
        prof, a.port, car_pin, modus=a.modus, spender_pin=a.spender_pin,
        wsc=a.wsc, basis=basis, verbose=a.verbose, trocken=a.trocken,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
