"""Reiter 6: VDO Tacho-EEPROM (Audi A2 8Z0 920 D04-D06, 93C86 = 2048 Byte).

Offline-Werkzeug fuer Audi-A2-VDO-Kombiinstrument-Dumps (a2ecu/cluster/vdo_a2.py):
  - Anzeige von Teilenummer/SW, FIN, WFS3-ID, WFS3-PIN, km-Stand (nur lesend!) & Patch-Slot 0x32A
  - 1-Klick-Presets: Benzin/FSI <-> Diesel, 34 L alt <-> 34 L 1.2 TDI inv. <-> 42 L neu inv., 240/200/UK mph
  - Manueller Kennlinien-Editor fuer Tachoskala (7 Pkt), Drehzahlmesser und Tankkennlinie (8 Pkt)
  - SW7300 Staging-Patch (0x32A-0x38D) mit ausdruecklicher Schutzpruefung fuer A2-Werks-Patches
  - Speichert immer als neue .bin-Kopie (das Original bleibt unveraendert)
"""
import datetime
import importlib.util
import os
import threading
import tkinter as tk
from tkinter import ttk

from a2ecu.cluster import vdo_a2
from a2ecu.gui import tab_tacho_cfg, tacho_sim
from a2ecu.gui.common import Dialog, ask_open, ask_save, btn_icon, mb


def _find_local_vdo_tool() -> str:
    """Sucht optional ein lokales v2/engineering.py (steht in .gitignore, nicht Teil des Repos)."""
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.abspath(os.path.join(here, "..", "..", "engineering.py"))
    return path if os.path.isfile(path) else ""


