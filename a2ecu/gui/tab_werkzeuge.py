"""Reiter 4: Offline-Werkzeuge (SGO <-> BIN, Pruefsummen, EEPROM & Auslieferungszustand/Virgin)."""
import os
import tkinter as tk
from tkinter import ttk

from a2ecu import checksums, eeprom, profiles, sa2, sgo as sgomod, werkstatt
from a2ecu.gui.common import ask_open, ask_save, mb


def build_werkzeuge_tab(app, parent):
    """Standalone-Werkzeuge fuer 4MV und MED7.5.11 - funktionieren ohne angeschlossene ECU."""
    sub = ttk.Notebook(parent)
    sub.pack(fill="both", expand=True)

    t_sgo = ttk.Frame(sub, padding=8)
    t_cs = ttk.Frame(sub, padding=8)
    t_ee = ttk.Frame(sub, padding=8)
    sub.add(t_sgo, text="  SGO <-> BIN  ")
    sub.add(t_cs, text="  Pruefsummen  ")
    sub.add(t_ee, text="  EEPROM & Auslieferungszustand (Virgin)  ")

    _build_sgo_pane(app, t_sgo)
    _build_cs_pane(app, t_cs)
    _build_ee_pane(app, t_ee)


def _build_sgo_pane(app, parent):
    # SGO -> BIN
    f_ent = ttk.LabelFrame(parent, text="SGO -> BIN (entpacken)", padding=8)
    f_ent.pack(fill="x", pady=(0, 8))
    app.wkz_sgo_in = tk.StringVar()
    app.wkz_basis_in = tk.StringVar()
    ttk.Label(f_ent, text="SGO-Datei:").grid(row=0, column=0, sticky="w")
    ttk.Entry(f_ent, textvariable=app.wkz_sgo_in, width=64).grid(row=0, column=1, sticky="ew", padx=6)
    ttk.Button(f_ent, text="Waehlen ...", command=lambda: app.wkz_sgo_in.set(
        ask_open(parent=app, title="SGO-Datei waehlen",
                 filetypes=[("SGO", "*.sgo *.SGO"), ("alle", "*")]) or app.wkz_sgo_in.get()
    )).grid(row=0, column=2, padx=(0, 4))
    ttk.Button(f_ent, text="SGO-Info", command=lambda: wkz_sgo_info(app)).grid(row=0, column=3, padx=(0, 4))
    ttk.Button(f_ent, text="Als BIN entpacken ...", command=lambda: wkz_sgo_entpacken(app)).grid(row=0, column=4)

    ttk.Label(f_ent, text="Basis-BIN (optional):").grid(row=1, column=0, sticky="w", pady=(4, 0))
    ttk.Entry(f_ent, textvariable=app.wkz_basis_in, width=64).grid(row=1, column=1, sticky="ew", padx=6, pady=(4, 0))
    ttk.Button(f_ent, text="Waehlen ...", command=lambda: app.wkz_basis_in.set(
        ask_open(parent=app, title="Basis-BIN fuer Bootbereich (optional)",
                 filetypes=[("Flash-BIN", "*.bin *.BIN *.ori"), ("alle", "*")]) or app.wkz_basis_in.get()
    )).grid(row=1, column=2, padx=(0, 4), pady=(4, 0))
    ttk.Button(f_ent, text="Leeren", command=lambda: app.wkz_basis_in.set("")).grid(row=1, column=3, pady=(4, 0))
    ttk.Label(f_ent, text="optional: uebernimmt Bootbereich (0x0000-0x3FFF / 0x0000-0xFFFF) aus Spender-Backup statt FF",
              style="Hint.TLabel").grid(row=2, column=1, columnspan=4, sticky="w", padx=6, pady=(2, 0))
    f_ent.columnconfigure(1, weight=1)

    # BIN -> SGO
    f_bau = ttk.LabelFrame(parent, text="BIN -> SGO (bauen)", padding=8)
    f_bau.pack(fill="x")
    app.wkz_bin_in = tk.StringVar()
    app.wkz_tmpl_in = tk.StringVar()
    app.wkz_bau_prof = tk.StringVar(value="auto")
    app.wkz_bau_fix = tk.BooleanVar(value=False)
    ttk.Label(f_bau, text="Flash-BIN:").grid(row=0, column=0, sticky="w")
    ttk.Entry(f_bau, textvariable=app.wkz_bin_in, width=64).grid(row=0, column=1, sticky="ew", padx=6)
    ttk.Button(f_bau, text="Waehlen ...", command=lambda: app.wkz_bin_in.set(
        ask_open(parent=app, title="Flash-BIN waehlen (512 KB 4MV / 1 MB MED7)",
                 filetypes=[("Flash-BIN", "*.bin *.BIN *.ori"), ("alle", "*")]) or app.wkz_bin_in.get()
    )).grid(row=0, column=2, padx=(0, 4))
    ttk.Combobox(f_bau, textvariable=app.wkz_bau_prof, values=["auto"] + list(profiles.PROFILES),
                 state="readonly", width=7).grid(row=0, column=3, padx=(0, 4))
    ttk.Button(f_bau, text="Als SGO bauen ...", command=lambda: wkz_sgo_bauen(app)).grid(row=0, column=4)

    ttk.Label(f_bau, text="Beispiel-SGO (optional):").grid(row=1, column=0, sticky="w", pady=(4, 0))
    ttk.Entry(f_bau, textvariable=app.wkz_tmpl_in, width=64).grid(row=1, column=1, sticky="ew", padx=6, pady=(4, 0))
    ttk.Button(f_bau, text="Waehlen ...", command=lambda: app.wkz_tmpl_in.set(
        ask_open(parent=app, title="Beispiel-/Vorlage-SGO waehlen (optional)",
                 filetypes=[("SGO", "*.sgo *.SGO"), ("alle", "*")]) or app.wkz_tmpl_in.get()
    )).grid(row=1, column=2, padx=(0, 4), pady=(4, 0))
    ttk.Button(f_bau, text="Leeren", command=lambda: app.wkz_tmpl_in.set("")).grid(row=1, column=3, pady=(4, 0))
    ttk.Checkbutton(f_bau, text="Pruefsummen vor dem SGO-Bau korrigieren (sonst nur pruefen)",
                    variable=app.wkz_bau_fix).grid(row=2, column=1, columnspan=4, sticky="w", padx=6, pady=(4, 0))
    ttk.Label(f_bau, text="Mit Beispiel-SGO werden Kopf, SA2 und Layout direkt uebernommen. Ohne Beispiel-SGO "
                          "wird fuer 4MV und MED7.5.11 die eingebaute Vorlage genutzt (mit Hinweis).",
              style="Hint.TLabel", wraplength=900, justify="left").grid(row=3, column=1, columnspan=4, sticky="w", padx=6)
    f_bau.columnconfigure(1, weight=1)


