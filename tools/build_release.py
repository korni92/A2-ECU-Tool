#!/usr/bin/env python3
"""
Baut die Einzeldatei fuer das aktuelle System (Windows: A2-ECU-Tool.exe, Linux: A2-ECU-Tool-linux).

  python tools/build_release.py            # braucht: pip install pyinstaller pyserial

Das C167BootTool (GPL-3.0, https://github.com/EcuProg7/C167BootTool) liegt in third_party/ und wird mit
seinen Treibern eingebaut, damit auch der Bootmode ohne weitere Dateien geht.
Ausgabe in dist/.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C167_URL = "https://github.com/EcuProg7/C167BootTool.git"
C167_COMMIT = "4cd3399ce3cebbd09949412afe94e4acad6b6c83"


def run(cmd, **kw):
    print("$", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def c167(build):
    """Mitgeliefertes C167BootTool (third_party/), sonst die feste Version von GitHub."""
    mit = os.path.join(HERE, "third_party", "C167BootTool")
    if os.path.exists(os.path.join(mit, "ME7BootTool.py")):
        return mit
    ziel = os.path.join(build, "C167BootTool")
    if not os.path.exists(os.path.join(ziel, "ME7BootTool.py")):
        shutil.rmtree(ziel, ignore_errors=True)
        run(["git", "clone", "-q", C167_URL, ziel])
    run(["git", "-C", ziel, "checkout", "-q", C167_COMMIT])
    return ziel


def main():
    os.chdir(HERE)
    build = os.path.join(HERE, "build")
    os.makedirs(build, exist_ok=True)
    c = c167(build)
    sep = os.pathsep
    name = "A2-ECU-Tool" if os.name == "nt" else "A2-ECU-Tool-linux"
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--name", name,
           "--distpath", os.path.join(HERE, "dist"), "--workpath", os.path.join(build, "pyi"),
           "--specpath", build,
           # ME7BootTool sucht Drivers/ und Minimon/ im Bundle-Stamm (sys._MEIPASS)
           "--add-data", f"{os.path.join(c, 'ME7BootTool.py')}{sep}C167BootTool",
           "--add-data", f"{os.path.join(c, 'LICENSE')}{sep}C167BootTool",
           "--add-data", f"{os.path.join(c, 'Drivers')}{sep}Drivers",
           "--add-data", f"{os.path.join(c, 'Minimon')}{sep}Minimon",
           "--add-data", f"{os.path.join(HERE, 'LICENSE')}{sep}.",
           "--paths", HERE]
    for m in ("a2tool", "a2gui", "med7diag", "med7toolbox", "me7checksum", "serial.tools.list_ports"):
        cmd += ["--hidden-import", m]
    cmd += ["--collect-submodules", "a2ecu", "--collect-submodules", "serial"]
    # Windows: Konsolenprogramm (Kommandozeile und Ausgabe an die GUI ohne Umwege); beim Doppelklick
    # blendet a2ecu_app.py die eigene Konsole aus.
    cmd.append(os.path.join(HERE, "a2ecu_app.py"))
    run(cmd)
    out = os.path.join(HERE, "dist", name + (".exe" if os.name == "nt" else ""))
    print(f"\nFertig: {out} ({os.path.getsize(out) // 1024} KB)")


if __name__ == "__main__":
    main()
