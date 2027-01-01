"""Interaktive Audi-A2-Tacho-Simulation (Live 65C02-Emulator) & VDO-Editor-Kurvenansicht.

Zeigt:
  1. Live-Kombiinstrument (Audi A2 8Z0 920):
     - 4 Rundinstrumente (Drehzahl, Kuehlmittel/Oel, Tank, Tacho) mit realen EEPROM-Kennlinien
     - Linkes kleines 7-Segment-LCD (Uhr / Datum, beleuchtungsabhaengig)
     - Rechtes kleines 7-Segment-LCD (Gesamt-km + live 65C02-dekodiertes Tages-km-Display $9C-$9F)
     - Mittleres FIS-Feld (Status-Icons + live 65C02-dekodierte Aussentemperatur-Zeile $0C85 inkl. GRA-Overlay!)
     - Echte 65C02-Live-Ausfuehrung ueber vdo_a2_patcher.A2ClusterSim:
       Zuendung EIN/AUS (Staging, Fade-In, Goodbye-Fade-Out), Kanal 19 live, Kl.58d-Lichtschalter,
       Tages-km-Knopf (kurz = Seite wechseln, lang = Peak-Hold/Reset), Oeltemp-Nadel + 105-degC-Sicherheit,
       Warmfahr-Dimmer, Schaltblitz, Oelwarn-Blinken und Tempomat (GRA)!
  2. VDO-Editor-Kurvenplotter (Original gestrichelt vs. Aktuell durchgezogen):
     - Tacho, Kuehlmitteltemp (2 Kurven), Drehzahl, Tank (2 Kurven)
"""
import math
import tkinter as tk
from tkinter import ttk
import webbrowser

from a2ecu.cluster import vdo_a2, vdo_a2_patcher as vp
from a2ecu.gui import tacho_3d
from a2ecu.gui.common import btn_icon


_CURVE_VIEWS = [
    ("tacho", "Tacho (km/h -> Schritte & Linear-Referenz)"),
    ("temp", "Kuehlmitteltemp (Anzeige-Plateau 0x13F + Sensor 0x126)"),
    ("rpm", "Drehzahlmesser (RPM -> Schritte 0x10E/0x112)"),
    ("tank", "Tankanzeige (Geber ADC -> Liter 0x15E + Liter -> Schritte 0x180)"),
]


_SIM_K19_MODES = [
    (None, "Kanal 19: aus Dump"),
    (0, "Kanal 19: 0xxxx (Aus)"),
    (1, "Kanal 19: 1xxxx (2 Zeiger)"),
    (2, "Kanal 19: 2xxxx (4 Zeiger)"),
    (3, "Kanal 19: 3xxxx (4Z + Licht)"),
]


