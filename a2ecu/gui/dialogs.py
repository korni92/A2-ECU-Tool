"""Dialoge: Neues Geraet, Neuer Stand, BIN-OBD, Boot-EEPROM, KWP1281-Service."""
import os
import time
import tkinter as tk
from tkinter import ttk

from a2ecu import eeprom, profiles
from a2ecu.gui.common import Dialog, NAME_RE, ask_open, check_range, parse_bytes, parse_int, werkstatt_root
from a2ecu.sprache import T
from a2ecu.werkstatt import Geraet, WerkstattError


class NewDeviceDialog(Dialog):
    def __init__(self, master):
        super().__init__(master, "Neues Steuergeraet")
        b = self.body
        ttk.Label(b, text="Name (Ordner):").grid(row=0, column=0, sticky="w")
        self.name = tk.StringVar()
        ttk.Entry(b, textvariable=self.name, width=30).grid(row=0, column=1, sticky="we")
        ttk.Label(b, text="Profil:").grid(row=1, column=0, sticky="w")
        self._prof_choices = [
            (f"{k}  [EXPERIMENTELL]" if p.experimental else k)
            for k, p in profiles.PROFILES.items()
        ]
        self.profil = tk.StringVar(value=self._prof_choices[0] if self._prof_choices else "4mv")
        ttk.Combobox(b, textvariable=self.profil, values=self._prof_choices, state="readonly",
                     width=24).grid(row=1, column=1, sticky="w")
        self.ptext = ttk.Label(b, text="", foreground="gray", wraplength=420, justify="left")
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

    def _profil_key(self):
        return (self.profil.get() or "").split()[0]

    def validate(self):
        p = profiles.PROFILES.get(self._profil_key())
        if p:
            txt = f"{p.title} - {p.hw_hint}"
            if p.experimental:
                txt += "\n[EXPERIMENTELL] Noch nicht am echten Steuergeraet getestet!"
            self.ptext.config(text=txt, foreground="#b36b00" if p.experimental else "gray")
        else:
            self.ptext.config(text="", foreground="gray")
        n = self.name.get()
        err = ""
        if not n:
            err = "Name fehlt"
        elif not NAME_RE.fullmatch(n):
            err = "Name nur aus Buchstaben, Ziffern, _ . -"
        elif os.path.exists(os.path.join(werkstatt_root(), n, "geraet.json")):
            err = "Geraet existiert bereits"
        self.msg.config(text=err)
        self.ok_btn.state(["disabled"] if err else ["!disabled"])

    def on_ok(self):
        self.result = (self.name.get(), self._profil_key(), self.notiz.get())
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
        if self.p.caps.bootmode_flash:
            ttk.Checkbutton(cs, text="Aenderungen im Bootbereich erlauben (nur Bootmode, mit Warnung)",
                            variable=self.boot, command=self.validate).pack(anchor="w")
        ttk.Label(cs, text="Pruefsummen werden geprueft und angezeigt, aber nicht veraendert. "
                           "Korrigieren danach mit 'Summe korrigieren'.",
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
            ask_open(parent=self, title="Komplette BIN",
                     filetypes=[("BIN", "*.bin *.BIN *.ori"), ("alle", "*")]) or self.datei.get())
        ).grid(row=1, column=2, pady=(8, 0))
        ia, ie = p.ident_bereich or (0, 0)
        idf = ttk.LabelFrame(b, text=f"Ident-Bereich 0x{ia:06X}-0x{ie:06X}", padding=6)
        idf.grid(row=2, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.ident = tk.StringVar(value="geraet")
        self.r_geraet = ttk.Radiobutton(idf, text="behalten: aus dem Steuergeraet lesen (empfohlen)",
                                        value="geraet", variable=self.ident)
        self.r_geraet.pack(anchor="w")
        self.has_org = any(o["art"] == "flash" for o in geraet.flash_originale())
        self.r_org = ttk.Radiobutton(idf, text="behalten: aus dem Original-Dump", value="original", variable=self.ident)
        self.r_org.pack(anchor="w")
        if not self.has_org:
            self.r_org.state(["disabled"])
        self.r_bin = ttk.Radiobutton(idf, text="aus der BIN uebernehmen (nur mit Chip-Erase)",
                                     value="bin", variable=self.ident)
        self.r_bin.pack(anchor="w")
        self.r_bin.state(["disabled"])
        pf = ttk.LabelFrame(b, text="Wenn Pruefsumme nicht stimmt", padding=6)
        pf.grid(row=3, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.pol = tk.StringVar(value="abbrechen")
        for v, t in (("abbrechen", "abbrechen, vor dem Loeschen"),
                     ("korrigieren", "korrigieren (ROMSYS + MED7.5.11-Tabellen)"),
                     ("ohne", "ohne Korrektur flashen")):
            ttk.Radiobutton(pf, text=t, value=v, variable=self.pol).pack(anchor="w")
        sf = ttk.LabelFrame(b, text="Schreiben", padding=6)
        sf.grid(row=5, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.schreiben = tk.StringVar(value="aenderungen")
        self.r_aend = ttk.Radiobutton(sf, text="nur Aenderungen (je 64-KB-Sektor vergleichen)",
                                      value="aenderungen", variable=self.schreiben)
        self.r_alles = ttk.Radiobutton(sf, text="alles schreiben (Force full write)", value="alles",
                                       variable=self.schreiben)
        self.r_aend.pack(anchor="w")
        self.r_alles.pack(anchor="w")
        self.erzw = tk.BooleanVar(value=False)
        self.c_erzw = ttk.Checkbutton(sf, text="auch abschliessen, wenn nichts geschrieben wurde", variable=self.erzw)
        self.c_erzw.pack(anchor="w")
        xf = ttk.LabelFrame(b, text="Experte+", padding=6)
        xf.grid(row=6, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.chip = tk.BooleanVar(value=False)
        ttk.Checkbutton(xf, text="Chip-Erase: alles inkl. Bootloader und Bootbereich aus der BIN schreiben",
                        variable=self.chip, command=self._chip).pack(anchor="w")
        ttk.Label(xf, text="Loescht den GANZEN Flash. Nur verwenden, wenn Bootmode als Fallnetz bereitsteht.",
                  foreground="red", wraplength=540, justify="left").pack(anchor="w")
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


class EepromBootDialog(Dialog):
    def __init__(self, master, geraet: Geraet):
        super().__init__(master, f"EEPROM im Bootmode schreiben - {geraet.name}")
        b = self.body
        self.art = tk.StringVar(value="status")
        ttk.Radiobutton(b, text="Flash-Status aendern (Seite 30/31 + Pruefsummen)",
                        value="status", variable=self.art).grid(row=0, column=0, columnspan=3, sticky="w")
        self.flags, self.logins, self.prog = tk.StringVar(value="0x00"), tk.StringVar(), tk.StringVar()
        for i, (t, v) in enumerate((("0x1E8 Flags (0x00 = sauber)", self.flags),
                                    ("0x1E9 Logins", self.logins),
                                    ("0x1EA Programmierungen", self.prog)), 1):
            ttk.Label(b, text=t).grid(row=i, column=0, sticky="w", padx=(20, 6))
            ttk.Entry(b, textvariable=v, width=8).grid(row=i, column=1, sticky="w")
        ttk.Radiobutton(b, text="Fahrgestellnummer eintragen (nur FGN, WFS bleibt unberuehrt)",
                        value="fgn", variable=self.art).grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.fgn = tk.StringVar()
        e = ttk.Entry(b, textvariable=self.fgn, width=22)
        e.grid(row=5, column=0, sticky="w", padx=(20, 6))
        e.bind("<FocusIn>", lambda *_: self.art.set("fgn"))
        ttk.Radiobutton(b, text="komplette EEPROM-Datei (512 Byte, z.B. Sicherung oder Virgin-BIN)",
                        value="datei", variable=self.art).grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.datei = tk.StringVar()
        ttk.Entry(b, textvariable=self.datei, width=50).grid(row=7, column=0, sticky="we", padx=(20, 6))
        ttk.Button(b, text="...", width=3, command=lambda: (self.datei.set(ask_open(
            parent=self, title="EEPROM-Datei", filetypes=[("EEPROM", "*.bin *.BIN"), ("alle", "*")]) or self.datei.get()),
            self.art.set("datei"))).grid(row=7, column=1, sticky="w")
        self.msg = ttk.Label(b, text="", foreground="red")
        self.msg.grid(row=9, column=0, columnspan=3, sticky="w", pady=(6, 0))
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
            v = self.fgn.get().strip().upper()
            if not eeprom.fgn_plausibel(v):
                self.msg.config(text="Fahrgestellnummer: 17 Zeichen A-Z/0-9 ohne I, O, Q")
                return
            self.result = (["--fgn", v], f"Fahrgestellnummer im EEPROM auf {v} setzen.")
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
                    self.msg.config(text=f"{name}: Zahl erwartet")
                    return
                if not 0 <= n <= 255:
                    self.msg.config(text=f"{name}: 0..255")
                    return
                args += [opt, str(n)]
                txt.append(f"{name} = {n} (0x{n:02X})")
            if not args:
                self.msg.config(text="Mindestens einen Wert angeben")
                return
            self.result = (args, "Flash-Status setzen: " + ", ".join(txt) + ".")
        self.destroy()


class CountdownDialog(Dialog):
    """Zweistufiger Warte-Dialog nach Phase 1 (4MV 95080-EEPROM oder Sektor-0-Bootloader):
      1. Nutzer schaltet 12 V aus und wieder ein und klickt '12 V ist AN - Timer starten'.
      2. Countdown-Timer + Fortschrittsbalken laufen runter; der Weiter-Button ist waehrenddessen gesperrt.
      3. Nach Ablauf wird der Phase-2-Button freigegeben."""

    def __init__(self, master, wait_s: int = 5, ist_virgin: bool = True, modus: str = None):
        super().__init__(master, "Phase 1 fertig - jetzt 12 V aus/an")
        self.wait_s = max(3, int(wait_s))
        self.modus = modus or ("virgin" if ist_virgin else "ee_file")
        self.phase = "power"   # power -> counting -> ready
        self._after_id = None
        self._t0 = None
        b = self.body
        kopf = ("48-KB-Sektor-0-Helfer wurde erfolgreich geflasht!"
                if self.modus == "boot_s0" else "8-KB-Helfer wurde erfolgreich geflasht!")
        ttk.Label(b, text=kopf, font=("", 10, "bold")).pack(anchor="w")
        ttk.Label(
            b,
            text="1. Steuergeraet 12 V fuer ca. 3 Sekunden AUSSCHALTEN.\n"
                 "2. Steuergeraet 12 V wieder EINSCHALTEN.\n"
                 "3. Sobald 12 V wieder AN ist, unten auf '12 V ist AN - Timer starten' klicken.",
            wraplength=500, justify="left",
        ).pack(anchor="w", pady=(8, 8))
        if self.modus == "boot_s0":
            hinweis = (f"WICHTIG: Netzteil stabil lassen! Der Timer ({self.wait_s} s) wartet, bis Sektor 0 "
                       "(Bootloader, ~0,9 s) sicher geschrieben und verifiziert ist.")
        elif self.modus == "virgin":
            hinweis = f"Danach laeuft ein Timer ({self.wait_s} s), waehrend der Helfer die Virgin-Daten ins 95080 schreibt."
        else:
            hinweis = f"Danach laeuft ein Timer ({self.wait_s} s), waehrend der Helfer alle 918 Bytes ins 95080 schreibt."
        self.info_lbl = ttk.Label(b, text=hinweis, foreground="#444", wraplength=500, justify="left")
        self.info_lbl.pack(anchor="w", pady=(0, 8))
        self.pb = ttk.Progressbar(b, maximum=100, value=0, length=460)
        self.pb.pack(fill="x", pady=(0, 6))
        self.timer_lbl = ttk.Label(b, text=f"Wartezeit nach dem Einschalten: {self.wait_s} s",
                                   font=("", 10, "bold"), foreground="#0055aa")
        self.timer_lbl.pack(anchor="w")
        self.buttons("12 V ist AN - Timer starten")
        self.protocol("WM_DELETE_WINDOW", self._cancel)

    def _cancel(self):
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        self.result = None
        self.destroy()

    def on_ok(self):
        if self.phase == "power":
            self.phase = "counting"
            self._t0 = time.monotonic()
            self.ok_btn.state(["disabled"])
            self.ok_btn.config(text=T(f"Bitte warten ({self.wait_s} s) ..."))
            msg = ("Bitte 12 V absolut stabil AN lassen! Sektor 0 (Bootloader) wird geschrieben & verifiziert ..."
                   if self.modus == "boot_s0" else
                   "Bitte 12 V AN lassen! Der Helfer schreibt gerade ins 95080-EEPROM ...")
            self.info_lbl.config(text=msg)
            self._tick()
        elif self.phase == "ready":
            self.result = True
            self.destroy()

    def _tick(self):
        elapsed = time.monotonic() - self._t0
        rem = max(0.0, self.wait_s - elapsed)
        pct = min(100.0, (elapsed / self.wait_s) * 100.0)
        self.pb["value"] = pct
        if rem > 0:
            sec = int(rem + 0.99)
            lbl = (f"Sektor 0 (Bootloader) wird geschrieben - noch {sec} s ..."
                   if self.modus == "boot_s0" else
                   f"95080-EEPROM wird geschrieben - noch {sec} s ...")
            self.timer_lbl.config(text=lbl)
            self.ok_btn.config(text=T(f"Bitte warten ({sec} s) ..."))
            self._after_id = self.after(200, self._tick)
        else:
            self._after_id = None
            self.phase = "ready"
            self.pb["value"] = 100
            self.timer_lbl.config(text="Wartezeit abgelaufen - 12 V AN lassen und jetzt Phase 2 starten!",
                                  foreground="green")
            done_msg = ("Sektor 0 (Bootloader) wurde geschrieben. Phase 2 verifiziert ihn jetzt direkt."
                        if self.modus == "boot_s0" else
                        "Das 95080-EEPROM wurde geschrieben. Phase 2 stellt nun die aktiven 8 KB wieder her.")
            btn_txt = ("Phase 2 starten (Verifizieren & App)" if self.modus == "boot_s0"
                       else "Phase 2 starten (8-KB-Restore)")
            self.info_lbl.config(text=done_msg)
            self.ok_btn.config(text=T(btn_txt))
            self.ok_btn.state(["!disabled"])
