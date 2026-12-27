"""Interaktive Audi-A2-Tacho-Simulation & VDO-Editor-Kurvenansicht (reines Tkinter-Canvas).

Zeigt:
  1. Live-Kombiinstrument (4 Rundinstrumente: Drehzahl, Kuehlmitteltemp, Tank, Tacho)
     - 65C02-Staging-Animation in Echtzeit (inkl. ROM +21-Offset bei 0x7743 -> zeigt Ueberschlag sofort!)
     - 4 Test-Schieberegler (RPM, degC, Liter, km/h) direkt ueber die EEPROM-Kennlinien ausgewertet
  2. VDO-Editor-Kurvenplotter (Original gestrichelt vs. Aktuell durchgezogen):
     - Tacho: km/h -> Schritte (mit Linear-Referenz fuer den A2-Knick bei 100 km/h)
     - Kuehlmitteltemp: 2 Kurven nebeneinander (Anzeige-Plateau 0x13F->0x14B & Sensor-NTC 0x126->0x132)
     - Drehzahl: RPM -> Schritte (0x10E/0x112)
     - Tank: 2 Kurven nebeneinander (Geber-ADC -> Liter 0x15E->0x16E & Liter -> Schritte 0x180->0x190)
"""
import math
import tkinter as tk
from tkinter import ttk

from a2ecu.cluster import vdo_a2


_CURVE_VIEWS = [
    ("tacho", "Tacho (km/h -> Schritte & Linear-Referenz)"),
    ("temp", "Kuehlmitteltemp (Anzeige-Plateau 0x13F + Sensor 0x126)"),
    ("rpm", "Drehzahlmesser (RPM -> Schritte 0x10E/0x112)"),
    ("tank", "Tankanzeige (Geber ADC -> Liter 0x15E + Liter -> Schritte 0x180)"),
]


def build_sim_panel(app, parent):
    """Erstellt die Simulations- und Kurvenansicht im Unterreiter 2 von Tab 'VDO Tacho'."""
    app.ki_sim_after = None
    app.ki_sim_frames = []
    app.ki_sim_idx = 0
    app.ki_sim_steps = [0.0, 0.0, 0.0, 0.0]  # VDO-RAM-Reihenfolge: [rpm, tank, temp, tacho] ($12D6..$12DD)
    app.ki_sim_peak = [0.0, 0.0, 0.0, 0.0]
    app.ki_sim_active = False

    app.ki_sl_rpm = tk.DoubleVar(value=0.0)
    app.ki_sl_temp = tk.DoubleVar(value=90.0)
    app.ki_sl_tank = tk.DoubleVar(value=21.0)
    app.ki_sl_kmh = tk.DoubleVar(value=0.0)
    app.ki_curve_view = tk.StringVar(value=_CURVE_VIEWS[0][1])

    # --- OBEN: Kombiinstrument-Canvas + Staging-Steuerung + Test-Regler ---
    top = ttk.LabelFrame(parent, text="Live-Simulation Kombiinstrument (Audi A2 8Z0 920)", padding=6)
    top.pack(fill="x")

    app.ki_gauge_cv = tk.Canvas(top, height=225, bg="#14171c", highlightthickness=1, highlightbackground="#2c3340")
    app.ki_gauge_cv.pack(fill="x")
    app.ki_gauge_cv.bind("<Configure>", lambda _e: refresh_sim(app))

    ctrl = ttk.Frame(top)
    ctrl.pack(fill="x", pady=(6, 2))
    app.b_ki_sim_play = ttk.Button(ctrl, text="Staging simulieren (Zuendung EIN)", width=31,
                                   command=lambda: start_staging_sim(app))
    app.b_ki_sim_play.pack(side="left")
    app.b_ki_sim_stop = ttk.Button(ctrl, text="Stopp / Regler", width=15,
                                   command=lambda: stop_staging_sim(app))
    app.b_ki_sim_stop.pack(side="left", padx=(6, 12))
    app.ki_sim_lbl = ttk.Label(ctrl, text="Kein Tacho-Dump geladen.", style="Hint.TLabel")
    app.ki_sim_lbl.pack(side="left", fill="x", expand=True)

    sl = ttk.Frame(top)
    sl.pack(fill="x", pady=(2, 0))
    for col, (lbl, var, lo, hi) in enumerate((
        ("Drehzahl (/min):", app.ki_sl_rpm, 0, 8000),
        ("Temp (degC):", app.ki_sl_temp, 30, 130),
        ("Tank (L):", app.ki_sl_tank, 0, 42),
        ("Tempo (km/h):", app.ki_sl_kmh, 0, 240),
    )):
        f = ttk.Frame(sl)
        f.grid(row=0, column=col, sticky="ew", padx=4)
        ttk.Label(f, text=lbl).pack(anchor="w")
        ttk.Scale(f, from_=lo, to=hi, variable=var, orient="horizontal",
                  command=lambda _v, a=app: _on_slider(a)).pack(fill="x")
        sl.columnconfigure(col, weight=1)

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

    app.ki_curve_cv = tk.Canvas(bot, height=230, bg="#171b22", highlightthickness=1, highlightbackground="#2c3340")
    app.ki_curve_cv.pack(fill="both", expand=True)
    app.ki_curve_cv.bind("<Configure>", lambda _e: draw_curves(app))