def build_sim_panel(app, parent):
    """Erstellt die Live-65C02-Simulations- und Kurvenansicht im Unterreiter 3 von Tab 'VDO Tacho'."""
    app.ki_sim_after = None
    app.ki_live_sim = None
    app.ki_live_hash = None
    app.ki_sim_active = False
    app.ki_sim_ign_on = False
    app.ki_sim_btn_ticks = 0
    app.ki_sim_off_settle = 0
    app.ki_sim_steps = [0.0, 0.0, 0.0, 0.0]  # [rpm, tank, temp, tacho]
    app.ki_sim_light = [0, 0]                # [ptr_pwm ($1F50), scale_pwm ($1F51)]
    app.ki_sim_trip_lcd = "123.4"
    app.ki_sim_out_lcd = "+18.5 degC"
    app.ki_sim_fis_text = ""
    app.ki_sim_fis_active = False
    app.ki_sim_fis_zone = "aus"
    app.ki_sim_bc_page = 0
    app.ki_sim_bc_top = ""
    app.ki_sim_bc_bot = ""
    app.ki_sim_mfa_gra = None
    app.ki_sim_sweep_lamps = False
    app.ki_sim_stalk_dir = 0
    app.ki_3d_bridge = None
    app.ki_3d_profile_hash = None
    app.ki_3d_look = tk.StringVar(value="Standard")

    # Sensor-Schieberegler & Schalter
    app.ki_sl_rpm = tk.DoubleVar(value=900.0)
    app.ki_sl_temp = tk.DoubleVar(value=90.0)
    app.ki_sl_tank = tk.DoubleVar(value=28.0)
    app.ki_sl_kmh = tk.DoubleVar(value=100.0)
    app.ki_sl_oil = tk.DoubleVar(value=92.0)
    app.ki_sl_boost = tk.DoubleVar(value=1550.0)
    app.ki_sl_pedal = tk.DoubleVar(value=30.0)
    app.ki_sl_out = tk.DoubleVar(value=18.5)
    app.ki_sim_gra_on = tk.BooleanVar(value=False)
    app.ki_sim_gra_stby = tk.BooleanVar(value=False)
    app.ki_sim_gra_kmh = tk.IntVar(value=120)
    app.ki_sl_lh = tk.DoubleVar(value=1.2)
    app.ki_sim_hl_on = tk.BooleanVar(value=False)
    app.ki_curve_view = tk.StringVar(value=_CURVE_VIEWS[0][1])
    app.ki_sim_k19 = tk.StringVar(value=_SIM_K19_MODES[0][1])

    # --- OBEN: Kombiinstrument-Canvas + Live-65C02-Steuerung + Sensor-Regler ---
    top = ttk.LabelFrame(parent, text="Live-65C02-Simulation Kombiinstrument (Audi A2 8Z0 920 mit 2 LCDs & FIS)", padding=6)
    top.pack(fill="x")

    app.ki_gauge_cv = tk.Canvas(top, height=248, bg="#14171c", highlightthickness=1, highlightbackground="#2c3340")
    app.ki_gauge_cv.pack(fill="x")
    app.ki_gauge_cv.bind("<Configure>", lambda _e: draw_gauges(app))

    # Bedienleiste: Zuendung EIN/AUS, Tages-km-Knopf, Licht, Kanal 19
    ctrl = ttk.Frame(top)
    ctrl.pack(fill="x", pady=(6, 2))
    app.b_ki_sim_play = ttk.Button(ctrl, text="Zuendung EIN (Staging)",
                                   command=lambda: start_staging_sim(app))
    btn_icon(app, app.b_ki_sim_play, "play", accent=True)
    app.b_ki_sim_play.pack(side="left")
    app.b_ki_sim_off = ttk.Button(ctrl, text="Zuendung AUS (Goodbye)",
                                  command=lambda: ignition_off_sim(app))
    btn_icon(app, app.b_ki_sim_off, "power")
    app.b_ki_sim_off.pack(side="left", padx=(6, 0))
    app.b_ki_sim_btn_s = ttk.Button(ctrl, text="Tages-km (kurz)",
                                    command=lambda: press_trip_button(app, long_press=False))
    app.b_ki_sim_btn_s.pack(side="left", padx=(6, 0))
    app.b_ki_sim_btn_l = ttk.Button(ctrl, text="Tages-km (lang/Peak)",
                                    command=lambda: press_trip_button(app, long_press=True))
    app.b_ki_sim_btn_l.pack(side="left", padx=(4, 0))
    app.b_ki_sim_stalk_u = ttk.Button(ctrl, text="Hebel +", width=8,
                                      command=lambda: press_bc_stalk(app, 1))
    app.b_ki_sim_stalk_u.pack(side="left", padx=(6, 0))
    app.b_ki_sim_stalk_d = ttk.Button(ctrl, text="Hebel -", width=7,
                                      command=lambda: press_bc_stalk(app, -1))
    app.b_ki_sim_stalk_d.pack(side="left", padx=(2, 0))
    ttk.Checkbutton(ctrl, text="Licht (Kl.58d)", variable=app.ki_sim_hl_on,
                    command=lambda: _on_sensor_change(app)).pack(side="left", padx=(8, 4))
    cb_k19 = ttk.Combobox(ctrl, textvariable=app.ki_sim_k19, state="readonly", width=22,
                          values=[t for _, t in _SIM_K19_MODES])
    cb_k19.pack(side="left", padx=(4, 0))
    cb_k19.bind("<<ComboboxSelected>>", lambda _e: _on_sensor_change(app))
    app.b_ki_sim_stop = ttk.Button(ctrl, text="Stopp",
                                   command=lambda: stop_staging_sim(app))
    app.b_ki_sim_stop.pack(side="right")

    app.ki_sim_lbl = ttk.Label(top, text="Kein Tacho-Dump geladen.", style="Hint.TLabel")
    app.ki_sim_lbl.pack(anchor="w", pady=(2, 2))

    # Sensor-Regler (2 kompakte Reihen)
    sl = ttk.Frame(top)
    sl.pack(fill="x")
    row1 = (
        ("Drehzahl (/min):", app.ki_sl_rpm, 0, 8000),
        ("Kuehlwasser (degC):", app.ki_sl_temp, 30, 130),
        ("Tank (L):", app.ki_sl_tank, 0, 42),
        ("Tempo (km/h):", app.ki_sl_kmh, 0, 240),
    )
    row2 = (
        ("Oeltemp (degC):", app.ki_sl_oil, 40, 145),
        ("Ladedruck (mbar):", app.ki_sl_boost, 1000, 2600),
        ("Gaspedal (%):", app.ki_sl_pedal, 0, 100),
        ("Aussentemp (degC):", app.ki_sl_out, -15, 45),
    )
    for r_idx, items in enumerate((row1, row2)):
        for col, (lbl, var, lo, hi) in enumerate(items):
            f = ttk.Frame(sl)
            f.grid(row=r_idx, column=col, sticky="ew", padx=4, pady=1)
            ttk.Label(f, text=lbl, font=("TkDefaultFont", 8)).pack(anchor="w")
            ttk.Scale(f, from_=lo, to=hi, variable=var, orient="horizontal",
                      command=lambda _v, a=app: _on_sensor_change(a)).pack(fill="x")
            sl.columnconfigure(col, weight=1)

    # GRA-Zeile (Tempomat aktiv/Standby + Soll-Geschwindigkeit + Verbrauch l/h + 3D-Tacho-Start)
    gf = ttk.Frame(top)
    gf.pack(fill="x", pady=(3, 0))
    ttk.Checkbutton(gf, text="GRA aktiv (SET)", variable=app.ki_sim_gra_on,
                    command=lambda: _on_sensor_change(app)).pack(side="left")
    ttk.Checkbutton(gf, text="Standby (ON)", variable=app.ki_sim_gra_stby,
                    command=lambda: _on_sensor_change(app)).pack(side="left", padx=(6, 0))
    ttk.Label(gf, text="GRA Soll:").pack(side="left", padx=(10, 4))
    ttk.Spinbox(gf, from_=30, to=200, increment=5, width=4, textvariable=app.ki_sim_gra_kmh,
                command=lambda: _on_sensor_change(app)).pack(side="left")
    ttk.Label(gf, text="km/h", style="Hint.TLabel").pack(side="left", padx=(3, 0))
    ttk.Label(gf, text="Verbrauch:").pack(side="left", padx=(12, 4))
    ttk.Spinbox(gf, from_=0.0, to=25.0, increment=0.2, width=4, textvariable=app.ki_sl_lh,
                command=lambda: _on_sensor_change(app)).pack(side="left")
    ttk.Label(gf, text="l/h", style="Hint.TLabel").pack(side="left", padx=(3, 0))

    app.b_ki_3d = ttk.Button(gf, text="3D-Tacho im Browser oeffnen",
                             command=lambda: open_3d_tacho(app))
    btn_icon(app, app.b_ki_3d, "box", accent=True)
    app.b_ki_3d.pack(side="right")
    cb_look = ttk.Combobox(gf, textvariable=app.ki_3d_look, state="readonly", width=10,
                           values=("Standard", "S line"))
    cb_look.pack(side="right", padx=(6, 6))
    cb_look.bind("<<ComboboxSelected>>", lambda _e: _push_3d_state(app, force_profile=True))
    ttk.Label(gf, text="3D-Optik:").pack(side="right")

    # --- UNTEN: VDO-Editor-Kurvenplotter ---
    bot = ttk.LabelFrame(parent, text="Kennlinien-Ansicht (Original grau gestrichelt vs. Aktuell farbig)", padding=6)
    bot.pack(fill="both", expand=True, pady=(6, 0))

    cbar = ttk.Frame(bot)
    cbar.pack(fill="x", pady=(0, 4))
    ttk.Label(cbar, text="Kennlinie:").pack(side="left")
    cb = ttk.Combobox(cbar, textvariable=app.ki_curve_view, state="readonly", width=58,
                      values=[t for _, t in _CURVE_VIEWS])
    cb.pack(side="left", padx=(6, 0))
    cb.bind("<<ComboboxSelected>>", lambda _e: draw_curves(app))

    app.ki_curve_cv = tk.Canvas(bot, height=195, bg="#171b22", highlightthickness=1, highlightbackground="#2c3340")
    app.ki_curve_cv.pack(fill="both", expand=True)
    app.ki_curve_cv.bind("<Configure>", lambda _e: draw_curves(app))


def _ensure_live_sim(app):
    """Erstellt oder aktualisiert den 65C02-Live-Emulator wenn sich app.ki_data geaendert hat."""
    if app.ki_data is None:
        app.ki_live_sim = None
        app.ki_live_hash = None
        return None
    h = hash(app.ki_data)
    if app.ki_live_sim is None or app.ki_live_hash != h:
        app.ki_live_sim = vp.A2ClusterSim(app.ki_data)
        app.ki_live_hash = h
        app.ki_sim_ign_on = False
        app.ki_sim_btn_ticks = 0
        app.ki_sim_light = [0, 0]
        app.ki_sim_trip_lcd = "123.4"
        app.ki_sim_out_lcd = f"{app.ki_sl_out.get():+.1f} degC"
        app.ki_sim_fis_text = ""
        app.ki_sim_fis_active = False
        app.ki_sim_fis_zone = getattr(app.ki_live_sim, "fis_zone", "aus")
        app.ki_sim_bc_page = 0
        app.ki_sim_bc_top = ""
        app.ki_sim_bc_bot = ""
        app.ki_sim_mfa_gra = None
        app.ki_sim_sweep_lamps = False
        app.ki_sim_stalk_dir = 0
    return app.ki_live_sim


