"""Unterreiter 2 in Tab 'VDO Tacho': Modularer Audi-A2-Patch-Konfigurator (Baukasten).

Erlaubt die freie Zusammenstellung aller verifizierten 65C02-Module (a2ecu/cluster/vdo_a2_patcher.py)
mit Live-RAM- und ROM-Zellen-Budgetanzeige sowie automatischem 65C02-Emulator-Selbsttest.
"""
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from a2ecu.cluster import vdo_a2, vdo_a2_patcher as vp
from a2ecu.gui.common import Dialog, ask_open, btn_icon, mb


_STAG_ITEMS = list(vp.STAGING_MODES.items())
_LIGHT_ITEMS = list(vp.LIGHT_MODES.items())
_GRA_ITEMS = list(vp.GRA_DISPLAY_MODES.items())
_FIS_ITEMS = list(vp.FIS_TARGETS.items())
_K19_ITEMS = list(vdo_a2.KANAL19_MODES.items())
_DAUER_ITEMS = list(vdo_a2.STAGING_DAUER_PRESETS.items())
_PAGE_KEYS = list(vp.STD_DISPLAY_PAGE_KEYS)
_BC_ROW_ITEMS = [("", "(leer)")] + [(k, vp.DISPLAY_PAGES[k]["titel"]) for k in vp.DISPLAY_PAGES]