def _on_slider(app):
    if app.ki_sim_active:
        stop_staging_sim(app, redraw=False)
    refresh_sim(app)


def stop_staging_sim(app, redraw: bool = True):
    if getattr(app, "ki_sim_after", None) is not None:
        try:
            app.after_cancel(app.ki_sim_after)
        except Exception:
            pass
        app.ki_sim_after = None
    app.ki_sim_active = False
    if redraw:
        refresh_sim(app)


def start_staging_sim(app):
    if app.ki_data is None:
        return
    stop_staging_sim(app, redraw=False)
    frames = vdo_a2.simulate_staging_frames(app.ki_data)
    if not frames:
        app.ki_sim_lbl.config(
            text="Kein aktiver SW7300-Staging-Patch in 0x32A-0x38D - bitte zuerst im Reiter 'Umbau & Staging' generieren.",
            style="Warn.TLabel",
        )
        return
    app.ki_sim_frames = frames
    app.ki_sim_idx = 0
    app.ki_sim_peak = [0.0, 0.0, 0.0, 0.0]
    app.ki_sim_active = True
    _tick_staging(app)


def _tick_staging(app):
    if not app.ki_sim_active or app.ki_data is None:
        return
    if app.ki_sim_idx >= len(app.ki_sim_frames):
        app.ki_sim_active = False
        app.ki_sim_after = None
        info = vdo_a2.analyze(app.ki_data)
        dmax = _dial_max_steps(info)
        pr, pf, pt, ps = app.ki_sim_peak
        over = []
        for nm, pk, mx in (("RPM", pr, dmax[0]), ("Tank", pf, dmax[1]), ("Temp", pt, dmax[2]), ("Tacho", ps, dmax[3])):
            if pk > mx + 12:
                over.append(f"{nm} +{int(pk - mx)}")
        if over:
            app.ki_sim_lbl.config(
                text=f"Staging fertig | Spitzen: RPM {int(pr)}/{int(dmax[0])}, Tacho {int(ps)}/{int(dmax[3])} | Ueberschlag: {', '.join(over)}",
                style="Warn.TLabel",
            )
        else:
            app.ki_sim_lbl.config(
                text=f"Staging fertig (sauber ohne Ueberschlag) | Spitzen: RPM {int(pr)}/{int(dmax[0])}, Tank {int(pf)}/{int(dmax[1])}, Temp {int(pt)}/{int(dmax[2])}, Tacho {int(ps)}/{int(dmax[3])}",
                style="Hint.TLabel",
            )
        draw_gauges(app)
        return

    fr = app.ki_sim_frames[app.ki_sim_idx]
    app.ki_sim_steps = list(fr)
    for i in range(4):
        app.ki_sim_peak[i] = max(app.ki_sim_peak[i], fr[i])
    app.ki_sim_idx += 1
    app.ki_sim_lbl.config(
        text=f"Staging laeuft (Tick {app.ki_sim_idx}/{len(app.ki_sim_frames)}) | RPM {int(fr[0])}, Tank {int(fr[1])}, Temp {int(fr[2])}, Tacho {int(fr[3])} Schritte",
        style="Hint.TLabel",
    )
    draw_gauges(app)
    app.ki_sim_after = app.after(28, lambda: _tick_staging(app))


def _dial_max_steps(info: dict) -> tuple:
    """Gedruckte Skalenenden in VDO-RAM-Reihenfolge: (rpm, tank, temp, tacho).

    Tacho nutzt steps_8[6] (0x0E0, z.B. 3994 = gedruckte 240/200/150-Marke; 0x0E2 ~4119 ist ~10 km/h dahinter).
    """
    rpm_max = float(info["drehzahl"]["needle_pts_4"][-1] or 4000)
    tank_max = float(info["tank"]["steps_190"][-1] or 1478)
    temp_max = float(info["temp"]["disp_steps"][-1] or 1460)
    tacho_max = float(info["tacho"]["steps_8"][6] or 4000)
    return (rpm_max, tank_max, temp_max, tacho_max)


