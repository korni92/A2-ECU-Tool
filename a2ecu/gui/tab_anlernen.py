"""Reiter 5: WFS3 Anlernen (KWP1281 Kanal 50 - dezentral ueber ECU-AnlernConfig).

Ermoeglicht das gefuehrte Anlernen gebrauchter oder im Auslieferungszustand (Virgin)
befindlicher Motorsteuergeraete (4MV, MED7.5.11, ME7, spaeter weitere Profile) inklusive
optionalem Offline-Upload eines vorhandenen Tacho-EEPROMs (VDO 93C86 2 KB) oder
Alt-Steuergeraete-EEPROMs (512 B / 1 KB) als Fahrzeug-Basis.
"""
import os
import tkinter as tk
from tkinter import ttk

from a2ecu.ecu import anlernen as anl
from a2ecu.gui.common import ask_open, btn_icon, mb


def build_anlernen_tab(app, parent):
    """Baut die eigene Seite fuer das automatische WFS3-Anlernen (KWP1281 Kanal 50)."""
    app.anl_basis_path = tk.StringVar()
    app.anl_basis_data = None
    app.anl_car_pin = tk.StringVar()
    app.anl_wsc = tk.StringVar(value="12345")
    app.anl_modus = tk.StringVar(value="virgin")
    app.anl_donor_pin = tk.StringVar()

    # Profil-Banner oben (zeigt dezentrale AnlernConfig des aktiven Steuergeraets)
    top = ttk.Frame(parent)
    top.pack(fill="x", pady=(0, 8))
    app.anl_prof_lbl = ttk.Label(top, text="", style="Head.TLabel")
    app.anl_prof_lbl.pack(anchor="w")
    app.anl_hint_lbl = ttk.Label(top, text="", style="Hint.TLabel", wraplength=1180, justify="left")
    app.anl_hint_lbl.pack(anchor="w")

    # Mittelteil: links Zielfahrzeug / Tacho-EEPROM-Basis, rechts Ersatz-Steuergeraet
    cols = ttk.Frame(parent)
    cols.pack(fill="both", expand=True)

    # Links: Zielfahrzeug-Basis
    f_car = ttk.LabelFrame(cols, text="1. Zielfahrzeug (Tacho-EEPROM-Basis & Fahrzeug-PIN)", padding=8)
    f_car.pack(side="left", fill="both", expand=True)

    r_up = ttk.Frame(f_car)
    r_up.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 6))
    app.b_anl_load_basis = ttk.Button(r_up, text="Tacho- / Alt-STG-EEPROM laden ...",
                                      command=lambda: _load_basis(app))
    app.b_anl_load_basis.pack(side="left")
    app.b_anl_clr_basis = ttk.Button(r_up, text="Entfernen", width=10,
                                     command=lambda: _clear_basis(app))
    app.b_anl_clr_basis.pack(side="left", padx=(6, 0))
    ttk.Label(r_up, text="optional (VDO 93C86 2 KB / 4MV 1 KB / MED7 512 B)",
              style="Hint.TLabel").pack(side="left", padx=(8, 0))

    app.anl_basis_info = ttk.Label(
        f_car,
        text="Keine Basis-Datei geladen (du kannst die 5-stellige Fahrzeug-PIN auch direkt unten eingeben).",
        style="Hint.TLabel", wraplength=540, justify="left",
    )
    app.anl_basis_info.grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))

    ttk.Label(f_car, text="Fahrzeug-PIN (Tacho, 5-stellig):").grid(row=2, column=0, sticky="w", pady=3)
    app.e_anl_car_pin = ttk.Entry(f_car, textvariable=app.anl_car_pin, width=10)
    app.e_anl_car_pin.grid(row=2, column=1, sticky="w", padx=6)
    ttk.Label(f_car, text="z.B. 02994 (vom Schluesselanhaenger / Tacho-Backup)",
              style="Hint.TLabel").grid(row=2, column=2, sticky="w")

    ttk.Label(f_car, text="Werkstattcode (WSC):").grid(row=3, column=0, sticky="w", pady=3)
    ttk.Entry(f_car, textvariable=app.anl_wsc, width=10).grid(row=3, column=1, sticky="w", padx=6)
    ttk.Label(f_car, text="Standard 12345 (5-stellig)", style="Hint.TLabel").grid(row=3, column=2, sticky="w")

    # Rechts: Ersatz-Steuergeraet (Virgin vs Gebraucht)
    f_ecu = ttk.LabelFrame(cols, text="2. Ersatz-Motorsteuergeraet (im Fahrzeug eingebaut)", padding=8)
    f_ecu.pack(side="left", fill="both", expand=True, padx=(10, 0))

    ttk.Radiobutton(
        f_ecu, text="Virgin / Auslieferungszustand (kein Vorab-Login, direkt Kanal 50)",
        value="virgin", variable=app.anl_modus, command=lambda: _toggle_modus(app),
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=2)
    ttk.Radiobutton(
        f_ecu, text="Gebraucht / Spender-STG (erst KWP1281-Login 0x2B mit Spender-PIN)",
        value="gebraucht", variable=app.anl_modus, command=lambda: _toggle_modus(app),
    ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 8))

    ttk.Label(f_ecu, text="Spender-PIN (nur Gebraucht):").grid(row=2, column=0, sticky="w", pady=3)
    app.e_anl_donor_pin = ttk.Entry(f_ecu, textvariable=app.anl_donor_pin, width=10)
    app.e_anl_donor_pin.grid(row=2, column=1, sticky="w", padx=6)
    app.b_anl_donor_from_ws = ttk.Button(
        f_ecu, text="Aus Werkstatt-EEPROM", command=lambda: _donor_from_werkstatt(app),
    )
    app.b_anl_donor_from_ws.grid(row=2, column=2, sticky="w")

    app.anl_donor_info = ttk.Label(
        f_ecu,
        text="Bei Virgin-Steuergeraeten bleibt die Spender-PIN leer.",
        style="Hint.TLabel", wraplength=520, justify="left",
    )
    app.anl_donor_info.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))

    # Unten: Aktionen & Sicherheits-Checkliste
    f_act = ttk.LabelFrame(parent, text="3. WFS3-Anlernen ausfuehren (KWP1281 Kanal 50)", padding=8)
    f_act.pack(fill="x", pady=(8, 0))

    bar = ttk.Frame(f_act)
    bar.pack(fill="x")
    app.b_anl_status = ttk.Button(bar, text="Status pruefen (MWB 081)", width=24,
                                  command=lambda: _run_status(app))
    app.b_anl_status.pack(side="left")
    app.b_anl_dry = ttk.Button(bar, text="Trockenlauf (Simulation)", width=22,
                               command=lambda: _run_anlernen(app, trocken=True))
    app.b_anl_dry.pack(side="left", padx=(8, 0))
    app.b_anl_start = ttk.Button(bar, text="WFS3 Anlernen starten (Kanal 50) ...",
                                 command=lambda: _run_anlernen(app, trocken=False))
    btn_icon(app, app.b_anl_start, "key-round", accent=True)
    app.b_anl_start.pack(side="left", padx=(14, 0))

    ttk.Label(
        f_act,
        text="Voraussetzungen im Fahrzeug: Zuendung EIN mit angelerntem Fahrzeugschluessel, "
             "Batteriespannung stabil (> 12 V), Motor AUS. Nach erfolgreichem Kanal 50 Zuendung fuer 60 s AUS.",
        style="Hint.TLabel", wraplength=1180, justify="left",
    ).pack(anchor="w", pady=(6, 0))

    _toggle_modus(app)


