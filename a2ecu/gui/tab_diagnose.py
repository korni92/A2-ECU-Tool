"""Reiter 1: Diagnose (Basis-Diagnose + steuergeraeteuebergreifender VAG-KWP1281-Service)."""
import tkinter as tk
from tkinter import ttk

from a2ecu.gui.common import mb, zeile


def build_diagnose_tab(app, parent):
    """Baut den Diagnose-Reiter: links Basis-Diagnose, rechts VAG-Service (KWP1281)."""
    row = ttk.Frame(parent)
    row.pack(fill="both", expand=True)

    # Links: Standard-Diagnose
    dg = ttk.LabelFrame(row, text="Basis-Diagnose (kein Flash-Login, kein Zaehler)", padding=8)
    dg.pack(side="left", fill="both", expand=True)
    app.b_ident = zeile(dg, 0, "Identifikation", lambda: app.diag("ident"),
                        "Teilenummer, SW-Version, Flash-Status, 4MV-Sperrtimer")
    app.b_dtc = zeile(dg, 1, "Fehlerspeicher lesen", lambda: app.diag("fehler"),
                      "gespeicherte Fehlercodes auslesen")
    app.b_clr = zeile(dg, 2, "Fehlerspeicher loeschen ...", app.diag_clear,
                      "zeigt vorher und nachher")
    app.b_eep = zeile(dg, 3, "EEPROM lesen (OBD)", lambda: app.diag("eeprom"),
                      "MED7: 95040 (0x600000) | 4MV: 95080-RAM-Spiegel (inkl. WFS3/PIN)")
    app.b_baud = zeile(dg, 4, "Baudrate suchen (roh)", lambda: app.diag("baudsuche"),
                       "sucht K-Line-Baudrate des Steuergeraets (~1 min)")

    # Rechts: VAG-KWP1281-Service (Messwerte, Codierung, Anpassung Kanal 50 / 60)
    sv = ttk.LabelFrame(row, text="VAG-Service (KWP1281: Messwerte, Codierung, Anpassung)", padding=8)
    sv.pack(side="left", fill="both", expand=True, padx=(10, 0))

    app.svc_adr = tk.StringVar(value="0x01")
    app.svc_login = tk.StringVar()
    app.svc_grp = tk.StringVar(value="1")
    app.svc_code = tk.StringVar()
    app.svc_ch = tk.StringVar(value="50")
    app.svc_val = tk.StringVar()

    # Gemeinsame Zeile: Adresse + optionaler Login
    r0 = ttk.Frame(sv)
    r0.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 8))
    ttk.Label(r0, text="Adresse:").pack(side="left")
    ttk.Combobox(r0, textvariable=app.svc_adr, values=["0x01", "0x17", "0x03", "0x08", "0x15"],
                 width=6).pack(side="left", padx=(4, 12))
    ttk.Label(r0, text="Login / PIN (optional):").pack(side="left")
    ttk.Entry(r0, textvariable=app.svc_login, width=8).pack(side="left", padx=4)
    ttk.Label(r0, text="z.B. 02994", style="Hint.TLabel").pack(side="left")

    # Messwertblock
    ttk.Label(sv, text="Messwertblock:").grid(row=1, column=0, sticky="w", pady=3)
    ttk.Entry(sv, textvariable=app.svc_grp, width=6).grid(row=1, column=1, sticky="w", padx=4)
    app.b_svc_grp = ttk.Button(sv, text="Lesen", width=12, command=lambda: _run_group(app))
    app.b_svc_grp.grid(row=1, column=2, sticky="w", padx=4)
    ttk.Label(sv, text="Gruppe 0..255", style="Hint.TLabel").grid(row=1, column=3, sticky="w")

    # Codierung
    ttk.Label(sv, text="Codierung:").grid(row=2, column=0, sticky="w", pady=3)
    ttk.Entry(sv, textvariable=app.svc_code, width=8).grid(row=2, column=1, sticky="w", padx=4)
    app.b_svc_code = ttk.Button(sv, text="Schreiben ...", width=12, command=lambda: _run_recode(app))
    app.b_svc_code.grid(row=2, column=2, sticky="w", padx=4)
    ttk.Label(sv, text="0..32767", style="Hint.TLabel").grid(row=2, column=3, sticky="w")

    # Anpassung (Kanal 50 WFS3, Kanal 60 Drosselklappe, ...)
    ttk.Separator(sv, orient="horizontal").grid(row=3, column=0, columnspan=4, sticky="ew", pady=8)
    ttk.Label(sv, text="Anpassungskanal:").grid(row=4, column=0, sticky="w", pady=3)
    ttk.Entry(sv, textvariable=app.svc_ch, width=6).grid(row=4, column=1, sticky="w", padx=4)
    ttk.Label(sv, text="Neuer Wert (opt.):").grid(row=5, column=0, sticky="w", pady=3)
    ttk.Entry(sv, textvariable=app.svc_val, width=10).grid(row=5, column=1, sticky="w", padx=4)
    bf = ttk.Frame(sv)
    bf.grid(row=4, column=2, rowspan=2, columnspan=2, sticky="w", padx=4)
    app.b_svc_aread = ttk.Button(bf, text="Kanal lesen", width=13, command=lambda: _run_adapt(app, save=False))
    app.b_svc_asave = ttk.Button(bf, text="Testen & speichern ...", width=19, command=lambda: _run_adapt(app, save=True))
    app.b_svc_aread.pack(side="left", padx=(0, 4))
    app.b_svc_asave.pack(side="left")
    ttk.Label(sv, text="Tipp WFS3 (Kanal 50): oben Spender-PIN als Login (bei Virgin leer lassen), "
                       "Kanal 50, neuer Wert = Tacho-PIN des Zielfahrzeugs.",
              style="Hint.TLabel", wraplength=420, justify="left").grid(
        row=6, column=0, columnspan=4, sticky="w", pady=(8, 0))


