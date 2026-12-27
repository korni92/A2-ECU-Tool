"""Bosch EDC16 (EDC16U1 = 1 MB / EDC16U31 & U34 = 2 MB, MPC555/562) - Flash-Pruefung (experimentell)."""
import re

EDC16_FLASH_SIZES = (0x100000, 0x200000)  # 1 MB (EDC16U1) oder 2 MB (EDC16U31/U34)

_RE_VAG = re.compile(rb"03[G8]9060(?:16|21)[A-Z0-9 ]{0,4}")
_RE_BOSCH = re.compile(rb"1037[0-9]{6}")
_RE_EDC = re.compile(rb"EDC16[A-Z0-9+\- ]{0,10}")


def inspect_flash(img: bytes) -> dict:
    vag = sorted({m.group(0).decode("ascii", "ignore").strip() for m in _RE_VAG.finditer(img)})
    bosch = sorted({m.group(0).decode("ascii", "ignore").strip() for m in _RE_BOSCH.finditer(img)})
    edc = sorted({m.group(0).decode("ascii", "ignore").strip() for m in _RE_EDC.finditer(img)})
    typ = "EDC16U1 (1 MB)" if len(img) == 0x100000 else "EDC16U31/U34 (2 MB)" if len(img) == 0x200000 else "unbekannt"
    return {"typ": typ, "vag": vag[:4], "bosch": bosch[:4], "edc": edc[:4]}


def check(img: bytes) -> dict:
    if len(img) not in EDC16_FLASH_SIZES:
        return {
            "verfahren": "edc16",
            "ok": False,
            "text": f"EDC16-Flash muss 1 MB (1048576 B) oder 2 MB (2097152 B) gross sein (gefunden: {len(img)} Byte)",
            "fehler": [f"Falsche Dateigroesse: {len(img)} Byte"],
            "bloecke": [],
        }
    info = inspect_flash(img)
    parts = [info["typ"]]
    if info["vag"]:
        parts.append("VAG " + "/".join(info["vag"]))
    if info["bosch"]:
        parts.append("Bosch " + "/".join(info["bosch"]))
    if info["edc"]:
        parts.append("/".join(info["edc"]))
    return {
        "verfahren": "edc16 (experimentell)",
        "ok": None,
        "text": (f"[EXPERIMENTELL] Struktur OK ({', '.join(parts)}) - "
                 "Bosch-EDC16-Pruefsummen-Algo erst nach Test an echtem Dump aktiv"),
        "fehler": [],
        "bloecke": [],
    }


def fix(img: bytes, boot: bool = False):
    raise ValueError(
        "EDC16 Pruefsummen-Korrektur ist noch gesperrt [EXPERIMENTELL]: "
        "wird erst nach Verifikation an einem echten EDC16-Testdump freigeschaltet."
    )