def _selected_sim_k19(app):
    val = app.ki_sim_k19.get() if hasattr(app, "ki_sim_k19") else ""
    return next((k for k, t in _SIM_K19_MODES if t == val), None)


def _step_live_once(app, smooth: bool = True):
    sim = _ensure_live_sim(app)
    if sim is None:
        return None
    btn_down = app.ki_sim_btn_ticks > 0
    if app.ki_sim_btn_ticks > 0:
        app.ki_sim_btn_ticks -= 1
    stalk_dir = int(getattr(app, "ki_sim_stalk_dir", 0))
    app.ki_sim_stalk_dir = 0
    res = sim.step(
        rpm=app.ki_sl_rpm.get(),
        coolant_c=app.ki_sl_temp.get(),
        fuel_l=app.ki_sl_tank.get(),
        kmh=app.ki_sl_kmh.get(),
        oil_c=app.ki_sl_oil.get(),
        load_pct=min(100.0, app.ki_sl_pedal.get() * 0.9 + 10.0),
        pedal_pct=app.ki_sl_pedal.get(),
        iat_c=max(-10.0, app.ki_sl_out.get() + 12.0),
        boost_mbar=app.ki_sl_boost.get(),
        outside_c=app.ki_sl_out.get(),
        gra_active=bool(app.ki_sim_gra_on.get()),
        gra_standby=bool(app.ki_sim_gra_stby.get()),
        gra_set_kmh=int(app.ki_sim_gra_kmh.get()),
        fuel_lh=float(app.ki_sl_lh.get()),
        headlights_on=bool(app.ki_sim_hl_on.get()),
        button_pressed=btn_down,
        bc_stalk_dir=stalk_dir,
        kanal19_override=_selected_sim_k19(app),
        smooth_needles=smooth,
    )
    app.ki_sim_steps = list(res["steps"])
    app.ki_sim_light = [int(res["ptr_pwm"]), int(res["scale_pwm"])]
    app.ki_sim_trip_lcd = res["trip_lcd"]
    app.ki_sim_out_lcd = res["outside_lcd"]
    app.ki_sim_fis_text = res.get("fis_text", "")
    app.ki_sim_fis_active = bool(res.get("fis_active", False))
    app.ki_sim_fis_zone = res.get("fis_zone", "aus")
    app.ki_sim_bc_page = int(res.get("fis_bc_page", 0))
    app.ki_sim_bc_top = res.get("fis_bc_top", "")
    app.ki_sim_bc_bot = res.get("fis_bc_bot", "")
    app.ki_sim_bc_top_big = bool(res.get("fis_bc_top_big", False))
    app.ki_sim_bc_bot_big = bool(res.get("fis_bc_bot_big", False))
    app.ki_sim_mfa_gra = res.get("mfa_gra_kmh")
    app.ki_sim_sweep_lamps = bool(res.get("sweep_lamps_on", False))
    return res


def _schedule_live_tick(app):
    if app.ki_sim_after is not None:
        try:
            app.after_cancel(app.ki_sim_after)
        except Exception:
            pass
    app.ki_sim_after = app.after(28, lambda: _tick_live(app))


def _3d_look_key(app) -> str:
    return "sline" if getattr(app, "ki_3d_look", None) and app.ki_3d_look.get() == "S line" else "standard"


def _handle_3d_action(app, action: str):
    if action == "ign_on":
        app.after(0, lambda: start_staging_sim(app))
    elif action == "ign_off":
        app.after(0, lambda: ignition_off_sim(app))
    elif action == "trip_short":
        app.after(0, lambda: press_trip_button(app, long_press=False))
    elif action == "trip_long":
        app.after(0, lambda: press_trip_button(app, long_press=True))


def _push_3d_state(app, force_profile: bool = False):
    bridge = getattr(app, "ki_3d_bridge", None)
    if bridge is None or not bridge.running or app.ki_data is None:
        return
    info = vdo_a2.analyze(app.ki_data)
    look = _3d_look_key(app)
    prof_key = (info["drehzahl_preset"], info["tacho_preset"], info["km_stand"], look)
    if force_profile or app.ki_3d_profile_hash != prof_key:
        app.ki_3d_profile_hash = prof_key
        bridge.push(tacho_3d.eeprom_to_3d_profile(info, look=look))
    payload = tacho_3d.build_live_3d_payload(
        info=info,
        steps=app.ki_sim_steps,
        dial_max=_dial_max_steps(info),
        ptr_pwm=app.ki_sim_light[0],
        scale_pwm=app.ki_sim_light[1],
        trip_lcd=app.ki_sim_trip_lcd,
        outside_lcd=app.ki_sim_out_lcd,
        ignition_on=bool(app.ki_sim_ign_on or not app.ki_sim_active),
        headlights_on=bool(app.ki_sim_hl_on.get()),
        gra_active=bool(app.ki_sim_gra_on.get()),
        gra_kmh=int(app.ki_sim_gra_kmh.get()),
        kmh=float(app.ki_sl_kmh.get()),
        look=look,
        fis_text=getattr(app, "ki_sim_fis_text", ""),
        fis_active=bool(getattr(app, "ki_sim_fis_active", False)),
        fis_zone=getattr(app, "ki_sim_fis_zone", "aus"),
        fis_bc_top=getattr(app, "ki_sim_bc_top", ""),
        fis_bc_bot=getattr(app, "ki_sim_bc_bot", ""),
        mfa_gra_kmh=getattr(app, "ki_sim_mfa_gra", None),
        sweep_lamps_on=bool(getattr(app, "ki_sim_sweep_lamps", False)),
    )
    bridge.push(payload)


def open_3d_tacho(app):
    """Startet die lokale 3D-Tacho-Bruecke (HTTP/SSE) und oeffnet den Live-3D-Audi-A2-Tacho im Browser."""
    if app.ki_data is None:
        return
    if app.ki_3d_bridge is None:
        app.ki_3d_bridge = tacho_3d.Tacho3DBridge(on_action=lambda act: _handle_3d_action(app, act))
    if not app.ki_3d_bridge.running:
        app.ki_3d_bridge.start()
        app.log(f"  OK     3D-Tacho-Bruecke gestartet: {app.ki_3d_bridge.url}  (Vollansicht: {app.ki_3d_bridge.full_url})", "ok")
    _push_3d_state(app, force_profile=True)
    webbrowser.open(app.ki_3d_bridge.url)


