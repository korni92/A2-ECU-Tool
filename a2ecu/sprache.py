"""
Sprache der Oberflaeche und der Ausgabe: Deutsch (Quelltext) oder Englisch.

Die Texte im Programm bleiben deutsch. Uebersetzt wird beim Anzeigen ueber ein Woerterbuch
(a2ecu/sprache_en.py): ganze Texte oder Vorlagen mit {} fuer eingesetzte Werte
("Verbindung: {}" -> "Connection: {}"). Fehlt ein Eintrag, erscheint der deutsche Text -
nichts geht verloren. Neue Texte kommen nur ins Woerterbuch, nicht in den Code.

Einstellung: Umgebungsvariable A2ECU_SPRACHE (de/en), sonst ~/.a2ecu.json {"sprache": ...}.
"""
import io
import json
import os
import re

SPRACHEN = {"de": "Deutsch", "en": "English"}
_DATEI = os.path.join(os.path.expanduser("~"), ".a2ecu.json")
_aktuell = None
_exakt = None
_vorlagen = None


def _einstellungen():
    try:
        with open(_DATEI, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def aktuell():
    global _aktuell
    if _aktuell is None:
        s = os.environ.get("A2ECU_SPRACHE") or _einstellungen().get("sprache") or "de"
        _aktuell = s if s in SPRACHEN else "de"
    return _aktuell


def setzen(s, speichern=True):
    """Sprache umschalten (und fuer den naechsten Start merken)."""
    global _aktuell
    if s not in SPRACHEN:
        raise ValueError(s)
    _aktuell = s
    os.environ["A2ECU_SPRACHE"] = s
    if speichern:
        e = _einstellungen()
        e["sprache"] = s
        try:
            with open(_DATEI, "w", encoding="utf-8") as f:
                json.dump(e, f, indent=1)
        except OSError:
            pass


def _laden():
    global _exakt, _vorlagen
    if _exakt is not None:
        return
    from a2ecu.sprache_en import EINTRAEGE
    eintraege = list(EINTRAEGE)
    for de, en in IDENT_EN.items():         # med7diag: f"  {label:28s} {wert}"
        eintraege.append((de.ljust(28) + " {}", en.ljust(28) + " {}"))
    _exakt, _vorlagen = {}, []
    for de, en in eintraege:
        if "{}" in de:
            teile = [re.escape(t) for t in de.split("{}")]
            rx = re.compile("^" + "(.*?)".join(teile) + "$", re.S)
            _vorlagen.append((rx, en, de.count("{}")))
        else:
            _exakt[de] = en
    # laengere Vorlagen zuerst: spezifischere gewinnen gegen allgemeine wie "{}: {}"
    _vorlagen.sort(key=lambda v: -len(v[0].pattern))


IDENT_EN = {
    "Kalibrierungs-Ident (VAG)": "Calibration ident (VAG)", "VAG-Teilenummer": "VAG part number",
    "VAG-Hardwarenummer": "VAG hardware number", "VAG-Softwarenummer": "VAG software number",
    "VAG-Softwareversion": "VAG software version", "Bosch-Hardwarenummer": "Bosch hardware number",
    "Bosch-Softwarenummer": "Bosch software number", "Systemlieferant": "System supplier",
    "Seriennummer": "Serial number", "Fahrgestellnummer": "VIN", "System / Motor": "System / engine",
    "Flash-Status (roh)": "Flash status (raw)",
}


def _wert(g, tiefe):
    """Eingesetzter Wert: selbst uebersetzbar? (auch Listen 'a, b, c')"""
    if g in _exakt:
        return _exakt[g]
    if tiefe < 4:
        r = _einzeln(g, tiefe + 1)
        if r is not None:
            return r
    if "; " in g and tiefe < 4:
        return "; ".join(_wert(t, tiefe + 1) for t in g.split("; "))
    if ", " in g:
        teile = g.split(", ")
        if any(t in _exakt for t in teile):
            return ", ".join(_exakt.get(t, t) for t in teile)
    return g


def _einzeln(s, tiefe=0):
    if s in _exakt:
        return _exakt[s]
    kern = s.strip()
    if kern and kern != s and kern in _exakt:
        i = s.index(kern)
        return s[:i] + _exakt[kern] + s[i + len(kern):]
    for rx, en, n in _vorlagen:
        m = rx.match(s)
        if m:
            out = en
            for g in m.groups():
                out = out.replace("{}", _wert(g, tiefe).replace("{}", "{ }"), 1)
            return out.replace("{ }", "{}")
    return None


def T(s):
    """Text in der aktuellen Sprache. Unbekanntes bleibt deutsch."""
    if aktuell() == "de" or not isinstance(s, str) or not s.strip():
        return s
    _laden()
    r = _einzeln(s)
    if r is not None:
        return r
    if "\n" in s:                                      # mehrzeilig: Zeile fuer Zeile
        return "\n".join(T(z) for z in s.split("\n"))
    for trenner in ("   |   ", "  |  ", "; "):          # zusammengesetzte Statuszeilen
        if trenner in s:
            return trenner.join(T(t) for t in s.split(trenner))
    return s


# Feste Kennungen in der Ausgabe (Fortschritt, Meldungsart). Die GUI versteht beide Sprachen.
_PRAEFIX = [
    (re.compile(r"^(\s*)OK     (.*)$", re.S), "{0}OK     {1}"),
    (re.compile(r"^(\s*)WARN   (.*)$", re.S), "{0}WARN   {1}"),
    (re.compile(r"^(\s*)FEHLER (.*)$", re.S), "{0}ERROR  {1}"),
    (re.compile(r"^(\s*)\[Plan (\d+/\d+)\] (.*)$", re.S), "{0}[Plan {1}] {2}"),
    (re.compile(r"^(\s*)\[Schritt (\d+/\d+)\] (.*)$", re.S), "{0}[Step {1}] {2}"),
    (re.compile(r"^(\s*)\[Fertig\] ?(.*)$", re.S), "{0}[Done] {1}"),
    (re.compile(r"^(\s*)\[Abbruch\] ?(.*)$", re.S), "{0}[Aborted] {1}"),
]


def zeile(line):
    """Eine Ausgabezeile uebersetzen (Einrueckung und Kennung bleiben erhalten)."""
    if aktuell() == "de" or not line.strip():
        return line
    for rx, fmt in _PRAEFIX:
        m = rx.match(line)
        if m:
            g = list(m.groups())
            g[-1] = T(g[-1])
            return fmt.format(*g)
    m = re.match(r"^(\s*)(.*?)(\s*)$", line, re.S)
    return m.group(1) + T(m.group(2)) + m.group(3)


class UebersetzerStrom(io.TextIOBase):
    """Legt sich um sys.stdout: jede Zeile (auch mit \\r fuer Fortschritt) wird uebersetzt.
    Ein angefangener Text ohne Zeilenende (Eingabeaufforderung) wird bei flush() uebersetzt."""

    def __init__(self, ziel):
        self.ziel = ziel
        self.puffer = ""

    def writable(self):
        return True

    def write(self, s):
        self.puffer += s
        while True:
            i = min((k for k in (self.puffer.find("\n"), self.puffer.find("\r")) if k >= 0), default=-1)
            if i < 0:
                break
            self.ziel.write(zeile(self.puffer[:i]) + self.puffer[i])
            self.puffer = self.puffer[i + 1:]
        return len(s)

    def flush(self):
        if self.puffer:
            self.ziel.write(zeile(self.puffer))
            self.puffer = ""
        self.ziel.flush()

    def isatty(self):
        return self.ziel.isatty()

    @property
    def encoding(self):
        return getattr(self.ziel, "encoding", "utf-8")