def refresh_anlernen_tab(app):
    """Aktualisiert die dezentrale Profil-Anzeige auf dem Anlernen-Reiter."""
    if not hasattr(app, "anl_prof_lbl"):
        return
    if not app.g:
        app.anl_prof_lbl.config(text="Kein Steuergeraet gewaehlt.")
        app.anl_hint_lbl.config(text="Bitte oben ein Steuergeraet (z.B. 4MV oder MED7.5.11) waehlen oder anlegen.")
        return
    p = app.g.profile
    cfg = p.anlernen
    if cfg.unterstuetzt:
        bauds = "/".join(str(b) for b in cfg.kwp1281_bauds)
        mwb = f"MWB {cfg.mwb_ident:03d}" + (f" & MWB {cfg.mwb_wfs_status:03d}" if cfg.mwb_wfs_status else "")
        exp_tag = "[EXPERIMENTELL] " if p.experimental else ""
        app.anl_prof_lbl.config(
            text=f"Aktives Profil: {exp_tag}{p.title}  |  KWP1281 0x{cfg.adresse:02X} ({bauds} Baud)  |  Kanal {cfg.kanal_wfs:02d}  |  {mwb}"
        )
        app.anl_hint_lbl.config(text=cfg.hinweis, style=("Warn.TLabel" if p.experimental else "Hint.TLabel"))
        if not app.anl_wsc.get().strip():
            app.anl_wsc.set(f"{cfg.wsc_standard:05d}")
    else:
        app.anl_prof_lbl.config(text=f"Aktives Profil: {p.title} - WFS3-Anlernen noch nicht hinterlegt")
        app.anl_hint_lbl.config(text="Fuer dieses Profil ist noch keine AnlernConfig im ECU-Ordner definiert.")


