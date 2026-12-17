#!/usr/bin/env python3
"""
a2gui - grafische Oberflaeche fuer a2tool (Tkinter, keine weiteren Pakete).

Die Oberflaeche prueft Eingaben, bevor etwas passiert, zeigt fehlende Programme an
und fuehrt jede Aktion ueber a2tool.py aus. Die Ausgabe erscheint unten im Fenster,
die Protokolle liegen wie gewohnt in der Werkstatt.

Start:  python3 a2gui.py            (Werkstatt: ./werkstatt oder A2ECU_WERKSTATT)
"""
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from a2ecu import __version__, checksums, pfade, profiles, sa2, sgo as sgomod, sprache, umgebung, werkstatt  # noqa: E402
from a2ecu.sprache import T  # noqa: E402
from a2ecu.werkstatt import Geraet, WerkstattError  # noqa: E402

MONO = ("Consolas", 9) if os.name == "nt" else ("Monospace", 9)


class mb:
    """messagebox mit Uebersetzung von Titel und Text."""
    @staticmethod
    def _t(args, kw):
        args = [T(a) if isinstance(a, str) else a for a in args]
        for k in ("title", "message", "detail"):
            if k in kw:
                kw[k] = T(kw[k])
        return args, kw

    @staticmethod
    def askyesno(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.askyesno(*a, **kw)

    @staticmethod
    def askyesnocancel(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.askyesnocancel(*a, **kw)

    @staticmethod
    def showerror(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.showerror(*a, **kw)

    @staticmethod
    def showwarning(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.showwarning(*a, **kw)

    @staticmethod
    def showinfo(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.showinfo(*a, **kw)


def ask_open(**kw):
    if "title" in kw:
        kw["title"] = T(kw["title"])
    return filedialog.askopenfilename(**kw)


def ask_save(**kw):
    if "title" in kw:
        kw["title"] = T(kw["title"])
    return filedialog.asksaveasfilename(**kw)


_label_configure = getattr(ttk.Label, "_a2_orig_configure", ttk.Label.configure)
ttk.Label._a2_orig_configure = _label_configure


def _label_cfg(self, cnf=None, **kw):
    if isinstance(kw.get("text"), str):
        kw["text"] = T(kw["text"])
    return _label_configure(self, cnf, **kw)


ttk.Label.configure = ttk.Label.config = _label_cfg


def uebersetze(w):
    """Alle festen Beschriftungen eines Fensters in die aktuelle Sprache (rekursiv)."""
    if sprache.aktuell() == "de":
        return
    try:
        t = w.cget("text")
        if isinstance(t, str) and t.strip():
            w.configure(text=T(t))
    except tk.TclError:
        pass
    if isinstance(w, ttk.Treeview):
        for c in ("#0",) + tuple(w["columns"]):
            try:
                h = w.heading(c, "text")
                if h:
                    w.heading(c, text=T(h))
            except tk.TclError:
                pass
    if isinstance(w, ttk.Notebook):
        for tab in w.tabs():
            txt = w.tab(tab, "text")
            w.tab(tab, text=f"  {T(txt.strip())}  ")
    if isinstance(w, tk.Menu):
        end = w.index("end")
        for i in range(0 if end is None else end + 1):
            try:
                w.entryconfigure(i, label=T(w.entrycget(i, "label")))
            except tk.TclError:
                pass
    if isinstance(w, ttk.Menubutton):
        try:
            uebersetze(w.nametowidget(w["menu"]))
        except (tk.TclError, KeyError):
            pass
    for c in w.winfo_children():
        uebersetze(c)


ROOT = pfade.werkstatt_standard()
NAME_RE = re.compile(r"[A-Za-z0-9_.-]+")
HEX_RE = re.compile(r"(0x)?[0-9A-Fa-f]+")


# =============================================================================== Eingabepruefung

def parse_int(text):
    t = text.strip()
    if not t:
        raise ValueError("leer")
    if not re.fullmatch(r"0x[0-9A-Fa-f]+|\d+", t):
        raise ValueError(f"'{t}' ist keine Zahl (hex mit 0x, z.B. 0x57EB5)")
    return int(t, 0)


def parse_bytes(text):
    parts = [p for p in re.split(r"[\s,]+", text.strip()) if p]
    if not parts:
        raise ValueError("keine Werte")
    out = []
    for p in parts:
        if not HEX_RE.fullmatch(p):
            raise ValueError(f"'{p}' ist kein Hex-Byte")
        v = int(p, 16)
        if v > 0xFF:
            raise ValueError(f"'{p}' ist groesser als ein Byte")
        out.append(v)
    return out


def cs_text(st):
    """Kurztext der gespeicherten Pruefsummen-Pruefung eines Stands."""
    c = st.get("pruefsumme") or {}
    if "ok" in c:
        t = {True: "stimmt", False: "FALSCH", None: "nicht pruefbar"}[c["ok"]]
    else:
        t = c.get("status", "-")  # Staende aus aelteren Versionen
    if st.get("bootbereich_abweichend"):
        t += ", BOOT geaendert"
    return t


def zeilen_zerlegen(buf, ende=False):
    """Ausgabe in Zeilen: \n und \r\n (Windows) = neue Zeile ('line'), einzelnes \r = Zeile
    ueberschreiben ('cr', Fortschritt). Ein \r am Pufferende wartet auf das naechste Byte.
    Gibt [(art, bytes), ...] zurueck, zuletzt ('rest', unvollstaendiger Rest)."""
    out = []
    while True:
        i = min((x for x in (buf.find(b"\n"), buf.find(b"\r")) if x >= 0), default=-1)
        if i < 0:
            break
        if buf[i:i + 1] == b"\r":
            if i + 1 == len(buf) and not ende:
                break                                  # \r\n moeglich: auf das naechste Byte warten
            if buf[i + 1:i + 2] == b"\n":
                out.append(("line", buf[:i]))
                buf = buf[i + 2:]
                continue
            out.append(("cr", buf[:i]))
        else:
            out.append(("line", buf[:i]))
        buf = buf[i + 1:]
    if ende and buf:
        out.append(("line", buf))
        buf = b""
    out.append(("rest", buf))
    return out


def check_range(profile, adr, n, boot_ok=False):
    """Gibt (offset, fehlertext|None) zurueck - wie werkstatt._check_patch."""
    base = profile.image_base
    off = adr - base if adr >= base else adr
    if off < 0 or off + n > profile.image_size:
        return off, f"ausserhalb des Images (0x{base:06X}-0x{base + profile.image_size - 1:06X})"
    ps, pe = profile.protected[0] - base, profile.protected[1] - base
    if not boot_ok and not (off + n - 1 < ps or off > pe):
        return off, f"im geschuetzten Bootbereich 0x{profile.protected[0]:06X}-0x{profile.protected[1]:06X}"
    return off, None


# =============================================================================== Hilfsfenster

class Dialog(tk.Toplevel):
    def __init__(self, master, title):
        super().__init__(master)
        self.title(T(title))
        self.transient(master)
        self.resizable(True, False)
        self.result = None
        self.body = ttk.Frame(self, padding=10)
        self.body.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda e: self.destroy())

    def buttons(self, ok_text="OK"):
        f = ttk.Frame(self, padding=(10, 0, 10, 10))
        f.pack(fill="x")
        self.ok_btn = ttk.Button(f, text=ok_text, command=self.on_ok)
        self.ok_btn.pack(side="right")
        ttk.Button(f, text="Abbrechen", command=self.destroy).pack(side="right", padx=6)

    def run(self):
        uebersetze(self)
        self.grab_set()
        self.wait_window()
        return self.result


class NewDeviceDialog(Dialog):
    def __init__(self, master):
        super().__init__(master, "Neues Steuergeraet")
        b = self.body
        ttk.Label(b, text="Name (Ordner):").grid(row=0, column=0, sticky="w")
        self.name = tk.StringVar()
        ttk.Entry(b, textvariable=self.name, width=30).grid(row=0, column=1, sticky="we")
        ttk.Label(b, text="Profil:").grid(row=1, column=0, sticky="w")
        self.profil = tk.StringVar(value="4mv")
        ttk.Combobox(b, textvariable=self.profil, values=list(profiles.PROFILES), state="readonly",
                     width=10).grid(row=1, column=1, sticky="w")
        self.ptext = ttk.Label(b, text="", foreground="gray")
        self.ptext.grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Label(b, text="Notiz:").grid(row=3, column=0, sticky="w")
        self.notiz = tk.StringVar()
        ttk.Entry(b, textvariable=self.notiz, width=40).grid(row=3, column=1, sticky="we")
        self.msg = ttk.Label(b, text="", foreground="red")
        self.msg.grid(row=4, column=0, columnspan=2, sticky="w")
        b.columnconfigure(1, weight=1)
        self.buttons("Anlegen")
        for v in (self.name, self.profil):
            v.trace_add("write", lambda *a: self.validate())
        self.validate()

    def validate(self):
        p = profiles.PROFILES.get(self.profil.get())
        self.ptext.config(text=f"{p.title} - {p.hw_hint}" if p else "")
        n = self.name.get()
        err = ""
        if not n:
            err = "Name fehlt"
        elif not NAME_RE.fullmatch(n):
            err = "Name nur aus Buchstaben, Ziffern, _ . -"
        elif os.path.exists(os.path.join(ROOT, n, "geraet.json")):
            err = "Geraet existiert bereits"
        self.msg.config(text=err)
        self.ok_btn.state(["disabled"] if err else ["!disabled"])

    def on_ok(self):
        self.result = (self.name.get(), self.profil.get(), self.notiz.get())
        self.destroy()


class NewStandDialog(Dialog):
    def __init__(self, master, geraet: Geraet):
        super().__init__(master, f"Neuer Versuchsstand - {geraet.name}")
        self.g = geraet
        self.p = geraet.profile
        b = self.body
        ttk.Label(b, text="Name:").grid(row=0, column=0, sticky="w")
        self.name = tk.StringVar()
        ttk.Entry(b, textvariable=self.name, width=30).grid(row=0, column=1, sticky="w")
        ttk.Label(b, text="Basis:").grid(row=1, column=0, sticky="w")
        bases = [f"{o['id']}  ({o['art']}, {o['datei']})" for o in geraet.flash_originale()]
        bases += [f"{s['id']}  ({s['name']})" for s in geraet.staende()]
        self.basis = tk.StringVar(value=bases[0] if bases else "")
        ttk.Combobox(b, textvariable=self.basis, values=bases, state="readonly", width=50).grid(
            row=1, column=1, columnspan=3, sticky="we")

        pf = ttk.LabelFrame(b, text="Aenderungen: Adresse und Bytes (hex)", padding=6)
        pf.grid(row=2, column=0, columnspan=4, sticky="we", pady=6)
        self.prows = []
        self.pframe = pf
        ttk.Button(pf, text="+ Aenderung", command=self.add_patch).grid(row=99, column=0, sticky="w", pady=(4, 0))

        uf = ttk.LabelFrame(b, text="Bereich aus anderem Image/SGO uebernehmen", padding=6)
        uf.grid(row=3, column=0, columnspan=4, sticky="we")
        self.urows = []
        self.uframe = uf
        ttk.Button(uf, text="+ Uebernahme", command=self.add_ueb).grid(row=99, column=0, sticky="w", pady=(4, 0))

        ttk.Label(b, text="Notiz:").grid(row=4, column=0, sticky="w", pady=(6, 0))
        self.notiz = tk.StringVar()
        ttk.Entry(b, textvariable=self.notiz, width=60).grid(row=4, column=1, columnspan=3, sticky="we", pady=(6, 0))
        df = ttk.Frame(b)
        df.grid(row=5, column=0, columnspan=4, sticky="we", pady=(6, 0))
        ttk.Label(df, text="Komplette Datei (optional):").pack(side="left")
        self.datei = tk.StringVar()
        ttk.Entry(df, textvariable=self.datei, width=40).pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(df, text="...", width=3, command=lambda: self.datei.set(
            ask_open(parent=self, title="Komplettes Flash-Image (BIN/SGO)") or self.datei.get())
        ).pack(side="left")
        self.datei.trace_add("write", lambda *a: self.validate())
        cs = ttk.Frame(b)
        cs.grid(row=6, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.boot = tk.BooleanVar()
        if self.p.bootmode:
            ttk.Checkbutton(cs, text="Aenderungen im Bootbereich erlauben (nur Bootmode, mit Warnung)",
                            variable=self.boot, command=self.validate).pack(anchor="w")
        ttk.Label(cs, text="Pruefsummen werden geprueft und angezeigt, aber nicht veraendert. "
                           "Korrigieren danach mit 'Pruefsumme korrigieren' (legt einen neuen Stand an).",
                  foreground="gray", wraplength=560, justify="left").pack(anchor="w")
        self.msg = ttk.Label(b, text="", foreground="red", wraplength=560, justify="left")
        self.msg.grid(row=7, column=0, columnspan=4, sticky="w", pady=(6, 0))
        b.columnconfigure(1, weight=1)
        self.buttons("Stand anlegen")
        self.name.trace_add("write", lambda *a: self.validate())
        self.validate()

    def add_patch(self):
        r = len(self.prows)
        adr, val, info = tk.StringVar(), tk.StringVar(), ttk.Label(self.pframe, text="", foreground="gray")
        e1 = ttk.Entry(self.pframe, textvariable=adr, width=12)
        e2 = ttk.Entry(self.pframe, textvariable=val, width=28)
        e1.grid(row=r, column=0, padx=2)
        e2.grid(row=r, column=1, padx=2)
        info.grid(row=r, column=2, sticky="w")
        row = {"adr": adr, "val": val, "info": info, "w": [e1, e2, info]}
        x = ttk.Button(self.pframe, text="x", width=2, command=lambda: self.remove(self.prows, row))
        x.grid(row=r, column=3)
        row["w"].append(x)
        self.prows.append(row)
        for v in (adr, val):
            v.trace_add("write", lambda *a: self.validate())
        e1.focus_set()
        self.validate()

    def add_ueb(self):
        r = len(self.urows)
        f, a, e, info = tk.StringVar(), tk.StringVar(), tk.StringVar(), ttk.Label(self.uframe, text="", foreground="gray")
        ent = ttk.Entry(self.uframe, textvariable=f, width=30)
        ent.grid(row=r, column=0, padx=2)
        pick = ttk.Button(self.uframe, text="...", width=3,
                          command=lambda: f.set(ask_open(parent=self, title="Quelle (BIN/SGO)") or f.get()))
        pick.grid(row=r, column=1)
        ea = ttk.Entry(self.uframe, textvariable=a, width=10)
        ee = ttk.Entry(self.uframe, textvariable=e, width=10)
        ea.grid(row=r, column=2, padx=2)
        ee.grid(row=r, column=3, padx=2)
        info.grid(row=r, column=4, sticky="w")
        row = {"file": f, "von": a, "bis": e, "info": info, "w": [ent, pick, ea, ee, info]}
        x = ttk.Button(self.uframe, text="x", width=2, command=lambda: self.remove(self.urows, row))
        x.grid(row=r, column=5)
        row["w"].append(x)
        self.urows.append(row)
        for v in (f, a, e):
            v.trace_add("write", lambda *a_: self.validate())
        self.validate()

    def remove(self, rows, row):
        for w in row["w"]:
            w.destroy()
        rows.remove(row)
        self.validate()

    def validate(self):
        errs = []
        n = self.name.get()
        if not n:
            errs.append("Name fehlt")
        elif not NAME_RE.fullmatch(n):
            errs.append("Name nur aus Buchstaben, Ziffern, _ . -")
        elif any(s["name"] == n for s in self.g.staende()):
            errs.append(f"Stand '{n}' existiert schon")
        if not self.basis.get():
            errs.append("keine Basis (erst ein Flash-Original importieren)")
        used = []
        for i, r in enumerate(self.prows, 1):
            try:
                adr = parse_int(r["adr"].get())
                vals = parse_bytes(r["val"].get())
                off, e = check_range(self.p, adr, len(vals), self.boot.get())
                if e:
                    raise ValueError(e)
                for a0, n0 in used:
                    if off < a0 + n0 and a0 < off + len(vals):
                        raise ValueError("ueberschneidet eine andere Aenderung")
                used.append((off, len(vals)))
                r["info"].config(text=f"0x{self.p.image_base + off:06X}: {len(vals)} Byte", foreground="gray")
            except ValueError as ex:
                r["info"].config(text=str(ex), foreground="red")
                errs.append(f"Aenderung {i}: {ex}")
        for i, r in enumerate(self.urows, 1):
            try:
                if not os.path.isfile(r["file"].get()):
                    raise ValueError("Quelldatei fehlt")
                a, e = parse_int(r["von"].get()), parse_int(r["bis"].get())
                if e < a:
                    raise ValueError("Ende vor Anfang")
                _, er = check_range(self.p, a, e - a + 1, self.boot.get())
                if er:
                    raise ValueError(er)
                r["info"].config(text=f"{e - a + 1} Byte", foreground="gray")
            except ValueError as ex:
                r["info"].config(text=str(ex), foreground="red")
                errs.append(f"Uebernahme {i}: {ex}")
        d = self.datei.get().strip()
        if d:
            if not os.path.isfile(d):
                errs.append("Komplette Datei: nicht gefunden")
            else:
                try:
                    img = self.g._load_foreign(d)
                    if self.g.bootbereich_abweichung(img) and not self.boot.get():
                        errs.append("Komplette Datei aendert den Bootbereich - nur mit 'Bootbereich erlauben'")
                except (WerkstattError, ValueError) as ex:
                    errs.append(f"Komplette Datei: {ex}")
        self.msg.config(text="\n".join(errs))
        self.ok_btn.state(["disabled"] if errs else ["!disabled"])

    def on_ok(self):
        args = ["stand", "neu", self.g.name, self.name.get(), "--basis", self.basis.get().split()[0]]
        for r in self.prows:
            vals = parse_bytes(r["val"].get())
            args += ["--patch", f"0x{parse_int(r['adr'].get()):X}=" + ",".join(f"0x{v:02X}" for v in vals)]
        for r in self.urows:
            args += ["--uebernahme", f"{r['file'].get()}:0x{parse_int(r['von'].get()):X}-0x{parse_int(r['bis'].get()):X}"]
        if self.notiz.get():
            args += ["--notiz", self.notiz.get()]
        if self.datei.get().strip():
            args += ["--datei", self.datei.get().strip()]
        if self.boot.get():
            args.append("--bootbereich")
        self.result = args
        self.destroy()


class BinObdDialog(Dialog):
    """Expertenweg: komplette BIN ueber OBD."""

    def __init__(self, master, geraet: Geraet):
        super().__init__(master, f"BIN ueber OBD (Experte) - {geraet.name}")
        self.g = geraet
        p = geraet.profile
        b = self.body
        ttk.Label(b, text="Komplette BIN ueber OBD flashen. Der Bootbereich bleibt unberuehrt (ausser Experte+). "
                          "Inhalt und Pruefsummen verantwortest du selbst.", foreground="#b36b00", wraplength=560,
                  justify="left").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, text="BIN-Datei:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.datei = tk.StringVar()
        ttk.Entry(b, textvariable=self.datei, width=50).grid(row=1, column=1, sticky="we", pady=(8, 0))
        ttk.Button(b, text="...", width=3, command=lambda: self.datei.set(
            ask_open(parent=self, title="Komplette BIN", filetypes=[("BIN", "*.bin *.BIN *.ori"),
                                                                                    ("alle", "*")]) or self.datei.get())
        ).grid(row=1, column=2, pady=(8, 0))
        ia, ie = p.ident_bereich or (0, 0)
        idf = ttk.LabelFrame(b, text=f"Ident-Bereich 0x{ia:06X}-0x{ie:06X} (Seriennummer/Ident, bleibt beim Flashen)",
                             padding=6)
        idf.grid(row=2, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.ident = tk.StringVar(value="geraet")
        self.r_geraet = ttk.Radiobutton(idf, text="behalten: aus dem Steuergeraet lesen (im selben Login, empfohlen)",
                                        value="geraet", variable=self.ident)
        self.r_geraet.pack(anchor="w")
        self.has_org = any(o["art"] == "flash" for o in geraet.flash_originale())
        self.r_org = ttk.Radiobutton(idf, text="behalten: aus dem Original-Dump dieses Steuergeraets", value="original",
                                     variable=self.ident)
        self.r_org.pack(anchor="w")
        if not self.has_org:
            self.r_org.state(["disabled"])
        self.r_bin = ttk.Radiobutton(idf, text="aus der BIN uebernehmen (nur mit Chip-Erase; Steuergeraet bekommt "
                                               "den Ident der Datei)", value="bin", variable=self.ident)
        self.r_bin.pack(anchor="w")
        self.r_bin.state(["disabled"])
        sf = ttk.LabelFrame(b, text="Schreiben", padding=6)
        sf.grid(row=5, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.schreiben = tk.StringVar(value="aenderungen")
        self.r_aend = ttk.Radiobutton(sf, text="nur Aenderungen (je 64-KB-Sektor vergleichen, gleiche ueberspringen)",
                                      value="aenderungen", variable=self.schreiben)
        self.r_alles = ttk.Radiobutton(sf, text="alles schreiben (Force full write)", value="alles",
                                       variable=self.schreiben)
        self.r_aend.pack(anchor="w")
        self.r_alles.pack(anchor="w")
        self.erzw = tk.BooleanVar(value=False)
        self.c_erzw = ttk.Checkbutton(sf, text="auch abschliessen, wenn nichts geschrieben wurde (Bit 7 weg, "
                                               "Programmierungen +1)", variable=self.erzw)
        self.c_erzw.pack(anchor="w")
        xf = ttk.LabelFrame(b, text="Experte+", padding=6)
        xf.grid(row=6, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.chip = tk.BooleanVar(value=False)
        ttk.Checkbutton(xf, text="Chip-Erase: alles inkl. Bootloader und Bootbereich aus der BIN schreiben "
                                 "(Softwarewechsel, z.B. 4628 -> 5130)",
                        variable=self.chip, command=self._chip).pack(anchor="w")
        ttk.Label(xf, text="Loescht den GANZEN Flash, auch Bootloader und Ident-Sicherung. Bricht die Verbindung danach "
                           "ab, laesst sich das Steuergeraet NUR NOCH IM BOOTMODE flashen. Nur verwenden, wenn du das "
                           "Steuergeraet im Bootmode flashen kannst.", foreground="red", wraplength=540,
                  justify="left").pack(anchor="w")
        pf = ttk.LabelFrame(b, text="Wenn Multipoint- oder ROMSYS-Pruefsumme nicht stimmt", padding=6)
        pf.grid(row=3, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.pol = tk.StringVar(value="abbrechen")
        for v, t in (("abbrechen", "abbrechen, vor dem Loeschen (Steuergeraet bleibt unveraendert)"),
                     ("korrigieren", "korrigieren (ROMSYS-Ausgleichswort im Programm, dann Multipoint)"),
                     ("ohne", "ohne Korrektur flashen")):
            ttk.Radiobutton(pf, text=t, value=v, variable=self.pol).pack(anchor="w")
        self.msg = ttk.Label(b, text="", foreground="red")
        self.msg.grid(row=7, column=0, columnspan=3, sticky="w", pady=(6, 0))
        b.columnconfigure(1, weight=1)
        f = ttk.Frame(self, padding=(10, 0, 10, 10))
        f.pack(fill="x")
        ttk.Button(f, text="Flashen ...", command=lambda: self.done(False)).pack(side="right")
        ttk.Button(f, text="Trockenlauf", command=lambda: self.done(True)).pack(side="right", padx=6)
        ttk.Button(f, text="Abbrechen", command=self.destroy).pack(side="right")

    def _chip(self):
        st = ["disabled"] if self.chip.get() else ["!disabled"]
        for w in (self.r_aend, self.r_alles, self.c_erzw):
            w.state(st)
        self.r_bin.state(["!disabled"] if self.chip.get() else ["disabled"])
        if not self.chip.get() and self.ident.get() == "bin":
            self.ident.set("geraet")

    def done(self, trocken):
        d = self.datei.get().strip()
        if not os.path.isfile(d):
            self.msg.config(text="BIN-Datei waehlen")
            return
        try:
            self.g._load_foreign(d)
        except (WerkstattError, ValueError) as e:
            self.msg.config(text=str(e))
            return
        self.result = (d, self.ident.get(), self.pol.get(), trocken, self.schreiben.get(), self.chip.get(),
                       self.erzw.get() and self.schreiben.get() == "aenderungen" and not self.chip.get())
        self.destroy()


BOOT_HINWEIS = ("Bootmode starten: Steuergeraet stromlos, Pin 24 des Flash ueber 1 kOhm auf Masse bruecken, "
                "Strom einschalten und die Bruecke halten, bis der Bootmode laeuft. Danach kann die Bruecke weg; "
                "mehrere Bootmode-Aktionen nacheinander gehen bis zum naechsten Neustart.")


class EepromBootDialog(Dialog):
    """EEPROM im Bootmode schreiben: Flash-Status im gelesenen EEPROM aendern oder komplette Datei."""

    def __init__(self, master, geraet: Geraet):
        super().__init__(master, f"EEPROM im Bootmode schreiben - {geraet.name}")
        b = self.body
        self.art = tk.StringVar(value="status")
        ttk.Radiobutton(b, text="Flash-Status aendern (EEPROM wird vorher gelesen, nur diese Werte aendern sich, "
                                "beide Kopien Seite 30/31 und Seiten-Pruefsummen werden nachgezogen)",
                        value="status", variable=self.art).grid(row=0, column=0, columnspan=3, sticky="w")
        self.flags, self.logins, self.prog = tk.StringVar(value="0x00"), tk.StringVar(), tk.StringVar()
        for i, (t, v) in enumerate((("0x1E8 Flags (0x00 = sauber, leer = unveraendert)", self.flags),
                                    ("0x1E9 Logins im Bootloader (leer = unveraendert)", self.logins),
                                    ("0x1EA abgeschlossene Programmierungen (leer = unveraendert)", self.prog)), 1):
            ttk.Label(b, text=t).grid(row=i, column=0, sticky="w", padx=(20, 6))
            ttk.Entry(b, textvariable=v, width=8).grid(row=i, column=1, sticky="w")
        ttk.Radiobutton(b, text="Fahrgestellnummer eintragen (z.B. Spender-EEPROM; nur die FGN, Seiten 11-14 und "
                                "deren Pruefsummen - Wegfahrsperren-Daten bleiben unberuehrt)",
                        value="fgn", variable=self.art).grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.fgn = tk.StringVar()
        e = ttk.Entry(b, textvariable=self.fgn, width=22)
        e.grid(row=5, column=0, sticky="w", padx=(20, 6))
        e.bind("<FocusIn>", lambda *_: self.art.set("fgn"))
        ttk.Radiobutton(b, text="komplette EEPROM-Datei (512 Byte) schreiben, z.B. eine Sicherung",
                        value="datei", variable=self.art).grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.datei = tk.StringVar()
        ttk.Entry(b, textvariable=self.datei, width=50).grid(row=7, column=0, sticky="we", padx=(20, 6))
        ttk.Button(b, text="...", width=3, command=lambda: (self.datei.set(ask_open(
            parent=self, title="EEPROM-Datei", filetypes=[("EEPROM", "*.bin *.BIN"), ("alle", "*")]) or self.datei.get()),
            self.art.set("datei"))).grid(row=7, column=1, sticky="w")
        ttk.Label(b, text="Vor dem Schreiben wird das aktuelle EEPROM gelesen und gesichert, danach zurueckgelesen "
                          "und verglichen.", wraplength=560, justify="left").grid(row=8, column=0, columnspan=3,
                                                                               sticky="w", pady=(8, 0))
        self.msg = ttk.Label(b, text="", foreground="red")
        self.msg.grid(row=9, column=0, columnspan=3, sticky="w")
        b.columnconfigure(0, weight=1)
        self.buttons("Weiter ...")

    def on_ok(self):
        if self.art.get() == "datei":
            d = self.datei.get().strip()
            if not os.path.isfile(d) or os.path.getsize(d) != 512:
                self.msg.config(text="EEPROM-Datei mit 512 Byte waehlen")
                return
            self.result = (["--datei", d], f"Das EEPROM wird mit {os.path.basename(d)} ueberschrieben.")
        elif self.art.get() == "fgn":
            from a2ecu import eeprom
            v = self.fgn.get().strip().upper()
            if not eeprom.fgn_plausibel(v):
                self.msg.config(text="Fahrgestellnummer: 17 Zeichen A-Z/0-9 ohne I, O, Q")
                return
            self.result = (["--fgn", v], f"Fahrgestellnummer im EEPROM auf {v} setzen (nur FGN, "
                                         "Wegfahrsperren-Daten unberuehrt).")
        else:
            args, txt = [], []
            for opt, v, name in (("--flags", self.flags, "Flags"), ("--logins", self.logins, "Logins"),
                                 ("--programmierungen", self.prog, "Programmierungen")):
                t = v.get().strip()
                if not t:
                    continue
                try:
                    n = int(t, 0)
                except ValueError:
                    self.msg.config(text=f"{name}: Zahl erwartet (z.B. 0x00 oder 5)")
                    return
                if not 0 <= n <= 255:
                    self.msg.config(text=f"{name}: 0..255")
                    return
                args += [opt, str(n)]
                txt.append(f"{name} = {n} (0x{n:02X})")
            if not args:
                self.msg.config(text="Mindestens einen Wert angeben")
                return
            self.result = (args, "Flash-Status im EEPROM setzen: " + ", ".join(txt) + ".")
        self.destroy()


class ConfirmWordDialog(Dialog):
    def __init__(self, master, title, text, word):
        super().__init__(master, title)
        self.word = word
        ttk.Label(self.body, text=text, justify="left", wraplength=520).pack(anchor="w")
        ttk.Label(self.body, text=f"\nZum Fortfahren '{word}' eintippen:").pack(anchor="w")
        self.v = tk.StringVar()
        e = ttk.Entry(self.body, textvariable=self.v, width=20)
        e.pack(anchor="w")
        e.focus_set()
        self.buttons("Starten")
        self.ok_btn.state(["disabled"])
        self.v.trace_add("write", lambda *a: self.ok_btn.state(["!disabled"] if self.v.get() == word else ["disabled"]))

    def on_ok(self):
        self.result = self.v.get() == self.word
        self.destroy()


class EnvDialog(Dialog):
    def __init__(self, master, pkt):
        super().__init__(master, "Umgebung")
        tv = ttk.Treeview(self.body, columns=("status", "text", "wofuer", "abhilfe"), show="tree headings", height=12)
        for c, t, w in (("#0", "Punkt", 150), ("status", "Status", 60), ("text", "Befund", 260),
                        ("wofuer", "gebraucht fuer", 200), ("abhilfe", "Abhilfe", 320)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor="w")
        tv.tag_configure("fehlt", foreground="red")
        tv.tag_configure("warn", foreground="#b36b00")
        tv.tag_configure("ok", foreground="green")
        for p in pkt:
            tv.insert("", "end", text=T(p.name), values=(T(p.status), T(p.text), T(p.wofuer),
                                                       "" if p.status == "ok" else T(p.abhilfe)),
                      tags=(p.status,))
        tv.pack(fill="both", expand=True)
        self.resizable(True, True)
        self.geometry("1150x340")
        f = ttk.Frame(self, padding=(10, 0, 10, 10))
        f.pack(fill="x")
        ttk.Button(f, text="Schliessen", command=self.destroy).pack(side="right")
        uebersetze(self)


# =============================================================================== Hauptfenster

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"A2 ECU Tool {__version__}")
        self.geometry("1280x900")
        self.minsize(1100, 760)
        self.proc = None
        self.q = queue.Queue()
        self.g = None
        self.env = []
        self._build()
        self.refresh_env()
        self.refresh_devices()
        self.after(100, self._pump)

    # ------------------------------------------------------------------ Aufbau
    def _build(self):
        st = ttk.Style(self)
        st.configure("Warn.TLabel", foreground="#b36b00")
        st.configure("Danger.TLabel", foreground="#b00020")
        st.configure("Hint.TLabel", foreground="#555555")
        from tkinter import font as tkfont
        basis = tkfont.nametofont("TkDefaultFont").actual()
        st.configure("Head.TLabel", font=(basis["family"], basis["size"], "bold"))
        st.configure("Danger.TLabelframe.Label", foreground="#b00020")

        # ---- Kopf: Steuergeraet, Port, Optionen, Umgebung
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Steuergeraet", style="Head.TLabel").pack(side="left")
        self.dev = tk.StringVar()
        self.dev_cb = ttk.Combobox(top, textvariable=self.dev, state="readonly", width=26)
        self.dev_cb.pack(side="left", padx=(6, 2))
        self.dev_cb.bind("<<ComboboxSelected>>", lambda e: self.load_device())
        ttk.Button(top, text="Neu ...", width=6, command=self.new_device).pack(side="left")
        ttk.Separator(top, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Label(top, text="Port", style="Head.TLabel").pack(side="left")
        self.port = tk.StringVar()
        self.port_cb = ttk.Combobox(top, textvariable=self.port, width=24)
        self.port_cb.pack(side="left", padx=(6, 2))
        self.port.trace_add("write", lambda *a: self.update_buttons())
        ttk.Button(top, text="Neu pruefen", command=self.refresh_env).pack(side="left")
        self.addr = tk.BooleanVar()
        self.verbose = tk.BooleanVar()
        mb = ttk.Menubutton(top, text="Verbindung")
        m = tk.Menu(mb, tearoff=False)
        m.add_checkbutton(label="KWP-Header mit Adressen (0x10/0xF1)", variable=self.addr)
        m.add_checkbutton(label="jedes Byte protokollieren (-v)", variable=self.verbose)
        m.add_separator()
        self.kbaud = tk.StringVar(value="auto")
        m.add_radiobutton(label="K-Line-Baudrate: automatisch (Profil, gemerkte zuerst)", value="auto",
                          variable=self.kbaud)
        for b in ("10400", "9600", "4800", "2400", "1200"):
            m.add_radiobutton(label=f"K-Line-Baudrate: {b}", value=b, variable=self.kbaud)
        mb["menu"] = m
        mb.pack(side="left", padx=6)
        self.env_btn = ttk.Button(top, text="Umgebung ...", command=lambda: EnvDialog(self, self.env))
        self.env_btn.pack(side="right")
        self.lang = tk.StringVar(value=sprache.SPRACHEN[sprache.aktuell()])
        lc = ttk.Combobox(top, textvariable=self.lang, values=list(sprache.SPRACHEN.values()),
                          state="readonly", width=9)
        lc.pack(side="right", padx=(0, 8))
        lc.bind("<<ComboboxSelected>>", lambda e: self.sprache_wechseln())
        self.env_lbl = ttk.Label(top, text="")
        self.env_lbl.pack(side="right", padx=6)

        # ---- Status des Steuergeraets
        info = ttk.Frame(self, padding=(8, 0, 8, 4))
        info.pack(fill="x")
        self.dev_info = ttk.Label(info, text="", style="Hint.TLabel", wraplength=1240, justify="left")
        self.dev_info.pack(anchor="w")
        line = ttk.Frame(info)
        line.pack(fill="x")
        self.rw_info = ttk.Label(line, text="")
        self.rw_info.pack(side="left")
        ttk.Label(line, text="   |   ").pack(side="left")
        self.ecu_info = ttk.Label(line, text="")
        self.ecu_info.pack(side="left")
        self.reason = ttk.Label(info, text="", style="Warn.TLabel", wraplength=1240, justify="left")
        self.reason.pack(anchor="w")

        pw = ttk.PanedWindow(self, orient="vertical")
        pw.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.nb = ttk.Notebook(pw)
        pw.add(self.nb, weight=3)

        def tab(title):
            f = ttk.Frame(self.nb, padding=10)
            self.nb.add(f, text=f"  {title}  ")
            return f

        def zeile(parent, r, text, cmd, desc, width=24):
            b = ttk.Button(parent, text=text, command=cmd, width=width)
            b.grid(row=r, column=0, sticky="w", pady=2)
            ttk.Label(parent, text=desc, style="Hint.TLabel", wraplength=440,
                      justify="left").grid(row=r, column=1, sticky="w", padx=(10, 0))
            return b

        # ---- Reiter 1: Diagnose
        t = tab("Diagnose")
        dg = ttk.LabelFrame(t, text="K-Line, normale Sitzung - kein Login, kein Zaehler im EEPROM", padding=8)
        dg.pack(anchor="nw", fill="x")
        self.b_ident = zeile(dg, 0, "Identifikation", lambda: self.diag("ident"),
                             "Teilenummer, Softwareversion, Bosch-Nummern, Flash-Status (Flags/Logins/Programmierungen)")
        self.b_dtc = zeile(dg, 1, "Fehlerspeicher lesen", lambda: self.diag("fehler"), "")
        self.b_clr = zeile(dg, 2, "Fehlerspeicher loeschen ...", self.diag_clear, "zeigt vorher und nachher")
        self.b_eep = zeile(dg, 3, "EEPROM lesen (OBD)", lambda: self.diag("eeprom"),
                           "MED7: Spiegel 0x600000; 4MV: 95080-RAM-Spiegel 0x0E446C (0x000-0x395 inkl. WFS3/PIN, ohne Login)")
        self.b_baud = zeile(dg, 4, "Baudrate suchen (K-Line, roh)", lambda: self.diag("baudsuche"),
                            "findet die K-Line-Baudrate des Steuergeraets (z.B. 4MV), ca. 1 min")

        # ---- Reiter 2: Sichern
        t = tab("Lesen / Sichern")
        row = ttk.Frame(t)
        row.pack(fill="x")
        ob = ttk.LabelFrame(row, text="Ueber OBD (Bootloader-Login)", padding=8)
        ob.pack(side="left", fill="both", expand=True)
        self.b_read = zeile(ob, 0, "Flash lesen", self.obd_read,
                            "MED7: Login setzt EEPROM 0x1E8 Bit 7 und zaehlt 0x1E9 hoch; 4MV: 512 KB (am Tisch mit Direkteinstieg)", width=18)
        self.erzw = tk.BooleanVar(value=False)      # MED7: nach dem Lesen abschliessen (Bit 7 weg, 0x1EA +1)
        self.c_erzw = ttk.Checkbutton(ob, text="danach abschliessen: Bit 7 loeschen (Programmierungen +1)",
                                      variable=self.erzw)
        self.c_erzw.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.direkt = tk.BooleanVar(value=False)    # 4MV: Boot4MV-Direkteinstieg beim Einschalten (ohne WFS)
        self.c_direkt = ttk.Checkbutton(ob, text="4MV Tisch-Bootloader: beim Einschalten direkt einsteigen (ohne WFS)",
                                        variable=self.direkt)
        self.c_direkt.grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))
        bm = ttk.LabelFrame(row, text="Im Bootmode (ME7BootTool)", padding=8)
        bm.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self.b_bread = zeile(bm, 0, "Flash lesen", self.boot_read, "kompletter Flash inkl. Bootbereich", width=18)
        self.b_beread = zeile(bm, 1, "EEPROM lesen", self.boot_eeprom_read, "95040, vollstaendig", width=18)
        ttk.Label(bm, text=BOOT_HINWEIS, style="Hint.TLabel", wraplength=520,
                  justify="left").grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        of = ttk.LabelFrame(t, text="Originale (schreibgeschuetzt: Dumps, SGOs, EEPROMs)", padding=6)
        of.pack(fill="both", expand=True, pady=(8, 0))
        self.orig = ttk.Treeview(of, columns=("art", "groesse", "sha", "datei"), show="headings", height=4)
        for c, tt, w in (("art", "Art", 110), ("groesse", "Byte", 80), ("sha", "SHA-256", 140), ("datei", "Datei", 560)):
            self.orig.heading(c, text=tt)
            self.orig.column(c, width=w, anchor="w")
        self.orig.pack(side="left", fill="both", expand=True)
        obb = ttk.Frame(of)
        obb.pack(side="left", fill="y", padx=(6, 0))
        self.b_import = ttk.Button(obb, text="Importieren ...", command=self.do_import)
        self.b_oshow = ttk.Button(obb, text="Anzeigen", command=self.show_original)
        self.b_oexport = ttk.Button(obb, text="Exportieren ...", command=lambda: self.exportieren("o"))
        self.b_oweg = ttk.Button(obb, text="Entfernen ...", command=lambda: self.entfernen("o"))
        for b in (self.b_import, self.b_oshow, self.b_oexport, self.b_oweg):
            b.pack(fill="x", pady=1)
        self.orig.bind("<<TreeviewSelect>>", lambda e: self.update_buttons())
        self.orig.bind("<Double-1>", lambda e: self.show_original() if len(self.orig_selected()) == 1 else None)

        # ---- Reiter 3: Staende und Flashen
        t = tab("Staende & Flashen (OBD)")
        sf = ttk.Frame(t)
        sf.pack(fill="both", expand=True)
        self.stv = ttk.Treeview(sf, columns=("name", "basis", "aend", "pruef", "sgo", "flash", "notiz"),
                                show="headings", height=6, selectmode="extended")
        for c, tt, w in (("name", "Name", 170), ("basis", "Basis", 50), ("aend", "Aend.", 50),
                         ("pruef", "Pruefsumme", 210), ("sgo", "SGO", 160), ("flash", "geflasht", 60),
                         ("notiz", "Notiz", 260)):
            self.stv.heading(c, text=tt)
            self.stv.column(c, width=w, anchor="w")
        self.stv.pack(side="left", fill="both", expand=True)
        self.stv.bind("<<TreeviewSelect>>", lambda e: self.update_buttons())
        sb = ttk.Frame(sf)
        sb.pack(side="left", fill="y", padx=(6, 0))
        self.b_new = ttk.Button(sb, text="Neuer Stand ...", command=self.new_stand)
        self.b_sgo = ttk.Button(sb, text="SGO bauen", command=self.build_sgo)
        self.b_diff = ttk.Button(sb, text="2 vergleichen", command=self.do_diff)
        self.b_show = ttk.Button(sb, text="Details", command=self.show_stand)
        self.b_fix = ttk.Button(sb, text="Summe korrigieren ...", command=self.fix_checksum)
        self.b_sexport = ttk.Button(sb, text="Exportieren ...", command=lambda: self.exportieren("s"))
        self.b_sweg = ttk.Button(sb, text="Entfernen ...", command=lambda: self.entfernen("s"))
        for b in (self.b_new, self.b_sgo, self.b_diff, self.b_show, self.b_fix, self.b_sexport, self.b_sweg):
            b.pack(fill="x", pady=1)
        fl = ttk.LabelFrame(t, text="Ueber OBD flashen (Werkstattweg: SGO, Bootbereich bleibt unberuehrt)", padding=8)
        fl.pack(fill="x", pady=(8, 0))
        self.sel_info = ttk.Label(fl, text="", style="Head.TLabel")
        self.sel_info.grid(row=0, column=0, columnspan=6, sticky="w", pady=(0, 4))
        self.b_dry = ttk.Button(fl, text="Trockenlauf", command=lambda: self.obd_flash(dry=True))
        self.b_flash = ttk.Button(fl, text="Gewaehlten Stand flashen ...", command=self.obd_flash)
        self.b_dry.grid(row=1, column=0, sticky="w")
        self.b_flash.grid(row=1, column=1, sticky="w", padx=4)
        ttk.Label(fl, text="Modus").grid(row=1, column=2, sticky="e", padx=(16, 4))
        self.modus = tk.StringVar(value="sicher")
        self.c_modus = ttk.Combobox(fl, textvariable=self.modus, values=["sicher", "schnell"],
                                    state="readonly", width=8)
        self.c_modus.grid(row=1, column=3, sticky="w")
        self.pruefen = tk.BooleanVar(value=False)   # Kontroll-Lesen: weiterer Login, setzt Flag/Zaehler
        self.c_pruef = ttk.Checkbutton(fl, text="danach zuruecklesen (weiterer Login)", variable=self.pruefen)
        self.c_pruef.grid(row=1, column=4, sticky="w", padx=(16, 0))
        self.b_sgofile = ttk.Button(fl, text="SGO-Datei flashen ...", command=self.obd_flash_file)
        self.b_back = ttk.Button(fl, text="Original zurueck ...", command=self.obd_back)
        self.b_sgofile.grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.b_back.grid(row=2, column=1, sticky="w", padx=4, pady=(6, 0))
        self.c_direkt_fl = ttk.Checkbutton(fl, text="4MV Tisch-Bootloader: beim Einschalten direkt einsteigen (ohne WFS)",
                                           variable=self.direkt)
        self.c_direkt_fl.grid(row=2, column=2, columnspan=3, sticky="w", padx=(16, 0), pady=(6, 0))

        # ---- Reiter 4: Experte
        t = tab("Experte")
        ttk.Label(t, text="Hier wird ohne die Sicherungen des Werkstattwegs geschrieben. Inhalt, Pruefsummen und "
                          "Rueckweg verantwortest du selbst - der Bootmode ist das Fallnetz.",
                  style="Warn.TLabel", wraplength=1100, justify="left").pack(anchor="w", pady=(0, 6))
        ex = ttk.LabelFrame(t, text="OBD", padding=8)
        ex.pack(fill="x")
        self.b_binobd = zeile(ex, 0, "BIN ueber OBD ...", self.obd_bin,
                              "komplette BIN; nur Aenderungen oder alles; Pruefsumme abbrechen/korrigieren/ohne; "
                              "Experte+: Ident per Chip-Erase")
        bw = ttk.LabelFrame(t, text="Bootmode schreiben", style="Danger.TLabelframe", padding=8)
        bw.pack(fill="x", pady=(8, 0))
        self.b_bwrite = zeile(bw, 0, "Gewaehlten Stand schreiben ...", self.boot_write,
                              "kompletter Flash inkl. Bootbereich, danach Rueckleseprobe (Stand im Reiter "
                              "'Staende & Flashen' waehlen)", width=28)
        self.b_bfile = zeile(bw, 1, "BIN-Datei schreiben ...", self.boot_write_file,
                             "komplette 1-MB-Datei, wird als Stand abgelegt", width=28)
        self.b_bewrite = zeile(bw, 2, "EEPROM schreiben ...", self.boot_eeprom_write,
                               "Flash-Status (Flags/Logins/Programmierungen) setzen oder EEPROM-Datei; vorher "
                               "Sicherung, danach Rueckleseprobe", width=28)
        ttk.Label(bw, text=BOOT_HINWEIS, style="Hint.TLabel", wraplength=1000,
                  justify="left").grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # ---- Reiter 5: SGO & Pruefsummen (4MV & MED7.5.11, ohne Steuergeraet nutzbar)
        t = tab("SGO & Pruefsummen")
        ttk.Label(t, text="Einzelwerkzeuge fuer 4MV und MED7.5.11 (funktionieren auch ohne angeschlossenes Steuergeraet).",
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 6))

        # 5a: SGO -> BIN entpacken
        f_ent = ttk.LabelFrame(t, text="SGO -> BIN (entpacken)", padding=8)
        f_ent.pack(fill="x", pady=(0, 6))
        self.wkz_sgo_in = tk.StringVar()
        self.wkz_basis_in = tk.StringVar()
        ttk.Label(f_ent, text="SGO-Datei:").grid(row=0, column=0, sticky="w")
        ttk.Entry(f_ent, textvariable=self.wkz_sgo_in, width=68).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f_ent, text="Waehlen ...", command=lambda: self.wkz_sgo_in.set(
            ask_open(parent=self, title="SGO-Datei waehlen",
                     filetypes=[("SGO", "*.sgo *.SGO"), ("alle", "*")]) or self.wkz_sgo_in.get()
        )).grid(row=0, column=2, padx=(0, 4))
        ttk.Button(f_ent, text="SGO-Info", command=self.wkz_sgo_info).grid(row=0, column=3, padx=(0, 4))
        ttk.Button(f_ent, text="Als BIN entpacken ...", command=self.wkz_sgo_entpacken).grid(row=0, column=4)
        ttk.Label(f_ent, text="Basis-BIN (optional):").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(f_ent, textvariable=self.wkz_basis_in, width=68).grid(row=1, column=1, sticky="ew", padx=6, pady=(4, 0))
        ttk.Button(f_ent, text="Waehlen ...", command=lambda: self.wkz_basis_in.set(
            ask_open(parent=self, title="Basis-BIN fuer Bootbereich (optional)",
                     filetypes=[("Flash-BIN", "*.bin *.BIN *.ori"), ("alle", "*")]) or self.wkz_basis_in.get()
        )).grid(row=1, column=2, padx=(0, 4), pady=(4, 0))
        ttk.Button(f_ent, text="Leeren", command=lambda: self.wkz_basis_in.set("")).grid(row=1, column=3, pady=(4, 0))
        ttk.Label(f_ent, text="optional: uebernimmt Bootbereich (0x0000-0x3FFF / 0x0000-0xFFFF) statt FF",
                  style="Hint.TLabel").grid(row=2, column=1, columnspan=4, sticky="w", padx=6, pady=(2, 0))
        f_ent.columnconfigure(1, weight=1)

        # 5b: BIN -> SGO bauen
        f_bau = ttk.LabelFrame(t, text="BIN -> SGO (bauen)", padding=8)
        f_bau.pack(fill="x", pady=(0, 6))
        self.wkz_bin_in = tk.StringVar()
        self.wkz_tmpl_in = tk.StringVar()
        self.wkz_bau_prof = tk.StringVar(value="auto")
        self.wkz_bau_fix = tk.BooleanVar(value=False)
        ttk.Label(f_bau, text="Flash-BIN:").grid(row=0, column=0, sticky="w")
        ttk.Entry(f_bau, textvariable=self.wkz_bin_in, width=68).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f_bau, text="Waehlen ...", command=lambda: self.wkz_bin_in.set(
            ask_open(parent=self, title="Flash-BIN waehlen (512 KB 4MV / 1 MB MED7)",
                     filetypes=[("Flash-BIN", "*.bin *.BIN *.ori"), ("alle", "*")]) or self.wkz_bin_in.get()
        )).grid(row=0, column=2, padx=(0, 4))
        ttk.Combobox(f_bau, textvariable=self.wkz_bau_prof, values=["auto", "4mv", "med7", "me7"],
                     state="readonly", width=7).grid(row=0, column=3, padx=(0, 4))
        ttk.Button(f_bau, text="Als SGO bauen ...", command=self.wkz_sgo_bauen).grid(row=0, column=4)
        ttk.Label(f_bau, text="Beispiel-SGO (optional):").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(f_bau, textvariable=self.wkz_tmpl_in, width=68).grid(row=1, column=1, sticky="ew", padx=6, pady=(4, 0))
        ttk.Button(f_bau, text="Waehlen ...", command=lambda: self.wkz_tmpl_in.set(
            ask_open(parent=self, title="Beispiel-/Vorlage-SGO waehlen (optional)",
                     filetypes=[("SGO", "*.sgo *.SGO"), ("alle", "*")]) or self.wkz_tmpl_in.get()
        )).grid(row=1, column=2, padx=(0, 4), pady=(4, 0))
        ttk.Button(f_bau, text="Leeren", command=lambda: self.wkz_tmpl_in.set("")).grid(row=1, column=3, pady=(4, 0))
        ttk.Checkbutton(f_bau, text="Pruefsummen vor dem SGO-Bau korrigieren (sonst nur pruefen)",
                        variable=self.wkz_bau_fix).grid(row=2, column=1, columnspan=4, sticky="w", padx=6, pady=(4, 0))
        ttk.Label(f_bau, text="Mit Beispiel-SGO werden Kopf, SA2 und Layout direkt uebernommen. Ohne Beispiel-SGO "
                              "wird fuer 4MV und MED7.5.11 die eingebaute Vorlage genutzt (mit Hinweis).",
                  style="Hint.TLabel", wraplength=900, justify="left").grid(row=3, column=1, columnspan=4, sticky="w", padx=6)
        f_bau.columnconfigure(1, weight=1)

        # 5c: Pruefsummen pruefen & korrigieren
        f_cs = ttk.LabelFrame(t, text="Pruefsummen pruefen & korrigieren (4MV & MED7.5.11)", padding=8)
        f_cs.pack(fill="x")
        self.wkz_cs_in = tk.StringVar()
        self.wkz_cs_prof = tk.StringVar(value="auto")
        self.wkz_cs_boot = tk.BooleanVar(value=False)
        ttk.Label(f_cs, text="Datei (BIN / SGO):").grid(row=0, column=0, sticky="w")
        ttk.Entry(f_cs, textvariable=self.wkz_cs_in, width=68).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f_cs, text="Waehlen ...", command=lambda: self.wkz_cs_in.set(
            ask_open(parent=self, title="BIN oder SGO zur Pruefsummen-Pruefung waehlen",
                     filetypes=[("Flash/SGO", "*.bin *.BIN *.ori *.sgo *.SGO"), ("alle", "*")]) or self.wkz_cs_in.get()
        )).grid(row=0, column=2, padx=(0, 4))
        ttk.Combobox(f_cs, textvariable=self.wkz_cs_prof, values=["auto", "4mv", "med7", "me7"],
                     state="readonly", width=7).grid(row=0, column=3, padx=(0, 4))
        ttk.Button(f_cs, text="Pruefen", command=self.wkz_cs_pruefen).grid(row=0, column=4, padx=(0, 4))
        ttk.Button(f_cs, text="Korrigieren & speichern ...", command=self.wkz_cs_korrigieren).grid(row=0, column=5)
        ttk.Checkbutton(f_cs, text="MED7: Bootbereich mit korrigieren (ROMSYS-Kopf & Boot-Header, nur fuer Bootmode / Chip-Erase)",
                        variable=self.wkz_cs_boot).grid(row=1, column=1, columnspan=5, sticky="w", padx=6, pady=(4, 0))
        ttk.Label(f_cs, text="4MV: App-ROM (0x7FFE8), Gesamt-ROM (0x7FFBE), Ueberwachung (0x7FFEC)  |  "
                             "MED7.5.11: 66 Multipoint, 2 MoF (0x142A6), Main-ROM (0xFFFE0), Boot-Header, ROMSYS.",
                  style="Hint.TLabel", wraplength=980, justify="left").grid(row=2, column=1, columnspan=5, sticky="w", padx=6)
        f_cs.columnconfigure(1, weight=1)

        # ---- Ausgabe
        lower = ttk.Frame(pw)
        pw.add(lower, weight=2)
        lt = ttk.Frame(lower)
        lt.pack(fill="x", pady=(4, 0))
        ttk.Label(lt, text="Ausgabe", style="Head.TLabel").pack(side="left")
        self.b_stop = ttk.Button(lt, text="Abbrechen", command=self.stop, state="disabled")
        self.b_stop.pack(side="right")
        ttk.Button(lt, text="Leeren", command=lambda: self.out.delete("1.0", "end")).pack(side="right", padx=4)
        pf = ttk.Frame(lower)
        pf.pack(fill="x", pady=(2, 2))
        self.pbar = ttk.Progressbar(pf, orient="horizontal", mode="determinate", maximum=100)
        self.pbar.pack(side="left", fill="x", expand=True)
        self.plabel = ttk.Label(pf, text="", width=58, anchor="w")
        self.plabel.pack(side="left", padx=6)
        body = ttk.PanedWindow(lower, orient="horizontal")
        body.pack(fill="both", expand=True)
        self.plist = tk.Listbox(body, width=46, height=10, font=MONO, activestyle="none")
        body.add(self.plist, weight=1)
        of2 = ttk.Frame(body)
        body.add(of2, weight=3)
        self.out = tk.Text(of2, height=12, font=MONO, wrap="none")
        ys = ttk.Scrollbar(of2, orient="vertical", command=self.out.yview)
        self.out.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        self.out.pack(fill="both", expand=True)
        self.plan_n = 0
        self.plan_cur = 0
        self.plan_gesamt = False
        self.out.tag_configure("err", foreground="red")
        self.out.tag_configure("ok", foreground="green")
        self.out.tag_configure("warn", foreground="#b36b00")
        self.out.tag_configure("cmd", foreground="gray")
        uebersetze(self)

    def sprache_wechseln(self):
        neu = {v: k for k, v in sprache.SPRACHEN.items()}[self.lang.get()]
        if neu == sprache.aktuell():
            return
        if self.proc:
            mb.showwarning("Laeuft noch", "Es laeuft bereits eine Aktion.", parent=self)
            self.lang.set(sprache.SPRACHEN[sprache.aktuell()])
            return
        merk = dict(dev=self.dev.get(), port=self.port.get(), addr=self.addr.get(), verbose=self.verbose.get(),
                    kbaud=self.kbaud.get(),
                    modus=self.modus.get(), tab=self.nb.index("current"), log=self.out.get("1.0", "end-1c"))
        sprache.setzen(neu)
        for w in list(self.winfo_children()):
            w.destroy()
        self._build()
        self.dev.set(merk["dev"])
        self.port.set(merk["port"])
        self.addr.set(merk["addr"])
        self.verbose.set(merk["verbose"])
        self.kbaud.set(merk["kbaud"])
        self.modus.set(merk["modus"])
        self.out.insert("end", merk["log"])
        self.refresh_env()
        self.refresh_devices()
        self.nb.select(merk["tab"])

    # ------------------------------------------------------------------ Daten
    def refresh_env(self):
        self.env = umgebung.pruefen(pfade.APP_DIR)
        f, w = umgebung.zusammenfassung(self.env)
        self.env_lbl.config(text=f"{f} fehlt, {w} Warnung(en)" if f or w else "alles vorhanden",
                            foreground="red" if f else "#b36b00" if w else "green")
        ports = [d for d, _ in umgebung.serial_ports()]
        self.port_cb["values"] = ports
        if not self.port.get() and ports:
            self.port.set(ports[0])
        self.update_buttons()

    def env_ok(self, name):
        return any(p.name == name and p.status == "ok" for p in self.env)

    def refresh_devices(self):
        names = []
        if os.path.isdir(ROOT):
            names = sorted(n for n in os.listdir(ROOT) if os.path.exists(os.path.join(ROOT, n, "geraet.json")))
        self.dev_cb["values"] = names
        if self.dev.get() not in names:
            self.dev.set(names[0] if names else "")
        self.load_device()

    def load_device(self):
        keep = set(self.stv.selection()) if self.g and self.g.name == self.dev.get() else set()
        self.g = None
        for tv in (self.orig, self.stv):
            tv.delete(*tv.get_children())
        if self.dev.get():
            try:
                self.g = Geraet(ROOT, self.dev.get())
            except WerkstattError as e:
                self.log(str(e), "err")
        if not self.g:
            self.dev_info.config(text=f"Werkstatt: {ROOT}  (noch kein Steuergeraet angelegt)")
            self.rw_info.config(text="")
            self.ecu_info.config(text="")
            self.update_buttons()
            return
        p = self.g.profile
        self.dev_info.config(text=f"{p.title}  |  {p.hw_hint}  |  Bootbereich 0x{p.protected[0]:06X}-0x{p.protected[1]:06X}"
                                  f"  |  OBD-Flashen: {p.obd_flash}")
        try:
            ok, txt = self.g.rueckweg()
        except WerkstattError as e:
            ok, txt = False, str(e)
        self.rw_ok = ok
        fl, ee = self.g.backup_status()
        backup = ("Backup: Flash " + (fl["id"] if fl else "fehlt") + ", EEPROM " + (ee["id"] if ee else "fehlt"))
        self.rw_info.config(text=("Rueckweg: " if ok else "KEIN Rueckweg: ") + txt + "   |   " + backup,
                            foreground=("green" if fl and ee else "#b36b00") if ok else "red")
        im = self.g.meta.get("im_steuergeraet")
        unsure = im and str(im.get("stand", "")).startswith("UNSICHER")
        self.ecu_info.config(text=f"Im Steuergeraet: {im['stand']} (seit {im['seit']}, {im['methode']})" if im
                             else "Im Steuergeraet: unbekannt", foreground="red" if unsure else "black")
        for o in self.g.meta["originale"]:
            self.orig.insert("", "end", iid=o["id"], values=(o["art"], o["groesse"], o["sha256"][:16], f"{o['id']}  {o['datei']}"))
        for s in self.g.staende():
            self.stv.insert("", "end", iid=s["id"], values=(
                f"{s['id']} {s['name']}", s["basis"], len(s["aenderungen"]), cs_text(s),
                (s["sgo"] or {}).get("art", "-"), len(s["geflasht"]), s["notiz"]))
        keep &= set(self.stv.get_children())
        if keep:
            self.stv.selection_set(list(keep))
        self.update_buttons()

    def orig_selected(self):
        out = []
        for i in self.orig.selection() if self.g else ():
            try:
                out.append(self.g.original(i))
            except WerkstattError:
                pass
        return out

    def entfernen(self, wo):
        if self.proc:
            return
        if wo == "o":
            sel = self.orig_selected()
            ref = sel[0]["id"] if sel else None
        else:
            sel = self.selected()
            ref = sel[0]["id"] if sel else None
        if not ref:
            return
        try:
            art, rec, hin, warnungen = self.g.entfernen_pruefen(ref)
        except WerkstattError as e:
            mb.showerror("Entfernen", str(e), parent=self)
            return
        was = (f"Original {rec['id']}: {rec['datei']} ({rec['art']})" if art == "original"
               else f"Stand {rec['id']}: {rec['name']}")
        if hin:
            mb.showerror("Entfernen", was + "\n\n" + "\n".join(hin), parent=self)
            return
        text = was + ("\n\n" + "\n".join(warnungen) if warnungen else "") + "\n\nDie Datei wird endgueltig geloescht."
        if any("EINZIGE" in w_ for w_ in warnungen):
            if ConfirmWordDialog(self, "Entfernen", text, "LOESCHEN").run():
                self.run(["entfernen", self.g.name, ref], stdin_text="LOESCHEN\n")
        elif mb.askyesno("Entfernen", text + "\n\nWirklich entfernen?", parent=self):
            self.run(["entfernen", self.g.name, ref, "--ja"])

    def exportieren(self, wo):
        if wo == "o":
            sel = self.orig_selected()
            if not sel:
                return
            o = sel[0]
            als = "original"
            name = o["datei"].split("_", 1)[-1]
            if o["art"] in ("sgo", "sgo_fremd"):
                r = mb.askyesnocancel("Exportieren", "SGO als Flash-Abbild (BIN) entpacken?\n\n"
                                                     "Ja = BIN, Nein = SGO unveraendert", parent=self)
                if r is None:
                    return
                if r:
                    als, name = "bin", os.path.splitext(name)[0] + ".bin"
            ref = o["id"]
        else:
            sel = self.selected()
            if not sel:
                return
            s0 = sel[0]
            als, name = "bin", f"{self.g.name}_{s0['name']}.bin"
            if s0.get("sgo"):
                r = mb.askyesnocancel("Exportieren", "Als SGO speichern?\n\nJa = SGO, Nein = BIN (Flash-Abbild)",
                                      parent=self)
                if r is None:
                    return
                if r:
                    als, name = "sgo", f"{self.g.name}_{s0['name']}.sgo"
            ref = s0["id"]
        ziel = ask_save(parent=self, title="Exportieren", initialfile=name)
        if ziel:
            self.run(["export", self.g.name, ref, ziel, "--als", als])

    def selected(self):
        return [self.g.stand(i) for i in self.stv.selection()] if self.g else []

    def update_buttons(self):
        if not hasattr(self, "b_stop"):
            return
        g = self.g
        sel = self.selected() if g else []
        p = g.profile if g else None
        busy = self.proc is not None
        serial_ok = self.env_ok("pyserial")
        port_ok = bool(self.port.get())
        rw_ok = bool(g and getattr(self, "rw_ok", False))

        def st(btn, cond, why=None):
            btn.state(["!disabled"] if cond and not busy else ["disabled"])
            if not cond and why:
                reasons.append(why)

        reasons = []
        st(self.b_import, g, None)
        osel = self.orig_selected() if g else []
        st(self.b_oshow, len(osel) == 1, None)
        st(self.b_oexport, len(osel) == 1, None)
        st(self.b_oweg, len(osel) == 1 and not busy, None)
        st(self.b_sexport, len(sel) == 1, None)
        st(self.b_sweg, len(sel) == 1 and not busy, None)
        st(self.b_new, g and g.flash_originale(), "Neuer Stand: erst ein Flash-Original importieren")
        st(self.b_sgo, len(sel) == 1, None)
        st(self.b_diff, len(sel) == 2, None)
        st(self.b_show, len(sel) == 1, None)
        hw = serial_ok and port_ok
        if g and not serial_ok:
            reasons.append("pyserial fehlt: Hardware-Aktionen gesperrt")
        elif g and not port_ok:
            reasons.append("kein Port gewaehlt")
        st(self.b_read, g and hw and (p.key == "4mv" or p.obd_read_via == "med7diag"), None)
        st(self.b_fix, len(sel) == 1 and (sel[0].get("pruefsumme") or {}).get("ok") is False, None)
        has_sgo = len(sel) == 1 and bool(sel[0].get("sgo"))
        obd_w = bool(g and (p.obd_write or p.obd_write_experimental))
        st(self.b_dry, has_sgo and rw_ok, None)
        st(self.b_flash, obd_w and has_sgo and rw_ok and hw, None)
        st(self.b_back, obd_w and g and rw_ok and hw, None)
        st(self.b_sgofile, obd_w and g and rw_ok, None)
        if g and not obd_w:
            reasons.append(f"{p.key}: Schreiben nur im Bootmode")
        elif g and not p.obd_write:
            reasons.append(f"{p.key}: OBD-Flashen nur experimentell (Fallnetz Bootmode)")
        elif len(sel) == 1 and not has_sgo:
            reasons.append("Flashen: fuer den gewaehlten Stand erst 'SGO bauen'")
        if g and not rw_ok:
            reasons.append("Flashen gesperrt: kein Original-Flash als Rueckweg")
        boot_ok = bool(g and p.bootmode and hw and self.env_ok("ME7BootTool"))
        st(self.b_bread, boot_ok, None)
        st(self.b_beread, boot_ok and bool(p.boot_eeprom_cs), None)
        st(self.b_bewrite, boot_ok and bool(p.boot_eeprom_cs), None)
        for b in (self.b_ident, self.b_dtc, self.b_clr, self.b_baud):
            st(b, g and hw, None)
        st(self.b_eep, g and hw and p.key in ("med7", "me7", "4mv"), None)
        st(self.c_erzw, bool(g and p.abschluss_c5), None)
        st(self.c_direkt, bool(g and p.key == "4mv"), None)
        st(self.c_direkt_fl, bool(g and p.key == "4mv"), None)
        st(self.b_binobd, bool(g and p.ident_bereich and p.obd_write and rw_ok), None)
        st(self.b_bwrite, boot_ok and len(sel) == 1 and rw_ok, None)
        st(self.b_bfile, boot_ok and rw_ok, None)
        if g and p.bootmode and not self.env_ok("ME7BootTool"):
            reasons.append("Bootmode: ME7BootTool fehlt (siehe Umgebung)")
        if len(sel) == 1:
            s0 = sel[0]
            self.sel_info.config(text=f"Gewaehlt: {s0['id']} '{s0['name']}'"
                                      + ("" if s0.get("sgo") else "  -  noch keine SGO (erst 'SGO bauen')"))
        else:
            self.sel_info.config(text="Gewaehlt: -  (oben einen Stand waehlen)" if not sel else
                                 f"{len(sel)} Staende gewaehlt (zum Flashen genau einen)")
        self.b_stop.state(["!disabled"] if busy else ["disabled"])
        self.reason.config(text="   |   ".join(dict.fromkeys(reasons)))

    # ------------------------------------------------------------------ Ausfuehren
    def log(self, text, tag=None):
        self.out.insert("end", text + "\n", tag)
        self.out.see("end")

    def run(self, args, stdin_text=None, on_done=None):
        if self.proc:
            mb.showwarning("Laeuft noch", "Es laeuft bereits eine Aktion.", parent=self)
            return
        cmd = pfade.selbst("a2tool", *args)
        self.plist.delete(0, "end")
        self.pbar["value"] = 0
        self.plabel.config(text="")
        self.plan_n = self.plan_cur = 0
        self.plan_gesamt = False
        self.log("$ a2tool " + " ".join(args), "cmd")
        env = dict(os.environ, A2ECU_WERKSTATT=ROOT, PYTHONUNBUFFERED="1", PYTHONUTF8="1",
                   PYTHONIOENCODING="utf-8", A2ECU_SPRACHE=sprache.aktuell())
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     cwd=pfade.APP_DIR, env=env,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.on_done = on_done
        if stdin_text is not None:
            self.proc.stdin.write(stdin_text.encode())
        self.proc.stdin.close()
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self.update_buttons()

    def _reader(self, proc):
        buf = b""
        while True:
            ch = proc.stdout.read1(256) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
            if ch:
                buf += ch
            for kind, text in zeilen_zerlegen(buf, ende=not ch):
                if kind == "rest":
                    buf = text
                else:
                    self.q.put((kind, text.decode("utf-8", "replace")))
            if not ch:
                break
        self.q.put(("done", proc.wait()))

    def _pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind in ("line", "cr"):
                    self._progress(val)
                if kind == "line":
                    if self.out.tag_ranges("cr"):
                        self.out.delete("cr.first", "cr.last")
                        self.out.tag_remove("cr", "1.0", "end")
                    tag = "err" if "FEHLER" in val or "ERROR" in val or "Traceback" in val \
                        else "ok" if val.strip().startswith("OK") \
                        else "warn" if "WARN" in val else None
                    self.log(val, tag)
                elif kind == "cr":
                    if self.out.tag_ranges("cr"):
                        self.out.delete("cr.first", "cr.last")
                    self.out.insert("end", val + "\n", "cr")
                    self.out.see("end")
                elif kind == "done":
                    self.log(T(f"[Ende, Rueckgabe {val}]"), "ok" if val == 0 else "err")
                    if self.plan_n and val != 0 and self.plan_cur:
                        self._mark(self.plan_cur, "\u2717")
                    self.proc = None
                    cb, self.on_done = self.on_done, None
                    self.load_device()
                    if cb:
                        cb(val)
        except queue.Empty:
            pass
        self.after(100, self._pump)

    # ------------------------------------------------------------------ Fortschritt
    def _mark(self, i, sym):
        if 1 <= i <= self.plist.size():
            t = self.plist.get(i - 1)
            self.plist.delete(i - 1)
            self.plist.insert(i - 1, f"{sym} {t[2:]}")
            color = {"\u2713": "green", "\u25b6": "blue", "\u2717": "red"}.get(sym, "black")
            self.plist.itemconfig(i - 1, foreground=color)
            if sym == "\u25b6":
                self.plist.see(i - 1)

    def _progress(self, line):
        m = re.search(r"\[Plan (\d+)/(\d+)\] (.*)", line)
        if m:
            i, n = int(m.group(1)), int(m.group(2))
            if i == 1:
                self.plist.delete(0, "end")
                self.pbar["value"] = 0
                self.plan_cur, self.plan_gesamt = 0, False
            self.plan_n = n
            self.plist.insert("end", f"  {i:2d}/{n} {m.group(3)}")
            return
        m = re.search(r"\[(?:Schritt|Step) (\d+)/(\d+)\] (.*)", line)
        if m:
            i, n = int(m.group(1)), int(m.group(2))
            for k in range(1, i):
                if not self.plist.get(k - 1).startswith("\u2713"):
                    self._mark(k, "\u2713")
            self._mark(i, "\u25b6")
            self.plan_cur, self.plan_n = i, n
            self.plabel.config(text=f"Schritt {i}/{n}: {m.group(3)}"[:80])
            if not self.plan_gesamt:
                self.pbar["value"] = 100 * (i - 1) / n
            return
        m = re.search(r"\[(Fertig|Abbruch|Done|Aborted)\] ?(.*)", line)
        if m:
            if m.group(1) in ("Fertig", "Done"):
                for k in range(1, self.plist.size() + 1):
                    self._mark(k, "\u2713")
                self.pbar["value"] = 100
                self.plabel.config(text=f"Fertig: {m.group(2)}"[:80])
            else:
                self._mark(self.plan_cur, "\u2717")
                self.plabel.config(text=f"Abbruch: {m.group(2)}"[:80])
            return
        m = re.search(r"(?:Gesamt|Total)\s+(\d+) %", line)
        if m:
            self.plan_gesamt = True
            self.pbar["value"] = int(m.group(1))
            rest = re.search(r"(?:noch ca\.|approx\.)\s*([\d.]+) min", line)
            if rest and self.plan_cur:
                base = self.plabel.cget("text").split("  (")[0]
                self.plabel.config(text=f"{base}  (noch ca. {rest.group(1)} min)"[:90])
            return
        m = re.search(r"\(?\s*(\d{1,3})\s?%", line)
        if m and self.plan_n and not self.plan_gesamt and self.plan_cur:
            pct = min(int(m.group(1)), 100)
            self.pbar["value"] = 100 * (self.plan_cur - 1 + pct / 100) / self.plan_n

    def stop(self):
        if self.proc and mb.askyesno(
                "Abbrechen", "Laufende Aktion wirklich abbrechen?\n\nWaehrend des Loeschens oder Schreibens kann das "
                "Steuergeraet danach im Bootloader bleiben. Rueckweg: 'Original zurueck'.", parent=self):
            self.proc.terminate()

    def conn_args(self):
        a = ["--port", self.port.get()]
        if self.addr.get():
            a.append("--adressiert")
        if self.verbose.get():
            a.append("-v")
        if self.kbaud.get() != "auto":
            a += ["--kline-baud", self.kbaud.get()]
        return a

    # ------------------------------------------------------------------ Aktionen
    def new_device(self):
        r = NewDeviceDialog(self).run()
        if r:
            name, profil, notiz = r
            args = ["geraet", "anlegen", name, "--profil", profil] + (["--notiz", notiz] if notiz else [])
            self.run(args, on_done=lambda rc: (self.dev.set(name), self.refresh_devices()))

    def do_import(self):
        path = ask_open(parent=self, title="Original importieren (BIN, SGO, EEPROM)",
                                          filetypes=[("Flash/SGO/EEPROM", "*.bin *.BIN *.ori *.sgo *.SGO"), ("alle", "*")])
        if not path:
            return
        size = os.path.getsize(path)
        p = self.g.profile
        args = ["import", self.g.name, path]
        with open(path, "rb") as f:
            magic = f.read(17)
        if magic != b"SGML Object File\x00" and size not in (p.image_size, 512, 1024):
            if not mb.askyesno("Groesse", f"{size} Byte passt weder zu Flash ({p.image_size}) noch EEPROM.\n"
                                                  "Trotzdem als Flash importieren?", parent=self):
                return
            args += ["--art", "flash"]
        self.run(args)

    def new_stand(self):
        r = NewStandDialog(self, self.g).run()
        if r:
            self.run(r)

    def build_sgo(self):
        s = self.selected()[0]
        args = ["stand", "sgo", self.g.name, s["id"]]
        v = self.g.sgo_vorlage()
        p = self.g.profile
        belegt = bool(p.sgo_layout) and p.obd_write and p.obd_flash.startswith("belegt")
        if not belegt and (v and v["art"] == "sgo_fremd" or (p.key != "4mv" and not v)):
            if not mb.askyesno("Experimentell", "Fuer dieses Steuergeraet gibt es keine passende Original-SGO.\n"
                                                         "Eine neue Blockaufteilung erzeugen (EXPERIMENTELL)?", parent=self):
                return
            args.append("--experimentell")
        self.run(args)

    def do_diff(self):
        a, b = self.selected()
        self.run(["stand", "diff", self.g.name, a["id"], b["id"]])

    def show_stand(self):
        self.run(["stand", "zeige", self.g.name, self.selected()[0]["id"]])

    def show_original(self):
        osel = self.orig_selected()
        if len(osel) != 1:
            return
        o = osel[0]
        pfad = os.path.join(self.g.root, "original", o["datei"])
        if o["art"] == "eeprom":
            self.run(["eeprom", "zeige", pfad])
        elif o["art"] in ("sgo", "sgo_fremd"):
            self.run(["sgo", "info", pfad])
        else:
            self.run(["pruefsumme", "pruefen", pfad, "--profil", self.g.profile.key])

    def _direkt_args(self):
        return ["--direkt"] if (self.g and self.g.profile.key == "4mv" and self.direkt.get()) else []

    def obd_read(self):
        direkt = bool(self._direkt_args())
        txt = ("4MV Tisch-Bootloader (--direkt): Steuergeraet erst AUS lassen, nach Klick auf Ja innerhalb von "
               "15 s einschalten (12 V / Zuendung an).\nGelesen wird direkt ueber Boot4MV r06 ohne WFS."
               if direkt else
               "Zuendung an, Motor aus.\nGelesen wird ueber den Bootloader (Programmier-Session, Login). "
               "Danach Zuendung aus/an.")
        erzw = bool(self.g.profile.abschluss_c5 and self.erzw.get())
        if self.g.profile.abschluss_c5:
            txt += ("\n\nMED7: der Login setzt EEPROM 0x1E8 Bit 7 (Flash-Inhalt bleibt unveraendert). "
                    + ("Danach wird abgeschlossen: Bit 7 wird geloescht, 0x1EA (Programmierungen) zaehlt +1."
                       if erzw else "Bit 7 bleibt bis zur naechsten Programmierung ('Lesen: Bit 7 loeschen' "
                                    "schliesst danach ab)."))
        if mb.askyesno("Flash lesen", txt + "\n\nStarten?", parent=self):
            self.run(["obd", "lesen", self.g.name] + (["--abschluss-erzwingen"] if erzw else [])
                     + self._direkt_args() + self.conn_args())

    # Pruefsummen / Bootbereich: Rueckfragen im Fenster, a2tool bekommt dann die Flags
    def write_gates(self, img):
        """Gibt die Zusatzflags zurueck oder None bei Abbruch."""
        flags = []
        cs = self.g.pruefe(img)
        if cs["ok"] is False:
            text = ("Die Pruefsumme STIMMT NICHT:\n" + cs["text"] + "\n" + "\n".join(cs["fehler"][:6]) +
                    "\n\nMit falscher Pruefsumme startet das Steuergeraet evtl. nicht. Besser vorher "
                    "'Pruefsumme korrigieren'.\nTrotzdem schreiben?")
            if not ConfirmWordDialog(self, "Pruefsumme falsch", text, "TROTZDEM").run():
                return None
            flags.append("--pruefsumme-falsch-ok")
        elif cs["ok"] is None:
            if not mb.askyesno("Pruefsumme", f"Pruefsumme nicht pruefbar ({cs['text']}).\nWeiter?", parent=self):
                return None
        return flags

    def boot_gate(self, img):
        n = self.g.bootbereich_abweichung(img)
        if not n:
            return []
        p = self.g.profile
        text = (f"ACHTUNG: Der Bootbereich 0x{p.protected[0]:06X}-0x{p.protected[1]:06X} weicht in {n} Byte "
                "vom Original ab.\nEin fehlerhafter Bootbereich kann das Steuergeraet unbrauchbar machen; "
                "dann hilft nur noch Bootmode.\n\nBootbereich wirklich ueberschreiben?")
        return ["--bootloader-ok"] if ConfirmWordDialog(self, "Bootbereich", text, "BOOTLOADER").run() else None

    def fix_checksum(self):
        s = self.selected()[0]
        c = s.get("pruefsumme") or {}
        if mb.askyesno("Pruefsumme korrigieren",
                               f"Stand {s['id']} '{s['name']}': {c.get('text', '')}\n\n"
                               "Korrigierte Kopie als NEUEN Stand anlegen? Der Stand selbst bleibt unveraendert.",
                               parent=self):
            self.run(["stand", "korrigieren", self.g.name, s["id"], "--ja"])

    def obd_flash(self, dry=False):
        s = self.selected()[0]
        args = ["obd", "flashen", self.g.name, s["id"], "--modus", self.modus.get()]
        p = self.g.profile
        exp = ("EXPERIMENTELL" in (s.get("sgo") or {}).get("art", "") or p.obd_flash.startswith("teilweise")
               or not p.obd_write)
        if exp:
            if not dry and not mb.askyesno(
                    "Experimentell", "Der OBD-Ablauf fuer dieses Steuergeraet ist nicht vollstaendig belegt.\n"
                    + (p.obd_flash + "\n" if not p.obd_write else "")
                    + "\nNur mit Fallnetz (Bootmode) fortfahren?", parent=self):
                return
            args.append("--experimentell")
        if dry:
            self.run(args + ["--trocken"])
            return
        text = (f"Steuergeraet {self.g.name} ({self.g.profile.title})\nStand {s['id']} '{s['name']}', "
                f"SHA {s['sha256'][:16]}\nSGO: {s['sgo']['art']}\n\nDer Programmbereich wird geloescht und neu "
                + ("beschrieben.\n4MV Tisch-Bootloader (--direkt): Steuergeraet erst AUS lassen, nach Bestaetigung "
                   "innerhalb von 15 s einschalten (12 V an)."
                   if self._direkt_args() else "beschrieben. Zuendung an, Motor aus, Ladegeraet an der Batterie."))
        gates = self.write_gates(self.g.stand_image(s))
        if gates is None:
            return
        if ConfirmWordDialog(self, "Stand flashen", text, "FLASHEN").run():
            if self.pruefen.get():
                args.append("--pruefen")
            self.run(args + gates + self._direkt_args() + self.conn_args(), stdin_text="FLASHEN\n")

    def obd_bin(self):
        r = BinObdDialog(self, self.g).run()
        if not r:
            return
        path, ident, pol, trocken, schreiben, chip, erzw = r
        args = ["obd", "flashen", self.g.name, "--bin", path, "--ident", ident, "--pruefsumme", pol,
                "--modus", self.modus.get(), "--schreiben", schreiben] + (["--chiperase"] if chip else []) \
            + (["--abschluss-erzwingen"] if erzw else [])
        if trocken:
            self.run(args + ["--trocken"])
            return
        if not self.port.get() or not self.env_ok("pyserial"):
            mb.showerror("Port", "Kein Port gewaehlt oder pyserial fehlt.", parent=self)
            return
        if chip:
            text = (f"CHIP-ERASE: der GESAMTE Flash von {self.g.name} wird geloescht, auch Bootloader und "
                    f"Ident-Sicherung, und komplett aus {os.path.basename(path)} neu geschrieben.\n\n"
                    "Bricht die Verbindung danach ab, laesst sich das Steuergeraet NUR NOCH IM BOOTMODE flashen.\n"
                    "Zuendung an, Motor aus, Ladegeraet an der Batterie.")
            wort = "CHIPERASE"
        else:
            text = (f"Komplette BIN {os.path.basename(path)} ueber OBD auf {self.g.name}.\n"
                    f"Ident: {ident}, Schreiben: {schreiben}, Pruefsumme: {pol}.\n"
                    "Zuendung an, Motor aus, Ladegeraet an der Batterie.")
            wort = "EXPERTE"
        if ConfirmWordDialog(self, "Experte: BIN ueber OBD", text, wort).run():
            self.run(args + self.conn_args(), stdin_text=wort + "\n")

    def diag(self, aktion):
        self.run(["diag", aktion, self.g.name] + self.conn_args())

    def diag_clear(self):
        if mb.askyesno("Fehlerspeicher loeschen",
                               "Fehlerspeicher wirklich loeschen?\nDie Eintraege werden vorher angezeigt und "
                               "stehen danach im Ausgabefenster.", parent=self):
            self.run(["diag", "loeschen", self.g.name, "--ja"] + self.conn_args())

    def obd_flash_file(self):
        path = ask_open(parent=self, title="SGO-Datei flashen",
                                          filetypes=[("SGO", "*.sgo *.SGO"), ("alle", "*")])
        if not path:
            return
        try:
            img, x, _ = self.g.sgo_bild(path)
        except (WerkstattError, ValueError) as e:
            mb.showerror("SGO-Datei", str(e), parent=self)
            return
        p = self.g.profile
        bl = "\n".join(f"  0x{b.start:06X}-0x{b.end:06X}" for b in x.blocks)
        args = ["obd", "flashen", self.g.name, "--sgo", path, "--modus", self.modus.get()]
        if not p.obd_write:
            args.append("--experimentell")
        r = mb.askyesnocancel(
            "SGO-Datei", f"{os.path.basename(path)}\n{x.name}, Bloecke:\n{bl}\n\n"
            "Erst einen Trockenlauf gegen das simulierte Steuergeraet machen?\n"
            "Ja = Trockenlauf, Nein = jetzt echt flashen", parent=self)
        if r is None:
            return
        if r:
            self.run(args + ["--trocken"])
            return
        if not self.port.get() or not self.env_ok("pyserial"):
            mb.showerror("Port", "Kein Port gewaehlt oder pyserial fehlt.", parent=self)
            return
        if not p.obd_write and not mb.askyesno(
                "Experimentell", p.obd_flash + "\n\nNur mit Fallnetz (Bootmode) fortfahren?", parent=self):
            return
        gates = self.write_gates(img)
        if gates is None:
            return
        text = (f"Steuergeraet {self.g.name} ({p.title})\nSGO-Datei {os.path.basename(path)}\n\n"
                "Die Bloecke werden geloescht und neu beschrieben. Zuendung an, Motor aus, Ladegeraet an der Batterie.")
        if ConfirmWordDialog(self, "SGO-Datei flashen", text, "FLASHEN").run():
            if self.pruefen.get():
                args.append("--pruefen")
            self.run(args + gates + self._direkt_args() + self.conn_args(), stdin_text="FLASHEN\n")

    def obd_back(self):
        args = ["obd", "zurueck", self.g.name, "--modus", self.modus.get()]
        if self.g.profile.key != "4mv":
            args.append("--experimentell")
        if ConfirmWordDialog(self, "Original zurueckspielen",
                             f"Das Original von {self.g.name} wird per OBD zurueckgespielt.", "FLASHEN").run():
            self.run(args + self._direkt_args() + self.conn_args(), stdin_text="FLASHEN\n")

    def boot_read(self):
        if mb.askyesno("Bootmode", BOOT_HINWEIS + "\n\nBootmode aktiv?", parent=self):
            self.run(["boot", "lesen", self.g.name, "--port", self.port.get()])

    def boot_eeprom_read(self):
        if mb.askyesno("Bootmode: EEPROM lesen", BOOT_HINWEIS + "\n\nBootmode aktiv?", parent=self):
            self.run(["boot", "eeprom-lesen", self.g.name, "--port", self.port.get()])

    def boot_eeprom_write(self):
        r = EepromBootDialog(self, self.g).run()
        if not r:
            return
        args, text = r
        if ConfirmWordDialog(self, "Bootmode: EEPROM schreiben", BOOT_HINWEIS + "\n\n" + text, "EEPROM").run():
            self.run(["boot", "eeprom-schreiben", self.g.name] + args + ["--port", self.port.get()],
                     stdin_text="EEPROM\n")

    def boot_write(self):
        s = self.selected()[0]
        img = self.g.stand_image(s)
        self._boot_write(img, ["boot", "schreiben", self.g.name, s["id"]], f"Stand {s['id']} '{s['name']}'")

    def boot_write_file(self):
        path = ask_open(parent=self, title="Komplettes Flash-Image schreiben (BIN/SGO)",
                                          filetypes=[("Flash/SGO", "*.bin *.BIN *.ori *.sgo *.SGO"), ("alle", "*")])
        if not path:
            return
        try:
            img = self.g._load_foreign(path)
        except (WerkstattError, ValueError) as e:
            mb.showerror("Datei", str(e), parent=self)
            return
        self._boot_write(img, ["boot", "schreiben", self.g.name, "--datei", path],
                         f"Datei {os.path.basename(path)} (wird als Stand abgelegt)")

    def _boot_write(self, img, args, was):
        gates = self.write_gates(img)
        if gates is None:
            return
        b = self.boot_gate(img)
        if b is None:
            return
        text = (f"Bootmode: der KOMPLETTE Flash von {self.g.name} inkl. Bootbereich wird geloescht und mit {was} "
                f"beschrieben, danach zurueckgelesen.\nBootbereich: {'GEAENDERT' if b else 'wie Original'}\n"
                "Ident-Bereich (Seriennummer/Ident): bleibt der dieses Steuergeraets (aus dem Original)")
        if ConfirmWordDialog(self, "Bootmode schreiben", text, "SCHREIBEN").run():
            self.run(args + gates + b + ["--port", self.port.get()], stdin_text="SCHREIBEN\n")

    # ------------------------------------------------------------------ SGO & Pruefsummen (Einzelwerkzeuge)
    def _wkz_lade_bild(self, path, prof_wahl="auto"):
        """Laedt BIN oder SGO, erkennt Profil ('auto') und dreht 16-Bit wortgetauschte 4MV-Dumps."""
        with open(path, "rb") as f:
            raw = f.read()
        ist_sgo = raw[:17] == sgomod.MAGIC
        if ist_sgo:
            x = sgomod.Sgo.parse(raw)
            pk = profiles.guess_from_sgo(x) if prof_wahl == "auto" else prof_wahl
            p = profiles.get(pk)
            data = bytes(x.image(p.image_base, p.image_size))
            return p, data, True
        if prof_wahl != "auto":
            p = profiles.get(prof_wahl)
        else:
            p = next((pr for pr in profiles.PROFILES.values() if len(raw) == pr.image_size), None)
            if p is None:
                raise ValueError(f"Profil fuer {len(raw)} Byte unklar - bitte Profil manuell waehlen")
        if p.key == "4mv" and b"AMERLL IoBtoM4" in raw:
            raw = bytes(b for i in range(0, len(raw), 2) for b in (raw[i + 1], raw[i]))
            self.log("  Hinweis: 16-Bit wortgetauschtes 4MV-Leseformat erkannt und gedreht", "warn")
        if len(raw) != p.image_size:
            raise ValueError(f"Datei hat {len(raw)} Byte, {p.key} erwartet {p.image_size} Byte")
        return p, raw, False

    def _wkz_cs_ausgeben(self, p, cs):
        tag = "ok" if cs["ok"] is True else "err" if cs["ok"] is False else "warn"
        self.log(f"  Pruefsumme ({p.key}): {cs['text']}", tag)
        bloecke = cs.get("bloecke") or []
        if p.key == "4mv":
            for b in bloecke:
                st = "OK" if b["ok"] else "FALSCH"
                self.log(f"    [{st:6s}] {b['name']} @ 0x{b['addr']:05X}: "
                         f"{b['ist']:04X}/{b['ist_inv']:04X} (Soll {b['soll']:04X}/{b['soll_inv']:04X})",
                         "ok" if b["ok"] else "err")
        elif bloecke:
            # MED7.5.11: immer die wichtigen Sonderbloecke (Boot, MoF, Main-ROM, ROMSYS) + alle falschen zeigen
            for b in bloecke:
                if not b["ok"] or b["gruppe"] != "multipoint":
                    st = "OK" if b["ok"] else "FALSCH"
                    if "ist_inv" in b:
                        self.log(f"    [{st:6s}] {b['name']} @ 0x{b['addr']:05X}: "
                                 f"{b['ist']:08X} (Soll {b['soll']:08X})", "ok" if b["ok"] else "err")
                    else:
                        self.log(f"    [{st:6s}] {b['name']} @ 0x{b['addr']:05X}: "
                                 f"{b['ist']:08X} (Soll {b['soll']:08X})", "ok" if b["ok"] else "err")

    def wkz_sgo_info(self):
        path = self.wkz_sgo_in.get().strip()
        if not path:
            mb.showinfo("SGO-Info", "Bitte zuerst eine SGO-Datei waehlen.", parent=self)
            return
        try:
            x = sgomod.Sgo.load(path)
            pk = profiles.guess_from_sgo(x)
            self.log(f"== SGO-Info: {os.path.basename(path)} ==", "cmd")
            self.log(f"  Name: {x.name}   Version: {x.version}   Profil (geschaetzt): {pk}")
            self.log(f"  SA2 ({len(x.sa2)} Byte): {x.sa2.hex(' ')}")
            try:
                self.log(f"  SA2-Test: Seed 12345678 -> Key {sa2.run(x.sa2, 0x12345678):08X}")
            except sa2.Sa2Error as e:
                self.log(f"  WARN   SA2: {e}", "warn")
            for b in x.blocks:
                pl = x.plain(b)
                okc = sgomod.default_block_checksum(pl, b) == b.checksum
                self.log(f"  Block 0x{b.start:06X}-0x{b.end:06X} Format 0x{b.fmt:02X} "
                         f"Loeschen 0x{b.erase[0]:06X}-0x{b.erase[1]:06X} "
                         f"Summe {b.checksum:04X} {'ok' if okc else 'ABWEICHEND'}",
                         "ok" if okc else "err")
        except Exception as e:
            mb.showerror("SGO-Info", str(e), parent=self)

    def wkz_sgo_entpacken(self):
        path = self.wkz_sgo_in.get().strip()
        if not path:
            mb.showinfo("SGO entpacken", "Bitte zuerst eine SGO-Datei waehlen.", parent=self)
            return
        try:
            x = sgomod.Sgo.load(path)
            pk = profiles.guess_from_sgo(x)
            p = profiles.get(pk)
            img = bytearray(x.image(p.image_base, p.image_size))
            basis_pfad = self.wkz_basis_in.get().strip()
            if basis_pfad:
                bp, bdata, _ = self._wkz_lade_bild(basis_pfad, p.key)
                bs, be = bp.protected[0] - bp.image_base, bp.protected[1] - bp.image_base + 1
                img[bs:be] = bdata[bs:be]
            stem = os.path.splitext(os.path.basename(path))[0]
            dst = ask_save(parent=self, title="Entpackte BIN speichern",
                           initialfile=f"{stem}.bin", defaultextension=".bin",
                           filetypes=[("Flash-BIN", "*.bin"), ("alle", "*")])
            if not dst:
                return
            with open(dst, "wb") as f:
                f.write(img)
            self.log(f"== SGO -> BIN: {os.path.basename(path)} -> {os.path.basename(dst)} ==", "cmd")
            if basis_pfad:
                self.log(f"  Bootbereich 0x{p.protected[0]:06X}-0x{p.protected[1]:06X} aus "
                         f"{os.path.basename(basis_pfad)} uebernommen")
            self.log(f"  OK     {len(img)} Byte ({p.key}), SHA {werkstatt.sha256(bytes(img))[:16]} -> {dst}", "ok")
            self._wkz_cs_ausgeben(p, checksums.check(p.key, bytes(img)))
        except Exception as e:
            mb.showerror("SGO entpacken", str(e), parent=self)

    def wkz_sgo_bauen(self):
        path = self.wkz_bin_in.get().strip()
        if not path:
            mb.showinfo("SGO bauen", "Bitte zuerst eine Flash-BIN waehlen.", parent=self)
            return
        try:
            tmpl_pfad = self.wkz_tmpl_in.get().strip()
            tmpl = sgomod.Sgo.load(tmpl_pfad) if tmpl_pfad else None
            prof_wahl = self.wkz_bau_prof.get()
            if prof_wahl == "auto" and tmpl is not None:
                prof_wahl = profiles.guess_from_sgo(tmpl)
            p, data, _ = self._wkz_lade_bild(path, prof_wahl)
            self.log(f"== BIN -> SGO: {os.path.basename(path)} ({p.key}) ==", "cmd")
            cs = checksums.check(p.key, data)
            self._wkz_cs_ausgeben(p, cs)
            if cs["ok"] is False:
                if self.wkz_bau_fix.get():
                    data, ftxt = checksums.fix(p.key, data)
                    self.log(f"  OK     Pruefsummen vor SGO-Bau korrigiert: {ftxt}", "ok")
                    self._wkz_cs_ausgeben(p, checksums.check(p.key, data))
                else:
                    if not mb.askyesno(
                        "Pruefsumme falsch",
                        f"Die Pruefsumme stimmt nicht:\n{cs['text']}\n\n"
                        "Haken 'Pruefsummen vor dem SGO-Bau korrigieren' ist nicht gesetzt.\n"
                        "SGO trotzdem unveraendert bauen?",
                        parent=self,
                    ):
                        self.log("  Abgebrochen (Pruefsumme nicht korrigiert).", "warn")
                        return
            if tmpl is None:
                if sgomod.eingebaute_vorlage(p.key) is None or not p.sgo_layout:
                    raise ValueError(f"Fuer Profil {p.key} gibt es keine eingebaute Vorlage - bitte Beispiel-SGO waehlen")
                self.log(f"  WARN   Keine Beispiel-SGO gewaehlt - verwende eingebaute {p.key}-Vorlage "
                         "(aus originalen VAG-SGOs ermittelt)", "warn")
            new_sgo, ist_eingebaut = sgomod.build_for_profile(p, data, template=tmpl)
            stem = os.path.splitext(os.path.basename(path))[0]
            dst = ask_save(parent=self, title="SGO speichern",
                           initialfile=f"{stem}.sgo", defaultextension=".sgo",
                           filetypes=[("SGO", "*.sgo"), ("alle", "*")])
            if not dst:
                return
            with open(dst, "wb") as f:
                f.write(new_sgo.raw)
            hin = "eingebaute Vorlage" if ist_eingebaut else f"Vorlage {os.path.basename(tmpl_pfad)}"
            self.log(f"  OK     {dst} ({len(new_sgo.raw)} Byte, {hin}, SHA {werkstatt.sha256(new_sgo.raw)[:16]})", "ok")
            for b in new_sgo.blocks:
                self.log(f"    Block 0x{b.start:06X}-0x{b.end:06X} Format 0x{b.fmt:02X} Summe {b.checksum:04X}")
            if ist_eingebaut:
                mb.showinfo(
                    "SGO gebaut (eingebaute Vorlage)",
                    f"SGO gespeichert: {os.path.basename(dst)}\n\n"
                    f"Hinweis: Es war keine Beispiel-SGO gewaehlt — fuer {p.title} wurde die eingebaute "
                    "Vorlage verwendet (SA2/Kopf aus originalen VAG-SGOs).",
                    parent=self,
                )
        except Exception as e:
            mb.showerror("SGO bauen", str(e), parent=self)

    def wkz_cs_pruefen(self):
        path = self.wkz_cs_in.get().strip()
        if not path:
            mb.showinfo("Pruefsumme", "Bitte zuerst eine BIN- oder SGO-Datei waehlen.", parent=self)
            return
        try:
            p, data, ist_sgo = self._wkz_lade_bild(path, self.wkz_cs_prof.get())
            self.log(f"== Pruefsumme pruefen: {os.path.basename(path)} ({p.key}{', SGO' if ist_sgo else ''}) ==", "cmd")
            cs = checksums.check(p.key, data)
            self._wkz_cs_ausgeben(p, cs)
        except Exception as e:
            mb.showerror("Pruefsumme pruefen", str(e), parent=self)

    def wkz_cs_korrigieren(self):
        path = self.wkz_cs_in.get().strip()
        if not path:
            mb.showinfo("Pruefsumme korrigieren", "Bitte zuerst eine BIN-Datei waehlen.", parent=self)
            return
        try:
            p, data, ist_sgo = self._wkz_lade_bild(path, self.wkz_cs_prof.get())
            if ist_sgo:
                raise ValueError("SGO bitte zuerst zu BIN entpacken oder beim SGO-Bau korrigieren lassen")
            self.log(f"== Pruefsumme korrigieren: {os.path.basename(path)} ({p.key}) ==", "cmd")
            cs = checksums.check(p.key, data)
            self._wkz_cs_ausgeben(p, cs)
            if cs["ok"] is True:
                mb.showinfo("Pruefsumme", "Alle Pruefsummen stimmen bereits - nichts zu korrigieren.", parent=self)
                return
            boot = bool(self.wkz_cs_boot.get()) and p.key == "med7"
            new_data, ftxt = checksums.fix(p.key, data, boot=boot)
            n_diff, lines = werkstatt.diff(data, new_data, p.image_base, 16)
            self.log(f"  Vorschlag ({n_diff} Byte geaendert): {ftxt}")
            for ln in lines:
                self.log("    " + ln)
            stem, ext = os.path.splitext(os.path.basename(path))
            dst = ask_save(parent=self, title="Korrigierte BIN als neue Datei speichern",
                           initialfile=f"{stem}_cs_ok{ext or '.bin'}", defaultextension=".bin",
                           filetypes=[("Flash-BIN", "*.bin"), ("alle", "*")])
            if not dst:
                return
            if os.path.abspath(dst) == os.path.abspath(path):
                mb.showerror("Original schuetzen",
                             "Bitte eine neue Datei waehlen - das Original wird nicht ueberschrieben.", parent=self)
                return
            with open(dst, "wb") as f:
                f.write(new_data)
            self.log(f"  OK     Gespeichert: {dst} (SHA {werkstatt.sha256(new_data)[:16]})", "ok")
            self._wkz_cs_ausgeben(p, checksums.check(p.key, new_data))
        except Exception as e:
            mb.showerror("Pruefsumme korrigieren", str(e), parent=self)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
