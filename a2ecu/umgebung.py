"""
Pruefung der Arbeitsumgebung: was ist installiert, was fehlt, wofuer wird es gebraucht.
Wird von 'a2tool umgebung' und von der GUI benutzt.
"""
import glob
import importlib.util
import os
import shutil
import sys
from dataclasses import dataclass

from a2ecu import pfade

HERE = pfade.QUELLE


@dataclass
class Punkt:
    name: str
    status: str        # "ok" | "fehlt" | "warn" | "info"
    text: str
    wofuer: str
    abhilfe: str = ""


def _module(name):
    return importlib.util.find_spec(name) is not None


def serial_ports():
    """[(geraet, beschreibung)] - Linux ueber /dev/serial/by-id, sonst (Windows: COMx) ueber pyserial."""
    out = []
    if os.name != "nt":
        for p in sorted(glob.glob("/dev/serial/by-id/*")):
            out.append((os.path.realpath(p), os.path.basename(p)))
        known = {r for r, _ in out}
        for p in sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*")):
            if p not in known:
                out.append((p, os.path.basename(p)))
        if out:
            return out
    try:
        from serial.tools import list_ports
        for c in sorted(list_ports.comports(), key=lambda c: c.device):
            out.append((c.device, c.description or c.device))
    except Exception:
        pass
    return out


def find_boottool(cwd=None):
    if cwd:
        p = os.path.join(cwd, "C167BootTool", "ME7BootTool.py")
        if os.path.exists(p):
            return p
    return pfade.boottool_suchen()


def pruefen(cwd=None):
    pkt = []
    v = sys.version_info
    pkt.append(Punkt("Python", "ok" if v >= (3, 8) else "fehlt", f"{v.major}.{v.minor}.{v.micro}",
                     "alles", "Python 3.8 oder neuer installieren"))
    pkt.append(Punkt("pyserial", "ok" if _module("serial") else "fehlt",
                     "installiert" if _module("serial") else "nicht installiert",
                     "K-Line (OBD) und Bootmode", "pip install pyserial"))
    pkt.append(Punkt("tkinter", "ok" if _module("tkinter") else "warn",
                     "installiert" if _module("tkinter") else "nicht installiert",
                     "nur fuer die grafische Oberflaeche",
                     "Python von python.org installieren (Tcl/Tk anhaken)" if os.name == "nt"
                     else "sudo apt install python3-tk"))
    for fn, zweck in (("med7diag.py", "K-Line-Transport, MED7 OBD-Lesen"), ("med7toolbox.py", "Bootmode-Aufruf, Diagnose")):
        ok = pfade.FROZEN or os.path.exists(os.path.join(HERE, fn))
        pkt.append(Punkt(fn, "ok" if ok else "fehlt", ("eingebaut" if pfade.FROZEN else "vorhanden") if ok
                         else "fehlt im Programmordner", zweck,
                         "aus dem Repository wiederherstellen"))
    bt = find_boottool(cwd)
    pkt.append(Punkt("ME7BootTool", "ok" if bt else "warn", bt or "nicht gefunden",
                     "MED7 Bootmode lesen/schreiben",
                     "third_party/C167BootTool aus dem Repository wiederherstellen"))
    if bt:
        # ME7BootTool nimmt in der Einzeldatei die Treiber aus dem Bundle-Stamm (sys._MEIPASS)
        drv = os.path.join(pfade.BUNDLE if pfade.FROZEN else os.path.dirname(bt), "Drivers", "FX00Bx_Driver.bin")
        pkt.append(Punkt("Flash-Treiber", "ok" if os.path.exists(drv) else "fehlt",
                         "FX00Bx_Driver.bin vorhanden" if os.path.exists(drv) else "Drivers/FX00Bx_Driver.bin fehlt",
                         "MED7 Bootmode schreiben", "third_party/C167BootTool vollstaendig wiederherstellen"))
    cs = pfade.FROZEN or os.path.exists(os.path.join(HERE, "me7checksum.py"))
    pkt.append(Punkt("me7checksum.py", "ok" if cs else "fehlt", ("eingebaut" if pfade.FROZEN else "vorhanden") if cs
                     else "fehlt im Programmordner",
                     "MED7/ME7-Pruefsummen pruefen (immer) und auf Wunsch korrigieren",
                     "aus dem Repository wiederherstellen"))
    m7 = shutil.which("ME7Sum") or shutil.which("me7sum")
    pkt.append(Punkt("ME7Sum (optional)", "ok" if m7 else "info", m7 or "nicht installiert - nicht noetig",
                     "nur zweite Meinung zu me7checksum.py", "optional: ME7Sum bauen und in den PATH legen"))
    ports = serial_ports()
    pkt.append(Punkt("Serieller Port", "ok" if ports else "warn",
                     ", ".join(f"{d} ({n})" for d, n in ports) or "kein USB-Seriell-Adapter gefunden",
                     "K-Line / KKL-Kabel", "KKL-Kabel einstecken"))
    if os.name == "nt":
        from a2ecu.kline import ftdi_latenz_windows
        for dev, _ in ports:
            val = ftdi_latenz_windows(dev)
            if val is not None:
                pkt.append(Punkt(f"FTDI-Latenz {dev}", "ok" if val <= 2 else "warn", f"{val} ms",
                                 "Timing beim Slow Init",
                                 f"Geraete-Manager -> {dev} -> Anschlusseinstellungen -> Erweitert -> "
                                 "Wartezeit (Latency Timer) = 1 ms"))
        if sys.version_info < (3, 11):
            pkt.append(Punkt("Python-Timer", "warn", f"Python {v.major}.{v.minor}",
                             "K-Line-Timing unter Windows", "Python 3.11 oder neuer (genaue Wartezeiten)"))
        return pkt
    try:
        import grp
        groups = {grp.getgrgid(g).gr_name for g in os.getgroups()}
        in_dialout = "dialout" in groups or os.geteuid() == 0
    except Exception:
        in_dialout = True
    pkt.append(Punkt("Gruppe dialout", "ok" if in_dialout else "warn",
                     "Mitglied" if in_dialout else "nicht Mitglied",
                     "Zugriff auf /dev/ttyUSB*", "sudo usermod -aG dialout $USER, danach neu anmelden"))
    for dev, _ in ports:
        lt = f"/sys/bus/usb-serial/devices/{os.path.basename(dev)}/latency_timer"
        if os.path.exists(lt):
            try:
                val = int(open(lt).read().strip())
            except (OSError, ValueError):
                continue
            writable = os.access(lt, os.W_OK)
            st = "ok" if val <= 1 or writable else "warn"
            pkt.append(Punkt(f"FTDI-Latenz {os.path.basename(dev)}", st, f"{val} ms" + ("" if writable else ", nicht beschreibbar"),
                             "Timing beim Slow Init", f"sudo sh -c 'echo 1 > {lt}'"))
    return pkt


def zusammenfassung(pkt):
    fehlt = [p for p in pkt if p.status == "fehlt"]
    warn = [p for p in pkt if p.status == "warn"]
    return len(fehlt), len(warn)
