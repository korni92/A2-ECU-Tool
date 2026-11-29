#!/usr/bin/env python3
"""
Einstieg fuer die fertige Einzeldatei (Windows .exe / Linux): eine Datei fuer alles.

  A2-ECU-Tool                 grafische Oberflaeche
  A2-ECU-Tool <befehl> ...    Kommandozeile wie a2tool.py (z.B. A2-ECU-Tool diag ident NAME --port COM3)
  intern: --a2tool, --med7toolbox, --med7diag  (Unterprozesse der GUI bzw. des Bootmode)
"""
import os
import sys


def _konsole_ausblenden():
    """Windows, Doppelklick auf die .exe (Konsolenprogramm): die eigene, leere Konsole ausblenden.
    Gestartet aus cmd/PowerShell teilen sich mehrere Prozesse die Konsole - dann bleibt sie."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        liste = (ctypes.c_uint * 4)()
        if k.GetConsoleProcessList(liste, 4) <= 1:
            hwnd = k.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)       # SW_HIDE
    except Exception:
        pass


def main():
    argv = sys.argv[1:]
    if argv and argv[0] == "--med7toolbox":
        import med7toolbox
        return med7toolbox.main(argv[1:])
    if argv and argv[0] == "--med7diag":
        import med7diag
        sys.argv = ["med7diag"] + argv[1:]
        return med7diag.main(argv[1:])
    if argv and argv[0] not in ("--gui",):
        import a2tool
        return a2tool.main(argv[1:] if argv[0] == "--a2tool" else argv)
    _konsole_ausblenden()
    import a2gui
    a2gui.main()
    return 0


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main() or 0)