def _load_local_vdo_module(path: str):
    spec = importlib.util.spec_from_file_location("_local_engineering_vdo", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Konnte lokales engineering.py nicht laden: {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "VdoD04Client"):
        raise RuntimeError(f"VdoD04Client nicht in {path} gefunden")
    return mod


_RPM_KEYS = list(vdo_a2.DREHZAHL_PRESETS.keys())
_TANK_KEYS = list(vdo_a2.TANK_PRESETS.keys())
_TACHO_KEYS = list(vdo_a2.TACHO_PRESETS.keys())
_TEMP_KEYS = list(vdo_a2.TEMP_PRESETS.keys())
_STAG_VARIANTS = {
    "kanal19": "1. Kanal 19 + Werkspatch (VCDS 0/1/2/3xxxx: Aus / 2Z / 4Z / 4Z+Licht)",
    "kompakt": "2. Kompakt mit Werkspatch (nur Drehzahl + Tacho, 100/100 B)",
    "alle4": "3. Klassisch ohne Werkspatch (alle 4 Anzeigen, 100 B)",
}
_STAG_DAUER_ITEMS = list(vdo_a2.STAGING_DAUER_PRESETS.items())
_K19_ITEMS = list(vdo_a2.KANAL19_MODES.items())


def build_tacho_tab(app, parent):
    """Baut den eigenen Reiter fuer VDO-Tacho-EEPROMs (Audi A2 93C86)."""
    app.ki_path = ""
    app.ki_orig = None
    app.ki_data = None
    app.ki_ext_tool = _find_local_vdo_tool()
    app.ki_ext_busy = False

    app.ki_rpm_choice = tk.StringVar(value=vdo_a2.DREHZAHL_PRESETS[_RPM_KEYS[0]]["titel"])
    app.ki_rpm_extras = tk.BooleanVar(value=True)
    app.ki_tank_choice = tk.StringVar(value=vdo_a2.TANK_PRESETS[_TANK_KEYS[0]]["titel"])
    app.ki_tacho_choice = tk.StringVar(value=vdo_a2.TACHO_PRESETS[_TACHO_KEYS[0]]["titel"])
    app.ki_temp_choice = tk.StringVar(value=vdo_a2.TEMP_PRESETS[_TEMP_KEYS[0]]["titel"])
    app.ki_stag_variant = tk.StringVar(value=_STAG_VARIANTS["kanal19"])
    app.ki_stag_k19 = tk.StringVar(value=vdo_a2.KANAL19_MODES[3])
    app.ki_stag_dauer = tk.StringVar(value=vdo_a2.STAGING_DAUER_PRESETS[0x28])
    app.ki_stag_targets = tk.StringVar(value=", ".join(str(v) for v in vdo_a2.STAGING_A2_TARGETS))

    # Manuelle Kennlinien-Felder
    app.ki_man_sp_x = tk.StringVar()
    app.ki_man_sp_y = tk.StringVar()
    app.ki_man_rpm_f108 = tk.StringVar()
    app.ki_man_rpm_f10c = tk.StringVar()
    app.ki_man_rpm_x = tk.StringVar()
    app.ki_man_rpm_y = tk.StringVar()
    app.ki_man_tk_adc = tk.StringVar()
    app.ki_man_tk_inh = tk.StringVar()
    app.ki_man_tk_anz = tk.StringVar()
    app.ki_man_tmp_x = tk.StringVar()
    app.ki_man_tmp_y = tk.StringVar()
    app.ki_w_val = tk.StringVar()
    app.ki_z_val = tk.StringVar()
    app.ki_funkuhr_on = tk.BooleanVar(value=False)
    app.ki_kfis_lh = tk.BooleanVar(value=False)

    # Kopfzeile: Laden, Diff, Zuruecksetzen, Speichern, Uebernahme nach WFS3-Anlernen
    bar = ttk.Frame(parent)
    bar.pack(fill="x", pady=(0, 6))
    b_load = ttk.Button(bar, text="Tacho-EEPROM laden (2 KB) ...", command=lambda: _load_ki(app))
    btn_icon(app, b_load, "folder-open", accent=True)
    b_load.pack(side="left")
    app.b_ki_diff = ttk.Button(bar, text="Diff", command=lambda: _show_diff(app))
    btn_icon(app, app.b_ki_diff, "git-compare")
    app.b_ki_diff.pack(side="left", padx=(6, 0))
    app.b_ki_reset = ttk.Button(bar, text="Zuruecksetzen", command=lambda: _reset_ki(app))
    btn_icon(app, app.b_ki_reset, "rotate-ccw")
    app.b_ki_reset.pack(side="left", padx=(4, 0))
    app.b_ki_save = ttk.Button(bar, text="Als neue BIN speichern ...", command=lambda: _save_ki(app))
    btn_icon(app, app.b_ki_save, "save")
    app.b_ki_save.pack(side="left", padx=(8, 0))
    ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
    app.b_ki_ext_read = ttk.Button(bar, text="Tacho lesen (extern)",
                                   command=lambda: _ext_read_ki(app))
    app.b_ki_ext_read.pack(side="left")
    app.b_ki_ext_diff = ttk.Button(bar, text="Diff flashen (extern)",
                                   command=lambda: _ext_diff_ki(app))
    app.b_ki_ext_diff.pack(side="left", padx=(4, 0))
    app.b_ki_to_anl = ttk.Button(bar, text="Nach WFS3-Anlernen",
                                 command=lambda: _send_to_anlernen(app))
    btn_icon(app, app.b_ki_to_anl, "key-round")
    app.b_ki_to_anl.pack(side="right")

    # Info-Banner (nur lesend)
    app.ki_info_lbl = ttk.Label(
        parent,
        text="Kein VDO-Tacho-EEPROM geladen. Funktioniert komplett offline ohne seriellen Port.",
        style="Hint.TLabel", wraplength=1180, justify="left",
    )
    app.ki_info_lbl.pack(anchor="w", pady=(0, 6))

    # Unterreiter: 1) Umbau, Kennlinien & Staging  |  2) Patch-Konfigurator (Baukasten)  |  3) Simulation & Kurven
    app.ki_sub_nb = ttk.Notebook(parent)
    app.ki_sub_nb.pack(fill="both", expand=True)
    sub_edit = ttk.Frame(app.ki_sub_nb, padding=4)
    sub_cfg = ttk.Frame(app.ki_sub_nb, padding=4)
    sub_sim = ttk.Frame(app.ki_sub_nb, padding=4)
    app.ki_sub_nb.add(sub_edit, text="Umbau, Kennlinien & Staging")
    app.ki_sub_nb.add(sub_cfg, text="Patch-Konfigurator (Baukasten)")
    app.ki_sub_nb.add(sub_sim, text="Simulation & Kurven (VDO-Ansicht)")
    app.ki_sub_nb.bind("<<NotebookTabChanged>>", lambda _e: (tab_tacho_cfg.refresh_configurator(app), tacho_sim.refresh_sim(app)))

    # Zweispaltiger Arbeitsbereich im Edit-Unterreiter
    cols = ttk.Frame(sub_edit)
    cols.pack(fill="both", expand=True)

    # LINKS: 1-Klick-Presets + Staging (0x32A)
    left = ttk.Frame(cols)
    left.pack(side="left", fill="both", expand=True)

    fp = ttk.LabelFrame(left, text="1-Klick-Umbau (verifizierte A2-VDO-Presets)", padding=8)
    fp.pack(fill="x")

    ttk.Label(fp, text="Drehzahlmesser:").grid(row=0, column=0, sticky="w", pady=3)
    ttk.Combobox(fp, textvariable=app.ki_rpm_choice, state="readonly", width=44,
                 values=[vdo_a2.DREHZAHL_PRESETS[k]["titel"] for k in _RPM_KEYS]).grid(
        row=0, column=1, sticky="ew", padx=6)
    app.b_ki_rpm = ttk.Button(fp, text="Anwenden", width=11, command=lambda: _apply_rpm(app))
    app.b_ki_rpm.grid(row=0, column=2, sticky="w")
    ttk.Checkbutton(fp, text="FSI-/MJ03-Zusatzbytes mit angleichen (0x092, 0x12A, 0x136, 0x145)",
                    variable=app.ki_rpm_extras).grid(row=1, column=1, columnspan=2, sticky="w", padx=6, pady=(0, 4))

    ttk.Label(fp, text="Tankkennlinie:").grid(row=2, column=0, sticky="w", pady=3)
    ttk.Combobox(fp, textvariable=app.ki_tank_choice, state="readonly", width=44,
                 values=[vdo_a2.TANK_PRESETS[k]["titel"] for k in _TANK_KEYS]).grid(
        row=2, column=1, sticky="ew", padx=6)
    app.b_ki_tank = ttk.Button(fp, text="Anwenden", width=11, command=lambda: _apply_tank(app))
    app.b_ki_tank.grid(row=2, column=2, sticky="w")

    ttk.Label(fp, text="Tachoskala:").grid(row=3, column=0, sticky="w", pady=3)
    ttk.Combobox(fp, textvariable=app.ki_tacho_choice, state="readonly", width=44,
                 values=[vdo_a2.TACHO_PRESETS[k]["titel"] for k in _TACHO_KEYS]).grid(
        row=3, column=1, sticky="ew", padx=6)
    app.b_ki_tacho = ttk.Button(fp, text="Anwenden", width=11, command=lambda: _apply_tacho(app))
    app.b_ki_tacho.grid(row=3, column=2, sticky="w")

    ttk.Label(fp, text="Wassertemp:").grid(row=4, column=0, sticky="w", pady=3)
    ttk.Combobox(fp, textvariable=app.ki_temp_choice, state="readonly", width=44,
                 values=[vdo_a2.TEMP_PRESETS[k]["titel"] for k in _TEMP_KEYS]).grid(
        row=4, column=1, sticky="ew", padx=6)
    app.b_ki_temp = ttk.Button(fp, text="Anwenden", width=11, command=lambda: _apply_temp(app))
    app.b_ki_temp.grid(row=4, column=2, sticky="w")
    fp.columnconfigure(1, weight=1)

    # Staging-Generator (0x32A-0x585, mit Erhalt beider A2-Werks-Patches + VCDS Kanal 19 + 65C02-Selbsttest)
    fs = ttk.LabelFrame(left, text="Zeigerwischen / Staging-Generator (0x32A-0x585, ROM SW7300)", padding=8)
    fs.pack(fill="x", pady=(8, 0))
    app.ki_patch_lbl = ttk.Label(
        fs, text="Patch-Bereich 0x32A-0x585 (604 B): kein Dump geladen.",
        style="Hint.TLabel", wraplength=540, justify="left",
    )
    app.ki_patch_lbl.pack(anchor="w")

    sg = ttk.Frame(fs)
    sg.pack(fill="x", pady=(6, 0))
    ttk.Label(sg, text="Variante:").grid(row=0, column=0, sticky="w", pady=2)
    cb_var = ttk.Combobox(sg, textvariable=app.ki_stag_variant, state="readonly", width=56,
                          values=list(_STAG_VARIANTS.values()))
    cb_var.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(6, 0))
    cb_var.bind("<<ComboboxSelected>>", lambda _e: _sync_staging_variant_ui(app))

    ttk.Label(sg, text="Start-Modus Kanal 19 (0x1DE):").grid(row=1, column=0, sticky="w", pady=2)
    app.cb_ki_k19 = ttk.Combobox(sg, textvariable=app.ki_stag_k19, state="readonly", width=56,
                                 values=[v for _, v in _K19_ITEMS])
    app.cb_ki_k19.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(6, 0))

    ttk.Label(sg, text="Dauer (Vorauswahl / frei):").grid(row=2, column=0, sticky="w", pady=2)
    ttk.Combobox(sg, textvariable=app.ki_stag_dauer, state="normal", width=28,
                 values=[v for _, v in _STAG_DAUER_ITEMS]).grid(row=2, column=1, sticky="ew", padx=(6, 6))
    ttk.Label(sg, text="z.B. 0.7 s, 45 oder 0x28 (0,32-1,92 s)", style="Hint.TLabel").grid(
        row=2, column=2, sticky="w")

    app.ki_stag_targets_lbl = ttk.Label(sg, text="Endpunkte (RPM, Tank, Temp, Tacho):")
    app.ki_stag_targets_lbl.grid(row=3, column=0, sticky="w", pady=2)
    sf = ttk.Frame(sg)
    sf.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(6, 0))
    app.e_ki_stag_targets = ttk.Entry(sf, textvariable=app.ki_stag_targets, width=26)
    app.e_ki_stag_targets.pack(side="left", fill="x", expand=True)
    app.b_ki_stag_std = ttk.Button(sf, text="Aus Dump kalibrieren", width=20, command=lambda: _fill_a2_standard_targets(app))
    app.b_ki_stag_std.pack(side="left", padx=(4, 0))
    sg.columnconfigure(1, weight=1)

    sb = ttk.Frame(fs)
    sb.pack(fill="x", pady=(6, 0))
    app.b_ki_stag_on = ttk.Button(sb, text="Staging generieren & einbauen",
                                  command=lambda: _apply_staging(app))
    btn_icon(app, app.b_ki_stag_on, "sparkles", accent=True)
    app.b_ki_stag_on.pack(side="left")
    app.b_ki_stag_off = ttk.Button(sb, text="Slot 0x32A leeren (0x00)",
                                   command=lambda: _remove_staging(app))
    btn_icon(app, app.b_ki_stag_off, "trash-2")
    app.b_ki_stag_off.pack(side="left", padx=(6, 0))

    # RECHTS: Manueller Kennlinien-Editor
    fm = ttk.LabelFrame(cols, text="Manueller Kennlinien-Editor (kommagetrennte Werte, U16 LE)", padding=8)
    fm.pack(side="left", fill="both", expand=True, padx=(10, 0))

    # Tacho (7 Pkt)
    ttk.Label(fm, text="Tacho X (7x 1/16 km/h @ 0x0C6):").grid(row=0, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_sp_x, width=42).grid(row=0, column=1, sticky="ew", padx=4)
    ttk.Label(fm, text="Tacho Y (7x Schritte @ 0x0D6):").grid(row=1, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_sp_y, width=42).grid(row=1, column=1, sticky="ew", padx=4)
    app.b_ki_man_sp = ttk.Button(fm, text="Tacho uebernehmen", width=18, command=lambda: _apply_man_tacho(app))
    app.b_ki_man_sp.grid(row=0, column=2, rowspan=2, sticky="w", padx=(4, 0))

    ttk.Separator(fm, orient="horizontal").grid(row=2, column=0, columnspan=3, sticky="ew", pady=5)

    # Drehzahl (2+3 Pkt)
    r_fl = ttk.Frame(fm)
    r_fl.grid(row=3, column=0, columnspan=2, sticky="ew", pady=2)
    ttk.Label(r_fl, text="0x108 (01=B/03=D):").pack(side="left")
    ttk.Entry(r_fl, textvariable=app.ki_man_rpm_f108, width=5).pack(side="left", padx=(4, 10))
    ttk.Label(r_fl, text="0x10C (20=B/1E=D):").pack(side="left")
    ttk.Entry(r_fl, textvariable=app.ki_man_rpm_f10c, width=5).pack(side="left", padx=(4, 10))
    ttk.Label(r_fl, text="RPM (2x):").pack(side="left")
    ttk.Entry(r_fl, textvariable=app.ki_man_rpm_x, width=14).pack(side="left", padx=4)

    ttk.Label(fm, text="Drehzahl Zeiger (3x @ 0x112):").grid(row=4, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_rpm_y, width=42).grid(row=4, column=1, sticky="ew", padx=4)
    app.b_ki_man_rpm = ttk.Button(fm, text="Drehzahl uebernehmen", width=18, command=lambda: _apply_man_rpm(app))
    app.b_ki_man_rpm.grid(row=3, column=2, rowspan=2, sticky="w", padx=(4, 0))

    ttk.Separator(fm, orient="horizontal").grid(row=5, column=0, columnspan=3, sticky="ew", pady=5)

    # Tank (8 Pkt)
    ttk.Label(fm, text="Tank Geber ADC (8x @ 0x15E):").grid(row=6, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_tk_adc, width=42).grid(row=6, column=1, sticky="ew", padx=4)
    ttk.Label(fm, text="Tank Inhalt 1/8 L (8x @ 0x16E):").grid(row=7, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_tk_inh, width=42).grid(row=7, column=1, sticky="ew", padx=4)
    ttk.Label(fm, text="Tank Anzeige 1/8 L (8x @ 0x180):").grid(row=8, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_tk_anz, width=42).grid(row=8, column=1, sticky="ew", padx=4)
    app.b_ki_man_tk = ttk.Button(fm, text="Tank uebernehmen", width=18, command=lambda: _apply_man_tank(app))
    app.b_ki_man_tk.grid(row=6, column=2, rowspan=3, sticky="w", padx=(4, 0))

    ttk.Separator(fm, orient="horizontal").grid(row=9, column=0, columnspan=3, sticky="ew", pady=5)

    # Kuehlmitteltemp (6 Pkt, 0x13F degC*8 -> 0x14B Schritte)
    ttk.Label(fm, text="Wassertemp X (6x 1/8 degC @ 0x13F):").grid(row=10, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_tmp_x, width=42).grid(row=10, column=1, sticky="ew", padx=4)
    ttk.Label(fm, text="Wassertemp Y (6x Schritte @ 0x14B):").grid(row=11, column=0, sticky="w", pady=2)
    ttk.Entry(fm, textvariable=app.ki_man_tmp_y, width=42).grid(row=11, column=1, sticky="ew", padx=4)
    app.b_ki_man_tmp = ttk.Button(fm, text="Temp uebernehmen", width=18, command=lambda: _apply_man_temp(app))
    app.b_ki_man_tmp.grid(row=10, column=2, rowspan=2, sticky="w", padx=(4, 0))

    ttk.Separator(fm, orient="horizontal").grid(row=12, column=0, columnspan=3, sticky="ew", pady=5)

    # W-Wert / Zeiger-K-Wert (0x0B5-0x0C0 + CS 0x0B0) & Funkuhr (0x01D4 Bit 5)
    app.ki_w_info_lbl = ttk.Label(
        fm, text="W-Wert (0x0B5-0x0C0) & Funkuhr (0x01D4): kein Dump geladen.",
        style="Hint.TLabel",
    )
    app.ki_w_info_lbl.grid(row=13, column=0, columnspan=3, sticky="w", pady=(0, 2))
    wf = ttk.Frame(fm)
    wf.grid(row=14, column=0, columnspan=3, sticky="ew", pady=2)
    ttk.Label(wf, text="W-Wert (Imp/km):").pack(side="left")
    ttk.Entry(wf, textvariable=app.ki_w_val, width=7).pack(side="left", padx=(4, 8))
    ttk.Label(wf, text="Zeiger-K:").pack(side="left")
    ttk.Entry(wf, textvariable=app.ki_z_val, width=7).pack(side="left", padx=(4, 8))
    app.b_ki_w_apply = ttk.Button(wf, text="W-Wert setzen", width=13, command=lambda: _apply_w_wert(app))
    app.b_ki_w_apply.pack(side="left")
    app.b_ki_w_factory = ttk.Button(wf, text="Werk", width=6, command=lambda: _reset_w_wert(app))
    app.b_ki_w_factory.pack(side="left", padx=(4, 0))
    app.b_ki_w_calc = ttk.Button(wf, text="W-Rechner (GPS) ...", command=lambda: _open_w_calc_dialog(app))
    app.b_ki_w_calc.pack(side="left", padx=(6, 0))
    opt_row = ttk.Frame(fm)
    opt_row.grid(row=15, column=0, columnspan=3, sticky="w", pady=(3, 0))
    app.cb_ki_funkuhr = ttk.Checkbutton(
        opt_row, text="Funkuhr-Software (0x01D4 Bit 5)",
        variable=app.ki_funkuhr_on, command=lambda: _toggle_funkuhr(app),
    )
    app.cb_ki_funkuhr.pack(side="left")
    app.cb_ki_kfis_lh = ttk.Checkbutton(
        opt_row, text="L/100 km unter Temp (kl. FIS, 0x0027 Bit 0)",
        variable=app.ki_kfis_lh, command=lambda: _toggle_kfis_lh(app),
    )
    app.cb_ki_kfis_lh.pack(side="left", padx=(12, 0))
    fm.columnconfigure(1, weight=1)

    tab_tacho_cfg.build_configurator_panel(app, sub_cfg, on_applied=_update_ki_state)
    tacho_sim.build_sim_panel(app, sub_sim)
    _sync_staging_variant_ui(app)
    _update_ki_state(app)