def _build_cs_pane(app, parent):
    f_cs = ttk.LabelFrame(parent, text="Flash-Pruefsummen pruefen & korrigieren (4MV & MED7.5.11)", padding=8)
    f_cs.pack(fill="x")
    app.wkz_cs_in = tk.StringVar()
    app.wkz_cs_prof = tk.StringVar(value="auto")
    app.wkz_cs_boot = tk.BooleanVar(value=False)
    ttk.Label(f_cs, text="Datei (BIN / SGO):").grid(row=0, column=0, sticky="w")
    ttk.Entry(f_cs, textvariable=app.wkz_cs_in, width=64).grid(row=0, column=1, sticky="ew", padx=6)
    ttk.Button(f_cs, text="Waehlen ...", command=lambda: app.wkz_cs_in.set(
        ask_open(parent=app, title="BIN oder SGO waehlen",
                 filetypes=[("Flash/SGO", "*.bin *.BIN *.ori *.sgo *.SGO"), ("alle", "*")]) or app.wkz_cs_in.get()
    )).grid(row=0, column=2, padx=(0, 4))
    ttk.Combobox(f_cs, textvariable=app.wkz_cs_prof, values=["auto"] + list(profiles.PROFILES),
                 state="readonly", width=7).grid(row=0, column=3, padx=(0, 4))
    ttk.Button(f_cs, text="Pruefen", command=lambda: wkz_cs_pruefen(app)).grid(row=0, column=4, padx=(0, 4))
    ttk.Button(f_cs, text="Korrigieren & speichern ...", command=lambda: wkz_cs_korrigieren(app)).grid(row=0, column=5)
    ttk.Checkbutton(f_cs, text="MED7: Bootbereich mit korrigieren (ROMSYS-Kopf & Boot-Header, nur Bootmode / Chip-Erase)",
                    variable=app.wkz_cs_boot).grid(row=1, column=1, columnspan=5, sticky="w", padx=6, pady=(4, 0))
    ttk.Label(f_cs, text="4MV: App-ROM (0x7FFE8), Gesamt-ROM (0x7FFBE), Ueberwachung (0x7FFEC)  |  "
                         "MED7.5.11: 66 Multipoint, 2 MoF (0x142A6), Main-ROM (0xFFFE0), Boot-Header, ROMSYS.",
              style="Hint.TLabel", wraplength=980, justify="left").grid(row=2, column=1, columnspan=5, sticky="w", padx=6)
    f_cs.columnconfigure(1, weight=1)