def _tick_live(app):
    if not app.ki_sim_active or app.ki_data is None:
        app.ki_sim_after = None
        return
    res = _step_live_once(app, smooth=True)
    if res is None:
        app.ki_sim_active = False
        app.ki_sim_after = None
        return

    ign_txt = "Kl.15 EIN" if app.ki_sim_ign_on else "Kl.15 AUS"
    lp, ls = app.ki_sim_light
    l_pct = int(round(max(lp, ls) * 100.0 / 254.0))
    st_txt = " [Staging]" if res["timer_12e1"] > 0 else ""
    lm_txt = " [LAMPEN]" if res.get("sweep_lamps_on") else ""
    fis_live = f" | FIS({res['fis_zone']}): '{res['fis_text'].strip()}'" if res.get("fis_active") and res.get("fis_text") else ""
    mfa_txt = f" | GRA-MFA: {res['mfa_gra_kmh']} km/h" if res.get("mfa_gra_kmh") is not None else ""
    app.ki_sim_lbl.config(
        text=(f"65C02 Live ({ign_txt}{st_txt}{lm_txt}) | Zeiger: RPM {int(res['steps'][0])}, Temp {int(res['steps'][2])}, "
              f"Tank {int(res['steps'][1])}, Tacho {int(res['steps'][3])} | "
              f"LCD: '{res['trip_lcd']}' | AT: {res['outside_lcd']}{mfa_txt}{fis_live} | Licht: {l_pct} %"),
        style="Card.Hint.TLabel",
    )
    draw_gauges(app)
    _push_3d_state(app)

    # Bei Zuendung AUS automatisch pausieren, sobald Nadeln & Goodbye-Fade-Out komplett bei 0 sind
    if not app.ki_sim_ign_on and all(s <= 0.5 for s in res["steps"]) and lp == 0 and ls == 0:
        app.ki_sim_off_settle += 1
        if app.ki_sim_off_settle >= 8:
            app.ki_sim_active = False
            app.ki_sim_after = None
            app.ki_sim_lbl.config(
                text="Zuendung AUS (Ruhezustand - Nadeln & Goodbye-Fade-Out beendet).",
                style="Card.Hint.TLabel",
            )
            return
    else:
        app.ki_sim_off_settle = 0
    _schedule_live_tick(app)


def start_staging_sim(app):
    """Schaltet im 65C02-Live-Emulator die Zuendung EIN (startet Staging, Fade-In & Live-Anzeigen)."""
    if app.ki_data is None:
        return
    sim = _ensure_live_sim(app)
    sim.set_ignition(False)
    _step_live_once(app, smooth=False)
    sim.set_ignition(True)
    app.ki_sim_ign_on = True
    app.ki_sim_off_settle = 0
    app.ki_sim_active = True
    _tick_live(app)


def ignition_off_sim(app):
    """Schaltet im 65C02-Live-Emulator die Zuendung AUS (zeigt Goodbye-Fade-Out & Nadel-Ruecklauf!)."""
    if app.ki_data is None:
        return
    sim = _ensure_live_sim(app)
    sim.set_ignition(False)
    app.ki_sim_ign_on = False
    app.ki_sim_off_settle = 0
    app.ki_sim_active = True
    _tick_live(app)


def press_trip_button(app, long_press: bool = False):
    """Drueckt den Tages-km-Knopf ($0287 Bit 2) im 65C02-Live-Emulator (kurz = Seite, lang = Peak/Reset)."""
    if app.ki_data is None:
        return
    sim = _ensure_live_sim(app)
    if not app.ki_sim_ign_on:
        sim.set_ignition(True)
        sim.mem[0x12E1] = 0
        app.ki_sim_ign_on = True
    app.ki_sim_btn_ticks = 68 if long_press else 3
    if not app.ki_sim_active:
        app.ki_sim_active = True
        _tick_live(app)


def press_bc_stalk(app, direction: int = 1):
    """Betaetigt den Wischerhebel ($023B) im Dual-65C02-FIS-Emulator (blaettert Serien-BC 0..4 & eigene Seiten 5..7)."""
    if app.ki_data is None:
        return
    sim = _ensure_live_sim(app)
    if not app.ki_sim_ign_on:
        sim.set_ignition(True)
        sim.mem[0x12E1] = 0
        app.ki_sim_ign_on = True
    app.ki_sim_stalk_dir = 1 if direction >= 0 else -1
    if not app.ki_sim_active:
        app.ki_sim_active = True
        _tick_live(app)


def _on_sensor_change(app):
    if app.ki_data is None:
        return
    if app.ki_sim_active:
        return
    # Wenn Live-Loop pausiert ist, sofort 1 Schritt aktualisieren (oder im statischen Regler-Modus anzeigen)
    sim = _ensure_live_sim(app)
    if app.ki_sim_ign_on and sim is not None:
        _step_live_once(app, smooth=False)
        draw_gauges(app)
        _push_3d_state(app)
    else:
        refresh_sim(app)


def stop_staging_sim(app, redraw: bool = True):
    if getattr(app, "ki_sim_after", None) is not None:
        try:
            app.after_cancel(app.ki_sim_after)
        except Exception:
            pass
        app.ki_sim_after = None
    app.ki_sim_active = False
    app.ki_sim_ign_on = False
    app.ki_sim_btn_ticks = 0
    app.ki_sim_light = [0, 0]
    if redraw:
        refresh_sim(app)


def _dial_max_steps(info: dict) -> tuple:
    """Gedruckte Skalenenden in VDO-RAM-Reihenfolge: (rpm, tank, temp, tacho)."""
    rpm_max = float(info["drehzahl"]["needle_pts_4"][-1] or 4000)
    tank_max = float(info["tank"]["steps_190"][-1] or 1478)
    temp_max = float(info["temp"]["disp_steps"][-1] or 1460)
    tacho_max = float(info["tacho"]["steps_8"][6] or 4000)
    return (rpm_max, tank_max, temp_max, tacho_max)


def refresh_sim(app):
    """Aktualisiert Instrumente, LCDs und Kurven nach Laden oder Bearbeiten des EEPROMs."""
    if not hasattr(app, "ki_gauge_cv"):
        return
    has = app.ki_data is not None
    for b in (app.b_ki_sim_play, app.b_ki_sim_off, app.b_ki_sim_btn_s, app.b_ki_sim_btn_l,
              app.b_ki_sim_stalk_u, app.b_ki_sim_stalk_d, app.b_ki_sim_stop, app.b_ki_3d):
        b.state(["!disabled"] if has else ["disabled"])
    if not has:
        app.ki_live_sim = None
        app.ki_live_hash = None
        app.ki_gauge_cv.delete("all")
        app.ki_curve_cv.delete("all")
        app.ki_sim_lbl.config(text="Kein Tacho-Dump geladen.", style="Hint.TLabel")
        return
    _ensure_live_sim(app)
    if not app.ki_sim_active:
        st = vdo_a2.gauge_steps_for_values(
            app.ki_data,
            rpm=app.ki_sl_rpm.get(),
            temp_c=app.ki_sl_temp.get(),
            fuel_l=app.ki_sl_tank.get(),
            kmh=app.ki_sl_kmh.get(),
        )
        app.ki_sim_steps = [st["rpm"], st["tank"], st["temp"], st["tacho"]]
        hl = 0xA0 if app.ki_sim_hl_on.get() else 0
        app.ki_sim_light = [hl, hl]
        app.ki_sim_out_lcd = f"{app.ki_sl_out.get():+.1f} degC"
        app.ki_sim_lbl.config(
            text=(f"Regler-Vorschau (klicke 'Zuendung EIN' fuer Live-65C02-Emulator) | "
                  f"{int(app.ki_sl_rpm.get())} /min, {app.ki_sl_temp.get():.0f} degC, "
                  f"{app.ki_sl_tank.get():.1f} L, {app.ki_sl_kmh.get():.0f} km/h"),
            style="Card.Hint.TLabel",
        )
    draw_gauges(app)
    _push_3d_state(app)
    draw_curves(app)