def _key_by_title(mapping, title):
    for k, v in mapping.items():
        if v["titel"] == title:
            return k
    return next(iter(mapping))


def _update_ki_state(app):
    has = app.ki_data is not None
    dirty = bool(has and app.ki_data != app.ki_orig)
    has_ext = bool(app.ki_ext_tool) and not app.ki_ext_busy
    for b in (app.b_ki_diff, app.b_ki_reset, app.b_ki_save, app.b_ki_to_anl,
              app.b_ki_rpm, app.b_ki_tank, app.b_ki_tacho, app.b_ki_temp,
              app.b_ki_stag_on, app.b_ki_stag_off, app.b_ki_stag_std,
              app.b_ki_man_sp, app.b_ki_man_rpm, app.b_ki_man_tk, app.b_ki_man_tmp,
              app.b_ki_w_apply, app.b_ki_w_factory, app.b_ki_w_calc,
              app.cb_ki_funkuhr, app.cb_ki_kfis_lh):
        b.state(["!disabled"] if (has and not app.ki_ext_busy) else ["disabled"])
    app.b_ki_ext_read.state(["!disabled"] if has_ext else ["disabled"])
    app.b_ki_ext_diff.state(["!disabled"] if (has_ext and dirty) else ["disabled"])
    if not has:
        tab_tacho_cfg.refresh_configurator(app)
        tacho_sim.refresh_sim(app)
        return

    info = vdo_a2.analyze(app.ki_data)
    ndiff = sum(1 for a, b in zip(app.ki_orig, app.ki_data) if a != b)
    km_txt = f"~{info['km_stand']:,d} km (Info)".replace(",", ".") if info["km_stand"] is not None else "-"
    immo_txt = f"  |  {info['immo_modus_text']}" if info.get("immo_modus_text") else ""
    status_txt = f"  |  GEAENDERT ({ndiff} Bytes)" if dirty else "  |  unveraendert"
    app.ki_info_lbl.config(
        text=(f"Datei: {os.path.basename(app.ki_path)}  |  {info['teilenummer'] or 'VDO 93C86'}  |  "
              f"FIN: {info['fgn'] or '-'}  |  WFS: {info['immo_id'] or '-'}{immo_txt}  |  "
              f"PIN: {info['pin_text'] or '-'}  |  km: {km_txt}{status_txt}")
    )
    ps = info["patch_slot"]
    app.ki_patch_lbl.config(
        text=ps["text"],
        style=("Card.Warn.TLabel" if ps["hat_werks_patch"] else "Card.Hint.TLabel"),
    )

    if info["drehzahl_preset"] in vdo_a2.DREHZAHL_PRESETS:
        app.ki_rpm_choice.set(vdo_a2.DREHZAHL_PRESETS[info["drehzahl_preset"]]["titel"])
    if info["tank_preset"] in vdo_a2.TANK_PRESETS:
        app.ki_tank_choice.set(vdo_a2.TANK_PRESETS[info["tank_preset"]]["titel"])
    if info["tacho_preset"] in vdo_a2.TACHO_PRESETS:
        app.ki_tacho_choice.set(vdo_a2.TACHO_PRESETS[info["tacho_preset"]]["titel"])
    if info["temp_preset"] in vdo_a2.TEMP_PRESETS:
        app.ki_temp_choice.set(vdo_a2.TEMP_PRESETS[info["temp_preset"]]["titel"])

    app.ki_man_sp_x.set(", ".join(str(v) for v in info["tacho"]["kmh_x16"]))
    app.ki_man_sp_y.set(", ".join(str(v) for v in info["tacho"]["steps"]))
    app.ki_man_rpm_f108.set(f"0x{info['drehzahl']['flag_108']:02X}")
    app.ki_man_rpm_f10c.set(f"0x{info['drehzahl']['flag_10c']:02X}")
    app.ki_man_rpm_x.set(", ".join(str(v) for v in info["drehzahl"]["rpm_pts"]))
    app.ki_man_rpm_y.set(", ".join(str(v) for v in info["drehzahl"]["needle_pts"]))
    app.ki_man_tk_adc.set(", ".join(str(v) for v in info["tank"]["adc_15e"]))
    app.ki_man_tk_inh.set(", ".join(str(v) for v in info["tank"]["inhalt_16e"]))
    app.ki_man_tk_anz.set(", ".join(str(v) for v in info["tank"]["anzeige_180"]))
    app.ki_man_tmp_x.set(", ".join(str(v) for v in info["temp"]["disp_degc_x8"]))
    app.ki_man_tmp_y.set(", ".join(str(v) for v in info["temp"]["disp_steps"]))
    ww = info["w_wert"]
    app.ki_w_val.set(str(ww["w"]))
    app.ki_z_val.set(str(ww["zeiger"]))
    app.ki_funkuhr_on.set(bool(info["funkuhr"]))
    app.ki_kfis_lh.set(bool(info["kleines_fis_verbrauch"]))
    cs_txt = f"0x{ww['cs_0b0_ist']:02X} OK" if ww["cs_0b0_ok"] else f"0x{ww['cs_0b0_ist']:02X} != Soll 0x{ww['cs_0b0_soll']:02X}"
    app.ki_w_info_lbl.config(
        text=(f"Codierung 0x020: {ww['coding']:05d} (Paar #{ww['pair_index'] + 1} @ 0x{ww['w_off']:03X})  |  "
              f"CS 0x0B0: {cs_txt}  |  {'Werkswerte' if ww['ist_werk'] else 'angepasst'}"),
        style=("Card.Hint.TLabel" if ww["cs_0b0_ok"] else "Card.Warn.TLabel"),
    )
    tab_tacho_cfg.refresh_configurator(app)
    tacho_sim.refresh_sim(app)