def _toggle_modus(app):
    gebr = app.anl_modus.get() == "gebraucht"
    st = "!disabled" if gebr else "disabled"
    app.e_anl_donor_pin.state([st])
    if hasattr(app, "b_anl_donor_from_ws"):
        app.b_anl_donor_from_ws.state([st if (gebr and app.g) else "disabled"])
    if gebr:
        app.anl_donor_info.config(
            text="Gebrauchtes STG: Spender-PIN wird vor Kanal 50 per KWP1281-Login (0x2B) gesendet. "
                 "Bei Ablehnung wird sofort abgebrochen (keine Sperrzeit)."
        )
    else:
        app.anl_donor_info.config(text="Bei Virgin-Steuergeraeten bleibt die Spender-PIN leer.")


def _load_basis(app):
    fn = ask_open(parent=app, title="Tacho- oder Alt-STG-EEPROM waehlen",
                  filetypes=[("EEPROM-Dump", "*.bin *.BIN *.eep *.EEP"), ("Alle", "*")])
    if not fn:
        return
    try:
        info = anl.basis_eeprom_lesen(fn)
    except Exception as e:
        mb.showerror("Basis-EEPROM", str(e), parent=app)
        return
    app.anl_basis_path.set(fn)
    app.anl_basis_data = info
    parts = [f"Datei: {os.path.basename(fn)}  ({info['quelle']})"]
    meta = []
    if info.get("teilenummer"):
        meta.append(f"TN: {info['teilenummer']}")
    if info.get("fgn"):
        meta.append(f"FIN: {info['fgn']}")
    if info.get("immo_id"):
        meta.append(f"WFS-ID: {info['immo_id']}")
    if info.get("pin_text"):
        meta.append(f"PIN: {info['pin_text']}")
        app.anl_car_pin.set(info["pin_text"])
    if meta:
        parts.append(" | ".join(meta))
    if info.get("hinweis"):
        parts.append(info["hinweis"])
    app.anl_basis_info.config(text="\n".join(parts))
    app.log(f"  OK     Fahrzeug-Basis geladen: {os.path.basename(fn)} ({info['quelle']})", "ok")


def _clear_basis(app):
    app.anl_basis_path.set("")
    app.anl_basis_data = None
    app.anl_basis_info.config(
        text="Keine Basis-Datei geladen (du kannst die 5-stellige Fahrzeug-PIN auch direkt unten eingeben)."
    )


