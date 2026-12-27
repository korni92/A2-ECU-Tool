"""Bosch EDC15 / EDC15P+ Flash-Pruefung (512 KB, AM29F400BT) - experimentell.

Wichtig (Sicherheitsgrundsatz):
  Eine bitgenaue tdi41v2-Pruefsummen-Verifikation & -Korrektur wird erst aktiviert,
  sobald sie gegen ein echtes Audi-A2-EDC15P+- bzw. EDC15V-Flash-Original
  verifiziert wurde. Bis dahin prueft dieses Modul Groesse, Bosch-/VAG-Kennungen
  und typische 0xC3-Blockgrenzen und meldet status ok=None ('experimentell').
"""
import re

EDC15_FLASH_SIZE = 0x80000  # 512 KB (AM29F400BT)

# Typische VAG-EDC15P+-Blockgrenzen (Ende jedes Bereichs in 512-KB-Image)
EDC15_BLOCK_ENDS = (0x10000, 0x14000, 0x58000, 0x58B80, 0x64000, 0x70000, 0x70B80, 0x7C000)

_RE_VAG = re.compile(rb"0(?:45|38|3G)9060(?:19|12)[A-Z0-9 ]{0,4}")
_RE_BOSCH = re.compile(rb"1037[0-9]{6}")
_RE_EDC = re.compile(rb"EDC15[A-Z0-9+\- ]{0,10}")


def inspect_flash(img: bytes) -> dict:
    """Liest Kennungen und Blockbelegung aus einem 512-KB-EDC15-Flash (nur lesend)."""
    vag = sorted({m.group(0).decode("ascii", "ignore").strip() for m in _RE_VAG.finditer(img)})
    bosch = sorted({m.group(0).decode("ascii", "ignore").strip() for m in _RE_BOSCH.finditer(img)})
    edc = sorted({m.group(0).decode("ascii", "ignore").strip() for m in _RE_EDC.finditer(img)})
    belegt = sum(1 for e in EDC15_BLOCK_ENDS if e <= len(img) and img[e - 4:e] != b"\xC3\xC3\xC3\xC3")
    return {"vag": vag[:4], "bosch": bosch[:4], "edc": edc[:4], "aktive_bloecke": belegt}


def check(img: bytes) -> dict:
    """Experimentelle Struktur- & Kennungspruefung fuer EDC15/EDC15P+ (512 KB)."""
    if len(img) != EDC15_FLASH_SIZE:
        return {
            "verfahren": "edc15",
            "ok": False,
            "text": f"EDC15-Flash muss {EDC15_FLASH_SIZE} Byte (512 KB) gross sein (gefunden: {len(img)} Byte)",
            "fehler": [f"Falsche Dateigroesse: {len(img)} Byte"],
            "bloecke": [],
        }
    info = inspect_flash(img)
    parts = []
    if info["vag"]:
        parts.append("VAG " + "/".join(info["vag"]))
    if info["bosch"]:
        parts.append("Bosch " + "/".join(info["bosch"]))
    if info["edc"]:
        parts.append("/".join(info["edc"]))
    meta = (", ".join(parts) + "; ") if parts else ""
    return {
        "verfahren": "edc15 (experimentell)",
        "ok": None,
        "text": (f"[EXPERIMENTELL] 512 KB Struktur OK ({meta}{info['aktive_bloecke']}/{len(EDC15_BLOCK_ENDS)} "
                 "Block-Enden aktiv) - tdi41-Pruefsummen-Algo erst nach Test an echtem Dump aktiv"),
        "fehler": [],
        "bloecke": [],
    }


def fix(img: bytes, boot: bool = False):
    raise ValueError(
        "EDC15 / EDC15P+ Pruefsummen-Korrektur ist noch gesperrt [EXPERIMENTELL]: "
        "wird erst nach bitgenauer Verifikation an einem echten EDC15-Testdump freigeschaltet."
    )
