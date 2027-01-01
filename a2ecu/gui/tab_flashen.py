"""Reiter 3: Staende & Flashen (Werkstattweg + profilabhaengige Experten-/Bootmode-Optionen)."""
import tkinter as tk
from tkinter import ttk

from a2ecu.gui.common import BOOT_HINWEIS, btn_icon, zeile


def build_flashen_tab(app, parent):
    """Baut den Flashen-Reiter. Blendet MED7-Bootmode/Chip-Erase bei 4MV automatisch aus."""
    sf = ttk.Frame(parent)
    sf.pack(fill="both", expand=True)
    app.stv = ttk.Treeview(sf, columns=("name", "basis", "aend", "pruef", "sgo", "flash", "notiz"),
                           show="headings", height=6, selectmode="extended")
    for c, tt, w in (("name", "Name", 170), ("basis", "Basis", 50), ("aend", "Aend.", 50),
                     ("pruef", "Pruefsumme", 210), ("sgo", "SGO", 160), ("flash", "geflasht", 60),
                     ("notiz", "Notiz", 260)):
        app.stv.heading(c, text=tt)
        app.stv.column(c, width=w, anchor="w")
    app.stv.pack(side="left", fill="both", expand=True)
    app.stv.bind("<<TreeviewSelect>>", lambda e: app.update_buttons())
    sb = ttk.Frame(sf)
    sb.pack(side="left", fill="y", padx=(6, 0))
    app.b_new = ttk.Button(sb, text="Neuer Stand ...", command=app.new_stand)
    app.b_sgo = ttk.Button(sb, text="SGO bauen", command=app.build_sgo)
    app.b_diff = ttk.Button(sb, text="2 vergleichen", command=app.do_diff)
    app.b_show = ttk.Button(sb, text="Details", command=app.show_stand)
    app.b_fix = ttk.Button(sb, text="Summe korrigieren ...", command=app.fix_checksum)
    app.b_sexport = ttk.Button(sb, text="Exportieren ...", command=lambda: app.exportieren("s"))
    app.b_sweg = ttk.Button(sb, text="Entfernen ...", command=lambda: app.entfernen("s"))
    for b in (app.b_new, app.b_sgo, app.b_diff, app.b_show, app.b_fix, app.b_sexport, app.b_sweg):
        b.pack(fill="x", pady=1)

    # OBD Flashen
    fl = ttk.LabelFrame(parent, text="Ueber OBD flashen (Bootbereich bleibt unberuehrt)", padding=8)
    fl.pack(fill="x", pady=(8, 0))
    app.sel_info = ttk.Label(fl, text="", style="Head.TLabel")
    app.sel_info.grid(row=0, column=0, columnspan=6, sticky="w", pady=(0, 4))
    app.b_dry = ttk.Button(fl, text="Trockenlauf", command=lambda: app.obd_flash(dry=True))
    app.b_flash = ttk.Button(fl, text="Gewaehlten Stand flashen ...", command=app.obd_flash)
    btn_icon(app, app.b_flash, "zap", accent=True)
    app.b_sgofile = ttk.Button(fl, text="SGO-Datei flashen ...", command=app.obd_flash_file)
    app.b_back = ttk.Button(fl, text="Original zurueck ...", command=app.obd_back)
    app.b_dry.grid(row=1, column=0, sticky="w")
    app.b_flash.grid(row=1, column=1, sticky="w", padx=4)
    app.b_sgofile.grid(row=1, column=2, sticky="w", padx=4)
    app.b_back.grid(row=1, column=3, sticky="w", padx=4)

    opt = ttk.Frame(fl)
    opt.grid(row=2, column=0, columnspan=6, sticky="w", pady=(6, 0))
    app.f_modus = ttk.Frame(opt)
    app.f_modus.pack(side="left", padx=(0, 14))
    ttk.Label(app.f_modus, text="Modus:").pack(side="left")
    app.modus = tk.StringVar(value="sicher")
    app.c_modus = ttk.Combobox(app.f_modus, textvariable=app.modus, values=["sicher", "schnell"],
                               state="readonly", width=8)
    app.c_modus.pack(side="left", padx=4)
    app.pruefen = tk.BooleanVar(value=False)
    app.c_pruef = ttk.Checkbutton(opt, text="danach zuruecklesen (Kontroll-Login)", variable=app.pruefen)
    app.c_pruef.pack(side="left", padx=(0, 14))
    app.c_direkt_fl = ttk.Checkbutton(opt, text="4MV Tisch-Bootloader: beim Einschalten direkt einsteigen (ohne WFS)",
                                      variable=app.direkt)
    app.c_direkt_fl.pack(side="left")

    # 4MV K-Line EEPROM (ohne Oeffnen, 8-KB-Helfer in Boot4MV r06) - nur bei 4MV sichtbar!
    ee4 = ttk.LabelFrame(parent, text="4MV EEPROM ueber K-Line schreiben (ohne Oeffnen, 8-KB-Helfer)", padding=8)
    ee4.pack(fill="x", pady=(8, 0))
    app.f_mv4_ee = ee4
    e4r = ttk.Frame(ee4)
    e4r.pack(fill="x")
    app.b_mv4_virgin = ttk.Button(e4r, text="Virgin (Auslieferungszustand) schreiben ...", command=app.obd_4mv_virgin)
    app.b_mv4_eefile = ttk.Button(e4r, text="95080-Datei schreiben ...", command=app.obd_4mv_ee_file)
    app.b_mv4_eerest = ttk.Button(e4r, text="8-KB-Restore (Notfall)", command=app.obd_4mv_ee_restore)
    for b in (app.b_mv4_virgin, app.b_mv4_eefile, app.b_mv4_eerest):
        b.pack(side="left", padx=(0, 6))
    ttk.Label(ee4, text="Flasht nur Sektor 0x004000-0x005FFF (8 KB, ~12 s), schreibt 95080 ueber Boot4MV 0x27EE und "
                        "stellt die originalen 8 KB direkt wieder her. Boot4MV r06 (0x0000-0x3FFF) bleibt unberuehrt.",
              style="Hint.TLabel", wraplength=1040, justify="left").pack(anchor="w", pady=(4, 0))

    # MED7 K-Line EEPROM (ohne Oeffnen, C167-Helfer in 0x8D0000) - nur bei MED7.5.11 sichtbar!
    ee7 = ttk.LabelFrame(parent, text="MED7.5.11 EEPROM ueber K-Line schreiben (ohne Oeffnen, C167-Helfer)", padding=8)
    ee7.pack(fill="x", pady=(8, 0))
    app.f_med7_ee = ee7
    e7r = ttk.Frame(ee7)
    e7r.pack(fill="x")
    app.b_med7_virgin = ttk.Button(e7r, text="Virgin (Auslieferungszustand) schreiben ...", command=app.obd_med7_virgin)
    app.b_med7_eefile = ttk.Button(e7r, text="95040-Datei schreiben ...", command=app.obd_med7_ee_file)
    app.b_med7_eerest = ttk.Button(e7r, text="Flash-Restore (Notfall)", command=app.obd_med7_ee_restore)
    app.med7_ee_flreset = tk.BooleanVar(value=False)
    for b in (app.b_med7_virgin, app.b_med7_eefile, app.b_med7_eerest):
        b.pack(side="left", padx=(0, 6))
    ttk.Checkbutton(e7r, text="Flash-Status (0x1E8-0x1EA) bei Virgin mit zuruecksetzen",
                    variable=app.med7_ee_flreset).pack(side="left", padx=(8, 0))
    ttk.Label(ee7, text="Flasht nur 3 Sektoren (192 KB, ~2-3 min, Bootbereich 0x800000-0x80FFFF bleibt unberuehrt), "
                        "schreibt 95040 per C167-SPI-Helfer und springt direkt in den Bootloader zurueck -> "
                        "Phase 2 stellt die 3 originalen Sektoren wieder her. Fallnetz: Bootmode.",
              style="Hint.TLabel", wraplength=1040, justify="left").pack(anchor="w", pady=(4, 0))

    # ME7.1.1 ST10 K-Line EEPROM (ohne Oeffnen, EXPERIMENTELL) - nur bei ME7 sichtbar!
    eem = ttk.LabelFrame(parent, text="ME7.1.1 (ST10) EEPROM ueber K-Line schreiben (ohne Oeffnen, EXPERIMENTELL)", padding=8)
    eem.pack(fill="x", pady=(8, 0))
    app.f_me7_ee = eem
    emr = ttk.Frame(eem)
    emr.pack(fill="x")
    app.b_me7_virgin = ttk.Button(emr, text="Virgin (Auslieferungszustand) schreiben ...", command=app.obd_me7_virgin)
    app.b_me7_eefile = ttk.Button(emr, text="95P08/95160-Datei schreiben ...", command=app.obd_me7_ee_file)
    app.b_me7_eerest = ttk.Button(emr, text="Flash-Restore (Notfall)", command=app.obd_me7_ee_restore)
    for b in (app.b_me7_virgin, app.b_me7_eefile, app.b_me7_eerest):
        b.pack(side="left", padx=(0, 6))
    ttk.Label(eem, text="[EXPERIMENTELL - noch nicht am echten Steuergeraet getestet] ST10F275 (z.B. 022906032LP): "
                        "flasht nur 2 externe Sektoren (0x800000 & 0x8F0000), schreibt 95P08/95160 ueber P6.3 "
                        "(16-Bit-SPI) und kehrt per RAM[0x0F4000]=1 direkt in den internen ST10-Bootloader zurueck.",
              style="Warn.TLabel", wraplength=1040, justify="left").pack(anchor="w", pady=(4, 0))

    # 4MV Experte+: Voll-BIN inkl. Bootloader (Sektor 0, analog MED7 Chip-Erase, z.B. AUA <-> BBY)
    b4 = ttk.LabelFrame(parent, text="Experte+: 4MV Bootloader / Sektor 0 (0x0000-0x3FFF, z.B. AUA <-> BBY)",
                        style="Danger.TLabelframe", padding=8)
    b4.pack(fill="x", pady=(8, 0))
    app.f_mv4_boot = b4
    b4r = ttk.Frame(b4)
    b4r.pack(fill="x")
    app.b_mv4_boot_full = ttk.Button(b4r, text="Voll-BIN (512 KB inkl. Sektor 0) ...",
                                     command=lambda: app.obd_4mv_boot(nur_boot=False))
    app.b_mv4_boot_only = ttk.Button(b4r, text="Nur Bootloader (Sektor 0, 16 KB) ...",
                                     command=lambda: app.obd_4mv_boot(nur_boot=True))
    for b in (app.b_mv4_boot_full, app.b_mv4_boot_only):
        b.pack(side="left", padx=(0, 6))
    ttk.Label(b4, text="HOCHRISIKO (wie MED7 Chip-Erase): loescht und schreibt Sektor 0 (Bootloader) in ~0,9 s "
                       "aus internem SRAM mit Vorab-Pruefsumme, Blank-Check, Bit-Verify & Retry. Stromausfall "
                       "waehrend dieser ~0,9 s erfordert BDM/Programmer! Stabiles Netzteil Pflicht.",
              style="Hint.TLabel", wraplength=1040, justify="left").pack(anchor="w", pady=(4, 0))

    # Experte / Bootmode (wird dynamisch nur eingeblendet, wenn das Profil es kann!)
    ex = ttk.LabelFrame(parent, text="Experte & Bootmode (nur MED7/ME7)", style="Danger.TLabelframe", padding=8)
    ex.pack(fill="x", pady=(8, 0))
    app.f_expert_flash = ex
    er = ttk.Frame(ex)
    er.pack(fill="x")
    app.b_binobd = ttk.Button(er, text="BIN ueber OBD ...", command=app.obd_bin)
    app.b_bwrite = ttk.Button(er, text="Bootmode: Stand schreiben ...", command=app.boot_write)
    app.b_bfile = ttk.Button(er, text="Bootmode: BIN-Datei ...", command=app.boot_write_file)
    app.b_bewrite = ttk.Button(er, text="Bootmode: EEPROM schreiben ...", command=app.boot_eeprom_write)
    for b in (app.b_binobd, app.b_bwrite, app.b_bfile, app.b_bewrite):
        b.pack(side="left", padx=(0, 6))
    ttk.Label(ex, text=BOOT_HINWEIS, style="Hint.TLabel", wraplength=1040, justify="left").pack(anchor="w", pady=(4, 0))