def _load_ki(app):
    fn = ask_open(parent=app, title="Audi A2 VDO Tacho-EEPROM (93C86, 2048 Byte) waehlen",
                  filetypes=[("EEPROM-Dump", "*.bin *.BIN *.eep *.EEP"), ("Alle", "*")])
    if not fn:
        return
    try:
        with open(fn, "rb") as f:
            raw = f.read()
        vdo_a2.analyze(raw)
    except Exception as e:
        mb.showerror("VDO Tacho-EEPROM", str(e), parent=app)
        return
    app.ki_path = fn
    app.ki_orig = raw
    app.ki_data = raw
    _sync_staging_variant_ui(app)
    tab_tacho_cfg.sync_targets_from_dump(app)
    _update_ki_state(app)
    app.log(f"\n== VDO Tacho-EEPROM geladen: {os.path.basename(fn)} ==", "cmd")
    for z in vdo_a2.report_lines(raw):
        app.log(z)


def _reset_ki(app):
    if app.ki_orig is None:
        return
    tacho_sim.stop_staging_sim(app, redraw=False)
    app.ki_data = app.ki_orig
    _sync_staging_variant_ui(app)
    _update_ki_state(app)
    app.log("  OK     VDO-Tacho-Aenderungen auf Original zurueckgesetzt.", "ok")


