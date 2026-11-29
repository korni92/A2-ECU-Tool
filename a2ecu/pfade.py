"""
Wo liegt was - im Quellordner und in der fertigen Einzeldatei (PyInstaller).

APP_DIR:  Ordner fuer Benutzerdaten neben dem Programm (Werkstatt, C167BootTool zum Austauschen)
          - Quellordner bzw. Ordner der .exe / Linux-Datei.
BUNDLE:   wo die mitgelieferten Dateien liegen (Quellordner bzw. das entpackte Bundle).
selbst(): Befehl, um dieses Programm mit Argumenten erneut zu starten (GUI -> a2tool, Bootmode ...).
"""
import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))
QUELLE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLE = getattr(sys, "_MEIPASS", QUELLE)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else QUELLE


def python_exe():
    """Unter Windows mit pythonw.exe gestartet: Unterprozesse mit python.exe (Ausgabe ueber die Pipe)."""
    exe = sys.executable
    if os.name == "nt" and os.path.basename(exe).lower() == "pythonw.exe":
        cand = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(cand):
            return cand
    return exe


def selbst(teil, *args):
    """Befehl fuer einen Unterprozess: teil = 'a2tool' | 'med7toolbox' | 'med7diag'."""
    if FROZEN:
        return [sys.executable, "--" + teil] + list(args)
    return [python_exe(), "-u", os.path.join(QUELLE, teil + ".py")] + list(args)


def werkstatt_standard():
    return os.environ.get("A2ECU_WERKSTATT") or os.path.join(APP_DIR if FROZEN else os.getcwd(), "werkstatt")


MITGELIEFERT = os.path.join(QUELLE, "third_party", "C167BootTool")


def boottool_suchen(name="ME7BootTool.py"):
    """C167BootTool: zuerst ein eigener Ordner C167BootTool/ neben dem Programm/im Arbeitsordner
    (austauschbar), dann das mitgelieferte (Repository: third_party/, Einzeldatei: Bundle)."""
    orte = [os.path.join(b, "C167BootTool") for b in dict.fromkeys((APP_DIR, os.getcwd(), QUELLE))]
    orte += [MITGELIEFERT, os.path.join(BUNDLE, "C167BootTool")]
    for ort in orte:
        p = os.path.join(ort, name)
        if os.path.exists(p):
            return p
    return None