# --------------------------------------------------------------------------- Rundinstrumente + 2 LCDs + FIS (Canvas)

def _polar(cx, cy, r, deg):
    rad = math.radians(deg)
    return cx + r * math.cos(rad), cy - r * math.sin(rad)


def _lerp_hex(c0: tuple, c1: tuple, t: float) -> str:
    t = max(0.0, min(1.0, t))
    r = int(round(c0[0] + (c1[0] - c0[0]) * t))
    g = int(round(c0[1] + (c1[1] - c0[1]) * t))
    b = int(round(c0[2] + (c1[2] - c0[2]) * t))
    return f"#{r:02x}{g:02x}{b:02x}"


def _draw_small_lcd(cv, cx, cy, w_box, h_box, line1: str, line2: str, lit_factor: float):
    """Zeichnet ein authentisches rotes Audi-A2-7-Segment-LCD (Uhr/Datum links bzw. km/Tages-km rechts)."""
    x0, y0, x1, y1 = cx - w_box / 2, cy - h_box / 2, cx + w_box / 2, cy + h_box / 2
    bg = _lerp_hex((24, 10, 12), (72, 14, 18), lit_factor)
    fg1 = _lerp_hex((165, 55, 55), (255, 82, 82), lit_factor)
    fg2 = _lerp_hex((195, 65, 65), (255, 110, 96), lit_factor)
    brd = _lerp_hex((64, 34, 38), (150, 48, 52), lit_factor)
    cv.create_rectangle(x0, y0, x1, y1, fill=bg, outline=brd, width=1)
    cv.create_text(cx, cy - h_box * 0.22, text=line1, fill=fg1, font=("TkFixedFont", 7, "bold"))
    cv.create_text(cx, cy + h_box * 0.23, text=line2, fill=fg2, font=("TkFixedFont", 9, "bold"))


def _draw_fis_panel(cv, cx, cy, w_box, h_box, outside_txt: str, ign_on: bool, gra_on: bool, gra_kmh: int,
                    hl_on: bool, lit_factor: float, fis_text: str = "", fis_active: bool = False,
                    fis_zone: str = "aus", bc_page: int = 0, bc_top: str = "", bc_bot: str = "",
                    bc_top_big: bool = False, bc_bot_big: bool = False,
                    mfa_gra_kmh=None, sweep_lamps_on: bool = False):
    """Zeichnet das zentrale Audi-A2-FIS-Display (oben Radio, Mitte Aussentemp/2-Zeilen-BC, unten Ganganzeige)."""
    x0, y0, x1, y1 = cx - w_box / 2, cy - h_box / 2, cx + w_box / 2, cy + h_box / 2
    bg = "#1b0b0d" if ign_on else "#0e0a0b"
    brd = "#ffca28" if sweep_lamps_on else ("#7d2830" if ign_on else "#382428")
    cv.create_rectangle(x0, y0, x1, y1, fill=bg, outline=brd, width=2)
    y_top = y0 + h_box * 0.28
    y_bot = y0 + h_box * 0.74
    cv.create_line(x0 + 4, y_top, x1 - 4, y_top, fill="#582026", width=1)
    cv.create_line(x0 + 4, y_bot, x1 - 4, y_bot, fill="#582026", width=1)

    if not ign_on:
        cv.create_text(cx, cy, text="FIS AUS (Kl.15)", fill="#5c3538", font=("TkFixedFont", 8))
        return

    # 1. Obere Zeile (Radiofeld / fis_oben-Overlay / BC-Seite)
    if fis_active and fis_zone == "fis_oben" and fis_text:
        top_txt = fis_text.strip()
        top_col = "#ffeb3b" if top_txt.startswith(("SET", "ON")) else "#ff6b57"
    elif fis_active and fis_zone == "fis_bc":
        top_txt = f"FIS BC-SEITE {bc_page - 4}"
        top_col = "#ffca28"
    else:
        st_parts = []
        if sweep_lamps_on:
            st_parts.append("LAMPEN")
        if mfa_gra_kmh is not None:
            st_parts.append(f"GRA {mfa_gra_kmh}")
        elif gra_on:
            st_parts.append(f"GRA {gra_kmh}")
        if hl_on:
            st_parts.append("KL.58d")
        top_txt = "  ".join(st_parts) if st_parts else "AUDI A2 FIS  OK"
        top_col = "#ffca28" if (gra_on or sweep_lamps_on or mfa_gra_kmh is not None) else _lerp_hex((220, 68, 60), (255, 110, 88), lit_factor)
    cv.create_text(cx, y0 + h_box * 0.14, text=top_txt, fill=top_col, font=("TkFixedFont", 8, "bold"))

    # 2. Mittleres Feld (2-Zeilen-BC inkl. 11px-Grossschrift ~G1 & Live-Balken ~G3 ODER fis_klein ODER GRA-MFA)
    if fis_active and fis_zone == "fis_bc":
        for row_txt, row_big, ry in ((bc_top or "", bc_top_big, y0 + h_box * 0.42),
                                     (bc_bot or "", bc_bot_big, y0 + h_box * 0.61)):
            rt = row_txt.strip()
            if rt and ("█" in rt or "▁" in rt):
                n_seg = len(rt)
                bar_w = min(w_box - 18, n_seg * 12)
                seg_w = bar_w / max(1, n_seg)
                bx0 = cx - bar_w / 2
                for si, ch in enumerate(rt):
                    sx0 = bx0 + si * seg_w + 1
                    sx1 = bx0 + (si + 1) * seg_w - 1
                    if ch == "█":
                        cv.create_rectangle(sx0, ry - 4, sx1, ry + 4, fill="#ff3d3d", outline="")
                    else:
                        cv.create_rectangle(sx0, ry + 2, sx1, ry + 4, fill="#8a2828", outline="")
            else:
                fnt = ("TkFixedFont", 11, "bold") if row_big else ("TkFixedFont", 8, "bold")
                cv.create_text(cx, ry, text=rt or " ", fill="#ff5252", font=fnt)
    elif fis_active and fis_zone == "fis_klein" and fis_text:
        disp = fis_text.strip()
        out_col = "#ffeb3b" if disp.startswith(("SET", "ON")) else "#ff6b57"
        cv.create_text(cx, y0 + h_box * 0.51, text=disp, fill=out_col, font=("TkFixedFont", 10, "bold"))
    elif mfa_gra_kmh is not None:
        cv.create_text(cx, y0 + h_box * 0.51, text=f"{int(mfa_gra_kmh)} km/h", fill="#ffeb3b", font=("TkFixedFont", 10, "bold"))
    else:
        disp = outside_txt.replace("degC", "°C")
        is_gra_ov = False
        if gra_on:
            try:
                is_gra_ov = abs(float(disp.split()[0]) * 10.0 - gra_kmh) < 3.0
            except Exception:
                is_gra_ov = False
        out_col = "#ffeb3b" if is_gra_ov else "#ff5252"
        cv.create_text(cx, y0 + h_box * 0.51, text=disp, fill=out_col, font=("TkFixedFont", 10, "bold"))

    # 3. Untere Ganganzeige-Zeile (fis_unten / fis_unten_3l nativer Dual-65C02-Text)
    if fis_active and fis_zone in ("fis_unten", "fis_unten_3l") and fis_text:
        bot_txt = fis_text.strip()
        bot_col = "#ffeb3b" if bot_txt.startswith(("SET", "ON")) else "#ff6b57"
    elif fis_zone == "fis_bc":
        bot_txt = f"Hebel +/- (BC {bc_page})" if bc_page < 5 else "Hebel +/- (2-Zeilen)"
        bot_col = "#8c3a40"
    else:
        bot_txt = "GANG / FIS UNTEN" if fis_zone in ("fis_unten", "fis_unten_3l") else ""
        bot_col = "#5c262a"
    if bot_txt:
        cv.create_text(cx, y0 + h_box * 0.87, text=bot_txt, fill=bot_col, font=("TkFixedFont", 7, "bold"))