def refresh_sim(app):
    """Aktualisiert Instrumente und Kurven nach Laden oder Bearbeiten des EEPROMs."""
    if not hasattr(app, "ki_gauge_cv"):
        return
    has = app.ki_data is not None
    for b in (app.b_ki_sim_play, app.b_ki_sim_stop):
        b.state(["!disabled"] if has else ["disabled"])
    if not has:
        app.ki_gauge_cv.delete("all")
        app.ki_curve_cv.delete("all")
        app.ki_sim_lbl.config(text="Kein Tacho-Dump geladen.", style="Hint.TLabel")
        return
    if not app.ki_sim_active:
        st = vdo_a2.gauge_steps_for_values(
            app.ki_data,
            rpm=app.ki_sl_rpm.get(),
            temp_c=app.ki_sl_temp.get(),
            fuel_l=app.ki_sl_tank.get(),
            kmh=app.ki_sl_kmh.get(),
        )
        app.ki_sim_steps = [st["rpm"], st["tank"], st["temp"], st["tacho"]]
        app.ki_sim_lbl.config(
            text=(f"Regler: {int(app.ki_sl_rpm.get())} /min ({int(st['rpm'])} Schr.)  |  "
                  f"{app.ki_sl_temp.get():.0f} degC ({int(st['temp'])} Schr.)  |  "
                  f"{app.ki_sl_tank.get():.1f} L ({int(st['tank'])} Schr.)  |  "
                  f"{app.ki_sl_kmh.get():.0f} km/h ({int(st['tacho'])} Schr.)"),
            style="Hint.TLabel",
        )
    draw_gauges(app)
    draw_curves(app)


# --------------------------------------------------------------------------- Rundinstrumente (Canvas)

def _polar(cx, cy, r, deg):
    rad = math.radians(deg)
    return cx + r * math.cos(rad), cy - r * math.sin(rad)


def _draw_dial(cv, cx, cy, r, start_deg, span_deg, ratio, title, sub, labels, red_from=None, overshoot=False):
    """Zeichnet ein Audi-A2-Rundinstrument mit Skalenstrichen, Beschriftung und roter Nadel."""
    # Gehaeuse + Zifferblatt
    cv.create_oval(cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4, fill="#1f242d", outline="#4a5363", width=2)
    cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#0e1014", outline="#2b313d", width=1)

    # Skalenstriche + Zahlen (labels = Liste aus (frac 0..1, text))
    for frac, txt in labels:
        ang = start_deg - frac * span_deg
        is_red = (red_from is not None and frac >= red_from)
        col = "#e53935" if is_red else "#dfe6f0"
        x1, y1 = _polar(cx, cy, r - 3, ang)
        x2, y2 = _polar(cx, cy, r - 12, ang)
        cv.create_line(x1, y1, x2, y2, fill=col, width=2)
        if txt:
            tx, ty = _polar(cx, cy, r - 23, ang)
            cv.create_text(tx, ty, text=txt, fill=col, font=("TkDefaultFont", 8, "bold"))

    # Rote Bereichs-Markierung am Rand (z.B. Drehzahlmesser)
    if red_from is not None:
        a0 = start_deg - span_deg
        ext = (1.0 - red_from) * span_deg
        cv.create_arc(cx - r + 5, cy - r + 5, cx + r - 5, cy + r - 5,
                      start=a0, extent=ext, style="arc", outline="#d32f2f", width=3)

    cv.create_text(cx, cy + r * 0.42, text=title, fill="#b0bac9", font=("TkDefaultFont", 8, "bold"))
    cv.create_text(cx, cy + r * 0.60, text=sub, fill="#ff9800" if overshoot else "#7e8a9c", font=("TkDefaultFont", 7))

    # Rote A2-Nadel (darf ueber 1.0 hinausgehen -> zeigt Ueberschlag sichtbar an!)
    clamped = max(-0.04, min(1.12, ratio))
    ang = start_deg - clamped * span_deg
    nx, ny = _polar(cx, cy, r - 10, ang)
    bx, by = _polar(cx, cy, -12, ang)
    cv.create_line(bx, by, nx, ny, fill="#ff5252" if overshoot else "#ff2b2b", width=3, capstyle="round")
    cv.create_oval(cx - 6, cy - 6, cx + 6, cy + 6, fill="#2e3440", outline="#7c8798", width=1)