def _show_diff(app):
    if app.ki_orig is None:
        return
    lines = vdo_a2.diff_summary(app.ki_orig, app.ki_data)
    if not lines:
        app.log("  Keine Aenderungen gegenueber dem Original-Tacho-Dump.")
        return
    app.log("\n== Diff VDO Tacho-EEPROM ==", "cmd")
    for z in lines:
        app.log("  " + z)


def _save_ki(app):
    if app.ki_data is None:
        return
    base = os.path.splitext(os.path.basename(app.ki_path))[0] + "_mod.bin"
    out = ask_save(parent=app, title="Bearbeitetes VDO-Tacho-EEPROM speichern", initialfile=base,
                   defaultextension=".bin", filetypes=[("BIN-Datei", "*.bin *.BIN"), ("Alle", "*")])
    if not out:
        return
    if os.path.abspath(out) == os.path.abspath(app.ki_path):
        mb.showerror("Speichern", "Bitte als neue Datei speichern - das Original bleibt unveraendert.", parent=app)
        return
    with open(out, "wb") as f:
        f.write(app.ki_data)
    ndiff = sum(1 for a, b in zip(app.ki_orig, app.ki_data) if a != b)
    app.log(f"  OK     VDO-Tacho-EEPROM gespeichert ({ndiff} Bytes geaendert): {out}", "ok")


def _send_to_anlernen(app):
    if not app.ki_path or app.ki_orig is None:
        return
    from a2ecu.ecu import anlernen as anl
    info = anl.basis_eeprom_lesen(app.ki_orig)
    app.anl_basis_path.set(app.ki_path)
    app.anl_basis_data = info
    if info.get("pin_text"):
        app.anl_car_pin.set(info["pin_text"])
    parts = [f"Datei: {os.path.basename(app.ki_path)}  ({info['quelle']})"]
    meta = [x for x in (
        f"TN: {info['teilenummer']}" if info.get("teilenummer") else "",
        f"FIN: {info['fgn']}" if info.get("fgn") else "",
        f"WFS-ID: {info['immo_id']}" if info.get("immo_id") else "",
        f"PIN: {info['pin_text']}" if info.get("pin_text") else "",
    ) if x]
    if meta:
        parts.append(" | ".join(meta))
    app.anl_basis_info.config(text="\n".join(parts))
    app.nb.select(4)
    app.log(f"  OK     Tacho-Dump als Fahrzeug-Basis in 'WFS3 Anlernen' uebernommen (PIN {info['pin_text'] or '-'}).", "ok")


def _apply_rpm(app):
    k = _key_by_title(vdo_a2.DREHZAHL_PRESETS, app.ki_rpm_choice.get())
    app.ki_data = vdo_a2.apply_drehzahl_preset(app.ki_data, k, apply_fsi_extras=app.ki_rpm_extras.get())
    _update_ki_state(app)
    app.log(f"  OK     Drehzahlmesser-Preset angewendet: {vdo_a2.DREHZAHL_PRESETS[k]['titel']}", "ok")


def _apply_tank(app):
    k = _key_by_title(vdo_a2.TANK_PRESETS, app.ki_tank_choice.get())
    app.ki_data = vdo_a2.apply_tank_preset(app.ki_data, k)
    _update_ki_state(app)
    app.log(f"  OK     Tankkennlinie-Preset angewendet: {vdo_a2.TANK_PRESETS[k]['titel']}", "ok")


def _apply_tacho(app):
    k = _key_by_title(vdo_a2.TACHO_PRESETS, app.ki_tacho_choice.get())
    app.ki_data = vdo_a2.apply_tacho_preset(app.ki_data, k)
    _update_ki_state(app)
    app.log(f"  OK     Tachoskala-Preset angewendet: {vdo_a2.TACHO_PRESETS[k]['titel']}", "ok")


def _apply_temp(app):
    k = _key_by_title(vdo_a2.TEMP_PRESETS, app.ki_temp_choice.get())
    app.ki_data = vdo_a2.apply_temp_preset(app.ki_data, k)
    _update_ki_state(app)
    app.log(f"  OK     Wassertemp-Preset angewendet: {vdo_a2.TEMP_PRESETS[k]['titel']}", "ok")


def _staging_variant_key(app):
    val = app.ki_stag_variant.get()
    return next((k for k, v in _STAG_VARIANTS.items() if v == val), "kanal19")


def _kanal19_digit(app) -> int:
    val = app.ki_stag_k19.get()
    return next((k for k, v in _K19_ITEMS if v == val), 3)


def _dump_staging_defaults(app):
    if app.ki_data is not None:
        r, fl, tp, sp = vdo_a2.calc_a2_staging_targets(app.ki_data, pct=100)
        return int(round((r + sp) / 2.0)), (r, fl, tp, sp)
    return vdo_a2.STAGING_A2_TARGET_BIG, vdo_a2.STAGING_A2_TARGETS


def _sync_staging_variant_ui(app):
    key = _staging_variant_key(app)
    app.e_ki_stag_targets.state(["!disabled"])
    if hasattr(app, "cb_ki_k19"):
        app.cb_ki_k19.state(["!disabled"] if key == "kanal19" else ["disabled"])
    big, t4 = _dump_staging_defaults(app)
    if key == "kompakt":
        app.ki_stag_targets_lbl.config(text="Endpunkt (RPM + Tacho):")
        app.ki_stag_targets.set(str(big))
    else:
        app.ki_stag_targets_lbl.config(text="Endpunkte (RPM, Tank, Temp, Tacho):")
        app.ki_stag_targets.set(", ".join(str(v) for v in t4))