def _build_ee_pane(app, parent):
    f_ee = ttk.LabelFrame(parent, text="EEPROM anzeigen & Auslieferungszustand (WFS3-Neuteil / Virgin)", padding=8)
    f_ee.pack(fill="x")
    app.wkz_ee_in = tk.StringVar()
    app.wkz_ee_flreset = tk.BooleanVar(value=False)
    ttk.Label(f_ee, text="EEPROM-Datei:").grid(row=0, column=0, sticky="w")
    ttk.Entry(f_ee, textvariable=app.wkz_ee_in, width=64).grid(row=0, column=1, sticky="ew", padx=6)
    ttk.Button(f_ee, text="Waehlen ...", command=lambda: app.wkz_ee_in.set(
        ask_open(parent=app, title="EEPROM-Datei waehlen (512 B MED7 / 1024 B 4MV)",
                 filetypes=[("EEPROM-BIN", "*.bin *.BIN"), ("alle", "*")]) or app.wkz_ee_in.get()
    )).grid(row=0, column=2, padx=(0, 4))
    ttk.Button(f_ee, text="Anzeigen", command=lambda: wkz_ee_anzeigen(app)).grid(row=0, column=3, padx=(0, 4))
    ttk.Button(f_ee, text="Auslieferungszustand (Virgin) ...", command=lambda: wkz_ee_virgin(app)).grid(row=0, column=4)
    ttk.Checkbutton(f_ee, text="MED7: Flash-Status (Seite 30/31: Flags/Logins/Programmierungen) ebenfalls auf 00 setzen",
                    variable=app.wkz_ee_flreset).grid(row=1, column=1, columnspan=4, sticky="w", padx=6, pady=(4, 0))
    ttk.Label(f_ee, text="Setzt WFS3 in den VAG-Neuteilzustand (KEIN Immo-Off: FGN, WFS-ID, alter PIN & Schluessel werden "
                         "entfernt, Anlernen im Zielfahrzeug per VCDS Kanal 50 mit Tacho-PIN). "
                         "MED7: per Bootmode schreibbar | 4MV: direkt ueber K-Line im Reiter 'Flashen' (ohne Oeffnen).",
              style="Hint.TLabel", wraplength=980, justify="left").grid(row=2, column=1, columnspan=4, sticky="w", padx=6)
    f_ee.columnconfigure(1, weight=1)


# --------------------------------------------------------------------------- Aktionen

