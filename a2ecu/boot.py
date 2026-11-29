"""
Bootmode fuer ME7/MED7 ueber ME7BootTool (C167BootTool, GPL-3.0).

Unterschied zur Lesefunktion in med7toolbox: beim Schreiben bekommt das Tool
KEINE automatischen Eingaben. Jede Rueckfrage (z.B. 'no F400Bx or F800Bx AMD id
... ENTER to continue') endet mit EOF und damit mit Abbruch, bevor geloescht wird.
Nach dem Schreiben wird der ganze Flash zurueckgelesen und byte-genau verglichen.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLBOX = os.path.join(HERE, "med7toolbox.py")


def _cmd(port, tool, baud, args):
    return [sys.executable, TOOLBOX, "--me7boottool", "--port", port, "--tool", tool, str(baud)] + args


def find_tool(path="C167BootTool/ME7BootTool.py"):
    for base in (os.getcwd(), HERE):
        p = os.path.join(base, path)
        if os.path.exists(p):
            return p
    return path if os.path.exists(path) else None


def read_flash(port, tool, baud, size, out_path, auto_answer=True):
    """Wie med7toolbox: leere Eingaben brechen die Chip-Select-Suche ab."""
    r = subprocess.run(_cmd(port, tool, baud, ["-readextflash", hex(size), out_path]),
                       input=b"\n" * 8 if auto_answer else None,
                       stdin=None if auto_answer else subprocess.DEVNULL)
    ok = os.path.exists(out_path) and os.path.getsize(out_path) == size
    return ok, r.returncode


def write_flash(port, tool, baud, image_path, log=print):
    """Schreibt das Image (kompletter Flash inkl. Bootbereich) im Bootmode.
    stdin = /dev/null: keine Rueckfrage des Tools wird bestaetigt. Ausgabe live."""
    proc = subprocess.Popen(_cmd(port, tool, baud, ["-writeextflash", os.path.abspath(image_path), "me7"]),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = []
    for raw in proc.stdout:
        for part in raw.decode(errors="replace").replace("\r", "\n").splitlines():
            if part.strip():
                lines.append(part)
                if re.search(r"finished\s+\d+\s*%", part):     # Fortschritt: Zeile ueberschreiben
                    print("\r  | " + part.strip(), end="", flush=True)
                else:
                    log("  | " + part)
    proc.wait()
    out = "\n".join(lines)
    low = out.lower()
    if "2258" not in out:
        log("  Hinweis: Device-ID 0x2258 (29F800BB) nicht in der Ausgabe gesehen.")
    ok = ("write extflash successfull" in low and "eoferror" not in low
          and "not successfull" not in low and "failed" not in low)
    if "eoferror" in low:
        log("  Abbruch: das Tool hat eine Rueckfrage gestellt (Chip-ID oder Groesse). Nichts bestaetigt.")
    return ok, out


# ---------------------------------------------------------------------------- EEPROM (95040 ueber SSC)
# Wie med7toolbox: -readeeprom/-writeeeprom -SSC 1 <Port> <Pin> mit festem Chip-Select (MED7: Port4 Pin7);
# die Brute-Force-Suche des ME7BootTool wird nie benutzt (sie schaltet beliebige Port-Pins als Ausgang).

def read_eeprom(port, tool, baud, cs, size, out_path):
    cs_port, cs_pin = cs
    r = subprocess.run(_cmd(port, tool, baud, ["-readeeprom", "-SSC", "1", cs_port, cs_pin, hex(size), out_path]),
                       input=b"\n" * 8)
    ok = os.path.exists(out_path) and os.path.getsize(out_path) == size
    return ok, r.returncode


def write_eeprom(port, tool, baud, cs, image_path, log=print):
    """Schreibt die EEPROM-Datei; Eingaben wie im med7toolbox (leere Zeilen = Rueckfragen verneinen).
    Erfolg wird zusaetzlich durch Zuruecklesen im Aufrufer belegt."""
    cs_port, cs_pin = cs
    proc = subprocess.Popen(_cmd(port, tool, baud, ["-writeeeprom", "-SSC", "1", cs_port, cs_pin,
                                                     os.path.abspath(image_path)]),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        proc.stdin.write(b"\n" * 8)
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    lines = []
    for raw in proc.stdout:
        for part in raw.decode(errors="replace").replace("\r", "\n").splitlines():
            if part.strip():
                lines.append(part)
                log("  | " + part)
    proc.wait()
    out = "\n".join(lines)
    low = out.lower()
    ok = "not successful" not in low and "not equal" not in low and "failed" not in low and proc.returncode == 0
    return ok, out