def _fill_a2_standard_targets(app):
    key = _staging_variant_key(app)
    big, t4 = _dump_staging_defaults(app)
    if key == "kompakt":
        app.ki_stag_targets.set(str(big))
        app.log(f"  OK     Individuelles Skalenende aus Dump uebernommen (RPM + Tacho = {big}).", "ok")
    else:
        app.ki_stag_targets.set(", ".join(str(v) for v in t4))
        app.log(f"  OK     Individuelle Skalenenden aus Dump uebernommen ({', '.join(str(v) for v in t4)}).", "ok")


def _apply_staging(app):
    mode = _staging_variant_key(app)
    try:
        up_ticks = vdo_a2.parse_staging_duration(app.ki_stag_dauer.get())
    except Exception as e:
        mb.showerror("Staging-Generator", str(e), parent=app)
        return

    target = None
    targets = None
    if mode == "kompakt":
        try:
            raw_txt = app.ki_stag_targets.get().strip().split(",")[0].strip()
            target = int(raw_txt, 0)
        except Exception:
            mb.showerror("Staging-Generator", "Endpunkt muss eine ganze Zahl sein (z.B. 3988).", parent=app)
            return
    else:
        try:
            targets = _parse_int_list(app.ki_stag_targets.get(), 4, "Endpunkte (RPM, Tank, Temp, Tacho)")
        except Exception as e:
            mb.showerror("Staging-Generator", str(e), parent=app)
            return

    ps = vdo_a2.analyze(app.ki_data)["patch_slot"]
    overwrite = False
    if mode == "alle4" and ps["hat_werks_patch"]:
        if not mb.askyesno(
            "Warnung: Werks-Patches in 0x32A-0x35F",
            "Im Modus 'Ohne Werkspatch (alle 4 Anzeigen)' werden die 2 originalen VDO-Werks-ROM-Patches "
            "(0x32A-0x35F) ueberschrieben.\n\n"
            "Tipp: Im Modus 'Mit Werkspatch (Drehzahl + Tacho)' bleiben BEIDE originalen "
            "Werks-Patches zu 100 % erhalten!\n\n"
            "Wirklich alle 4 Anzeigen ohne Werks-Patches einbauen?",
            parent=app,
        ):
            return
        overwrite = True
    try:
        span = vdo_a2.PATCH_AREA_LEN if mode == "kanal19" else vdo_a2.PATCH_SLOT_LEN
        cur_slot = app.ki_data[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + span]
        # Falls zuvor 'Ohne Werkspatch' getestet wurde, Original-Werks-Patches aus dem geladenen Dump wiederherstellen
        if mode in ("kanal19", "kompakt") and app.ki_orig is not None:
            orig_slot = app.ki_orig[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + span]
            p_cur = vdo_a2.parse_sw7300_slot(cur_slot)
            p_orig = vdo_a2.parse_sw7300_slot(orig_slot)
            cur_has_fp = p_cur["ok"] and p_cur["block1"]["status"] == "ok"
            orig_has_fp = p_orig["ok"] and p_orig["block1"]["status"] == "ok"
            if not cur_has_fp and orig_has_fp:
                cur_slot = orig_slot
        new_slot, sc = vdo_a2.build_staging_slot(
            cur_slot, mode=mode, up_ticks=up_ticks,
            overwrite_factory=overwrite, targets=targets, target=target,
        )
        out = bytearray(app.ki_data)
        out[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + len(new_slot)] = new_slot
        res = bytes(out)
        if mode == "kanal19":
            k19 = _kanal19_digit(app)
            res = vdo_a2.set_kanal19_mode(res, k19)
        app.ki_data = res
    except Exception as e:
        mb.showerror("Staging-Generator", str(e), parent=app)
        return
    _update_ki_state(app)
    wp = "BEIDE A2-Werks-Patches erhalten" if (sc["hat_werkspatch_1"] and sc["hat_werkspatch_2"]) else "ohne Werks-Patches"
    sec = up_ticks * vdo_a2.STAGING_TICK_SEC
    k19_info = f", Kanal 19={_kanal19_digit(app)}xxxx" if mode == "kanal19" else ""
    app.log(
        f"  OK     SW7300 Staging ({mode}{k19_info}, {sc.get('total_bytes', 100)} B, Dauer ~{sec:.2f} s / 0x{up_ticks:02X}, {wp}, "
        f"B0=0x{sc['block2_b0']:02X}, {sc['block2_slots']} ROM-Slots, "
        f"RPM={sc['peak_rpm']}, Tank={sc['peak_fuel']}, Temp={sc['peak_temp']}, Tacho={sc['peak_speed']}) "
        f"per 65C02-Emulator geprueft!",
        "ok",
    )


def _remove_staging(app):
    if not mb.askyesno("Slot 0x32A leeren",
                       "Patch-Slot 0x32A-0x38D komplett mit 0x00 leeren?", parent=app):
        return
    app.ki_data = vdo_a2.remove_staging_patch(app.ki_data)
    _update_ki_state(app)
    app.log("  OK     Patch-Slot 0x32A-0x38D geleert (0x00).", "ok")


def _ext_backup_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    bdir = os.path.abspath(os.path.join(here, "..", "..", "backups"))
    os.makedirs(bdir, exist_ok=True)
    return bdir


def _ext_port(app) -> str:
    p = app.port.get().strip() if hasattr(app, "port") else ""
    if not p:
        mb.showerror("Externes Tacho-Tool", "Bitte oben zuerst einen seriellen Port waehlen (z.B. /dev/ttyUSB0).", parent=app)
    return p


def _ext_read_ki(app):
    if not app.ki_ext_tool or app.ki_ext_busy:
        return
    port = _ext_port(app)
    if not port:
        return
    app.ki_ext_busy = True
    _update_ki_state(app)
    app.log(f"\n== Externes Tacho-Tool: 2-KB-EEPROM lesen ({port}) ==", "cmd")

    def _log_async(msg, tag=None):
        app.after(0, lambda m=msg, t=tag: app.log("  " + m, t) if t else app.log("  " + m))

    def _worker():
        client = None
        try:
            mod = _load_local_vdo_module(app.ki_ext_tool)
            client = mod.VdoD04Client(port, log_cb=_log_async)
            client.open()
            client.wakeup_5baud(0x17)
            client.enter_vdo_binary_mode()
            client.vdo_unlock()
            dump = bytearray()
            for addr in range(0, vdo_a2.VDO_SIZE, 16):
                dump.extend(client.read_block(addr, 16))
            client._write_kline_byte(0x03)
            raw = bytes(dump)
            vdo_a2.analyze(raw)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            bpath = os.path.join(_ext_backup_dir(), f"a2_vdo_read_{ts}.bin")
            with open(bpath, "wb") as f:
                f.write(raw)

            def _done():
                app.ki_ext_busy = False
                app.ki_path = bpath
                app.ki_orig = raw
                app.ki_data = raw
                _sync_staging_variant_ui(app)
                tab_tacho_cfg.sync_targets_from_dump(app)
                _update_ki_state(app)
                app.log(f"  OK     2048 Byte gelesen & gesichert: {bpath}", "ok")
                for z in vdo_a2.report_lines(raw):
                    app.log(z)
            app.after(0, _done)
        except Exception as e:
            err = str(e)
            def _fail():
                app.ki_ext_busy = False
                _update_ki_state(app)
                app.log(f"  FEHLER Externes Tacho-Lesen: {err}", "err")
                mb.showerror("Externes Tacho-Tool", err, parent=app)
            app.after(0, _fail)
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass

    threading.Thread(target=_worker, daemon=True).start()