def _lade_bild(app, path, prof_wahl="auto"):
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:17] == sgomod.MAGIC:
        x = sgomod.Sgo.parse(raw)
        pk = profiles.guess_from_sgo(x) if prof_wahl == "auto" else prof_wahl
        p = profiles.get(pk)
        return p, bytes(x.image(p.image_base, p.image_size)), True
    p = profiles.get(prof_wahl) if prof_wahl != "auto" else profiles.guess_from_size(len(raw))
    if p is None:
        raise ValueError(f"Profil fuer {len(raw)} Byte unklar - bitte Profil manuell waehlen")
    if p.key == "4mv" and b"AMERLL IoBtoM4" in raw:
        raw = bytes(b for i in range(0, len(raw), 2) for b in (raw[i + 1], raw[i]))
        app.log("  Hinweis: 16-Bit wortgetauschtes 4MV-Leseformat erkannt und gedreht", "warn")
    valid_sizes = (0x100000, 0x200000) if p.key == "edc16" else (p.image_size,)
    if len(raw) not in valid_sizes:
        raise ValueError(f"Datei hat {len(raw)} Byte, {p.key} erwartet {p.image_size} Byte")
    return p, raw, False


def _cs_ausgeben(app, p, cs):
    tag = "ok" if cs["ok"] is True else "err" if cs["ok"] is False else "warn"
    app.log(f"  Pruefsumme ({p.key}): {cs['text']}", tag)
    bloecke = cs.get("bloecke") or []
    if p.key == "4mv":
        for b in bloecke:
            st = "OK" if b["ok"] else "FALSCH"
            app.log(f"    [{st:6s}] {b['name']} @ 0x{b['addr']:05X}: "
                    f"{b['ist']:04X}/{b['ist_inv']:04X} (Soll {b['soll']:04X}/{b['soll_inv']:04X})",
                    "ok" if b["ok"] else "err")
    elif bloecke:
        for b in bloecke:
            if not b["ok"] or b["gruppe"] != "multipoint":
                st = "OK" if b["ok"] else "FALSCH"
                app.log(f"    [{st:6s}] {b['name']} @ 0x{b['addr']:05X}: {b['ist']:08X} (Soll {b['soll']:08X})",
                        "ok" if b["ok"] else "err")


def wkz_sgo_info(app):
    path = app.wkz_sgo_in.get().strip()
    if not path:
        mb.showinfo("SGO-Info", "Bitte zuerst eine SGO-Datei waehlen.", parent=app)
        return
    try:
        x = sgomod.Sgo.load(path)
        pk = profiles.guess_from_sgo(x)
        app.log(f"== SGO-Info: {os.path.basename(path)} ==", "cmd")
        app.log(f"  Name: {x.name}   Version: {x.version}   Profil: {pk}")
        app.log(f"  SA2 ({len(x.sa2)} Byte): {x.sa2.hex(' ')}")
        try:
            app.log(f"  SA2-Test: Seed 12345678 -> Key {sa2.run(x.sa2, 0x12345678):08X}")
        except sa2.Sa2Error as e:
            app.log(f"  WARN   SA2: {e}", "warn")
        for b in x.blocks:
            pl = x.plain(b)
            okc = sgomod.default_block_checksum(pl, b) == b.checksum
            app.log(f"  Block 0x{b.start:06X}-0x{b.end:06X} Format 0x{b.fmt:02X} Summe {b.checksum:04X} "
                    f"{'ok' if okc else 'ABWEICHEND'}", "ok" if okc else "err")
    except Exception as e:
        mb.showerror("SGO-Info", str(e), parent=app)