def _base_svc_args(app, aktion):
    args = ["diag", aktion, app.g.name, "--adresse", app.svc_adr.get().strip() or "0x01"]
    login = app.svc_login.get().strip()
    if login:
        args += ["--login", login]
    return args + app.conn_args()


def _run_group(app):
    try:
        grp = int(app.svc_grp.get().strip(), 0)
    except ValueError:
        mb.showerror("Messwertblock", "Bitte eine Gruppennummer (0..255) eingeben.", parent=app)
        return
    app.run(_base_svc_args(app, "messen") + ["--gruppe", str(grp)])


def _run_recode(app):
    try:
        code = int(app.svc_code.get().strip(), 0)
    except ValueError:
        mb.showerror("Codierung", "Bitte eine Codierung (0..32767) eingeben.", parent=app)
        return
    if mb.askyesno("Codierung", f"Codierung {code:05d} an Adresse {app.svc_adr.get()} schreiben?", parent=app):
        app.run(_base_svc_args(app, "codieren") + ["--code", str(code), "--ja"])


def _run_adapt(app, save=False):
    try:
        ch = int(app.svc_ch.get().strip(), 0)
    except ValueError:
        mb.showerror("Anpassung", "Bitte eine Kanalnummer (0..255) eingeben.", parent=app)
        return
    args = _base_svc_args(app, "anpassen") + ["--kanal", str(ch)]
    val = app.svc_val.get().strip()
    if save:
        if not val:
            mb.showerror("Anpassung", "Zum Speichern bitte einen neuen Wert eingeben.", parent=app)
            return
        if not mb.askyesno("Anpassung speichern",
                           f"Wert {val} in Kanal {ch:02d} (Adresse {app.svc_adr.get()}) testen und speichern?",
                           parent=app):
            return
        args += ["--wert", val, "--speichern", "--ja"]
    elif val:
        args += ["--wert", val]
    app.run(args)
