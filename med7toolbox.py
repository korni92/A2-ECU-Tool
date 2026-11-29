#!/usr/bin/env python3
"""
MED7.5.11 Toolbox - Konsolenoberflaeche fuer Diagnose und Backup
von Bosch ME7/MED7-Steuergeraeten (VAG, z.B. Audi A2 1.6 FSI) unter Linux.

Fasst zusammen:
  - K-Line im normalen Betrieb (med7diag.py): Ident, Fehlerspeicher,
    EEPROM ueber KWP2000 (ohne die zurueckgehaltenen Seiten 3/4)
  - Bootmode (C167BootTool / ME7BootTool.py, GPL-3.0): Handshake-Test,
    Flash 1 MB und EEPROM 95040 lesen, Komplett-Backup mit Doppellesung
  - Dumps pruefen und vergleichen

Es gibt bewusst noch keine Schreibfunktion. Kein Abschalten der
Wegfahrsperre, keine Eingriffe in die Abgasueberwachung.

Dateien im selben Ordner:
  med7toolbox.py, med7diag.py
  C167BootTool/  (git clone https://github.com/EcuProg7/C167BootTool.git)

Start:
  python3 med7toolbox.py            Menue mit Pfeiltasten
  python3 med7toolbox.py --plain    einfaches Nummernmenue
  python3 med7toolbox.py --check DATEI [DATEI2]   Dump pruefen / vergleichen

Lizenz: GPL-3.0-or-later
"""

import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

VERSION = "0.1"
CONFIG_FILE = "med7toolbox.json"
FLASH_SIZE = 0x100000          # AM29F800BB
EEPROM_SIZE = 512              # ST95040
BOOTTOOL_REPO = "https://github.com/EcuProg7/C167BootTool.git"

DEFAULTS = {
    "port": "",
    "device": "teststg",
    "backup_dir": "backups",
    "boot_baud": 57600,
    "boottool": "C167BootTool/ME7BootTool.py",
    "eeprom_cs_port": "Port4",
    "eeprom_cs_pin": "Pin7",
    "verbose": False,
}

# Sektoren AM29F800BB (Bottom Boot)
FLASH_SECTORS = [(0x00000, 0x4000), (0x04000, 0x2000), (0x06000, 0x2000),
                 (0x08000, 0x8000)] + [(0x10000 * i, 0x10000) for i in range(1, 16)]


# ---------------------------------------------------------------------------
# Ausgabe-Helfer
# ---------------------------------------------------------------------------

_COLOR = sys.stdout.isatty()


def _c(code, text):
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def ok(t):
    print(_c("32", "  OK    ") + t)


def warn(t):
    print(_c("33", "  WARN  ") + t)


def err(t):
    print(_c("31", "  FEHLER ") + t)


def head(t):
    print("\n" + _c("1;36", t) + "\n" + _c("36", "-" * len(t)))


def ask(prompt, default=""):
    d = f" [{default}]" if default != "" else ""
    ans = input(f"  {prompt}{d}: ").strip()
    return ans if ans else str(default)


def confirm(prompt):
    return input(f"  {prompt} [j/N] ").strip().lower() in ("j", "ja", "y", "yes")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------------------------

def detect_port():
    cands = sorted(glob.glob("/dev/serial/by-id/*FTDI*")) + \
        sorted(glob.glob("/dev/serial/by-id/*")) + \
        sorted(glob.glob("/dev/ttyUSB*"))
    for c in cands:
        if os.path.exists(c):
            return os.path.realpath(c)
    return ""


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE) as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    if not cfg["port"] or not os.path.exists(cfg["port"]):
        cfg["port"] = detect_port()
    return cfg