def _ext_diff_ki(app):
    if not app.ki_ext_tool or app.ki_ext_busy or app.ki_orig is None or app.ki_data is None:
        return
    port = _ext_port(app)
    if not port:
        return
    orig, mod_data = app.ki_orig, app.ki_data
    changed_blocks = [a for a in range(0, vdo_a2.VDO_SIZE, 16) if orig[a:a + 16] != mod_data[a:a + 16]]
    if not changed_blocks:
        mb.showinfo("Diff flashen (extern)", "Keine Aenderungen gegenueber dem Ausgangsstand.", parent=app)
        return
    # Schutzpruefung: niemals km-Stand (0x040-0x05F) oder WFS3/Immo/FIN/PIN (0x710-0x7FF) anfassen
    for a in changed_blocks:
        if (0x040 <= a < 0x060) or (a >= 0x710):
            mb.showerror(
                "Geschuetzter Bereich",
                f"Block 0x{a:03X} liegt im geschuetzten km-/WFS3-Bereich und wird ueber a2gui nicht geschrieben.",
                parent=app,
            )
            return
    if not mb.askyesno(
        "Diff zum Tacho flashen (extern)",
        f"Nur {len(changed_blocks)} geaenderte 16-Byte-Bloecke (0x{changed_blocks[0]:03X}-0x{changed_blocks[-1] + 15:03X}) "
        f"per lokalem engineering.py ueber {port} schreiben?\n\n"
        f"Ablauf: Auto-Backup -> Diff schreiben -> Verify -> Cluster-Reset.",
        parent=app,
    ):
        return

    app.ki_ext_busy = True
    _update_ki_state(app)
    app.log(f"\n== Externes Tacho-Tool: Diff-Patch ({len(changed_blocks)} Bloecke ueber {port}) ==", "cmd")

    def _log_async(msg, tag=None):
        app.after(0, lambda m=msg, t=tag: app.log("  " + m, t) if t else app.log("  " + m))

    def _worker():
        client = None
        try:
            mod = _load_local_vdo_module(app.ki_ext_tool)
            client = mod.VdoD04Client(port, log_cb=_log_async)
            client.open()
            client.wakeup_5baud(0x17)
            client.enter_vdo_binary_mode()
            client.vdo_unlock()
            # Sicherheits-Backup direkt vor dem Schreiben
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            bpath = os.path.join(_ext_backup_dir(), f"a2_vdo_prewrite_{ts}.bin")
            live = bytearray()
            for addr in range(0, vdo_a2.VDO_SIZE, 16):
                live.extend(client.read_block(addr, 16))
            with open(bpath, "wb") as f:
                f.write(live)
            _log_async(f"OK     Pre-Write-Backup gespeichert: {bpath}", "ok")
            for addr in changed_blocks:
                blk = mod_data[addr:addr + 16]
                client.write_block(addr, blk)
                ver = client.read_block(addr, 16)
                if ver != blk:
                    raise IOError(f"Verify-Fehler @ 0x{addr:04X}!")
                _log_async(f"OK     Block 0x{addr:03X}-0x{addr + 15:03X} geschrieben & verifiziert.", "ok")
            client.cluster_reset()

            def _done():
                app.ki_ext_busy = False
                app.ki_orig = mod_data
                _update_ki_state(app)
                app.log("  OK     Diff-Patch + Verify + Cluster-Reset abgeschlossen!", "ok")
            app.after(0, _done)
        except Exception as e:
            err = str(e)
            def _fail():
                app.ki_ext_busy = False
                _update_ki_state(app)
                app.log(f"  FEHLER Externer Diff-Patch: {err}", "err")
                mb.showerror("Externes Tacho-Tool", err, parent=app)
            app.after(0, _fail)
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass

    threading.Thread(target=_worker, daemon=True).start()


def _parse_int_list(text, count, label):
    parts = [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]
    if len(parts) != count:
        raise ValueError(f"{label}: genau {count} Werte erwartet (gefunden: {len(parts)})")
    return tuple(int(p, 0) for p in parts)


def _apply_man_tacho(app):
    try:
        xs = _parse_int_list(app.ki_man_sp_x.get(), 7, "Tacho X")
        ys = _parse_int_list(app.ki_man_sp_y.get(), 7, "Tacho Y")
        app.ki_data = vdo_a2.set_tacho_scale(app.ki_data, xs, ys)
    except Exception as e:
        mb.showerror("Tachoskala", str(e), parent=app)
        return
    _update_ki_state(app)
    app.log("  OK     Manuelle 7-Punkt-Tachoskala uebernommen.", "ok")


def _apply_man_rpm(app):
    try:
        f108 = int(app.ki_man_rpm_f108.get().strip(), 0)
        f10c = int(app.ki_man_rpm_f10c.get().strip(), 0)
        xs = _parse_int_list(app.ki_man_rpm_x.get(), 2, "Drehzahl X")
        ys = _parse_int_list(app.ki_man_rpm_y.get(), 3, "Drehzahl Y")
        app.ki_data = vdo_a2.set_drehzahl_scale(app.ki_data, f108, f10c, xs, ys)
    except Exception as e:
        mb.showerror("Drehzahlmesser", str(e), parent=app)
        return
    _update_ki_state(app)
    app.log("  OK     Manuelle Drehzahlmesser-Kennlinie uebernommen.", "ok")


def _apply_man_tank(app):
    try:
        adc = _parse_int_list(app.ki_man_tk_adc.get(), 8, "Tank Geber ADC")
        inh = _parse_int_list(app.ki_man_tk_inh.get(), 8, "Tank Inhalt")
        anz = _parse_int_list(app.ki_man_tk_anz.get(), 8, "Tank Anzeige")
        app.ki_data = vdo_a2.set_tank_scale(app.ki_data, adc, inh, anz)
    except Exception as e:
        mb.showerror("Tankkennlinie", str(e), parent=app)
        return
    _update_ki_state(app)
    app.log("  OK     Manuelle 8-Punkt-Tankkennlinie uebernommen.", "ok")


def _apply_man_temp(app):
    try:
        xs = _parse_int_list(app.ki_man_tmp_x.get(), 6, "Wassertemp X (1/8 degC)")
        ys = _parse_int_list(app.ki_man_tmp_y.get(), 6, "Wassertemp Y (Schritte)")
        app.ki_data = vdo_a2.set_temp_curve(app.ki_data, xs, ys)
    except Exception as e:
        mb.showerror("Wassertemperatur", str(e), parent=app)
        return
    _update_ki_state(app)
    app.log("  OK     Manuelle 6-Punkt-Wassertemperatur-Kennlinie uebernommen.", "ok")