def _draw_dial(cv, cx, cy, r, start_deg, span_deg, ratio, title, sub, labels, red_from=None, overshoot=False,
               ptr_pwm: int = 0, scale_pwm: int = 0, lcd_lines=None):
    """Zeichnet ein Audi-A2-Rundinstrument mit Skalenstrichen, Beleuchtungs-PWM, optionalem LCD und roter Nadel."""
    sf = max(0.0, min(1.0, scale_pwm / 254.0))
    pf = max(0.0, min(1.0, ptr_pwm / 254.0))
    ring_col = _lerp_hex((74, 83, 99), (210, 224, 245), sf)
    face_col = _lerp_hex((14, 16, 20), (22, 27, 36), sf)
    tick_col = _lerp_hex((185, 194, 208), (255, 255, 255), sf)
    red_col = _lerp_hex((215, 50, 48), (255, 65, 65), sf)

    cv.create_oval(cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4, fill="#1f242d", outline=ring_col, width=2)
    cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=face_col, outline="#2b313d", width=1)
    if sf > 0.08:
        cv.create_oval(cx - r + 2, cy - r + 2, cx + r - 2, cy + r - 2,
                       outline=_lerp_hex((36, 44, 58), (150, 175, 215), sf), width=2)

    for frac, txt in labels:
        ang = start_deg - frac * span_deg
        is_red = (red_from is not None and frac >= red_from)
        col = red_col if is_red else tick_col
        x1, y1 = _polar(cx, cy, r - 3, ang)
        x2, y2 = _polar(cx, cy, r - 12, ang)
        cv.create_line(x1, y1, x2, y2, fill=col, width=2)
        if txt:
            tx, ty = _polar(cx, cy, r - 23, ang)
            cv.create_text(tx, ty, text=txt, fill=col, font=("TkDefaultFont", 8, "bold"))

    if red_from is not None:
        a0 = start_deg - span_deg
        ext = (1.0 - red_from) * span_deg
        cv.create_arc(cx - r + 5, cy - r + 5, cx + r - 5, cy + r - 5,
                      start=a0, extent=ext, style="arc", outline=red_col, width=3)

    if lcd_lines is not None:
        # Titel ueber der Nabe, kleines rotes A2-LCD authentisch im unteren Bereich des Zifferblatts!
        cv.create_text(cx, cy - r * 0.28, text=title, fill=_lerp_hex((165, 176, 192), (240, 246, 255), sf),
                       font=("TkDefaultFont", 7, "bold"))
        _draw_small_lcd(cv, cx, cy + r * 0.48, r * 0.92, 30, lcd_lines[0], lcd_lines[1], max(0.25, sf))
    else:
        cv.create_text(cx, cy + r * 0.36, text=title, fill=_lerp_hex((176, 186, 201), (240, 246, 255), sf),
                       font=("TkDefaultFont", 8, "bold"))
        cv.create_text(cx, cy + r * 0.58, text=sub, fill="#ff9800" if overshoot else "#7e8a9c", font=("TkDefaultFont", 7))

    # Rote A2-Nadel (+ roter Beleuchtungs-Glow bei aktivem $1F50-PWM)
    clamped = max(-0.04, min(1.12, ratio))
    ang = start_deg - clamped * span_deg
    nx, ny = _polar(cx, cy, r - 10, ang)
    bx, by = _polar(cx, cy, -12, ang)
    if pf > 0.05:
        cv.create_line(bx, by, nx, ny, fill=_lerp_hex((95, 18, 22), (255, 36, 56), pf), width=7, capstyle="round")
    needle_col = "#ff5252" if overshoot else _lerp_hex((195, 42, 42), (255, 72, 72), pf)
    cv.create_line(bx, by, nx, ny, fill=needle_col, width=3, capstyle="round")
    cv.create_oval(cx - 6, cy - 6, cx + 6, cy + 6, fill="#2e3440", outline=ring_col, width=1)