def wkz_sgo_entpacken(app):
    path = app.wkz_sgo_in.get().strip()
    if not path:
        mb.showinfo("SGO entpacken", "Bitte zuerst eine SGO-Datei waehlen.", parent=app)
        return
    try:
        x = sgomod.Sgo.load(path)
        p = profiles.get(profiles.guess_from_sgo(x))
        img = bytearray(x.image(p.image_base, p.image_size))
        basis = app.wkz_basis_in.get().strip()
        if basis:
            bp, bdata, _ = _lade_bild(app, basis, p.key)
            bs, be = bp.protected[0] - bp.image_base, bp.protected[1] - bp.image_base + 1
            img[bs:be] = bdata[bs:be]
        stem = os.path.splitext(os.path.basename(path))[0]
        dst = ask_save(parent=app, title="Entpackte BIN speichern", initialfile=f"{stem}.bin",
                       defaultextension=".bin", filetypes=[("Flash-BIN", "*.bin"), ("alle", "*")])
        if not dst:
            return
        with open(dst, "wb") as f:
            f.write(img)
        app.log(f"== SGO -> BIN: {os.path.basename(path)} -> {os.path.basename(dst)} ==", "cmd")
        if basis:
            app.log(f"  Bootbereich 0x{p.protected[0]:06X}-0x{p.protected[1]:06X} aus {os.path.basename(basis)} uebernommen")
        app.log(f"  OK     {len(img)} Byte ({p.key}), SHA {werkstatt.sha256(bytes(img))[:16]} -> {dst}", "ok")
        _cs_ausgeben(app, p, checksums.check(p.key, bytes(img)))
    except Exception as e:
        mb.showerror("SGO entpacken", str(e), parent=app)


def wkz_sgo_bauen(app):
    path = app.wkz_bin_in.get().strip()
    if not path:
        mb.showinfo("SGO bauen", "Bitte zuerst eine Flash-BIN waehlen.", parent=app)
        return
    try:
        tmpl_pfad = app.wkz_tmpl_in.get().strip()
        tmpl = sgomod.Sgo.load(tmpl_pfad) if tmpl_pfad else None
        prof_wahl = app.wkz_bau_prof.get()
        if prof_wahl == "auto" and tmpl is not None:
            prof_wahl = profiles.guess_from_sgo(tmpl)
        p, data, _ = _lade_bild(app, path, prof_wahl)
        app.log(f"== BIN -> SGO: {os.path.basename(path)} ({p.key}) ==", "cmd")
        cs = checksums.check(p.key, data)
        _cs_ausgeben(app, p, cs)
        if cs["ok"] is False:
            if app.wkz_bau_fix.get():
                data, ftxt = checksums.fix(p.key, data)
                app.log(f"  OK     Pruefsummen vor SGO-Bau korrigiert: {ftxt}", "ok")
                _cs_ausgeben(app, p, checksums.check(p.key, data))
            elif not mb.askyesno("Pruefsumme falsch",
                                 f"Pruefsumme stimmt nicht:\n{cs['text']}\n\nTrotzdem unveraendert bauen?", parent=app):
                return
        if tmpl is None:
            app.log(f"  WARN   Keine Beispiel-SGO gewaehlt - verwende eingebaute {p.key}-Vorlage", "warn")
        new_sgo, ist_eingebaut = sgomod.build_for_profile(p, data, template=tmpl)
        stem = os.path.splitext(os.path.basename(path))[0]
        dst = ask_save(parent=app, title="SGO speichern", initialfile=f"{stem}.sgo",
                       defaultextension=".sgo", filetypes=[("SGO", "*.sgo"), ("alle", "*")])
        if not dst:
            return
        with open(dst, "wb") as f:
            f.write(new_sgo.raw)
        hin = "eingebaute Vorlage" if ist_eingebaut else f"Vorlage {os.path.basename(tmpl_pfad)}"
        app.log(f"  OK     {dst} ({len(new_sgo.raw)} Byte, {hin}, SHA {werkstatt.sha256(new_sgo.raw)[:16]})", "ok")
        if ist_eingebaut:
            mb.showinfo("SGO gebaut (eingebaute Vorlage)",
                        f"SGO gespeichert: {os.path.basename(dst)}\n\n"
                        f"Hinweis: Keine Beispiel-SGO gewaehlt - eingebaute {p.key}-Vorlage verwendet.", parent=app)
    except Exception as e:
        mb.showerror("SGO bauen", str(e), parent=app)