def save_config(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


def boottool_path(cfg):
    p = cfg["boottool"]
    if not os.path.isabs(p):
        for base in (os.getcwd(), HERE):
            if os.path.exists(os.path.join(base, p)):
                return os.path.join(base, p)
    return p if os.path.exists(p) else None


def device_dir(cfg):
    d = os.path.join(cfg["backup_dir"], cfg["device"])
    os.makedirs(d, exist_ok=True)
    return d


def new_name(cfg, kind, ts=None):
    ts = ts or time.strftime("%Y%m%d_%H%M%S")
    return os.path.join(device_dir(cfg), f"{cfg['device']}_{ts}_{kind}.bin")


def require_port(cfg):
    if not cfg["port"] or not os.path.exists(cfg["port"]):
        err("Kein serieller Port gefunden. KKL-Kabel einstecken oder unter "
            "Einstellungen eintragen.")
        return False
    return True


# ---------------------------------------------------------------------------
# Analyse von Dumps
# ---------------------------------------------------------------------------

FLASH_PATTERNS = [
    ("VAG-Teilenummer", rb"0[0-9]{2}906[0-9]{3}[A-Z]{0,3}"),
    ("Bosch-SW-Nummer", rb"1037[0-9]{6}"),
    ("Bosch-HW-Nummer", rb"0261S[0-9]{5}|0261[0-9]{6}"),
    ("System", rb"MED?7(?:\.[0-9]{1,2}){1,3}"),
]


def analyze_flash(data):
    """Gibt (zeilen, probleme) zurueck."""
    lines, problems = [], []
    lines.append(f"Groesse:         {len(data)} Byte")
    if len(data) != FLASH_SIZE:
        problems.append(f"Groesse {len(data)} statt {FLASH_SIZE} Byte (AM29F800BB = 1 MB)")
    if data.count(0xFF) == len(data) or data.count(0) == len(data):
        problems.append("Datei ist leer (nur FF oder 00)")
        return lines, problems
    if len(data) == FLASH_SIZE and data[:FLASH_SIZE // 2] == data[FLASH_SIZE // 2:]:
        problems.append("Beide Haelften identisch: gespiegelt, Groesse/Adressierung falsch")
    found_part = False
    for label, pat in FLASH_PATTERNS:
        hits = [(m.start(), m.group().decode()) for m in re.finditer(pat, data)][:3]
        if hits:
            txt = ", ".join(f"{v} @0x{o:05X}" for o, v in hits)
            lines.append(f"{label + ':':17s}{txt}")
            if label == "VAG-Teilenummer":
                found_part = True
    if not found_part:
        problems.append("Keine VAG-Teilenummer gefunden")
    if data[:1] != b"\xfa":
        problems.append("Kein C166-Sprungbefehl (JMPS 0xFA) am Anfang")
    return lines, problems


def analyze_eeprom(data):
    import med7diag as diag
    lines, problems = [], []
    lines.append(f"Groesse:         {len(data)} Byte")
    if len(data) != EEPROM_SIZE:
        problems.append(f"Groesse {len(data)} statt {EEPROM_SIZE} Byte (95040)")
        return lines, problems
    if data.count(0xFF) == len(data) or data.count(0) == len(data):
        problems.append("Datei ist leer (nur FF oder 00)")
        return lines, problems
    if data[:256] == data[256:]:
        problems.append("Beide Haelften identisch: 9. Adressbit beim Lesen nicht beachtet")
    if data[15] != 0x5A:
        problems.append(f"Seite 0 ohne Signatur 0x5A (gefunden 0x{data[15]:02X})")
    missing34 = data[0x30:0x50] == b"\xff" * 32
    ok_p, bad_p = diag.check_eeprom(data, missing=(3, 4) if missing34 else ())
    lines.append(f"Pruefsummen:      {len(ok_p)} Seiten ok, {len(bad_p)} falsch"
                 + (f" (Seiten {', '.join(map(str, bad_p))})" if bad_p else ""))
    if bad_p:
        problems.append(f"Seiten-Pruefsummen falsch: {', '.join(map(str, bad_p))}")
    if missing34:
        problems.append("Seiten 3/4 sind FF: KWP-Dump ohne Wegfahrsperren-Seiten, "
                        "fuer einen Klon nicht ausreichend")
    part = data[0x1C2:0x1CD]
    if all(0x20 <= b < 0x7F for b in part):
        lines.append(f"Teilenummer:      {part.decode().strip()} (0x1C2)")
    return lines, problems


def analyze_bytes(data):
    if len(data) == EEPROM_SIZE:
        return "EEPROM", *analyze_eeprom(data)
    return "Flash", *analyze_flash(data)


# EEPROM-Seiten, die die MED7.5.11 im Betrieb selbst aendert
# (beobachtet am Teststeuergeraet: 17 = 4-Byte-Wert, 21-25 = Zaehler/Fehlerdaten)
LIVE_PAGES = {17, 21, 22, 23, 24, 25}


def diff_ranges(a, b):
    ranges, start = [], None
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            if start is None:
                start = i
        elif start is not None:
            ranges.append((start, i - 1))
            start = None
    if start is not None:
        ranges.append((start, min(len(a), len(b)) - 1))
    return ranges


def compare_bytes(a, b):
    """Gibt (gleich, zeilen) zurueck."""
    lines = []
    if len(a) != len(b):
        lines.append(f"Unterschiedliche Groesse: {len(a)} / {len(b)} Byte")
    ranges = diff_ranges(a, b)
    if not ranges and len(a) == len(b):
        return True, ["Bytegleich."]
    total = sum(e - s + 1 for s, e in ranges)
    lines.append(f"{total} Byte unterschiedlich in {len(ranges)} Bereich(en)")
    if len(a) == EEPROM_SIZE:
        pages = sorted({p for s, e in ranges for p in range(s // 16, e // 16 + 1)})
        lines.append(f"Betroffene EEPROM-Seiten: {', '.join(map(str, pages))}")
        live = sorted(set(pages) & LIVE_PAGES)
        other = sorted(set(pages) - LIVE_PAGES - {3, 4})
        if {3, 4} & set(pages):
            lines.append("Seiten 3/4: gibt das Steuergeraet ueber K-Line nicht heraus "
                         "(KWP-Dump gegen Bootmode-Dump)")
        if live:
            lines.append(f"Seiten {', '.join(map(str, live))}: schreibt das Steuergeraet im "
                         "Betrieb selbst (beobachtet am Teststeuergeraet)")
        if other:
            lines.append(f"Seiten {', '.join(map(str, other))}: unerwartete Abweichung, genauer ansehen")
    else:
        secs = []
        for n, (base, size) in enumerate(FLASH_SECTORS):
            if any(s < base + size and e >= base for s, e in ranges):
                secs.append(f"SA{n} (0x{base:05X})")
        if secs:
            lines.append(f"Betroffene Flash-Sektoren: {', '.join(secs)}")
    for s, e in ranges[:12]:
        lines.append(f"  0x{s:05X}-0x{e:05X} ({e - s + 1} Byte)")
    if len(ranges) > 12:
        lines.append(f"  ... und {len(ranges) - 12} weitere")
    return False, lines


def print_analysis(path):
    with open(path, "rb") as f:
        data = f.read()
    kind, lines, problems = analyze_bytes(data)
    head(f"{kind}-Dump: {os.path.basename(path)}")
    for line in lines:
        print("  " + line)
    print(f"  SHA-256:         {sha256(data)}")
    for p in problems:
        warn(p)
    if not problems:
        ok("Plausibel")
    return problems


def print_compare(p1, p2):
    with open(p1, "rb") as f:
        a = f.read()
    with open(p2, "rb") as f:
        b = f.read()
    head("Vergleich")
    print(f"  A: {p1}\n  B: {p2}")
    same, lines = compare_bytes(a, b)
    for line in lines:
        print("  " + line)
    (ok if same else warn)("identisch" if same else "nicht identisch")
    return same


# ---------------------------------------------------------------------------
# K-Line (normaler Betrieb, med7diag.py)
# ---------------------------------------------------------------------------

def with_kwp(cfg, fn):
    import med7diag as diag
    if not require_port(cfg):
        return
    trace = diag.Trace(cfg["verbose"])
    try:
        link = diag.KLine(cfg["port"], trace=trace)
    except Exception as e:
        err(f"Port {cfg['port']} nicht nutzbar: {e}")
        return
    if link.hint:
        warn(link.hint)
    kwp = None
    try:
        kwp, texts, how = diag.connect(link, [0x11, 0x01], trace,
                                       status=lambda s: print("  " + s))
        ok(f"Verbindung: {how}")
        for t in texts:
            print(f"  KWP1281: {t.strip()}")
        if kwp is None:
            err("KWP2000 nicht verfuegbar (laeuft der Motor?)")
            return
        fn(kwp)
    except (diag.LinkError, diag.NegativeResponse) as e:
        err(str(e))
        print("  Tipp: unter Einstellungen 'Ausfuehrliche Ausgabe' einschalten.")
    finally:
        if kwp is not None:
            kwp.stop()
        link.close()


def act_info(cfg):
    import med7diag as diag
    head("Identifikation (K-Line)")
    with_kwp(cfg, diag.cmd_info)


def act_dtc(cfg):
    import med7diag as diag
    head("Fehlerspeicher (K-Line)")
    with_kwp(cfg, diag.cmd_dtc)


def act_clear(cfg):
    import med7diag as diag
    head("Fehlerspeicher loeschen (K-Line)")
    if not confirm("Fehlerspeicher wirklich loeschen? Vorher lesen und notieren!"):
        return
    with_kwp(cfg, lambda kwp: diag.cmd_clear(kwp, True))


def act_kwp_eeprom(cfg):
    import med7diag as diag
    head("Full EEPROM via OBD (mirror 0x600000 + RAM shadow)")
    print("  Reads the 95040 over the K-line. Pages 3/4 (immobiliser) are withheld\n"
          "  by the mirror and reconstructed from the RAM shadow at 0x380000.\n"
          "  No login, no programming flag. Takes ~60 s.")
    path = new_name(cfg, "eeprom_kwp")
    with_kwp(cfg, lambda kwp: diag.cmd_eeprom(kwp, path, shadow=True))


def act_obd_flash(cfg):
    import med7diag as diag
    head("Read flash via OBD  [EXPERIMENTAL]")
    print("  Uses the programming session (login + RequestUpload). This needs the\n"
          "  immobiliser authenticated, so it only works IN THE CAR (ignition on,\n"
          "  cluster connected), not on the bench. It SETS the programming flag\n"
          "  (P0602); clear it afterwards in bootmode. Reading itself changes nothing.\n"
          "  Not yet verified end-to-end on real hardware.")
    size = ask("Size to read (hex, e.g. 0x10000 for a 64 KB test, 0x100000 = full)",
               "0x10000")
    try:
        size = int(size, 0)
    except ValueError:
        err("Invalid size")
        return
    path = new_name(cfg, "flash_obd")
    with_kwp(cfg, lambda kwp: diag.cmd_readflash(kwp, size, path))


def act_readmem(cfg):
    import med7diag as diag
    head("Read arbitrary memory via 0x23  [EXPERIMENTAL / diagnostic]")
    print("  ReadMemoryByAddress in the development session. No login, no flag.\n"
          "  Serves the EEPROM mirror (0x600000) and RAM (0x380000); flash (0x800000)\n"
          "  is refused by this ECU. Useful for probing what the ECU exposes.")
    addr = ask("Address (hex)", "0x380000")
    size = ask("Size (hex)", "0x100")
    try:
        addr, size = int(addr, 0), int(size, 0)
    except ValueError:
        err("Invalid address/size")
        return
    path = new_name(cfg, f"mem_{addr:06X}") if confirm("Save to file?") else None
    with_kwp(cfg, lambda kwp: diag.cmd_readmem(kwp, addr, size, path))


# ---------------------------------------------------------------------------
# Bootmode (C167-Bootstrap-Loader, ME7BootTool.py)
# ---------------------------------------------------------------------------

BSL_IDS = {0x55: "8xC166", 0xA5: "C167 (alt)", 0xB5: "C165",
           0xC5: "C167-Derivat", 0xD5: "C167-Derivat mit ID-Registern"}

BOOT_HELP = """
  Bootmode starten:
   1. Steuergeraet stromlos machen.
   2. Bootpunkt (P0L.4 = Datenleitung D4, am Flash DQ4) ueber 1 kOhm
      auf Masse legen.
   3. 12 V Dauer + Zuendung einschalten. Die Stromaufnahme sinkt deutlich.
   4. Widerstand entfernen, dann die Bootmode-Funktion starten.

  Wichtig:
   - Der Bootstrap-Loader nimmt sein Startprogramm nur einmal pro Einschalten.
     Nach dem reinen Handshake-Test also neu im Bootmode starten.
   - Nach Flash/EEPROM-Lesen laeuft das Leseprogramm weiter im Steuergeraet;
     weitere Lesevorgaenge gehen ohne Neustart.
   - Die Brute-Force-Suche nach dem EEPROM-Chip-Select des ME7BootTools wird
     von der Toolbox automatisch abgelehnt: sie schaltet beliebige Port-Pins
     (Endstufen!) als Ausgang.
"""


def act_boot_help(cfg):
    head("Anleitung Bootmode")
    print(BOOT_HELP)


def act_handshake(cfg):
    head("Bootmode pruefen (Handshake)")
    if not require_port(cfg):
        return
    print("  Sendet nur das Startbyte 0x00 und liest die Prozessorkennung.\n"
          "  Danach muss das Steuergeraet fuer Lesevorgaenge neu im Bootmode starten.")
    if not confirm("Steuergeraet im Bootmode eingeschaltet?"):
        return
    import serial
    try:
        ser = serial.Serial(cfg["port"], int(cfg["boot_baud"]), timeout=1.0)
    except Exception as e:
        err(f"Port nicht nutzbar: {e}")
        return
    try:
        ser.reset_input_buffer()
        ser.write(b"\x00")
        ser.flush()
        resp = ser.read(2)
    finally:
        ser.close()
    print(f"  Empfangen: {resp.hex(' ') or '(nichts)'}")
    ident = resp[1] if len(resp) == 2 and resp[0] == 0 else (resp[0] if len(resp) == 1 and resp[0] else None)
    if ident in BSL_IDS:
        ok(f"Bootstrap-Loader aktiv, Kennung 0x{ident:02X}: {BSL_IDS[ident]}")
        warn("Vor dem Lesen Steuergeraet aus- und wieder im Bootmode einschalten.")
    elif resp == b"\x00":
        err("Nur Echo: nicht im Bootmode (Bootpunkt, Reset-Zeitpunkt pruefen)")
    elif resp == b"\x00\xaa" or resp == b"\xaa":
        ok("Leseprogramm laeuft bereits (0xAA), Lesen ist ohne Neustart moeglich")
    else:
        err("Keine gueltige Antwort (Verkabelung, Baudrate, Bootmode pruefen)")


def ensure_boottool(cfg):
    tool = boottool_path(cfg)
    if tool:
        return tool
    err(f"ME7BootTool.py nicht gefunden ({cfg['boottool']}).")
    if confirm(f"Jetzt per git klonen ({BOOTTOOL_REPO})?"):
        r = subprocess.run(["git", "clone", BOOTTOOL_REPO, "C167BootTool"])
        if r.returncode == 0:
            cfg["boottool"] = "C167BootTool/ME7BootTool.py"
            save_config(cfg)
            return boottool_path(cfg)
    return None


def run_boottool(cfg, tool_args, outfile, expected):
    """Startet ME7BootTool.py als Unterprozess. Prompts des Tools (z.B. die
    Brute-Force-Suche) bekommen automatisch eine leere Antwort = Abbruch."""
    tool = ensure_boottool(cfg)
    if not tool or not require_port(cfg):
        return False
    cmd = [sys.executable, os.path.abspath(__file__), "--me7boottool",
           "--port", cfg["port"], "--tool", tool,
           str(cfg["boot_baud"])] + tool_args + [outfile]
    print(_c("2", "  $ ME7BootTool " + " ".join([str(cfg["boot_baud"])] + tool_args
                                                  + [os.path.basename(outfile)])))
    try:
        subprocess.run(cmd, input=b"\n" * 8)
    except KeyboardInterrupt:
        err("Abgebrochen")
        return False
    size = os.path.getsize(outfile) if os.path.exists(outfile) else 0
    if size != expected:
        err(f"Lesen fehlgeschlagen: {size} von {expected} Byte")
        if os.path.exists(outfile):
            os.rename(outfile, outfile + ".unvollstaendig")
        return False
    ok(f"{os.path.basename(outfile)} ({size} Byte)")
    return True


def boot_read_flash(cfg, path):
    return run_boottool(cfg, ["-readextflash", hex(FLASH_SIZE)], path, FLASH_SIZE)


def boot_read_eeprom(cfg, path):
    return run_boottool(cfg, ["-readeeprom", "-SSC", "1", cfg["eeprom_cs_port"],
                              cfg["eeprom_cs_pin"], hex(EEPROM_SIZE)], path, EEPROM_SIZE)


def act_boot_flash(cfg):
    head("Flash lesen (Bootmode, 1 MB)")
    if confirm("Steuergeraet im Bootmode, Widerstand entfernt?"):
        p = new_name(cfg, "flash_boot")
        if boot_read_flash(cfg, p):
            print_analysis(p)


def act_boot_eeprom(cfg):
    head("EEPROM lesen (Bootmode, 95040)")
    if confirm("Steuergeraet im Bootmode, Widerstand entfernt?"):
        p = new_name(cfg, "eeprom_boot")
        if boot_read_eeprom(cfg, p):
            print_analysis(p)


def act_full_backup(cfg):
    head(f"Komplett-Backup '{cfg['device']}' (Bootmode)")
    print("  Liest Flash und EEPROM je zweimal, vergleicht, prueft und schreibt\n"
          "  einen Bericht. Dauer bei 57600 Baud: etwa 10 Minuten.")
    if not confirm("Steuergeraet im Bootmode, Widerstand entfernt?"):
        return
    ts = time.strftime("%Y%m%d_%H%M%S")
    files = {}
    for n in (1, 2):
        for kind, reader in (("flash", boot_read_flash), ("eeprom", boot_read_eeprom)):
            p = new_name(cfg, f"{kind}_boot{n}", ts)
            print(f"\n  >> {kind.upper()}, Durchgang {n}/2")
            if not reader(cfg, p):
                err("Backup abgebrochen. Bereits gelesene Dateien bleiben erhalten.")
                return
            files[(kind, n)] = p

    report = [f"MED7 Toolbox {VERSION} - Backup '{cfg['device']}' {ts}", ""]
    all_good = True
    for kind in ("flash", "eeprom"):
        p1, p2 = files[(kind, 1)], files[(kind, 2)]
        same = print_compare(p1, p2)
        problems = print_analysis(p1)
        with open(p1, "rb") as f:
            data = f.read()
        _, lines, _ = analyze_bytes(data)
        report += [f"[{kind.upper()}]", f"  Datei 1: {os.path.basename(p1)}",
                   f"  Datei 2: {os.path.basename(p2)}",
                   f"  SHA-256: {sha256(data)}",
                   f"  Doppellesung identisch: {'ja' if same else 'NEIN'}"]
        report += ["  " + line for line in lines]
        report += [f"  Problem: {p}" for p in problems] + [""]
        all_good &= same and not problems

    report.append("ERGEBNIS: " + ("Backup vollstaendig und konsistent." if all_good
                                  else "Backup NICHT in Ordnung, siehe oben."))
    rpath = os.path.join(device_dir(cfg), f"{cfg['device']}_{ts}_backup.txt")
    with open(rpath, "w") as f:
        f.write("\n".join(report) + "\n")
    head("Ergebnis")
    (ok if all_good else err)(report[-1].split(": ", 1)[1])
    print(f"  Bericht: {rpath}")
    if all_good:
        print("  Tipp: Ordner zusaetzlich an einem zweiten Ort sichern.")


# ---------------------------------------------------------------------------
# Dateien pruefen / vergleichen
# ---------------------------------------------------------------------------

def pick_file(cfg, prompt):
    files = sorted(glob.glob(os.path.join(cfg["backup_dir"], "**", "*.bin"), recursive=True),
                   key=os.path.getmtime, reverse=True)[:20]
    for i, f in enumerate(files, 1):
        print(f"   {i:2d}  {f}  ({os.path.getsize(f)} Byte)")
    ans = ask(f"{prompt} (Nummer oder Pfad)")
    if ans.isdigit() and 1 <= int(ans) <= len(files):
        return files[int(ans) - 1]
    if ans and os.path.exists(os.path.expanduser(ans)):
        return os.path.expanduser(ans)
    err("Datei nicht gefunden")
    return None


def act_check(cfg):
    head("Dump pruefen")
    p = pick_file(cfg, "Datei")
    if p:
        print_analysis(p)


def act_compare(cfg):
    head("Zwei Dumps vergleichen")
    a = pick_file(cfg, "Datei A")
    if not a:
        return
    b = pick_file(cfg, "Datei B")
    if b:
        print_compare(a, b)


# ---------------------------------------------------------------------------
# Einstellungen
# ---------------------------------------------------------------------------

def act_settings(cfg):
    head("Einstellungen")
    det = detect_port()
    print(f"  Erkannter Port: {det or '(keiner)'}")
    cfg["port"] = ask("Serieller Port", cfg["port"] or det)
    dev = ask("Geraetename (Ordner fuer Backups, z.B. teststg, original)", cfg["device"])
    cfg["device"] = re.sub(r"[^A-Za-z0-9_.-]", "_", dev)
    cfg["backup_dir"] = ask("Backup-Ordner", cfg["backup_dir"])
    baud = ask("Bootmode-Baudrate (57600 oder 38400)", cfg["boot_baud"])
    cfg["boot_baud"] = int(baud) if baud.isdigit() else cfg["boot_baud"]
    cfg["boottool"] = ask("Pfad ME7BootTool.py", cfg["boottool"])
    cfg["eeprom_cs_port"] = ask("EEPROM Chip-Select Port", cfg["eeprom_cs_port"])
    cfg["eeprom_cs_pin"] = ask("EEPROM Chip-Select Pin", cfg["eeprom_cs_pin"])
    v = ask("Ausfuehrliche K-Line-Ausgabe (j/n)", "j" if cfg["verbose"] else "n")
    cfg["verbose"] = v.lower().startswith("j")
    save_config(cfg)
    ok(f"Gespeichert in {CONFIG_FILE}")


# ---------------------------------------------------------------------------
# Menue
# ---------------------------------------------------------------------------

MENU = [
    ("K-Line - Steuergeraet laeuft normal", None, None),
    ("i", "Identifikation lesen", act_info),
    ("f", "Fehlerspeicher lesen", act_dtc),
    ("l", "Fehlerspeicher loeschen", act_clear),
    ("k", "Full EEPROM via OBD (mirror + RAM shadow)", act_kwp_eeprom),
    ("o", "Read flash via OBD  [experimental, in-car only]", act_obd_flash),
    ("m", "Read memory via 0x23  [experimental / advanced]", act_readmem),
    ("Bootmode - bench", None, None),
    ("a", "Anleitung Bootmode", act_boot_help),
    ("h", "Bootmode pruefen (Handshake)", act_handshake),
    ("b", "Komplett-Backup: Flash + EEPROM, je 2x mit Pruefung", act_full_backup),
    ("r", "Nur Flash lesen", act_boot_flash),
    ("e", "Nur EEPROM lesen", act_boot_eeprom),
    ("Dateien", None, None),
    ("p", "Dump pruefen", act_check),
    ("v", "Zwei Dumps vergleichen", act_compare),
    ("Allgemein", None, None),
    ("s", "Einstellungen", act_settings),
    ("q", "Beenden", None),
]
ACTIONS = [m for m in MENU if m[2] is not None or m[0] == "q"]


def status_lines(cfg):
    tool = boottool_path(cfg)
    return [
        f"Port: {cfg['port'] or '(nicht gefunden)'}    Geraet: {cfg['device']}    "
        f"Backups: {os.path.join(cfg['backup_dir'], cfg['device'])}",
        f"Bootmode: {cfg['boot_baud']} Baud, EEPROM-CS {cfg['eeprom_cs_port']}."
        f"{cfg['eeprom_cs_pin'][3:]}    C167BootTool: {'gefunden' if tool else 'fehlt'}",
    ]


def run_action(cfg, func):
    try:
        func(cfg)
    except KeyboardInterrupt:
        print("\n  Abgebrochen.")
    except Exception:
        traceback.print_exc()
    try:
        input("\n  [Enter] zurueck zum Menue ")
    except (EOFError, KeyboardInterrupt):
        pass


def plain_menu(cfg):
    while True:
        print("\n" + _c("1", f"MED7.5.11 Toolbox {VERSION}"))
        for line in status_lines(cfg):
            print("  " + line)
        for key, label, func in MENU:
            if func is None and key != "q":
                print("\n " + _c("36", key))
            else:
                print(f"   {key}  {label}")
        try:
            choice = input("\n  Auswahl: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if choice == "q":
            return
        for key, label, func in ACTIONS:
            if key == choice and func:
                run_action(cfg, func)


def curses_menu(cfg):
    import curses

    def draw(stdscr, sel):
        stdscr.erase()
        h, w = stdscr.getmaxyx()

        def put(y, x, text, attr=0):
            if 0 <= y < h - 1:
                try:
                    stdscr.addstr(y, x, text[:max(0, w - x - 1)], attr)
                except curses.error:
                    pass

        put(0, 1, f" MED7.5.11 Toolbox {VERSION} ", curses.A_REVERSE | curses.A_BOLD)
        for i, line in enumerate(status_lines(cfg)):
            put(1 + i, 2, line, curses.A_DIM)
        y = 4
        for key, label, func in MENU:
            if func is None and key != "q":
                y += 1
                put(y, 2, key, curses.A_BOLD | curses.color_pair(1))
            else:
                idx = ACTIONS.index((key, label, func))
                attr = curses.A_REVERSE if idx == sel else 0
                put(y, 4, f" {key}  {label} ".ljust(56), attr)
            y += 1
        put(h - 2, 2, "Pfeile + Enter oder Taste druecken    q = Beenden", curses.A_DIM)
        stdscr.refresh()

    def loop(stdscr):
        curses.curs_set(0)
        try:
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
        except curses.error:
            pass
        sel = 0
        while True:
            draw(stdscr, sel)
            ch = stdscr.getch()
            if ch == 27:
                # rohe Escape-Sequenz (ESC [ A / ESC O B ...) selbst auswerten,
                # damit deren Buchstaben nie als Menuetaste zaehlen
                stdscr.timeout(50)
                seq = []
                for _ in range(2):
                    c = stdscr.getch()
                    if c == -1:
                        break
                    seq.append(c)
                stdscr.timeout(-1)
                if len(seq) == 2 and seq[0] in (ord("["), ord("O")):
                    ch = {ord("A"): curses.KEY_UP, ord("B"): curses.KEY_DOWN}.get(seq[1], -1)
                else:
                    ch = -1
            chosen = None
            if ch == curses.KEY_UP:
                sel = (sel - 1) % len(ACTIONS)
            elif ch == curses.KEY_DOWN:
                sel = (sel + 1) % len(ACTIONS)
            elif ch in (curses.KEY_ENTER, 10, 13):
                chosen = ACTIONS[sel]
            elif 0 < ch < 256:
                # nur exakt die Kleinbuchstaben des Menues
                for i, a in enumerate(ACTIONS):
                    if a[0] == chr(ch):
                        sel, chosen = i, a
            if chosen:
                if chosen[0] == "q":
                    return
                curses.def_prog_mode()
                curses.endwin()
                print("\033[2J\033[H", end="")
                run_action(cfg, chosen[2])
                curses.reset_prog_mode()
                stdscr.clear()

    curses.wrapper(loop)


# ---------------------------------------------------------------------------
# Interner Modus: ME7BootTool.py mit vorgegebenem Port starten
# ---------------------------------------------------------------------------

def me7boottool_mode(argv):
    import runpy
    import serial.tools.list_ports as list_ports
    port, tool = argv[argv.index("--port") + 1], argv[argv.index("--tool") + 1]
    rest = [a for i, a in enumerate(argv)
            if a not in ("--port", "--tool") and argv[i - 1] not in ("--port", "--tool")]

    class Port:
        device = port

        def __str__(self):
            return port

    list_ports.grep = lambda pattern: iter([Port()])
    sys.argv = [tool] + rest
    runpy.run_path(tool, run_name="__main__")


def main(argv):
    if argv and argv[0] == "--me7boottool":
        return me7boottool_mode(argv[1:])
    if argv and argv[0] == "--check":
        files = argv[1:3]
        if not files:
            sys.exit("--check DATEI [DATEI2]")
        problems = sum(len(print_analysis(f)) for f in files)
        same = print_compare(*files) if len(files) == 2 else True
        return 0 if (not problems and same) else 1
    try:
        import serial  # noqa: F401
    except ImportError:
        sys.exit("pyserial fehlt: pip install pyserial")
    cfg = load_config()
    if "--plain" in argv or not sys.stdout.isatty():
        plain_menu(cfg)
        return 0
    try:
        curses_menu(cfg)
    except Exception as e:
        print(f"Menue mit Pfeiltasten nicht moeglich ({e}), nutze einfaches Menue.")
        plain_menu(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