def draw_gauges(app):
    cv = app.ki_gauge_cv
    cv.delete("all")
    if app.ki_data is None:
        return
    w = max(cv.winfo_width(), 760)
    h = max(cv.winfo_height(), 240)
    info = vdo_a2.analyze(app.ki_data)
    rpm_max, tank_max, temp_max, tacho_max = _dial_max_steps(info)
    s_rpm, s_tank, s_temp, s_tacho = app.ki_sim_steps
    ptr_pwm, scale_pwm = getattr(app, "ki_sim_light", [0, 0])

    r_big = min(98, h // 2 - 14, w // 8)
    r_sml = int(r_big * 0.56)
    cy_big = h // 2 + 2
    cy_sml = int(h * 0.34)

    # 1. Drehzahlmesser (links) + linkes kleines Uhr-/Datum-LCD
    rpm_end = info["drehzahl"]["rpm_pts"][1]
    if rpm_end < 5500:
        rpm_lbls = [(i / 5.0, str(i)) for i in range(6)]
        red_f = 4.4 / 5.0
    elif rpm_end < 7400:
        rpm_lbls = [(i / 7.0, str(i)) for i in range(8)]
        red_f = 6.2 / 7.0
    else:
        rpm_lbls = [(i / 8.0, str(i)) for i in range(9)]
        red_f = 6.8 / 8.0
    _draw_dial(
        cv, w * 0.17, cy_big, r_big, 225.0, 270.0, s_rpm / rpm_max,
        "1/min x1000", f"{int(s_rpm)} / {int(rpm_max)}", rpm_lbls, red_from=red_f, overshoot=(s_rpm > rpm_max + 5),
        ptr_pwm=ptr_pwm, scale_pwm=scale_pwm,
        lcd_lines=("12:34", "28.12.26"),
    )

    # 2. Kuehlmittel-/Oeltemp (Mitte links oben)
    t_lo = float(info["temp"]["disp_steps"][0])
    t_span = max(1.0, temp_max - t_lo)
    t_ratio = 0.0 if s_temp <= t_lo else (s_temp - t_lo) / t_span
    _draw_dial(
        cv, w * 0.42, cy_sml, r_sml, 150.0, 120.0, t_ratio,
        "Temp", f"{int(s_temp)}",
        [(0.0, "60"), (0.5, "90"), (1.0, "120")],
        red_from=0.83, overshoot=(s_temp > temp_max + 5),
        ptr_pwm=ptr_pwm, scale_pwm=scale_pwm,
    )

    # 3. Tankanzeige (Mitte rechts oben)
    f_lo = float(info["tank"]["steps_190"][0])
    f_span = max(1.0, tank_max - f_lo)
    f_ratio = 0.0 if s_tank <= f_lo else (s_tank - f_lo) / f_span
    _draw_dial(
        cv, w * 0.58, cy_sml, r_sml, 150.0, 120.0, f_ratio,
        "Tank", f"{int(s_tank)}",
        [(0.0, "R"), (0.5, "1/2"), (1.0, "1/1")],
        red_from=None, overshoot=(s_tank > tank_max + 5),
        ptr_pwm=ptr_pwm, scale_pwm=scale_pwm,
    )

    # 4. Mittleres FIS-Display (unter Temp & Tank: oben Radio, Mitte Aussentemp, unten Ganganzeige)
    _draw_fis_panel(
        cv, w * 0.50, int(h * 0.77), min(195, w * 0.23), 72,
        outside_txt=getattr(app, "ki_sim_out_lcd", "+18.5 degC"),
        ign_on=bool(getattr(app, "ki_sim_ign_on", False) or not app.ki_sim_active),
        gra_on=bool(app.ki_sim_gra_on.get()),
        gra_kmh=int(app.ki_sim_gra_kmh.get()),
        hl_on=bool(app.ki_sim_hl_on.get()),
        lit_factor=max(0.25, scale_pwm / 254.0),
        fis_text=getattr(app, "ki_sim_fis_text", ""),
        fis_active=bool(getattr(app, "ki_sim_fis_active", False)),
        fis_zone=getattr(app, "ki_sim_fis_zone", "aus"),
        bc_page=int(getattr(app, "ki_sim_bc_page", 0)),
        bc_top=getattr(app, "ki_sim_bc_top", ""),
        bc_bot=getattr(app, "ki_sim_bc_bot", ""),
        bc_top_big=bool(getattr(app, "ki_sim_bc_top_big", False)),
        bc_bot_big=bool(getattr(app, "ki_sim_bc_bot_big", False)),
        mfa_gra_kmh=getattr(app, "ki_sim_mfa_gra", None),
        sweep_lamps_on=bool(getattr(app, "ki_sim_sweep_lamps", False)),
    )

    # 5. Tacho (rechts) + rechtes kleines km-/Tages-km-LCD ($9C-$9F live!)
    sp_xs = [v / 16.0 for v in info["tacho"]["kmh_x16_8"]]
    sp_ys = list(info["tacho"]["steps_8"])
    if info["tacho_preset"] == "tdi12_200":
        marks, unit, dial_end_kmh = (0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200), "km/h", 200.0
    elif info["tacho_preset"] == "uk_150mph":
        marks, unit, dial_end_kmh = (0, 20, 40, 60, 80, 100, 120, 140, 150), "mph", 150.0 * 1.60934
    else:
        marks, unit, dial_end_kmh = (0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200, 220, 240), "km/h", 240.0
    lead = (sp_xs[6] / dial_end_kmh) if (sp_xs[6] > 50.0 and dial_end_kmh > 0) else 1.0
    spd_lbls = []
    for m in marks:
        kmh_val = (m * 1.60934 if unit == "mph" else float(m)) * lead
        frac = vdo_a2.eval_piecewise(sp_xs, sp_ys, kmh_val) / tacho_max if m > 0 else 0.0
        txt = str(m) if (m % 40 == 0 or m == marks[-1] or m == 80) else ""
        spd_lbls.append((max(0.0, min(1.0, frac)), txt))
    odo_txt = f"{info['km_stand']:06d}" if info["km_stand"] is not None else "184520"
    trip_txt = getattr(app, "ki_sim_trip_lcd", "123.4")
    _draw_dial(
        cv, w * 0.83, cy_big, r_big, 225.0, 270.0, s_tacho / tacho_max,
        unit, f"{int(s_tacho)} / {int(tacho_max)}", spd_lbls, red_from=None, overshoot=(s_tacho > tacho_max + 12),
        ptr_pwm=ptr_pwm, scale_pwm=scale_pwm,
        lcd_lines=(odo_txt, trip_txt),
    )


# --------------------------------------------------------------------------- VDO-Editor-Kurvenplotter (Canvas)

def _plot_box(cv, x0, y0, x1, y1, title, x_lbl, y_lbl, series):
    """Zeichnet ein einzelnes 2D-Kennlinien-Diagramm mit Gitter, Original-Vergleich und Stuetzpunkten."""
    pad_l, pad_r, pad_t, pad_b = 54, 18, 24, 30
    px0, py0, px1, py1 = x0 + pad_l, y0 + pad_t, x1 - pad_r, y1 - pad_b
    if px1 - px0 < 40 or py1 - py0 < 40:
        return
    cv.create_rectangle(px0, py0, px1, py1, fill="#101319", outline="#323a48")
    cv.create_text((px0 + px1) / 2, y0 + 11, text=title, fill="#e2e8f0", font=("TkDefaultFont", 8, "bold"))

    all_x = [v for s in series for v in s["xs"]]
    all_y = [v for s in series for v in s["ys"]]
    if not all_x or not all_y:
        return
    xmin, xmax = min(all_x), max(all_x)
    ymin, ymax = min(0.0, min(all_y)), max(all_y)
    if xmax <= xmin:
        xmax = xmin + 1.0
    if ymax <= ymin:
        ymax = ymin + 1.0
    ymax *= 1.06

    def _tx(v):
        return px0 + (v - xmin) / (xmax - xmin) * (px1 - px0)

    def _ty(v):
        return py1 - (v - ymin) / (ymax - ymin) * (py1 - py0)

    for k in range(5):
        f = k / 4.0
        gx = px0 + f * (px1 - px0)
        gy = py1 - f * (py1 - py0)
        cv.create_line(gx, py0, gx, py1, fill="#222834")
        cv.create_line(px0, gy, px1, gy, fill="#222834")
        xv = xmin + f * (xmax - xmin)
        yv = ymin + f * (ymax - ymin)
        cv.create_text(gx, py1 + 10, text=f"{xv:.0f}", fill="#8b96a8", font=("TkDefaultFont", 7))
        cv.create_text(px0 - 6, gy, text=f"{yv:.0f}", anchor="e", fill="#8b96a8", font=("TkDefaultFont", 7))

    cv.create_text((px0 + px1) / 2, y1 - 7, text=x_lbl, fill="#9aa6b8", font=("TkDefaultFont", 7))
    cv.create_text(x0 + 10, (py0 + py1) / 2, text=y_lbl, fill="#9aa6b8", font=("TkDefaultFont", 7), angle=90)

    leg_x = px0 + 8
    for s in series:
        pts = []
        for xv, yv in zip(s["xs"], s["ys"]):
            pts.extend((_tx(xv), _ty(yv)))
        if len(pts) >= 4:
            kw = {"fill": s["color"], "width": s.get("width", 2)}
            if s.get("dash"):
                kw["dash"] = s["dash"]
            cv.create_line(*pts, **kw)
        if s.get("dots", True):
            for xv, yv in zip(s["xs"], s["ys"]):
                cx, cy = _tx(xv), _ty(yv)
                cv.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill=s["color"], outline="#0e1014")
        if s.get("name"):
            cv.create_text(leg_x, py0 + 10, text=s["name"], anchor="w", fill=s["color"], font=("TkDefaultFont", 7, "bold"))
            leg_x += len(s["name"]) * 6 + 16


