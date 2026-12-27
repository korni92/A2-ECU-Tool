"""Zentrale Steuergeraete-Registry (a2ecu/ecu).

Neue ECU-Familien (z.B. edc15, edc16) einfach als eigenes Unterpaket unter a2ecu/ecu/<name>/
anlegen und hier in _PLUGIN_LIST registrieren - CLI, Werkzeuge und GUI erkennen sie automatisch.
"""
from a2ecu.ecu.base import Capabilities, EcuPlugin, Profile
from a2ecu.ecu.mv4 import PLUGIN as MV4_PLUGIN
from a2ecu.ecu.med7511 import PLUGIN as MED7_PLUGIN
from a2ecu.ecu.edc15p import PLUGIN as EDC15P_PLUGIN
from a2ecu.ecu.edc15 import PLUGIN as EDC15_PLUGIN
from a2ecu.ecu.edc16 import PLUGIN as EDC16_PLUGIN
from a2ecu.ecu.me7 import PLUGIN as ME7_PLUGIN

_PLUGIN_LIST = (MV4_PLUGIN, MED7_PLUGIN, EDC15P_PLUGIN, EDC15_PLUGIN, EDC16_PLUGIN, ME7_PLUGIN)
PLUGINS = {pl.key: pl for pl in _PLUGIN_LIST}
PROFILES = {pl.key: pl.profile for pl in _PLUGIN_LIST}


def get_plugin(key: str) -> EcuPlugin:
    if key not in PLUGINS:
        raise KeyError(f"Unbekanntes Profil {key!r} (bekannt: {', '.join(PLUGINS)})")
    return PLUGINS[key]


def get(key: str) -> Profile:
    return get_plugin(key).profile


def all_plugins() -> tuple:
    return _PLUGIN_LIST


def guess_from_sgo(sgo) -> str:
    if any(b.fmt == 0x01 for b in sgo.blocks):
        return "4mv"
    nm = (sgo.name or "").upper()
    if "036906013" in nm:
        return "med7"
    if "045906019" in nm or "038906019" in nm:
        return "edc15p"
    if "038906012" in nm or "038906018" in nm:
        return "edc15"
    if "03G906016" in nm or "03G906021" in nm or "038906016" in nm:
        return "edc16"
    if any(b.fmt == 0x11 for b in sgo.blocks):
        return "me7"
    return "med7"


def guess_from_size(size: int):
    for p in PROFILES.values():
        if p.image_size == size:
            return p
    return None


__all__ = [
    "Capabilities", "EcuPlugin", "Profile",
    "PLUGINS", "PROFILES",
    "get", "get_plugin", "all_plugins", "guess_from_sgo", "guess_from_size",
]