def wkz_cs_pruefen(app):
    path = app.wkz_cs_in.get().strip()
    if not path:
        mb.showinfo("Pruefsumme", "Bitte zuerst eine BIN- oder SGO-Datei waehlen.", parent=app)
        return
    try:
        p, data, ist_sgo = _lade_bild(app, path, app.wkz_cs_prof.get())
        app.log(f"== Pruefsumme pruefen: {os.path.basename(path)} ({p.key}{', SGO' if ist_sgo else ''}) ==", "cmd")
        _cs_ausgeben(app, p, checksums.check(p.key, data))
    except Exception as e:
        mb.showerror("Pruefsumme pruefen", str(e), parent=app)


def wkz_cs_korrigieren(app):
    path = app.wkz_cs_in.get().strip()
    if not path:
        mb.showinfo("Pruefsumme korrigieren", "Bitte zuerst eine BIN-Datei waehlen.", parent=app)
        return
    try:
        p, data, ist_sgo = _lade_bild(app, path, app.wkz_cs_prof.get())
        if ist_sgo:
            raise ValueError("SGO bitte erst zu BIN entpacken oder beim SGO-Bau korrigieren")
        app.log(f"== Pruefsumme korrigieren: {os.path.basename(path)} ({p.key}) ==", "cmd")
        cs = checksums.check(p.key, data)
        _cs_ausgeben(app, p, cs)
        if cs["ok"] is True:
            mb.showinfo("Pruefsumme", "Alle Pruefsummen stimmen bereits.", parent=app)
            return
        boot = bool(app.wkz_cs_boot.get()) and p.key == "med7"
        new_data, ftxt = checksums.fix(p.key, data, boot=boot)
        n_diff, lines = werkstatt.diff(data, new_data, p.image_base, 16)
        app.log(f"  Vorschlag ({n_diff} Byte geaendert): {ftxt}")
        for ln in lines:
            app.log("    " + ln)
        stem, ext = os.path.splitext(os.path.basename(path))
        dst = ask_save(parent=app, title="Korrigierte BIN als neue Datei speichern",
                       initialfile=f"{stem}_cs_ok{ext or '.bin'}", defaultextension=".bin",
                       filetypes=[("Flash-BIN", "*.bin"), ("alle", "*")])
        if not dst:
            return
        if os.path.abspath(dst) == os.path.abspath(path):
            mb.showerror("Original schuetzen", "Bitte eine neue Datei waehlen - Original bleibt unveraendert.", parent=app)
            return
        with open(dst, "wb") as f:
            f.write(new_data)
        app.log(f"  OK     Gespeichert: {dst} (SHA {werkstatt.sha256(new_data)[:16]})", "ok")
        _cs_ausgeben(app, p, checksums.check(p.key, new_data))
    except Exception as e:
        mb.showerror("Pruefsumme korrigieren", str(e), parent=app)


def wkz_ee_anzeigen(app):
    path = app.wkz_ee_in.get().strip()
    if not path:
        mb.showinfo("EEPROM", "Bitte zuerst eine EEPROM-Datei waehlen.", parent=app)
        return
    try:
        with open(path, "rb") as f:
            img = f.read()
        app.log(f"== EEPROM: {os.path.basename(path)} ({len(img)} Byte) ==", "cmd")
        if len(img) == eeprom.MV4_SIZE:
            if eeprom.ist_me7_eeprom(img):
                for ln in eeprom.me7_bericht(img):
                    app.log("  " + ln)
            else:
                for ln in eeprom.mv4_bericht(img):
                    app.log("  " + ln)
        elif len(img) == 2048 and eeprom.ist_me7_eeprom(img):
            for ln in eeprom.me7_bericht(img):
                app.log("  " + ln)
        elif len(img) == eeprom.EDC16_EE_SIZE:
            for ln in eeprom.edc16_bericht(img):
                app.log("  " + ln)
        elif len(img) == eeprom.SIZE:
            if eeprom.ist_edc15_24c04(img):
                for ln in eeprom.edc15_bericht(img):
                    app.log("  " + ln)
            else:
                for ln in eeprom.med7_bericht(img):
                    app.log("  " + ln)
        else:
            raise ValueError(
                f"Unerwartete Groesse {len(img)} Byte "
                "(erwartet 512 B MED7/EDC15, 1024 B 4MV/ME7-95P08, 2048 B ME7-95160 oder 4096 B EDC16)"
            )
    except Exception as e:
        mb.showerror("EEPROM anzeigen", str(e), parent=app)