def draw_curves(app):
    cv = app.ki_curve_cv
    cv.delete("all")
    if app.ki_data is None:
        return
    w = max(cv.winfo_width(), 720)
    h = max(cv.winfo_height(), 180)
    cur = vdo_a2.analyze(app.ki_data)
    orig = vdo_a2.analyze(app.ki_orig) if app.ki_orig is not None else cur
    key = next((k for k, t in _CURVE_VIEWS if t == app.ki_curve_view.get()), "tacho")

    if key == "tacho":
        cx = [v / 16.0 for v in cur["tacho"]["kmh_x16_8"]]
        cy = list(cur["tacho"]["steps_8"])
        ox = [v / 16.0 for v in orig["tacho"]["kmh_x16_8"]]
        oy = list(orig["tacho"]["steps_8"])
        series = [
            {"xs": [0.0, cx[-1]], "ys": [0.0, cy[-1]], "color": "#546e7a", "dash": (2, 4), "width": 1, "dots": False, "name": "Linear"},
            {"xs": ox, "ys": oy, "color": "#90a4ae", "dash": (5, 3), "width": 2, "dots": False, "name": "Original"},
            {"xs": cx, "ys": cy, "color": "#4fc3f7", "width": 2, "dots": True, "name": "Aktuell (0x0C4->0x0D4)"},
        ]
        _plot_box(cv, 4, 4, w - 4, h - 4, "Tachokennlinie (A2 nichtlinear: Knick bei ~100 km/h)", "km/h", "Schritte", series)

    elif key == "temp":
        mid = w // 2
        cx = [v / 8.0 for v in cur["temp"]["disp_degc_x8"]]
        cy = list(cur["temp"]["disp_steps"])
        ox = [v / 8.0 for v in orig["temp"]["disp_degc_x8"]]
        oy = list(orig["temp"]["disp_steps"])
        _plot_box(
            cv, 4, 4, mid - 2, h - 4,
            "Anzeige-Kurve mit 90-degC-Plateau (0x13F -> 0x14B)", "Temperatur (degC)", "Schritte",
            [
                {"xs": ox, "ys": oy, "color": "#90a4ae", "dash": (5, 3), "width": 2, "dots": False, "name": "Original"},
                {"xs": cx, "ys": cy, "color": "#ff7043", "width": 2, "dots": True, "name": "Aktuell"},
            ],
        )
        sx = list(cur["temp"]["adc_126"])
        sy = [v / 8.0 for v in cur["temp"]["sensor_degc_x8"]]
        osx = list(orig["temp"]["adc_126"])
        osy = [v / 8.0 for v in orig["temp"]["sensor_degc_x8"]]
        _plot_box(
            cv, mid + 2, 4, w - 4, h - 4,
            "NTC-Sensor-Kennlinie (0x126 ADC -> 0x132 degC)", "ADC-Rohwert", "degC",
            [
                {"xs": osx, "ys": osy, "color": "#90a4ae", "dash": (5, 3), "width": 2, "dots": False, "name": "Original"},
                {"xs": sx, "ys": sy, "color": "#ffd54f", "width": 2, "dots": True, "name": "Sensor"},
            ],
        )

    elif key == "rpm":
        def _rpm_xy(d):
            m_rpm, e_rpm = d["drehzahl"]["rpm_pts"]
            z, i, m, e = d["drehzahl"]["needle_pts_4"]
            return [0.0, max(500.0, m_rpm * 0.20), float(m_rpm), float(e_rpm)], [z, i, m, e]
        ox, oy = _rpm_xy(orig)
        cx, cy = _rpm_xy(cur)
        _plot_box(
            cv, 4, 4, w - 4, h - 4,
            "Drehzahlmesser-Kennlinie (0x10E RPM -> 0x112 Schritte)", "Drehzahl (/min)", "Schritte",
            [
                {"xs": ox, "ys": oy, "color": "#90a4ae", "dash": (5, 3), "width": 2, "dots": False, "name": "Original"},
                {"xs": cx, "ys": cy, "color": "#66bb6a", "width": 2, "dots": True, "name": "Aktuell"},
            ],
        )

    elif key == "tank":
        mid = w // 2
        cx1 = list(cur["tank"]["adc_15e"])
        cy1 = [v / 8.0 for v in cur["tank"]["inhalt_16e"]]
        ox1 = list(orig["tank"]["adc_15e"])
        oy1 = [v / 8.0 for v in orig["tank"]["inhalt_16e"]]
        _plot_box(
            cv, 4, 4, mid - 2, h - 4,
            "Tankgeber-Kurve (0x15E ADC -> 0x16E Liter)", "Geber-ADC", "Liter",
            [
                {"xs": ox1, "ys": oy1, "color": "#90a4ae", "dash": (5, 3), "width": 2, "dots": False, "name": "Original"},
                {"xs": cx1, "ys": cy1, "color": "#ab47bc", "width": 2, "dots": True, "name": "Aktuell"},
            ],
        )
        cx2 = [v / 8.0 for v in cur["tank"]["anzeige_180"]]
        cy2 = list(cur["tank"]["steps_190"])
        ox2 = [v / 8.0 for v in orig["tank"]["anzeige_180"]]
        oy2 = list(orig["tank"]["steps_190"])
        _plot_box(
            cv, mid + 2, 4, w - 4, h - 4,
            "Tankzeiger-Kurve (0x180 Liter -> 0x190 Schritte)", "Anzeige (Liter)", "Schritte",
            [
                {"xs": ox2, "ys": oy2, "color": "#90a4ae", "dash": (5, 3), "width": 2, "dots": False, "name": "Original"},
                {"xs": cx2, "ys": cy2, "color": "#26c6da", "width": 2, "dots": True, "name": "Aktuell"},
            ],
        )