def build_configurator_panel(app, parent, on_applied=None):
    """Baut den modularen Patch-Konfigurator (Baukasten) im Unterreiter von 'VDO Tacho'."""
    app._ki_cfg_on_applied = on_applied

    # Tkinter-Variablen fuer alle PatchConfig-Optionen
    app.cfg_stag_mode = tk.StringVar(value=vp.STAGING_MODES["kanal19"])
    app.cfg_k19_start = tk.StringVar(value=vdo_a2.KANAL19_MODES[3])
    app.cfg_dauer = tk.StringVar(value=vdo_a2.STAGING_DAUER_PRESETS[0x28])
    app.cfg_sweep_pause = tk.IntVar(value=0)
    app.cfg_sweep_lamps = tk.BooleanVar(value=False)
    app.cfg_targets = tk.StringVar(value=", ".join(str(v) for v in vdo_a2.STAGING_A2_TARGETS))

    app.cfg_light_mode = tk.StringVar(value=vp.LIGHT_MODES["kanal19"])
    app.cfg_goodbye = tk.BooleanVar(value=True)
    app.cfg_warmup = tk.BooleanVar(value=False)
    app.cfg_warmup_c = tk.IntVar(value=75)
    app.cfg_shift = tk.BooleanVar(value=False)
    app.cfg_shift_rpm = tk.IntVar(value=6000)

    app.cfg_oil_needle = tk.BooleanVar(value=True)
    app.cfg_oil_min_c = tk.IntVar(value=70)

    app.cfg_gra_mode = tk.StringVar(value=vp.GRA_DISPLAY_MODES["outside_div10"])
    app.cfg_gra_standby = tk.BooleanVar(value=True)
    app.cfg_fis_target = tk.StringVar(value=vp.FIS_TARGETS["aus"])
    app.cfg_fis_boot_text = tk.StringVar(value="")
    app.cfg_fis_boot_sec = tk.IntVar(value=3)
    app.cfg_pages = {k: tk.BooleanVar(value=False) for k in _PAGE_KEYS}
    app.cfg_bc_rows = [
        (tk.StringVar(value=vp.DISPLAY_PAGES["oil"]["titel"]), tk.StringVar(value=vp.DISPLAY_PAGES["coolant"]["titel"])),
        (tk.StringVar(value="(leer)"), tk.StringVar(value="(leer)")),
        (tk.StringVar(value="(leer)"), tk.StringVar(value="(leer)")),
    ]
    app.cfg_peak = tk.BooleanVar(value=False)
    app.cfg_oil_warn = tk.BooleanVar(value=False)
    app.cfg_oil_warn_c = tk.IntVar(value=130)

    # --- OBEN: Schnell-Vorlagen & Live-Budget-Leiste ---
    pbar = ttk.Frame(parent)
    pbar.pack(fill="x", pady=(0, 4))
    ttk.Label(pbar, text="Vorlagen:").pack(side="left")
    ttk.Button(pbar, text="Alltag (Kanal 19 + Oel-Nadel + GRA FIS)",
               command=lambda: _apply_preset(app, "alltag")).pack(side="left", padx=(6, 0))
    ttk.Button(pbar, text="FIS BC 2-Zeilen (Oel/KW)",
               command=lambda: _apply_preset(app, "fis_bc")).pack(side="left", padx=(4, 0))
    ttk.Button(pbar, text="FIS Grafik (11px + Balken)",
               command=lambda: _apply_preset(app, "fis_grafik")).pack(side="left", padx=(4, 0))
    ttk.Button(pbar, text="FIS unten (Oel + KW + GRA nativ)",
               command=lambda: _apply_preset(app, "fis_unten")).pack(side="left", padx=(4, 0))
    ttk.Button(pbar, text="TDI (Kanal 19 + Oel/Boost/GRA-Popup)",
               command=lambda: _apply_preset(app, "tdi")).pack(side="left", padx=(4, 0))
    ttk.Button(pbar, text="Sport (4Z + Warmfahr + Schaltblitz + IAT)",
               command=lambda: _apply_preset(app, "sport")).pack(side="left", padx=(4, 0))
    ttk.Button(pbar, text="Leeren", width=8,
               command=lambda: _apply_preset(app, "leer")).pack(side="left", padx=(4, 0))

    bbar = ttk.Frame(parent)
    bbar.pack(fill="x", pady=(0, 6))
    app.cfg_ram_pb = ttk.Progressbar(bbar, length=180, mode="determinate", maximum=578)
    app.cfg_ram_pb.pack(side="left")
    app.cfg_budget_lbl = ttk.Label(
        bbar, text="Kein Tacho-EEPROM geladen (Live-Budget startet nach dem Laden).",
        style="Hint.TLabel", wraplength=960, justify="left",
    )
    app.cfg_budget_lbl.pack(side="left", padx=(8, 0), fill="x", expand=True)

    # --- MITTE: 2 Spalten (Links: Zeiger & Licht | Rechts: GRA & Display-Seiten) ---
    cols = ttk.Frame(parent)
    cols.pack(fill="both", expand=True)
    left = ttk.Frame(cols)
    left.pack(side="left", fill="both", expand=True)
    right = ttk.Frame(cols)
    right.pack(side="left", fill="both", expand=True, padx=(10, 0))

    # 1. Zeigerwischen & Analoge Zeiger
    f_st = ttk.LabelFrame(left, text="1. Zeigerwischen & Analoge Zeiger (1-Zellen-Hook 0x7297)", padding=7)
    f_st.pack(fill="x")
    ttk.Label(f_st, text="Staging-Modus:").grid(row=0, column=0, sticky="w", pady=2)
    cb_st = ttk.Combobox(f_st, textvariable=app.cfg_stag_mode, state="readonly", width=46,
                         values=[v for _, v in _STAG_ITEMS])
    cb_st.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(6, 0))
    cb_st.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))

    ttk.Label(f_st, text="Kanal 19 Start (0x1DE):").grid(row=1, column=0, sticky="w", pady=2)
    app.cb_cfg_k19 = ttk.Combobox(f_st, textvariable=app.cfg_k19_start, state="readonly", width=46,
                                  values=[v for _, v in _K19_ITEMS])
    app.cb_cfg_k19.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(6, 0))
    app.cb_cfg_k19.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))

    ttk.Label(f_st, text="Staging-Dauer:").grid(row=2, column=0, sticky="w", pady=2)
    cb_dr = ttk.Combobox(f_st, textvariable=app.cfg_dauer, state="normal", width=26,
                         values=[v for _, v in _DAUER_ITEMS])
    cb_dr.grid(row=2, column=1, sticky="ew", padx=(6, 4))
    cb_dr.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))
    ttk.Label(f_st, text="0,32-1,92 s / 0x10-0x60", style="Hint.TLabel").grid(row=2, column=2, sticky="w")

    ttk.Label(f_st, text="Endpunkte (R,Tk,Tp,Sp):").grid(row=3, column=0, sticky="w", pady=2)
    tf = ttk.Frame(f_st)
    tf.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(6, 0))
    ttk.Entry(tf, textvariable=app.cfg_targets, width=26).pack(side="left", fill="x", expand=True)
    app.b_cfg_cal = ttk.Button(tf, text="Aus Dump", width=11, command=lambda: _calibrate_from_dump(app))
    app.b_cfg_cal.pack(side="left", padx=(4, 0))

    sw_row = ttk.Frame(f_st)
    sw_row.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(3, 0))
    ttk.Checkbutton(
        sw_row, text="Kontrollleuchten beim Sweep (IPC 0x0F)",
        variable=app.cfg_sweep_lamps, command=lambda: refresh_configurator(app),
    ).pack(side="left")
    ttk.Label(sw_row, text="Pause am Ende:").pack(side="left", padx=(10, 4))
    ttk.Spinbox(sw_row, from_=0, to=2000, increment=100, width=5, textvariable=app.cfg_sweep_pause,
                command=lambda: refresh_configurator(app)).pack(side="left")
    ttk.Label(sw_row, text="ms", style="Hint.TLabel").pack(side="left", padx=(3, 0))

    ttk.Separator(f_st, orient="horizontal").grid(row=5, column=0, columnspan=3, sticky="ew", pady=5)
    on_row = ttk.Frame(f_st)
    on_row.grid(row=6, column=0, columnspan=3, sticky="ew")
    ttk.Checkbutton(
        on_row, text="Oeltemperatur auf Kuehlmittel-Nadel (60-120 degC) ab:",
        variable=app.cfg_oil_needle, command=lambda: refresh_configurator(app),
    ).pack(side="left")
    ttk.Spinbox(on_row, from_=55, to=90, width=4, textvariable=app.cfg_oil_min_c,
                command=lambda: refresh_configurator(app)).pack(side="left", padx=(4, 2))
    ttk.Label(on_row, text="degC").pack(side="left")
    ttk.Label(
        f_st, text="Sicherheit: Bei Kuehlwasser >= 105 degC springt die Nadel sofort auf Wasser zurueck.",
        style="Hint.TLabel",
    ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(1, 0))
    f_st.columnconfigure(1, weight=1)

    # 2. Beleuchtung & Effekte
    f_li = ttk.LabelFrame(left, text="2. Beleuchtung & Effekte (Kl.58d-Lichtschalter hat immer Vorrang)", padding=7)
    f_li.pack(fill="x", pady=(6, 0))
    ttk.Label(f_li, text="Zeiger-/Skalenlicht:").grid(row=0, column=0, sticky="w", pady=2)
    cb_li = ttk.Combobox(f_li, textvariable=app.cfg_light_mode, state="readonly", width=46,
                         values=[v for _, v in _LIGHT_ITEMS])
    cb_li.grid(row=0, column=1, sticky="ew", padx=(6, 0))
    cb_li.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))

    ttk.Checkbutton(
        f_li, text="Goodbye-Fade-Out (sanftes Abblenden bei Zuendung AUS)",
        variable=app.cfg_goodbye, command=lambda: refresh_configurator(app),
    ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 1))

    w_row = ttk.Frame(f_li)
    w_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=1)
    ttk.Checkbutton(
        w_row, text="Warmfahr-Dimmer (Zeiger gedimmt bis Oeltemp erreicht):",
        variable=app.cfg_warmup, command=lambda: refresh_configurator(app),
    ).pack(side="left")
    ttk.Spinbox(w_row, from_=50, to=100, width=4, textvariable=app.cfg_warmup_c,
                command=lambda: refresh_configurator(app)).pack(side="left", padx=(4, 2))
    ttk.Label(w_row, text="degC").pack(side="left")

    s_row = ttk.Frame(f_li)
    s_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=1)
    ttk.Checkbutton(
        s_row, text="Schaltblitz (Zeiger blinken schnell ab Drehzahl):",
        variable=app.cfg_shift, command=lambda: refresh_configurator(app),
    ).pack(side="left")
    ttk.Spinbox(s_row, from_=3000, to=7500, increment=250, width=5, textvariable=app.cfg_shift_rpm,
                command=lambda: refresh_configurator(app)).pack(side="left", padx=(4, 2))
    ttk.Label(s_row, text="/min").pack(side="left")
    ttk.Label(
        f_li, text="Skalen-PWM ($1F51) beleuchtet nur Tacho-Zifferblaetter - Radio-/Klimatasten (CAN) bleiben aus.",
        style="Hint.TLabel",
    ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(2, 0))
    f_li.columnconfigure(1, weight=1)

    # 3. Tempomat / GRA
    f_gr = ttk.LabelFrame(right, text="3. Tempomat / GRA-Anzeige (CAN 0x288 Byte 4 $1B4A x 1,28)", padding=7)
    f_gr.pack(fill="x")
    ttk.Label(f_gr, text="GRA-Anzeigeort:").grid(row=0, column=0, sticky="w", pady=2)
    cb_gr = ttk.Combobox(f_gr, textvariable=app.cfg_gra_mode, state="readonly", width=48,
                         values=[v for _, v in _GRA_ITEMS])
    cb_gr.grid(row=0, column=1, sticky="ew", padx=(6, 0))
    cb_gr.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))
    app.cb_cfg_gra_standby = ttk.Checkbutton(
        f_gr, text="Standby-Modus (ON + gespeichertes Tempo bei GRA-Bereitschaft, sonst nur SET)",
        variable=app.cfg_gra_standby, command=lambda: refresh_configurator(app),
    )
    app.cb_cfg_gra_standby.grid(row=1, column=0, columnspan=2, sticky="w", pady=(3, 0))
    ttk.Label(
        f_gr,
        text="Tipp: Mit 'FIS unten/oben/klein' + 'Auto-Einblendung' erscheint nativ 'SET 120' / 'ON  120' im FIS! "
             "Ohne FIS-Text-Patch zeigt 'FIS-Aussentemp' km/h / 10 (z.B. +12.0 degC = 120 km/h).",
        style="Hint.TLabel", wraplength=540, justify="left",
    ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))
    f_gr.columnconfigure(1, weight=1)

    # 4. Messwerte & Anzeigeort (Tages-km-Display ODER nativer FIS-Text ueber Block 1 + obj 0x5B)
    f_pg = ttk.LabelFrame(right, text="4. Messwerte & Anzeigeort (Tages-km rechts ODER nativ im FIS)", padding=7)
    f_pg.pack(fill="both", expand=True, pady=(6, 0))

    fis_row = ttk.Frame(f_pg)
    fis_row.pack(fill="x", pady=(0, 5))
    ttk.Label(fis_row, text="Anzeigeort:").pack(side="left")
    cb_fis = ttk.Combobox(fis_row, textvariable=app.cfg_fis_target, state="readonly", width=48,
                          values=[v for _, v in _FIS_ITEMS])
    cb_fis.pack(side="left", fill="x", expand=True, padx=(6, 0))
    cb_fis.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))

    # Optionaler FIS-Begruessungstext (Boot-Screen bei Zuendung EIN, sichtbar wenn fis_target != "aus")
    app.f_cfg_boot = ttk.Frame(f_pg)
    ttk.Label(app.f_cfg_boot, text="FIS-Starttext:").pack(side="left")
    e_bt = ttk.Entry(app.f_cfg_boot, textvariable=app.cfg_fis_boot_text, width=22)
    e_bt.pack(side="left", padx=(6, 4))
    e_bt.bind("<KeyRelease>", lambda _e: refresh_configurator(app))
    ttk.Label(app.f_cfg_boot, text="Dauer:").pack(side="left", padx=(4, 2))
    sb_bt = ttk.Spinbox(app.f_cfg_boot, from_=1, to=8, width=3, textvariable=app.cfg_fis_boot_sec,
                        command=lambda: refresh_configurator(app))
    sb_bt.pack(side="left")
    ttk.Label(app.f_cfg_boot, text="s  ('|' = 2 Zeilen bei FIS BC)", style="Hint.TLabel").pack(side="left", padx=(4, 0))

    # 2-zeilige Bordcomputer-Seiten (nur sichtbar bei fis_target == "fis_bc")
    app.f_cfg_bc = ttk.Frame(f_pg)
    ttk.Label(app.f_cfg_bc, text="Seite", font=("TkDefaultFont", 8, "bold")).grid(row=0, column=0, sticky="w", padx=(0, 6))
    ttk.Label(app.f_cfg_bc, text="Obere Zeile (Y=0x33)", font=("TkDefaultFont", 8, "bold")).grid(row=0, column=1, sticky="w", padx=4)
    ttk.Label(app.f_cfg_bc, text="Untere Zeile (Y=0x3F)", font=("TkDefaultFont", 8, "bold")).grid(row=0, column=2, sticky="w", padx=4)
    bc_vals = [v for _, v in _BC_ROW_ITEMS]
    for p_i in range(3):
        ttk.Label(app.f_cfg_bc, text=f"Seite {p_i + 1}:").grid(row=p_i + 1, column=0, sticky="w", pady=2, padx=(0, 6))
        c1 = ttk.Combobox(app.f_cfg_bc, textvariable=app.cfg_bc_rows[p_i][0], state="readonly", width=26, values=bc_vals)
        c1.grid(row=p_i + 1, column=1, sticky="ew", padx=4, pady=2)
        c1.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))
        c2 = ttk.Combobox(app.f_cfg_bc, textvariable=app.cfg_bc_rows[p_i][1], state="readonly", width=26, values=bc_vals)
        c2.grid(row=p_i + 1, column=2, sticky="ew", padx=4, pady=2)
        c2.bind("<<ComboboxSelected>>", lambda _e: refresh_configurator(app))
    ttk.Label(
        app.f_cfg_bc,
        text="Blaettern per Wischerhebel hinter den 5 Serien-BC-Seiten (rote/gelbe Warnungen behalten Vorrang).",
        style="Hint.TLabel", wraplength=540, justify="left",
    ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))
    app.f_cfg_bc.columnconfigure(1, weight=1)
    app.f_cfg_bc.columnconfigure(2, weight=1)

    app.f_cfg_pg_wrap = ttk.Frame(f_pg)
    app.f_cfg_pg_wrap.pack(fill="x")
    pg_grid = ttk.Frame(app.f_cfg_pg_wrap)
    pg_grid.pack(fill="x")
    app.cb_cfg_pages = {}
    for idx, pk in enumerate(_PAGE_KEYS):
        spec = vp.DISPLAY_PAGES[pk]
        lbl = spec["titel"]
        cb = ttk.Checkbutton(
            pg_grid, text=lbl, variable=app.cfg_pages[pk],
            command=lambda k=pk: _on_page_toggle(app, k),
        )
        cb.grid(row=idx // 2, column=idx % 2, sticky="w", padx=(0, 10), pady=1)
        app.cb_cfg_pages[pk] = cb
    pg_grid.columnconfigure(0, weight=1)
    pg_grid.columnconfigure(1, weight=1)

    ttk.Separator(app.f_cfg_pg_wrap, orient="horizontal").pack(fill="x", pady=5)
    ex_row = ttk.Frame(app.f_cfg_pg_wrap)
    ex_row.pack(fill="x")
    app.cb_cfg_peak = ttk.Checkbutton(
        ex_row, text="Peak-Hold (langer Druck = Maximalwert)",
        variable=app.cfg_peak, command=lambda: refresh_configurator(app),
    )
    app.cb_cfg_peak.pack(side="left")
    app.cb_cfg_oil_warn = ttk.Checkbutton(
        ex_row, text="Oeltemp-Warnung (blinkt ab):",
        variable=app.cfg_oil_warn, command=lambda: refresh_configurator(app),
    )
    app.cb_cfg_oil_warn.pack(side="left", padx=(12, 0))
    app.sb_cfg_oil_warn = ttk.Spinbox(ex_row, from_=105, to=150, width=4, textvariable=app.cfg_oil_warn_c,
                                      command=lambda: refresh_configurator(app))
    app.sb_cfg_oil_warn.pack(side="left", padx=(4, 2))
    ttk.Label(ex_row, text="degC").pack(side="left")

    # --- UNTEN: Aktionsleiste ---
    abar = ttk.Frame(parent)
    abar.pack(fill="x", pady=(8, 0))
    app.b_cfg_build = ttk.Button(
        abar, text="Custom-Patch generieren, 65C02-pruefen & einbauen",
        command=lambda: _build_and_apply(app),
    )
    btn_icon(app, app.b_cfg_build, "sparkles", accent=True)
    app.b_cfg_build.pack(side="left")
    app.b_cfg_sim = ttk.Button(
        abar, text="Im Live-Simulator testen",
        command=lambda: _jump_to_sim(app),
    )
    btn_icon(app, app.b_cfg_sim, "gauge")
    app.b_cfg_sim.pack(side="left", padx=(8, 0))
    app.b_cfg_restore = ttk.Button(
        abar, text="Werks-Patches wiederherstellen",
        command=lambda: _restore_factory(app),
    )
    btn_icon(app, app.b_cfg_restore, "rotate-ccw")
    app.b_cfg_restore.pack(side="right")

    # --- FIS-Coprozessor-Analyse (Testtacho, rein lesend via ROM-IPC $8C/$8D) ---
    f_fis = ttk.LabelFrame(
        parent,
        text="FIS-Coprozessor-Analyse (Testtacho, rein lesend ueber UART0-IPC $8C/$8D -> RAM $1270-$12B3)",
        padding=6,
    )
    f_fis.pack(fill="x", pady=(8, 0))
    app.b_cfg_fis_probe = ttk.Button(
        f_fis, text="FIS-RPC-Probe bauen (Ident + ReadMem-Test)",
        command=lambda: _build_fis_probe(app),
    )
    btn_icon(app, app.b_cfg_fis_probe, "cpu")
    app.b_cfg_fis_probe.pack(side="left")
    app.b_cfg_fis_dec = ttk.Button(
        f_fis, text="FIS-Probe-RAM ($1270) auswerten ...",
        command=lambda: _decode_fis_probe_dialog(app),
    )
    btn_icon(app, app.b_cfg_fis_dec, "search")
    app.b_cfg_fis_dec.pack(side="left", padx=(8, 0))
    ttk.Label(
        f_fis,
        text="Testet ch=2 cmd 0x00/0x04/0x08 am Testtacho (behaelt beide Werks-Patches). "
             "Auslesen: kw1281test ... 17 DumpMem 0x1270 68",
        style="Hint.TLabel", wraplength=540, justify="left",
    ).pack(side="left", padx=(10, 0), fill="x", expand=True)

    refresh_configurator(app)


def _key_for_label(items, text, default):
    return next((k for k, v in items if v == text), default)


def _on_page_toggle(app, toggled_key: str):
    # Ansaugluft (0x380) und Ladedruck (0x588) teilen sich CAN-Slot 11 -> gegenseitig ausschliessen
    if toggled_key == "iat" and app.cfg_pages["iat"].get():
        app.cfg_pages["boost"].set(False)
    elif toggled_key == "boost" and app.cfg_pages["boost"].get():
        app.cfg_pages["iat"].set(False)
    refresh_configurator(app)


def _apply_preset(app, preset: str):
    for k in _PAGE_KEYS:
        app.cfg_pages[k].set(False)
    app.cfg_fis_target.set(vp.FIS_TARGETS["aus"])
    app.cfg_gra_standby.set(True)
    app.cfg_sweep_pause.set(0)
    app.cfg_sweep_lamps.set(False)
    if preset == "alltag":
        app.cfg_stag_mode.set(vp.STAGING_MODES["kanal19"])
        app.cfg_k19_start.set(vdo_a2.KANAL19_MODES[3])
        app.cfg_light_mode.set(vp.LIGHT_MODES["kanal19"])
        app.cfg_goodbye.set(True)
        app.cfg_warmup.set(True)
        app.cfg_shift.set(False)
        app.cfg_oil_needle.set(True)
        app.cfg_gra_mode.set(vp.GRA_DISPLAY_MODES["fis_mfa"])
        app.cfg_peak.set(False)
        app.cfg_oil_warn.set(False)
    elif preset == "fis_bc":
        app.cfg_stag_mode.set(vp.STAGING_MODES["aus"])
        app.cfg_light_mode.set(vp.LIGHT_MODES["aus"])
        app.cfg_goodbye.set(False)
        app.cfg_warmup.set(False)
        app.cfg_shift.set(False)
        app.cfg_oil_needle.set(False)
        app.cfg_fis_target.set(vp.FIS_TARGETS["fis_bc"])
        app.cfg_fis_boot_text.set("")
        app.cfg_gra_mode.set(vp.GRA_DISPLAY_MODES["fis_mfa"])
        app.cfg_bc_rows[0][0].set(vp.DISPLAY_PAGES["oil"]["titel"])
        app.cfg_bc_rows[0][1].set(vp.DISPLAY_PAGES["coolant"]["titel"])
        app.cfg_bc_rows[1][0].set(vp.DISPLAY_PAGES["boost"]["titel"])
        app.cfg_bc_rows[1][1].set(vp.DISPLAY_PAGES["load"]["titel"])
        app.cfg_bc_rows[2][0].set("(leer)")
        app.cfg_bc_rows[2][1].set("(leer)")
        app.cfg_peak.set(False)
        app.cfg_oil_warn.set(False)
    elif preset == "fis_grafik":
        app.cfg_stag_mode.set(vp.STAGING_MODES["aus"])
        app.cfg_light_mode.set(vp.LIGHT_MODES["aus"])
        app.cfg_goodbye.set(False)
        app.cfg_warmup.set(False)
        app.cfg_shift.set(False)
        app.cfg_oil_needle.set(False)
        app.cfg_fis_target.set(vp.FIS_TARGETS["fis_bc"])
        app.cfg_fis_boot_text.set("")
        app.cfg_gra_mode.set(vp.GRA_DISPLAY_MODES["aus"])
        app.cfg_bc_rows[0][0].set(vp.DISPLAY_PAGES["oil_big"]["titel"])
        app.cfg_bc_rows[0][1].set(vp.DISPLAY_PAGES["bar_oil"]["titel"])
        app.cfg_bc_rows[1][0].set("(leer)")
        app.cfg_bc_rows[1][1].set("(leer)")
        app.cfg_bc_rows[2][0].set("(leer)")
        app.cfg_bc_rows[2][1].set("(leer)")
        app.cfg_peak.set(False)
        app.cfg_oil_warn.set(False)
    elif preset == "fis_unten":
        app.cfg_stag_mode.set(vp.STAGING_MODES["aus"])
        app.cfg_light_mode.set(vp.LIGHT_MODES["aus"])
        app.cfg_goodbye.set(False)
        app.cfg_warmup.set(False)
        app.cfg_shift.set(False)
        app.cfg_oil_needle.set(False)
        app.cfg_fis_target.set(vp.FIS_TARGETS["fis_unten"])
        app.cfg_gra_mode.set(vp.GRA_DISPLAY_MODES["trip_auto"])
        app.cfg_gra_standby.set(True)
        for k in ("oil", "coolant", "gra"):
            app.cfg_pages[k].set(True)
        app.cfg_peak.set(False)
        app.cfg_oil_warn.set(False)
    elif preset == "tdi":
        app.cfg_stag_mode.set(vp.STAGING_MODES["kanal19"])
        app.cfg_k19_start.set(vdo_a2.KANAL19_MODES[3])
        app.cfg_light_mode.set(vp.LIGHT_MODES["kanal19"])
        app.cfg_goodbye.set(True)
        app.cfg_warmup.set(False)
        app.cfg_shift.set(False)
        app.cfg_oil_needle.set(False)
        app.cfg_gra_mode.set(vp.GRA_DISPLAY_MODES["trip_auto"])
        for k in ("oil", "gra", "boost"):
            app.cfg_pages[k].set(True)
        app.cfg_peak.set(False)
        app.cfg_oil_warn.set(False)
    elif preset == "sport":
        app.cfg_stag_mode.set(vp.STAGING_MODES["4z"])
        app.cfg_light_mode.set(vp.LIGHT_MODES["immer"])
        app.cfg_goodbye.set(False)
        app.cfg_warmup.set(True)
        app.cfg_shift.set(True)
        app.cfg_oil_needle.set(False)
        app.cfg_gra_mode.set(vp.GRA_DISPLAY_MODES["aus"])
        for k in ("oil", "iat", "load"):
            app.cfg_pages[k].set(True)
        app.cfg_peak.set(True)
        app.cfg_oil_warn.set(False)
    else:
        app.cfg_stag_mode.set(vp.STAGING_MODES["aus"])
        app.cfg_light_mode.set(vp.LIGHT_MODES["aus"])
        app.cfg_goodbye.set(False)
        app.cfg_warmup.set(False)
        app.cfg_shift.set(False)
        app.cfg_oil_needle.set(False)
        app.cfg_gra_mode.set(vp.GRA_DISPLAY_MODES["aus"])
        app.cfg_peak.set(False)
        app.cfg_oil_warn.set(False)
    refresh_configurator(app)


def _calibrate_from_dump(app):
    if app.ki_data is None:
        return
    t4 = vdo_a2.calc_a2_staging_targets(app.ki_data, pct=100)
    app.cfg_targets.set(", ".join(str(v) for v in t4))
    refresh_configurator(app)
    app.log(f"  OK     Baukasten-Endpunkte aus Dump kalibriert: {', '.join(str(v) for v in t4)}", "ok")


def _base_eeprom_for_build(app) -> bytes:
    """Liefert den aktuellen Dump, stellt aber Original-Werks-Patches aus app.ki_orig wieder her falls vorhanden."""
    cur = app.ki_data
    if cur is None:
        return None
    if app.ki_orig is not None:
        s_cur = vdo_a2.parse_sw7300_slot(cur[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN])
        s_org = vdo_a2.parse_sw7300_slot(app.ki_orig[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN])
        cur_fp = s_cur["ok"] and s_cur["block1"]["status"] == "ok"
        org_fp = s_org["ok"] and s_org["block1"]["status"] == "ok"
        if not cur_fp and org_fp:
            out = bytearray(cur)
            out[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN] = (
                app.ki_orig[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN]
            )
            return bytes(out)
    return cur


def _read_config(app) -> vp.PatchConfig:
    stag = _key_for_label(_STAG_ITEMS, app.cfg_stag_mode.get(), "kanal19")
    k19 = _key_for_label(_K19_ITEMS, app.cfg_k19_start.get(), 3)
    light = _key_for_label(_LIGHT_ITEMS, app.cfg_light_mode.get(), "kanal19")
    gra = _key_for_label(_GRA_ITEMS, app.cfg_gra_mode.get(), "aus")
    fis_t = _key_for_label(_FIS_ITEMS, app.cfg_fis_target.get(), "aus")
    up_ticks = vdo_a2.parse_staging_duration(app.cfg_dauer.get())
    parts = [p.strip() for p in app.cfg_targets.get().replace(";", ",").split(",") if p.strip()]
    if len(parts) != 4:
        raise ValueError("Endpunkte: genau 4 Werte erwartet (RPM, Tank, Temp, Tacho)")
    targets = tuple(int(p, 0) for p in parts)
    pages = [k for k in _PAGE_KEYS if app.cfg_pages[k].get()]
    bc_pages = [
        (_key_for_label(_BC_ROW_ITEMS, r_top.get(), ""), _key_for_label(_BC_ROW_ITEMS, r_bot.get(), ""))
        for r_top, r_bot in app.cfg_bc_rows
    ]
    return vp.PatchConfig(
        staging_mode=stag,
        kanal19_start=k19,
        up_ticks=up_ticks,
        sweep_pause_ms=max(0, min(2000, int(app.cfg_sweep_pause.get()))),
        sweep_lamps=bool(app.cfg_sweep_lamps.get()),
        targets=targets,
        light_mode=light,
        goodbye_fade=bool(app.cfg_goodbye.get()),
        warmup_dim=bool(app.cfg_warmup.get()),
        warmup_temp_c=int(app.cfg_warmup_c.get()),
        shift_light=bool(app.cfg_shift.get()),
        shift_rpm=int(app.cfg_shift_rpm.get()),
        oil_on_temp_needle=bool(app.cfg_oil_needle.get()),
        oil_needle_min_c=int(app.cfg_oil_min_c.get()),
        gra_display=gra,
        gra_show_standby=bool(app.cfg_gra_standby.get()),
        fis_target=fis_t,
        bc_pages=bc_pages if fis_t == "fis_bc" else [],
        fis_boot_text=app.cfg_fis_boot_text.get().strip() if fis_t != "aus" else "",
        fis_boot_sec=max(1, min(8, int(app.cfg_fis_boot_sec.get()))) if fis_t != "aus" else 3,
        pages=pages,
        peak_hold=bool(app.cfg_peak.get()) if fis_t == "aus" else False,
        oil_warn=bool(app.cfg_oil_warn.get()) if fis_t == "aus" else False,
        oil_warn_c=int(app.cfg_oil_warn_c.get()),
    )


def sync_targets_from_dump(app):
    """Uebernimmt beim Laden eines neuen Dumps automatisch dessen kalibrierte Endpunkte."""
    if not hasattr(app, "cfg_targets") or app.ki_data is None:
        return
    t4 = vdo_a2.calc_a2_staging_targets(app.ki_data, pct=100)
    app.cfg_targets.set(", ".join(str(v) for v in t4))
    refresh_configurator(app)


def refresh_configurator(app):
    """Aktualisiert die Live-RAM/ROM-Budget-Anzeige und Button-Zustaende."""
    if not hasattr(app, "cfg_budget_lbl"):
        return
    has = app.ki_data is not None
    busy = bool(getattr(app, "ki_ext_busy", False))
    for b in (app.b_cfg_cal, app.b_cfg_sim, app.b_cfg_restore, app.b_cfg_fis_probe):
        b.state(["!disabled"] if (has and not busy) else ["disabled"])

    stag = _key_for_label(_STAG_ITEMS, app.cfg_stag_mode.get(), "kanal19")
    light = _key_for_label(_LIGHT_ITEMS, app.cfg_light_mode.get(), "kanal19")
    fis_t = _key_for_label(_FIS_ITEMS, app.cfg_fis_target.get(), "aus")
    app.cb_cfg_k19.state(["!disabled"] if (stag == "kanal19" or light == "kanal19") else ["disabled"])
    if hasattr(app, "f_cfg_bc"):
        if fis_t == "fis_bc":
            app.f_cfg_pg_wrap.pack_forget()
            app.f_cfg_bc.pack(fill="x")
        else:
            app.f_cfg_bc.pack_forget()
            app.f_cfg_pg_wrap.pack(fill="x")
    if hasattr(app, "f_cfg_boot"):
        if fis_t != "aus":
            target_w = app.f_cfg_bc if fis_t == "fis_bc" else app.f_cfg_pg_wrap
            app.f_cfg_boot.pack(fill="x", pady=(0, 5), before=target_w)
        else:
            app.f_cfg_boot.pack_forget()
    if hasattr(app, "cb_cfg_peak"):
        lcd_only_state = ["!disabled"] if fis_t == "aus" else ["disabled"]
        app.cb_cfg_peak.state(lcd_only_state)
        app.cb_cfg_oil_warn.state(lcd_only_state)
        app.sb_cfg_oil_warn.state(lcd_only_state)

    if not has:
        app.b_cfg_build.state(["disabled"])
        app.cfg_ram_pb.config(maximum=578, value=0)
        app.cfg_budget_lbl.config(
            text="Kein Tacho-EEPROM geladen (Live-Budget startet nach dem Laden).",
            style="Hint.TLabel",
        )
        return

    base = _base_eeprom_for_build(app)
    try:
        cfg = _read_config(app)
    except Exception as e:
        app.b_cfg_build.state(["disabled"])
        app.cfg_ram_pb.config(maximum=578, value=0)
        app.cfg_budget_lbl.config(text=f"Eingabe pruefen: {e}", style="Warn.TLabel")
        return

    bud = vp.estimate_budget(base, cfg)
    max_b = max(1, bud["gesamt"])
    app.cfg_ram_pb.config(maximum=max_b, value=min(max_b, max(0, bud["belegt"])))
    if bud["ok"]:
        wp = "BEIDE Werks-Patches erhalten" if bud["hat_werkspatch"] else "D05/ohne Werks-Patch"
        app.cfg_budget_lbl.config(
            text=(f"OK  RAM: {bud['belegt']} / {bud['gesamt']} B ({bud['frei']} B frei)  |  "
                  f"ROM-Zellen: {bud['slots']} / {bud['slots_max']}  |  {wp}"),
            style="Hint.TLabel",
        )
        app.b_cfg_build.state(["!disabled"] if not busy else ["disabled"])
    else:
        ram_txt = f"RAM: {bud['belegt']}/{bud['gesamt']} B | Slots: {bud['slots']}/6 | " if bud["belegt"] else ""
        app.cfg_budget_lbl.config(text=f"{ram_txt}{bud['fehler']}", style="Warn.TLabel")
        app.b_cfg_build.state(["disabled"])


def _build_and_apply(app):
    if app.ki_data is None:
        return
    try:
        cfg = _read_config(app)
        base = _base_eeprom_for_build(app)
        res = vp.build_custom_patch(base, cfg, verify=True)
    except Exception as e:
        mb.showerror("Patch-Konfigurator", str(e), parent=app)
        return

    app.ki_data = res["eeprom"]
    if callable(app._ki_cfg_on_applied):
        app._ki_cfg_on_applied(app)
    sc = res["selfcheck"]
    wp = "BEIDE A2-Werks-Patches erhalten" if res["hat_werkspatch"] else "ohne Werks-Patch (z.B. D05)"
    pg_txt = f", Seiten={','.join(res['pages'])}" if res["pages"] else ""
    fis_txt = f", FIS({res['fis_target']})={sc['fis_samples']}" if sc.get("fis_samples") else ""
    lcd_txt = f", LCD-Test={sc['lcd_samples']}" if (sc.get("lcd_samples") and not sc.get("fis_samples")) else ""
    app.log(
        f"  OK     Baukasten-Patch generiert & 65C02-geprueft! RAM {res['belegt']}/{res['gesamt']} B "
        f"({res['frei']} B frei), {res['slots']}/6 ROM-Zellen, {wp}{pg_txt}{fis_txt}{lcd_txt}",
        "ok",
    )


def _jump_to_sim(app):
    if hasattr(app, "ki_sub_nb"):
        app.ki_sub_nb.select(2)


def _restore_factory(app):
    if app.ki_data is None:
        return
    if not mb.askyesno(
        "Werks-Patches wiederherstellen",
        "Patch-Bereich 0x32A-0x585 (und Kanal 19 @ 0x01DE) auf den Werkszustand zuruecksetzen?",
        parent=app,
    ):
        return
    if app.ki_orig is not None:
        out = bytearray(app.ki_data)
        out[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN] = (
            app.ki_orig[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN]
        )
        out[vdo_a2.KANAL19_EEPROM_OFF] = app.ki_orig[vdo_a2.KANAL19_EEPROM_OFF]
        app.ki_data = bytes(out)
    else:
        app.ki_data = vdo_a2.restore_factory_patches(app.ki_data)
    if callable(app._ki_cfg_on_applied):
        app._ki_cfg_on_applied(app)
    app.log("  OK     Patch-Bereich 0x32A-0x585 auf Werkszustand wiederhergestellt.", "ok")


def _build_fis_probe(app):
    """Erzeugt den rein lesenden FIS-Coprozessor-RPC-Probe-Patch und uebernimmt ihn in den Dump."""
    if app.ki_data is None:
        return
    try:
        base = _base_eeprom_for_build(app)
        res = vp.build_fis_rpc_probe_patch(base, keep_factory=True, verify=True)
    except Exception as e:
        mb.showerror("FIS-RPC-Probe", str(e), parent=app)
        return

    app.ki_data = res["eeprom"]
    if callable(app._ki_cfg_on_applied):
        app._ki_cfg_on_applied(app)
    wp = "BEIDE A2-Werks-Patches erhalten" if res["hat_werkspatch"] else "ohne Werks-Patch (z.B. D05)"
    cmd = res["kw1281_cmd"]
    app.log(
        f"  OK     FIS-Coprozessor-RPC-Probe gebaut & 65C02-geprueft! {res['belegt']} B "
        f"(Code-Ende ${res['code_end_ram']:04X}), {res['slots']}/6 ROM-Slots, {wp}.",
        "ok",
    )
    app.log(f"         Testtacho-Ablauf: EEPROM schreiben -> 12V aus/ein -> 3 s warten -> {cmd}", "dim")
    mb.showinfo(
        "FIS-Coprozessor-RPC-Probe bereit",
        "Der rein lesende FIS-RPC-Probe-Patch wurde 65C02-geprueft in das EEPROM eingebaut.\n\n"
        "Ablauf am Testtacho:\n"
        "1. Geaendertes EEPROM speichern und ins Test-KI schreiben.\n"
        "2. Strom kurz aus/ein (Kaltstart), Kl.15 mindestens 3 Sekunden EIN lassen.\n"
        "3. RAM-Ergebnisblock (68 Byte ab $1270) mit kw1281test auslesen:\n\n"
        f"   {cmd}\n\n"
        "4. Danach die gespeicherte .bin-Datei (oder die Hex-Bytes) hier ueber\n"
        "   'FIS-Probe-RAM ($1270) auswerten ...' dekodieren.",
        parent=app,
    )


def _decode_fis_probe_dialog(app):
    """Dialog zum Laden einer .bin-Datei oder Einfuegen von Hex-Bytes aus RAM $1270-$12B3."""
    dlg = Dialog(app, "FIS-Probe-RAM ($1270-$12B3) auswerten", width=680, height=430)
    b = dlg.body
    ttk.Label(
        b,
        text="Entweder die 68-Byte-Dump-Datei aus 'kw1281test ... DumpMem 0x1270 68' laden "
             "oder die Hex-Bytes unten einfuegen:",
        wraplength=640, justify="left",
    ).pack(anchor="w")

    txt = tk.Text(b, height=7, wrap="word")
    txt.pack(fill="x", pady=(6, 6))
    if hasattr(app, "theme"):
        app.theme.style_text_widget(txt, mono=True)

    out = tk.Text(b, height=10, wrap="word", state="disabled")
    out.pack(fill="both", expand=True, pady=(0, 6))
    if hasattr(app, "theme"):
        app.theme.style_text_widget(out, mono=True)

    def _show(dec: dict):
        lines = [
            f"Signatur 'FIS': {'OK' if dec['magic_ok'] else 'FEHLT'} | Abgeschlossene Probes: {dec['completed']}/4",
            "-" * 74,
        ]
        for p in dec["probes"]:
            asc = f"  ASCII='{p['ascii']}'" if p["ascii"] else ""
            det = f" -> {p['detail']}" if p["detail"] else ""
            lines.append(f"[{p['index']}] {p['titel']:<34} | {p['status_text']}{det}{asc}")
        lines.append("-" * 74)
        lines.append(f"Fazit: {dec['fazit']}")
        report = "\n".join(lines)
        out.config(state="normal")
        out.delete("1.0", "end")
        out.insert("1.0", report)
        out.config(state="disabled")
        app.log(f"  FIS-Probe: {dec['fazit']}", "ok" if dec["magic_ok"] else "warn")

    def _from_file():
        fn = ask_open(
            title="FIS-Probe-RAM-Dump ($1270, >= 68 Byte) waehlen",
            filetypes=[("RAM-Dump", "*.bin *.dmp *.hex *.txt"), ("Alle", "*")],
            parent=dlg,
        )
        if not fn:
            return
        raw = Path(fn).read_bytes()
        try:
            dec = vp.decode_fis_rpc_probe_ram(raw)
        except Exception:
            try:
                dec = vp.decode_fis_rpc_probe_ram(raw.decode("utf-8", errors="ignore"))
            except Exception as e:
                mb.showerror("FIS-Probe-Auswertung", str(e), parent=dlg)
                return
        txt.delete("1.0", "end")
        txt.insert("1.0", " ".join(f"{x:02X}" for x in raw[:vp.FIS_RPC_PROBE_RAM_LEN]))
        _show(dec)

    def _from_hex():
        s = txt.get("1.0", "end").strip()
        if not s:
            return
        try:
            dec = vp.decode_fis_rpc_probe_ram(s)
        except Exception as e:
            mb.showerror("FIS-Probe-Auswertung", str(e), parent=dlg)
            return
        _show(dec)

    bar = ttk.Frame(b)
    bar.pack(fill="x")
    ttk.Button(bar, text="Dump-Datei laden ...", command=_from_file).pack(side="left")
    ttk.Button(bar, text="Hex-Text auswerten", command=_from_hex).pack(side="left", padx=(8, 0))
    ttk.Button(bar, text="Schliessen", command=dlg.destroy).pack(side="right")