def draw_gauges(app):
    cv = app.ki_gauge_cv
    cv.delete("all")
    if app.ki_data is None:
        return
    w = max(cv.winfo_width(), 720)
    h = max(cv.winfo_height(), 210)
    info = vdo_a2.analyze(app.ki_data)
    rpm_max, tank_max, temp_max, tacho_max = _dial_max_steps(info)
    s_rpm, s_tank, s_temp, s_tacho = app.ki_sim_steps

    r_big = min(88, h // 2 - 14, w // 9)
    r_sml = int(r_big * 0.62)
    cy_big = h // 2 + 4
    cy_sml = int(h * 0.46)

    # 1. Drehzahlmesser (links)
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
    )

    # 2. Kuehlmitteltemp (Mitte links)
    t_lo = float(info["temp"]["disp_steps"][0])
    t_span = max(1.0, temp_max - t_lo)
    t_ratio = 0.0 if s_temp <= t_lo else (s_temp - t_lo) / t_span
    _draw_dial(
        cv, w * 0.41, cy_sml, r_sml, 150.0, 120.0, t_ratio,
        "Temp degC", f"{int(s_temp)} / {int(temp_max)}",
        [(0.0, "60"), (0.25, ""), (0.5, "90"), (0.75, ""), (1.0, "120")],
        red_from=0.83, overshoot=(s_temp > temp_max + 5),
    )

    # 3. Tankanzeige (Mitte rechts)
    f_lo = float(info["tank"]["steps_190"][0])
    f_span = max(1.0, tank_max - f_lo)
    f_ratio = 0.0 if s_tank <= f_lo else (s_tank - f_lo) / f_span
    _draw_dial(
        cv, w * 0.59, cy_sml, r_sml, 150.0, 120.0, f_ratio,
        "Tank", f"{int(s_tank)} / {int(tank_max)}",
        [(0.0, "R"), (0.25, ""), (0.5, "1/2"), (0.75, ""), (1.0, "1/1")],
        red_from=None, overshoot=(s_tank > tank_max + 5),
    )

    # 4. Tacho (rechts, reale nichtlineare A2-Skala mit 80-km/h-Knick, normiert auf gedrucktes Skalenende 0x0E0!)
    sp_xs = [v / 16.0 for v in info["tacho"]["kmh_x16_8"]]
    sp_ys = list(info["tacho"]["steps_8"])
    if info["tacho_preset"] == "tdi12_200":
        marks, unit, dial_end_kmh = (0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200), "km/h", 200.0
    elif info["tacho_preset"] == "uk_150mph":
        marks, unit, dial_end_kmh = (0, 20, 40, 60, 80, 100, 120, 140, 150), "mph", 150.0 * 1.60934
    else:
        marks, unit, dial_end_kmh = (0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200, 220, 240), "km/h", 240.0
    # EU-Tachovoreilung (~3,8 %): sp_xs[6] (z.B. 231,2 km/h echt) zeigt auf die gedruckte 240-Marke (sp_ys[6] = 3994)!
    lead = (sp_xs[6] / dial_end_kmh) if (sp_xs[6] > 50.0 and dial_end_kmh > 0) else 1.0
    spd_lbls = []
    for m in marks:
        kmh_val = (m * 1.60934 if unit == "mph" else float(m)) * lead
        frac = vdo_a2.eval_piecewise(sp_xs, sp_ys, kmh_val) / tacho_max if m > 0 else 0.0
        txt = str(m) if (m % 40 == 0 or m == marks[-1] or m == 80) else ""
        spd_lbls.append((max(0.0, min(1.0, frac)), txt))
    _draw_dial(
        cv, w * 0.83, cy_big, r_big, 225.0, 270.0, s_tacho / tacho_max,
        unit, f"{int(s_tacho)} / {int(tacho_max)}", spd_lbls, red_from=None, overshoot=(s_tacho > tacho_max + 12),
    )


# --------------------------------------------------------------------------- VDO-Editor-Kurvenplotter (Canvas)

def _plot_box(cv, x0, y0, x1, y1, title, x_lbl, y_lbl, series):
    """Zeichnet ein einzelnes 2D-Kennlinien-Diagramm mit Gitter, Original-Vergleich und Stuetzpunkten.

    series: Liste aus dict(xs, ys, color, dash, name, dots)
    """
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

    # Gitter (4x4)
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

    # Kurven zeichnen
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
    h = max(cv.winfo_height(), 210)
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
        # Links: Anzeige-Plateau (0x13F -> 0x14B)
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
        # Rechts: Sensor-NTC (0x126 -> 0x132)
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
        # Links: Geber ADC -> Inhalt Liter (0x15E -> 0x16E)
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
        # Rechts: Anzeige Liter -> Schritte (0x180 -> 0x190)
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