def _donor_from_werkstatt(app):
    if not app.g:
        return
    try:
        info = anl.spender_pin_aus_werkstatt(app.g)
    except Exception as e:
        mb.showerror("Werkstatt-EEPROM", str(e), parent=app)
        return
    if not info:
        mb.showinfo("Werkstatt-EEPROM",
                    "Fuer dieses Steuergeraet liegt noch kein EEPROM-Original in der Werkstatt.", parent=app)
        return
    if not info.get("pin_text"):
        mb.showinfo("Werkstatt-EEPROM",
                    f"EEPROM {info['original_id']} enthaelt keine angelernte Spender-PIN (vermutlich bereits Virgin).",
                    parent=app)
        return
    app.anl_donor_pin.set(info["pin_text"])
    app.anl_donor_info.config(
        text=f"Spender-PIN {info['pin_text']} aus {info['original_id']} uebernommen "
             f"(FIN: {info['fgn'] or '-'}, WFS-ID: {info['immo_id'] or '-'})."
    )


def _run_status(app):
    if not app.g:
        return
    args = ["anlernen", "status", app.g.name, "--modus", app.anl_modus.get()] + app.conn_args()
    app.run(args)


def _run_anlernen(app, trocken=False):
    if not app.g:
        return
    modus = app.anl_modus.get()
    car_raw = app.anl_car_pin.get().strip()
    try:
        car_pin = anl.parse_pin(car_raw)
    except ValueError as e:
        mb.showerror("Fahrzeug-PIN", str(e), parent=app)
        return

    donor_pin = None
    if modus == "gebraucht":
        try:
            donor_pin = anl.parse_pin(app.anl_donor_pin.get().strip())
        except ValueError as e:
            mb.showerror("Spender-PIN", f"Fuer Modus 'Gebraucht' erforderlich: {e}", parent=app)
            return

    wsc_raw = app.anl_wsc.get().strip() or "12345"
    try:
        wsc = int(wsc_raw, 10)
        if not (0 <= wsc <= 99999):
            raise ValueError
    except ValueError:
        mb.showerror("Werkstattcode", "Bitte eine gueltige 5-stellige Zahl (0..99999) fuer WSC eingeben.", parent=app)
        return

    if not trocken:
        cfg = app.g.profile.anlernen
        lines = [
            f"Steuergeraet: {app.g.name} ({app.g.profile.title})",
            f"Modus: {modus.upper()}"
            + (f"  (Login 0x2B mit Spender-PIN {anl.format_pin(donor_pin)})" if donor_pin else "  (kein Login)"),
            f"Kanal {cfg.kanal_wfs:02d} Ziel-Fahrzeug-PIN: {anl.format_pin(car_pin)}  (WSC {wsc:05d})",
        ]
        if app.anl_basis_data:
            if app.anl_basis_data.get("fgn"):
                lines.append(f"Erwartete Ziel-FIN: {app.anl_basis_data['fgn']}")
            if app.anl_basis_data.get("immo_id"):
                lines.append(f"Erwartete WFS-ID:   {app.anl_basis_data['immo_id']}")
        lines.append("\nZuendung im Fahrzeug mit angelerntem Schluessel EIN, Motor AUS?")
        if not mb.askyesno("WFS3 Anlernen starten (Kanal 50)", "\n".join(lines), parent=app):
            return

    args = ["anlernen", "starten", app.g.name,
            "--modus", modus,
            "--fahrzeug-pin", anl.format_pin(car_pin),
            "--wsc", str(wsc),
            "--ja"]
    if donor_pin is not None:
        args += ["--spender-pin", anl.format_pin(donor_pin)]
    if app.anl_basis_path.get().strip():
        args += ["--basis-eeprom", app.anl_basis_path.get().strip()]
    if trocken:
        args.append("--trocken")
    else:
        args += app.conn_args()
    app.run(args)