def wkz_ee_virgin(app):
    path = app.wkz_ee_in.get().strip()
    if not path:
        mb.showinfo("Auslieferungszustand", "Bitte zuerst eine EEPROM-Datei waehlen.", parent=app)
        return
    try:
        with open(path, "rb") as f:
            img = f.read()
        if len(img) == eeprom.MV4_SIZE:
            if eeprom.ist_me7_eeprom(img):
                neu, diff = eeprom.me7_virgin(img)
                bericht = eeprom.me7_bericht(neu)
                hinweis = "[EXPERIMENTELL] ME7.1.1 (95P08): per ST10-K-Line-Helfer oder Bootmode/Programmer schreibbar."
            else:
                neu, diff = eeprom.mv4_virgin(img)
                bericht = eeprom.mv4_bericht(neu)
                hinweis = "4MV (95080): kann im Reiter 'Flashen' direkt per K-Line (8-KB-Helfer) geschrieben werden."
        elif len(img) == 2048 and eeprom.ist_me7_eeprom(img):
            neu, diff = eeprom.me7_virgin(img)
            bericht = eeprom.me7_bericht(neu)
            hinweis = "[EXPERIMENTELL] ME7.1.1 (ST95160): per ST10-K-Line-Helfer oder Bootmode/Programmer schreibbar."
        elif len(img) == eeprom.EDC16_EE_SIZE:
            raise ValueError(
                "EDC16 ST95320 (4 KB) Auslieferungszustand (Virgin) ist noch gesperrt [EXPERIMENTELL] - "
                "wird erst nach Verifikation an einem echten EDC16-Dump freigeschaltet."
            )
        elif len(img) == eeprom.SIZE:
            if eeprom.ist_edc15_24c04(img):
                raise ValueError(
                    "EDC15 / EDC15P+ 24C04 (512 B) Auslieferungszustand (Virgin) ist noch gesperrt [EXPERIMENTELL] - "
                    "wird erst nach Verifikation an einem echten EDC15-Testdump freigeschaltet."
                )
            neu, diff = eeprom.med7_virgin(img, reset_flash_status=bool(app.wkz_ee_flreset.get()))
            bericht = eeprom.med7_bericht(neu)
            hinweis = "MED7.5.11 (95040): kann direkt per Bootmode (Bootmode: EEPROM schreiben ...) eingespielt werden."
        else:
            raise ValueError(
                f"Unerwartete Groesse {len(img)} Byte "
                "(erwartet 512 B MED7/EDC15, 1024 B 4MV oder 4096 B EDC16)"
            )
        stem, ext = os.path.splitext(os.path.basename(path))
        dst = ask_save(parent=app, title="Virgin-EEPROM als neue Datei speichern",
                       initialfile=f"{stem}_virgin{ext or '.bin'}", defaultextension=".bin",
                       filetypes=[("EEPROM-BIN", "*.bin"), ("alle", "*")])
        if not dst:
            return
        if os.path.abspath(dst) == os.path.abspath(path):
            mb.showerror("Original schuetzen", "Bitte eine neue Datei waehlen - Original bleibt unveraendert.", parent=app)
            return
        with open(dst, "wb") as f:
            f.write(neu)
        app.log(f"== Auslieferungszustand (Virgin): {os.path.basename(dst)} ({len(diff)} Byte geaendert) ==", "cmd")
        for ln in bericht:
            app.log("  " + ln)
        app.log("  OK     " + hinweis, "ok")
        mb.showinfo("Auslieferungszustand erstellt", f"Gespeichert: {os.path.basename(dst)}\n\n{hinweis}", parent=app)
    except Exception as e:
        mb.showerror("Auslieferungszustand", str(e), parent=app)