def _apply_w_wert(app):
    try:
        w_val = int(app.ki_w_val.get().strip(), 0)
        z_raw = app.ki_z_val.get().strip()
        z_val = int(z_raw, 0) if z_raw else None
        app.ki_data = vdo_a2.set_w_wert(app.ki_data, w_wert=w_val, zeiger_wert=z_val)
    except Exception as e:
        mb.showerror("W-Wert / Zeiger-K-Wert", str(e), parent=app)
        return
    _update_ki_state(app)
    ww = vdo_a2.get_w_wert(app.ki_data)
    app.log(f"  OK     W-Wert={ww['w']} / Zeiger-K={ww['zeiger']} gesetzt, Pruefsumme 0x0B0=0x{ww['cs_0b0_ist']:02X} aktualisiert.", "ok")


def _reset_w_wert(app):
    try:
        app.ki_data = vdo_a2.set_w_wert(app.ki_data, w_wert=None, zeiger_wert=None)
    except Exception as e:
        mb.showerror("W-Wert Werkswerte", str(e), parent=app)
        return
    _update_ki_state(app)
    ww = vdo_a2.get_w_wert(app.ki_data)
    app.log(f"  OK     Audi-A2-Werkswerte (0x0B5-0x0C0) & Pruefsumme 0x0B0=0x{ww['cs_0b0_ist']:02X} wiederhergestellt.", "ok")


def _toggle_funkuhr(app):
    if app.ki_data is None:
        return
    en = bool(app.ki_funkuhr_on.get())
    app.ki_data = vdo_a2.set_funkuhr(app.ki_data, en)
    _update_ki_state(app)
    app.log(f"  OK     Funkuhr-Software (0x01D4 Bit 5) {'aktiviert' if en else 'deaktiviert'}.", "ok")


def _toggle_kfis_lh(app):
    if app.ki_data is None:
        return
    en = bool(app.ki_kfis_lh.get())
    app.ki_data = vdo_a2.set_kleines_fis_verbrauch(app.ki_data, en)
    _update_ki_state(app)
    app.log(f"  OK     L/100 km im kleinen FIS (0x0027 Bit 0) {'eingeschaltet (0x35)' if en else 'ausgeschaltet (0x34)'}.", "ok")


def _open_w_calc_dialog(app):
    """Modaler GPS-W-Wert-Rechner (Tacho zeigt vs. GPS zeigt -> W-Wert oder 'Nur Zeiger' +/-5 %)."""
    if app.ki_data is None:
        return
    ww = vdo_a2.get_w_wert(app.ki_data)
    dlg = Dialog(app, "W-Wert-Rechner (GPS vs. Tacho)", resizable=False)
    f = dlg.body

    ttk.Label(
        f,
        text="Gleichmaessig fahren und beide Geschwindigkeiten ablesen (je schneller, desto genauer).\n"
             "Der Tacho darf danach nie weniger anzeigen als gefahren!",
        style="Hint.TLabel", justify="left",
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

    v_w = tk.StringVar(value=str(ww["w"]))
    v_t = tk.StringVar(value="105")
    v_g = tk.StringVar(value="100")

    ttk.Label(f, text="Aktueller W-Wert im Tacho:").grid(row=1, column=0, sticky="w", pady=3)
    ttk.Entry(f, textvariable=v_w, width=10).grid(row=1, column=1, sticky="w", padx=6)
    ttk.Label(f, text="Imp/km", style="Hint.TLabel").grid(row=1, column=2, sticky="w")

    ttk.Label(f, text="Tacho zeigt:").grid(row=2, column=0, sticky="w", pady=3)
    ttk.Entry(f, textvariable=v_t, width=10).grid(row=2, column=1, sticky="w", padx=6)
    ttk.Label(f, text="km/h", style="Hint.TLabel").grid(row=2, column=2, sticky="w")

    ttk.Label(f, text="GPS zeigt:").grid(row=3, column=0, sticky="w", pady=3)
    ttk.Entry(f, textvariable=v_g, width=10).grid(row=3, column=1, sticky="w", padx=6)
    ttk.Label(f, text="km/h", style="Hint.TLabel").grid(row=3, column=2, sticky="w")

    res_lbl = ttk.Label(f, text="", justify="left", wraplength=440)
    res_lbl.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 8))
    state = {"res": None}

    btns = ttk.Frame(f)
    btns.grid(row=5, column=0, columnspan=3, sticky="ew")
    b_w = ttk.Button(btns, text="W-Wert uebernehmen")
    b_z = ttk.Button(btns, text="Nur Zeiger uebernehmen")
    b_c = ttk.Button(btns, text="Schliessen", command=dlg.destroy)
    b_w.pack(side="left")
    b_z.pack(side="left", padx=(6, 0))
    b_c.pack(side="right")

    def _recalc(*_):
        try:
            r = vdo_a2.calc_w_wert_gps(int(v_w.get().strip()), float(v_t.get().replace(",", ".")),
                                       float(v_g.get().replace(",", ".")), z_alt=ww["zeiger"])
            state["res"] = r
            z_txt = (f"Stimmen die Kilometer schon? Dann nur Zeiger aendern: {r['zeiger_nur_neu']} Imp/km."
                     if r["nur_zeiger_moeglich"]
                     else f"Nur Zeiger ({r['zeiger_nur_neu']}) waere >5 % neben dem W-Wert ({r['lo_z']}..{r['hi_z']}).")
            res_lbl.config(
                text=(f"Neuer W-Wert: {r['w_neu']} Imp/km  (km-Zaehler aendert sich um {r['km_diff_pct']:+.1f} %)\n"
                      f"{z_txt}"),
                style="Card.Hint.TLabel",
            )
            b_w.state(["!disabled"])
            b_z.state(["!disabled"] if r["nur_zeiger_moeglich"] else ["disabled"])
        except Exception as e:
            state["res"] = None
            res_lbl.config(text=str(e), style="Warn.TLabel")
            b_w.state(["disabled"])
            b_z.state(["disabled"])

    def _take_w():
        r = state["res"]
        if not r:
            return
        app.ki_data = vdo_a2.set_w_wert(app.ki_data, w_wert=r["w_neu"], zeiger_wert=None)
        _update_ki_state(app)
        app.log(f"  OK     W-Rechner (GPS): neuer W-Wert {r['w_neu']} Imp/km (km {r['km_diff_pct']:+.1f} %) uebernommen.", "ok")
        dlg.destroy()

    def _take_z():
        r = state["res"]
        if not r or not r["nur_zeiger_moeglich"]:
            return
        app.ki_data = vdo_a2.set_w_wert(app.ki_data, w_wert=r["w_alt"], zeiger_wert=r["zeiger_nur_neu"])
        _update_ki_state(app)
        app.log(f"  OK     W-Rechner (GPS): nur Zeiger-K={r['zeiger_nur_neu']} Imp/km (W={r['w_alt']} unveraendert) uebernommen.", "ok")
        dlg.destroy()

    b_w.config(command=_take_w)
    b_z.config(command=_take_z)
    for var in (v_w, v_t, v_g):
        var.trace_add("write", _recalc)
    _recalc()
