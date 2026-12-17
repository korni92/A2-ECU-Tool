"""Reiter 2: Lesen & Sichern (OBD + profilabhaengiger Bootmode + Originale/Backups)."""
import tkinter as tk
from tkinter import ttk

from a2ecu.gui.common import BOOT_HINWEIS, zeile


def build_sichern_tab(app, parent):
    """Baut den Sichern-Reiter. Bootmode-Bereich wird bei ECUs ohne Bootmode automatisch ausgeblendet."""
    row = ttk.Frame(parent)
    row.pack(fill="x")
    app.sichern_row = row

    ob = ttk.LabelFrame(row, text="Ueber OBD lesen (Bootloader-Login)", padding=8)
    ob.pack(side="left", fill="both", expand=True)
    app.b_read = zeile(ob, 0, "Flash lesen (OBD)", app.obd_read,
                       "kompletter Flash ueber K-Line; automatisch als Original gesichert", width=20)
    app.erzw = tk.BooleanVar(value=False)
    app.c_erzw = ttk.Checkbutton(ob, text="MED7: danach abschliessen (Bit 7 loeschen, Programmierungen +1)",
                                 variable=app.erzw)
    app.c_erzw.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
    app.direkt = tk.BooleanVar(value=False)
    app.c_direkt = ttk.Checkbutton(ob, text="4MV Tisch-Bootloader: beim Einschalten direkt einsteigen (ohne WFS)",
                                   variable=app.direkt)
    app.c_direkt.grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))

    # Bootmode-Kasten (wird von _apply_capabilities nur bei MED7/ME7 eingeblendet!)
    bm = ttk.LabelFrame(row, text="Im Bootmode lesen (ME7BootTool)", padding=8)
    bm.pack(side="left", fill="both", expand=True, padx=(10, 0))
    app.f_boot_read = bm
    app.b_bread = zeile(bm, 0, "Flash lesen", app.boot_read, "kompletter Flash inkl. Bootbereich", width=18)
    app.b_beread = zeile(bm, 1, "EEPROM lesen", app.boot_eeprom_read, "95040, vollstaendig (512 Byte)", width=18)
    ttk.Label(bm, text=BOOT_HINWEIS, style="Hint.TLabel", wraplength=500,
              justify="left").grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

    # Originale-Liste
    of = ttk.LabelFrame(parent, text="Originale / Sicherungen (schreibgeschuetzt: Flash, SGO, EEPROM)", padding=6)
    of.pack(fill="both", expand=True, pady=(8, 0))
    app.orig = ttk.Treeview(of, columns=("art", "groesse", "sha", "datei"), show="headings", height=5)
    for c, tt, w in (("art", "Art", 110), ("groesse", "Byte", 80), ("sha", "SHA-256", 140), ("datei", "Datei", 580)):
        app.orig.heading(c, text=tt)
        app.orig.column(c, width=w, anchor="w")
    app.orig.pack(side="left", fill="both", expand=True)
    obb = ttk.Frame(of)
    obb.pack(side="left", fill="y", padx=(6, 0))
    app.b_import = ttk.Button(obb, text="Importieren ...", command=app.do_import)
    app.b_oshow = ttk.Button(obb, text="Anzeigen", command=app.show_original)
    app.b_oexport = ttk.Button(obb, text="Exportieren ...", command=lambda: app.exportieren("o"))
    app.b_oweg = ttk.Button(obb, text="Entfernen ...", command=lambda: app.entfernen("o"))
    for b in (app.b_import, app.b_oshow, app.b_oexport, app.b_oweg):
        b.pack(fill="x", pady=1)
    app.orig.bind("<<TreeviewSelect>>", lambda e: app.update_buttons())
    app.orig.bind("<Double-1>", lambda e: app.show_original() if len(app.orig_selected()) == 1 else None)
