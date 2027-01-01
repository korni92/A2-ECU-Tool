"""Schlankes Hauptfenster fuer A2-ECU-Tool v2 (a2ecu/gui/app.py).

Kombiniert 4 aufgeraeumte Reiter (Diagnose, Lesen & Sichern, Staende & Flashen, Werkzeuge)
und blendet profilabhaengige Elemente (Bootmode, 4MV-Direkteinstieg, Modus) automatisch ein/aus.
"""
import os
import queue
import re
import subprocess
import threading
import tkinter as tk
from tkinter import ttk

from a2ecu import __version__, pfade, profiles, sprache, umgebung
from a2ecu.gui import icons, theme
from a2ecu.gui.common import (
    ConfirmWordDialog, EnvDialog, MONO, ask_open, ask_save, cs_text, mb,
    uebersetze, werkstatt_root, zeilen_zerlegen,
)
from a2ecu.gui.dialogs import BinObdDialog, CountdownDialog, EepromBootDialog, NewDeviceDialog, NewStandDialog
from a2ecu.gui.tab_anlernen import build_anlernen_tab, refresh_anlernen_tab
from a2ecu.gui.tab_diagnose import build_diagnose_tab
from a2ecu.gui.tab_flashen import build_flashen_tab
from a2ecu.gui.tab_sichern import build_sichern_tab
from a2ecu.gui.tab_tacho import build_tacho_tab
from a2ecu.gui.tab_werkzeuge import build_werkzeuge_tab
from a2ecu.sprache import T
from a2ecu.werkstatt import Geraet, WerkstattError


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"A2 ECU Tool {__version__}")
        self.ui_prefs = theme.load_ui_prefs()
        self.theme_mode = self.ui_prefs["theme"]
        self.zoom_pct = self.ui_prefs["zoom"]
        self.log_open = self.ui_prefs["log_open"]
        self.icons = icons.IconBank(self)
        self.palette = theme.PALETTES[self.theme_mode]
        self.geometry("1320x880")
        self.minsize(920, 620)
        self.proc = None
        self.on_done = None
        self.q = queue.Queue()
        self.g = None
        self.rw_ok = False
        self.env = []
        self._build()
        self.refresh_env()
        self.refresh_devices()
        self.after(100, self._pump)

    # ------------------------------------------------------------------ Aufbau
    def _build(self):
        self.icons.clear()
        self.palette = theme.apply_theme(self, mode=self.theme_mode, zoom=self.zoom_pct)
        pal = self.palette
        ipx = pal["icon_px"]
        mono_font = (pal["mono_family"], pal["mono_size"])

        try:
            self.iconphoto(True, self.icons.brand_badge(32, accent=pal["accent"], fg=pal["accent_fg"]))
        except tk.TclError:
            pass

        # --- 1) Moderne Kopfzeile (Brand, Steuergeraet, Port, Verbindung, Zoom, Theme, Sprache) ---
        hdr = ttk.Frame(self, style="Header.TFrame", padding=(12, 8))
        hdr.pack(fill="x")

        brand_f = ttk.Frame(hdr, style="Header.TFrame")
        brand_f.pack(side="left", padx=(0, 14))
        b_ic = self.icons.brand_badge(max(24, int(round(28 * pal["scale"]))), accent=pal["accent"], fg=pal["accent_fg"])
        bl = ttk.Label(brand_f, image=b_ic, style="Header.TLabel")
        bl._img = b_ic
        bl.pack(side="left", padx=(0, 8))
        bt = ttk.Frame(brand_f, style="Header.TFrame")
        bt.pack(side="left")
        ttk.Label(bt, text="A2 ECU Tool", style="Brand.TLabel").pack(anchor="w")
        ttk.Label(bt, text=f"v{__version__}  |  Audi A2 8Z", style="BrandSub.TLabel").pack(anchor="w")

        ttk.Separator(hdr, orient="vertical").pack(side="left", fill="y", padx=(0, 12))

        ic_cpu = self.icons.get("cpu", size=ipx, color=pal["fg_sub"])
        l_dev = ttk.Label(hdr, text=" Steuergeraet", image=ic_cpu, compound="left", style="Header.TLabel")
        l_dev._img = ic_cpu
        l_dev.pack(side="left")
        self.dev = tk.StringVar()
        self.dev_cb = ttk.Combobox(hdr, textvariable=self.dev, state="readonly", width=24)
        self.dev_cb.pack(side="left", padx=(6, 4))
        self.dev_cb.bind("<<ComboboxSelected>>", lambda e: self.load_device())
        ic_plus = self.icons.get("plus", size=ipx - 2, color=pal["fg"])
        b_new_dev = ttk.Button(hdr, text=" Neu", image=ic_plus, compound="left", style="Header.TButton",
                               command=self.new_device)
        b_new_dev._img = ic_plus
        b_new_dev.pack(side="left")

        ttk.Separator(hdr, orient="vertical").pack(side="left", fill="y", padx=10)

        ic_plug = self.icons.get("plug", size=ipx, color=pal["fg_sub"])
        l_port = ttk.Label(hdr, text=" Port", image=ic_plug, compound="left", style="Header.TLabel")
        l_port._img = ic_plug
        l_port.pack(side="left")
        self.port = tk.StringVar()
        self.port_cb = ttk.Combobox(hdr, textvariable=self.port, width=16)
        self.port_cb.pack(side="left", padx=(6, 4))
        self.port.trace_add("write", lambda *a: self.update_buttons())
        ic_ref = self.icons.get("refresh-cw", size=ipx - 2, color=pal["fg"])
        b_ref = ttk.Button(hdr, text="", image=ic_ref, style="Header.TButton", command=self.refresh_env)
        b_ref._img = ic_ref
        b_ref.pack(side="left")

        self.addr = tk.BooleanVar()
        self.verbose = tk.BooleanVar()
        ic_sl = self.icons.get("sliders", size=ipx - 2, color=pal["fg"])
        mbtn = ttk.Menubutton(hdr, text=" Verbindung", image=ic_sl, compound="left")
        mbtn._img = ic_sl
        m = tk.Menu(mbtn, tearoff=False, bg=pal["surface"], fg=pal["fg"],
                    activebackground=pal["accent"], activeforeground=pal["accent_fg"])
        m.add_checkbutton(label="KWP-Header mit Adressen (0x10/0xF1)", variable=self.addr)
        m.add_checkbutton(label="jedes Byte protokollieren (-v)", variable=self.verbose)
        m.add_separator()
        self.kbaud = tk.StringVar(value="auto")
        m.add_radiobutton(label="K-Line-Baudrate: automatisch", value="auto", variable=self.kbaud)
        for b in ("10400", "9800", "9600", "4800"):
            m.add_radiobutton(label=f"K-Line-Baudrate: {b}", value=b, variable=self.kbaud)
        mbtn["menu"] = m
        mbtn.pack(side="left", padx=(6, 0))

        # Rechte Seite der Kopfzeile: Umgebung, Sprache, Zoom, Dark/Light-Toggle
        ic_sh = self.icons.get("shield-check", size=ipx - 2, color=pal["fg"])
        self.env_btn = ttk.Button(hdr, text=" Umgebung", image=ic_sh, compound="left",
                                  style="Header.TButton", command=lambda: EnvDialog(self, self.env))
        self.env_btn._img = ic_sh
        self.env_btn.pack(side="right")

        self.lang = tk.StringVar(value=sprache.SPRACHEN[sprache.aktuell()])
        lc = ttk.Combobox(hdr, textvariable=self.lang, values=list(sprache.SPRACHEN.values()),
                          state="readonly", width=8)
        lc.pack(side="right", padx=(0, 6))
        lc.bind("<<ComboboxSelected>>", lambda e: self.sprache_wechseln())

        # Dark / Light Umschalter
        th_ic_name = "sun" if self.theme_mode == "dark" else "moon"
        ic_th = self.icons.get(th_ic_name, size=ipx - 1, color=pal["warn"] if self.theme_mode == "dark" else pal["fg"])
        self.b_theme = ttk.Button(
            hdr, text=(" Hell" if self.theme_mode == "dark" else " Dunkel"),
            image=ic_th, compound="left", style="Header.TButton", command=self.toggle_theme,
        )
        self.b_theme._img = ic_th
        self.b_theme.pack(side="right", padx=(0, 6))

        # Live UI-Zoom (Skalierung 85%..130%)
        self.zoom_var = tk.StringVar(value=f"{self.zoom_pct}%")
        zc = ttk.Combobox(hdr, textvariable=self.zoom_var, state="readonly", width=5,
                          values=[f"{z}%" for z in theme.ZOOM_LEVELS])
        zc.pack(side="right", padx=(0, 6))
        zc.bind("<<ComboboxSelected>>", lambda e: self.change_zoom())
        ic_zm = self.icons.get("zoom-in", size=ipx - 2, color=pal["fg_sub"])
        lz = ttk.Label(hdr, image=ic_zm, style="Header.TLabel")
        lz._img = ic_zm
        lz.pack(side="right", padx=(0, 2))

        self.env_lbl = ttk.Label(hdr, text="", style="Badge.TLabel")
        self.env_lbl.pack(side="right", padx=(0, 8))

        tk.Frame(self, bg=pal["border"], height=1).pack(fill="x")

        # --- 2) Kompakte ECU-Statusleiste ---
        info = ttk.Frame(self, style="StatusBar.TFrame", padding=(14, 5))
        info.pack(fill="x")
        self.dev_info = ttk.Label(info, text="", style="Card.Hint.TLabel", justify="left")
        self.dev_info.pack(anchor="w", fill="x")
        self.exp_banner = ttk.Label(info, text="", style="Card.Warn.TLabel", justify="left")
        line = ttk.Frame(info, style="Surface.TFrame")
        line.pack(fill="x", pady=(2, 0))
        self.rw_info = ttk.Label(line, text="", style="Surface.TLabel")
        self.rw_info.pack(side="left")
        ttk.Label(line, text="   |   ", style="Card.Hint.TLabel").pack(side="left")
        self.ecu_info = ttk.Label(line, text="", style="Surface.TLabel")
        self.ecu_info.pack(side="left")
        self.reason = ttk.Label(info, text="", style="Card.Warn.TLabel", justify="left")
        self.reason.pack(anchor="w", fill="x")

        tk.Frame(self, bg=pal["border_soft"], height=1).pack(fill="x")

        # --- 3) Hauptbereich: Vertikale Icon-Sidebar + Scroll-Inhalte + einklappbares Log-Panel ---
        self.main_pw = ttk.PanedWindow(self, orient="vertical")
        self.main_pw.pack(fill="both", expand=True)

        nav_host = ttk.Frame(self.main_pw)
        self.main_pw.add(nav_host, weight=4)
        self.nb = theme.SidebarNav(nav_host, self.icons, pal)

        build_diagnose_tab(self, self.nb.add_page("Diagnose", "OBD & KWP1281-Service", "activity"))
        build_sichern_tab(self, self.nb.add_page("Lesen & Sichern", "Flash, EEPROM & Bootmode", "download"))
        build_flashen_tab(self, self.nb.add_page("Staende & Flashen", "Werkstattweg & Experten", "zap"))
        build_werkzeuge_tab(self, self.nb.add_page("Werkzeuge", "SGO, Pruefsummen & Hex", "wrench"))
        build_anlernen_tab(self, self.nb.add_page("WFS3 Anlernen", "Kanal 50, PIN & Basis", "key-round"))
        build_tacho_tab(self, self.nb.add_page("VDO Tacho", "93C86, Baukasten & 3D", "gauge"))

        # Alle Karten-Hintergruende sauber auf Surface abstimmen
        for it in self.nb.items:
            theme.sync_card_backgrounds(it["inner"], pal)

        # --- 4) Einklappbare Protokoll- & Fortschrittsleiste unten ---
        tk.Frame(self, bg=pal["border_soft"], height=1).pack(fill="x")
        lt = ttk.Frame(self, style="Header.TFrame", padding=(10, 5))
        lt.pack(side="bottom", fill="x")
        ic_trm = self.icons.get("terminal", size=ipx - 1, color=pal["accent"])
        l_out = ttk.Label(lt, text=" Protokoll", image=ic_trm, compound="left", style="Header.TLabel")
        l_out._img = ic_trm
        l_out.pack(side="left")

        self.pbar = ttk.Progressbar(lt, orient="horizontal", mode="determinate", maximum=100, length=200)
        self.pbar.pack(side="left", padx=(14, 8))
        self.plabel = ttk.Label(lt, text="", style="HeaderMuted.TLabel", anchor="w")
        self.plabel.pack(side="left", fill="x", expand=True)

        self.b_stop = ttk.Button(lt, text="Abbrechen", style="Danger.TButton", command=self.stop, state="disabled")
        self.b_stop.pack(side="right")
        ic_clr = self.icons.get("trash-2", size=ipx - 3, color=pal["fg_sub"])
        b_clr_log = ttk.Button(lt, text=" Leeren", image=ic_clr, compound="left", style="Header.TButton",
                               command=lambda: self.out.delete("1.0", "end"))
        b_clr_log._img = ic_clr
        b_clr_log.pack(side="right", padx=(0, 6))
        self.b_log_toggle = ttk.Button(lt, text="", style="Header.TButton", command=self.toggle_log_panel)
        self.b_log_toggle.pack(side="right", padx=(0, 6))

        self.log_body = ttk.PanedWindow(self.main_pw, orient="horizontal")
        self.plist = tk.Listbox(
            self.log_body, width=36, height=7, font=mono_font, activestyle="none",
            bg=pal["term_bg"], fg=pal["term_fg"], selectbackground=pal["select_bg"],
            selectforeground=pal["select_fg"], highlightthickness=1, highlightbackground=pal["border"], bd=0,
        )
        self.log_body.add(self.plist, weight=1)
        of2 = ttk.Frame(self.log_body)
        self.log_body.add(of2, weight=3)
        self.out = tk.Text(
            of2, height=8, font=mono_font, wrap="none",
            bg=pal["term_bg"], fg=pal["term_fg"], insertbackground=pal["fg"],
            selectbackground=pal["select_bg"], selectforeground=pal["select_fg"],
            highlightthickness=1, highlightbackground=pal["border"], bd=0, padx=6, pady=4,
        )
        ys = ttk.Scrollbar(of2, orient="vertical", command=self.out.yview)
        xs = ttk.Scrollbar(of2, orient="horizontal", command=self.out.xview)
        self.out.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        self.out.pack(fill="both", expand=True)

        self.plan_n = self.plan_cur = 0
        self.plan_gesamt = False
        self.out.tag_configure("err", foreground=pal["danger"])
        self.out.tag_configure("ok", foreground=pal["ok"])
        self.out.tag_configure("warn", foreground=pal["warn"])
        self.out.tag_configure("cmd", foreground=pal["info"])
        self._apply_log_visibility()
        uebersetze(self)

    def _apply_log_visibility(self):
        pal = self.palette
        ipx = pal["icon_px"]
        panes = [str(p) for p in self.main_pw.panes()]
        if self.log_open:
            if str(self.log_body) not in panes:
                self.main_pw.add(self.log_body, weight=1)
            ic = self.icons.get("chevron-down", size=ipx - 3, color=pal["fg_sub"])
            self.b_log_toggle.configure(text=" Einklappen", image=ic, compound="left")
            self.b_log_toggle._img = ic
        else:
            if str(self.log_body) in panes:
                self.main_pw.forget(self.log_body)
            ic = self.icons.get("chevron-up", size=ipx - 3, color=pal["fg_sub"])
            self.b_log_toggle.configure(text=" Log anzeigen", image=ic, compound="left")
            self.b_log_toggle._img = ic

    def toggle_log_panel(self):
        self.log_open = not self.log_open
        self.ui_prefs["log_open"] = self.log_open
        theme.save_ui_prefs(self.ui_prefs)
        self._apply_log_visibility()

    def _rebuild_ui(self):
        if self.proc:
            mb.showwarning("Laeuft noch", "Bitte erst warten, bis die laufende Aktion fertig ist.", parent=self)
            return False
        merk = dict(
            dev=self.dev.get(), port=self.port.get(), addr=self.addr.get(), verbose=self.verbose.get(),
            kbaud=self.kbaud.get(), modus=self.modus.get(), tab=self.nb.index("current"),
            log=self.out.get("1.0", "end-1c"),
            ki_path=getattr(self, "ki_path", ""),
            ki_orig=getattr(self, "ki_orig", None),
            ki_data=getattr(self, "ki_data", None),
            ki_3d_bridge=getattr(self, "ki_3d_bridge", None),
        )
        for w in list(self.winfo_children()):
            w.destroy()
        self._build()
        for k in ("dev", "port", "addr", "verbose", "kbaud", "modus"):
            getattr(self, k).set(merk[k])
        if merk["log"]:
            self.out.insert("end", merk["log"])
            self.out.see("end")
        if merk["ki_orig"] is not None:
            from a2ecu.gui import tab_tacho
            self.ki_path = merk["ki_path"]
            self.ki_orig = merk["ki_orig"]
            self.ki_data = merk["ki_data"]
            self.ki_3d_bridge = merk["ki_3d_bridge"]
            tab_tacho._sync_staging_variant_ui(self)
            tab_tacho._update_ki_state(self)
        self.refresh_env()
        self.refresh_devices()
        self.nb.select(merk["tab"])
        return True

    def toggle_theme(self):
        self.theme_mode = "light" if self.theme_mode == "dark" else "dark"
        self.ui_prefs["theme"] = self.theme_mode
        theme.save_ui_prefs(self.ui_prefs)
        self._rebuild_ui()

    def change_zoom(self):
        try:
            z = int(self.zoom_var.get().replace("%", "").strip())
        except ValueError:
            return
        if z == self.zoom_pct or z not in theme.ZOOM_LEVELS:
            return
        self.zoom_pct = z
        self.ui_prefs["zoom"] = z
        theme.save_ui_prefs(self.ui_prefs)
        self._rebuild_ui()

    def sprache_wechseln(self):
        neu = {v: k for k, v in sprache.SPRACHEN.items()}[self.lang.get()]
        if neu == sprache.aktuell():
            return
        if self.proc:
            mb.showwarning("Laeuft noch", "Es laeuft bereits eine Aktion.", parent=self)
            self.lang.set(sprache.SPRACHEN[sprache.aktuell()])
            return
        sprache.setzen(neu)
        self._rebuild_ui()

    # ------------------------------------------------------------------ Dynamische Sichtbarkeit
    def _apply_capabilities(self):
        """Blendet Optionen passend zum aktiven ECU-Profil ein/aus - haelt die UI aufgeraeumt."""
        if not self.g:
            return
        p = self.g.profile
        c = p.caps
        # Lesen & Sichern: Bootmode-Kasten nur bei ECUs mit Bootmode
        if c.bootmode_flash:
            if not self.f_boot_read.winfo_ismapped():
                self.f_boot_read.pack(side="left", fill="both", expand=True, padx=(10, 0))
        else:
            self.f_boot_read.pack_forget()
        # 4MV Tisch-Bootloader-Checkbox nur bei bench_direct (4MV)
        if c.bench_direct:
            self.c_direkt.grid()
            if not self.c_direkt_fl.winfo_ismapped():
                self.c_direkt_fl.pack(side="left")
        else:
            self.c_direkt.grid_remove()
            self.c_direkt_fl.pack_forget()
        # MED7 Abschluss-Checkbox nur bei abschluss_c5
        if c.abschluss_c5:
            self.c_erzw.grid()
        else:
            self.c_erzw.grid_remove()
        # Modus (sicher/schnell) nur bei ECUs mit fast_chunk
        if p.fast_chunk:
            if not self.f_modus.winfo_ismapped():
                self.f_modus.pack(side="left", padx=(0, 14))
        else:
            self.f_modus.pack_forget()
        # 4MV K-Line EEPROM- & Experte+ Bootloader-Kasten nur bei bench_direct (4MV)
        if c.bench_direct:
            if not self.f_mv4_ee.winfo_ismapped():
                self.f_mv4_ee.pack(fill="x", pady=(8, 0))
            if not self.f_mv4_boot.winfo_ismapped():
                self.f_mv4_boot.pack(fill="x", pady=(8, 0))
        else:
            self.f_mv4_ee.pack_forget()
            self.f_mv4_boot.pack_forget()
        # MED7 K-Line EEPROM-Kasten nur bei MED7.5.11
        if p.key == "med7" and c.eeprom_kline_write:
            if not self.f_med7_ee.winfo_ismapped():
                self.f_med7_ee.pack(fill="x", pady=(8, 0))
        else:
            self.f_med7_ee.pack_forget()
        # ME7.1.1 ST10 K-Line EEPROM-Kasten nur bei ME7
        if p.key == "me7" and c.eeprom_kline_write:
            if not self.f_me7_ee.winfo_ismapped():
                self.f_me7_ee.pack(fill="x", pady=(8, 0))
        else:
            self.f_me7_ee.pack_forget()
        # Experte & Bootmode Kasten nur bei Bootmode / Chip-Erase (MED7/ME7)
        if c.bootmode_flash or c.chip_erase:
            if not self.f_expert_flash.winfo_ismapped():
                self.f_expert_flash.pack(fill="x", pady=(8, 0))
        else:
            self.f_expert_flash.pack_forget()

    # ------------------------------------------------------------------ Daten & Zustand
    def refresh_env(self):
        self.env = umgebung.pruefen(pfade.APP_DIR)
        f, w = umgebung.zusammenfassung(self.env)
        pal = self.palette
        self.env_lbl.config(text=f"{f} fehlt, {w} Warnung(en)" if f or w else "System bereit",
                            foreground=pal["danger"] if f else pal["warn"] if w else pal["ok"])
        ports = [d for d, _ in umgebung.serial_ports()]
        self.port_cb["values"] = ports
        if ports and not self.port.get():
            self.port.set(ports[0])
        self.update_buttons()

    def env_ok(self, name):
        return any(p.name == name and p.status == "ok" for p in self.env)

    def refresh_devices(self, select=None):
        root = werkstatt_root()
        names = [d for d in sorted(os.listdir(root))
                 if os.path.exists(os.path.join(root, d, "geraet.json"))] if os.path.isdir(root) else []
        self.dev_cb["values"] = names
        if select and select in names:
            self.dev.set(select)
        elif self.dev.get() not in names:
            self.dev.set(names[0] if names else "")
        self.load_device()

    def load_device(self):
        keep = set(self.stv.selection())
        for tv in (self.orig, self.stv):
            tv.delete(*tv.get_children())
        n = self.dev.get()
        if not n:
            self.g = None
            self.dev_info.config(text="Kein Steuergeraet angelegt. Oben rechts 'Neu ...' waehlen oder Reiter 'Werkzeuge' nutzen.")
            self.exp_banner.pack_forget()
            self.rw_info.config(text="")
            self.ecu_info.config(text="")
            refresh_anlernen_tab(self)
            self.update_buttons()
            return
        self.g = Geraet(werkstatt_root(), n)
        p = self.g.profile
        exp_pre = "[EXPERIMENTELL]  " if p.experimental else ""
        self.dev_info.config(text=f"{exp_pre}{p.title}  |  {p.hw_hint}"
                             + (f"  |  {self.g.meta['notiz']}" if self.g.meta.get("notiz") else ""))
        if p.experimental:
            note = p.experimental_note or "Dieses Steuergeraete-Profil wurde noch nicht am echten Steuergeraet getestet."
            self.exp_banner.config(text=f"EXPERIMENTELL: {note}")
            if not self.exp_banner.winfo_ismapped():
                self.exp_banner.pack(anchor="w", after=self.dev_info)
        else:
            self.exp_banner.pack_forget()
        ok, txt = self.g.rueckweg()
        self.rw_ok = ok
        fl, ee = self.g.backup_status()
        backup = "Backup: Flash " + (fl["id"] if fl else "fehlt") + ", EEPROM " + (ee["id"] if ee else "fehlt")
        pal = self.palette
        self.rw_info.config(text=("Rueckweg: " if ok else "KEIN Rueckweg: ") + txt + "   |   " + backup,
                            foreground=(pal["ok"] if fl and ee else pal["warn"]) if ok else pal["danger"])
        im = self.g.meta.get("im_steuergeraet")
        unsure = im and str(im.get("stand", "")).startswith("UNSICHER")
        self.ecu_info.config(text=f"Im Steuergeraet: {im['stand']} (seit {im['seit']}, {im['methode']})" if im
                             else "Im Steuergeraet: unbekannt", foreground=pal["danger"] if unsure else pal["fg"])
        for o in self.g.meta["originale"]:
            self.orig.insert("", "end", iid=o["id"], values=(o["art"], o["groesse"], o["sha256"][:16], f"{o['id']}  {o['datei']}"))
        for s in self.g.staende():
            self.stv.insert("", "end", iid=s["id"], values=(
                f"{s['id']} {s['name']}", s["basis"], len(s["aenderungen"]), cs_text(s),
                (s["sgo"] or {}).get("art", "-"), len(s["geflasht"]), s["notiz"]))
        keep &= set(self.stv.get_children())
        if keep:
            self.stv.selection_set(list(keep))
        self._apply_capabilities()
        refresh_anlernen_tab(self)
        self.update_buttons()

    def orig_selected(self):
        out = []
        for i in self.orig.selection() if self.g else ():
            try:
                out.append(self.g.original(i))
            except WerkstattError:
                pass
        return out

    def selected(self):
        return [self.g.stand(i) for i in self.stv.selection()] if self.g else []

    def update_buttons(self):
        busy = self.proc is not None
        g = self.g
        p = g.profile if g else None
        c = p.caps if p else None
        port = bool(self.port.get().strip())
        sel = self.selected()
        s0 = sel[0] if len(sel) == 1 else None
        osel = self.orig_selected()
        o0 = osel[0] if len(osel) == 1 else None
        has_fl = bool(g and g.flash_originale())

        def set_st(w, en):
            w.state(["!disabled"] if (en and not busy) else ["disabled"])

        set_st(self.b_import, bool(g))
        set_st(self.b_oshow, bool(o0))
        set_st(self.b_oexport, bool(o0))
        set_st(self.b_oweg, bool(o0))
        set_st(self.b_new, has_fl)
        set_st(self.b_show, bool(s0))
        set_st(self.b_sexport, bool(s0))
        set_st(self.b_sweg, bool(s0))
        set_st(self.b_diff, len(sel) == 2)
        set_st(self.b_sgo, bool(s0))
        set_st(self.b_fix, bool(s0 and p and p.rom_checksum and s0["pruefsumme"].get("ok") is False))
        for b in (self.b_ident, self.b_dtc, self.b_clr, self.b_baud,
                  self.b_svc_grp, self.b_svc_code, self.b_svc_aread, self.b_svc_asave):
            set_st(b, bool(g and port))
        set_st(self.b_eep, bool(g and port and c and c.eeprom_obd_read))
        set_st(self.b_read, bool(g and port and c and c.obd_read))
        set_st(self.b_dry, bool(s0 and s0.get("sgo") and has_fl))
        can_obd_w = bool(c and (c.obd_write or c.obd_write_experimental))
        set_st(self.b_flash, bool(s0 and s0.get("sgo") and port and self.rw_ok and can_obd_w))
        set_st(self.b_sgofile, bool(g and port and self.rw_ok and can_obd_w))
        set_st(self.b_back, bool(g and port and self.rw_ok and can_obd_w))
        has_ee = bool(g and any(o["art"] == "eeprom" for o in g.meta["originale"]))
        set_st(self.b_mv4_virgin, bool(g and port and has_fl and has_ee and c and c.bench_direct))
        set_st(self.b_mv4_eefile, bool(g and port and has_fl and c and c.bench_direct))
        set_st(self.b_mv4_eerest, bool(g and port and has_fl and c and c.bench_direct))
        set_st(self.b_mv4_boot_full, bool(g and port and has_fl and c and c.bench_direct))
        set_st(self.b_mv4_boot_only, bool(g and port and has_fl and c and c.bench_direct))
        is_m7_ee = bool(g and p and p.key == "med7" and c and c.eeprom_kline_write)
        set_st(self.b_med7_virgin, bool(is_m7_ee and has_fl and has_ee))
        set_st(self.b_med7_eefile, bool(is_m7_ee and has_fl))
        set_st(self.b_med7_eerest, bool(is_m7_ee and has_fl and port))
        is_me7_ee = bool(g and p and p.key == "me7" and c and c.eeprom_kline_write)
        set_st(self.b_me7_virgin, bool(is_me7_ee and has_fl and has_ee))
        set_st(self.b_me7_eefile, bool(is_me7_ee and has_fl))
        set_st(self.b_me7_eerest, bool(is_me7_ee and has_fl and port))
        set_st(self.b_binobd, bool(g and port and c and c.chip_erase))
        set_st(self.b_bread, bool(g and port and c and c.bootmode_flash))
        set_st(self.b_beread, bool(g and port and c and c.bootmode_eeprom))
        set_st(self.b_bwrite, bool(s0 and port and self.rw_ok and c and c.bootmode_flash))
        set_st(self.b_bfile, bool(g and port and self.rw_ok and c and c.bootmode_flash))
        set_st(self.b_bewrite, bool(g and port and c and c.bootmode_eeprom))
        can_anl = bool(g and c and c.wfs_anlernen)
        set_st(self.b_anl_status, bool(can_anl and port))
        set_st(self.b_anl_dry, can_anl)
        set_st(self.b_anl_start, bool(can_anl and port))
        set_st(self.b_anl_donor_from_ws, bool(g and self.anl_modus.get() == "gebraucht"))
        self.b_stop.state(["!disabled"] if busy else ["disabled"])

        reasons = []
        if g and not port:
            reasons.append("Kein serieller Port gewaehlt (Werkzeuge-Reiter geht auch ohne Port)")
        if g and not self.rw_ok:
            reasons.append("Flashen gesperrt: erst Original lesen oder importieren")
        if s0 and not s0.get("sgo"):
            reasons.append("Flashen: fuer den gewaehlten Stand erst 'SGO bauen'")
        self.reason.config(text="   |   ".join(reasons))
        self.sel_info.config(
            text=(f"Gewaehlter Stand: {s0['id']} '{s0['name']}'  ({cs_text(s0)})"
                  + ("" if s0.get("sgo") else "  -  noch keine SGO")
                  if s0 else "Kein Stand gewaehlt (oben einen Stand anklicken)")
        )

    # ------------------------------------------------------------------ Prozess & Ausgabe
    def log(self, text, tag=None):
        self.out.insert("end", text + "\n", tag or ())
        self.out.see("end")

    def _mark(self, idx, sym):
        if 1 <= idx <= self.plist.size():
            s = self.plist.get(idx - 1)
            self.plist.delete(idx - 1)
            self.plist.insert(idx - 1, f" {sym} {s[3:]}")

    def _progress(self, line):
        m = re.match(r"\s*\[(?:Plan|Step|Schritt) (\d+)/(\d+)\]\s*(.*)", line)
        if m:
            i, n, txt = int(m.group(1)), int(m.group(2)), m.group(3)
            if "[Plan " in line:
                self.plan_n = n
                self.plist.insert("end", f"   {i}/{n}  {txt}")
                return
            if self.plan_cur and self.plan_cur < i:
                self._mark(self.plan_cur, "\u2713")
            self.plan_cur = i
            self._mark(i, "\u25b6")
            self.plist.see(i - 1)
            self.plabel.config(text=f"{i}/{n}  {txt}")
            return
        m = re.search(r"(?:Gesamt|Total)\s+(\d+)\s*%", line)
        if m:
            self.plan_gesamt = True
            self.pbar["value"] = int(m.group(1))
            self.plabel.config(text=line.strip())
            return
        if not self.plan_gesamt:
            m = re.search(r"(\d+)\s*%", line)
            if m:
                self.pbar["value"] = int(m.group(1))
                self.plabel.config(text=line.strip())
        if "[Fertig]" in line or "[Done]" in line:
            if self.plan_cur:
                self._mark(self.plan_cur, "\u2713")
            self.pbar["value"] = 100
            self.plabel.config(text=line.strip())
        elif "[Abgebrochen]" in line or "[Aborted]" in line:
            if self.plan_cur:
                self._mark(self.plan_cur, "\u2717")
            self.plabel.config(text=line.strip())

    def conn_args(self):
        a = ["--port", self.port.get().strip()]
        if self.addr.get():
            a.append("--adressiert")
        if self.verbose.get():
            a.append("-v")
        kb = self.kbaud.get()
        if kb and kb != "auto":
            a += ["--kline-baud", kb]
        return a

    def run(self, args, stdin_text=None, on_done=None):
        if self.proc:
            mb.showwarning("Laeuft noch", "Es laeuft bereits eine Aktion.", parent=self)
            return
        cmd = pfade.selbst("a2tool", *args)
        self.plist.delete(0, "end")
        self.pbar["value"] = 0
        self.plabel.config(text="")
        self.plan_n = self.plan_cur = 0
        self.plan_gesamt = False
        self.log("$ a2tool " + " ".join(args), "cmd")
        env = dict(os.environ, A2ECU_WERKSTATT=werkstatt_root(), PYTHONUNBUFFERED="1", PYTHONUTF8="1",
                   PYTHONIOENCODING="utf-8", A2ECU_SPRACHE=sprache.aktuell())
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     cwd=pfade.APP_DIR, env=env,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.on_done = on_done
        if stdin_text is not None:
            self.proc.stdin.write(stdin_text.encode())
        self.proc.stdin.close()
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self.update_buttons()

    def _reader(self, proc):
        buf = b""
        while True:
            ch = proc.stdout.read1(256) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
            if ch:
                buf += ch
            for kind, text in zeilen_zerlegen(buf, ende=not ch):
                if kind == "rest":
                    buf = text
                else:
                    self.q.put((kind, text.decode("utf-8", "replace")))
            if not ch:
                break
        self.q.put(("done", proc.wait()))

    def _pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind in ("line", "cr"):
                    self._progress(val)
                if kind == "line":
                    if self.out.tag_ranges("cr"):
                        self.out.delete("cr.first", "cr.last")
                        self.out.tag_remove("cr", "1.0", "end")
                    tag = "err" if "FEHLER" in val or "ERROR" in val or "Traceback" in val \
                        else "ok" if val.strip().startswith("OK") \
                        else "warn" if "WARN" in val else None
                    self.log(val, tag)
                elif kind == "cr":
                    if self.out.tag_ranges("cr"):
                        self.out.delete("cr.first", "cr.last")
                    self.out.insert("end", val + "\n", "cr")
                    self.out.see("end")
                elif kind == "done":
                    self.log(T(f"[Ende, Rueckgabe {val}]"), "ok" if val == 0 else "err")
                    if self.plan_n and val != 0 and self.plan_cur:
                        self._mark(self.plan_cur, "\u2717")
                    self.proc = None
                    cb, self.on_done = self.on_done, None
                    if cb:
                        cb(val)
                    else:
                        self.load_device()
        except queue.Empty:
            pass
        self.after(60, self._pump)

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.log(T("  Abbruch angefordert ..."), "warn")

    # ------------------------------------------------------------------ Aktionen (Werkstatt / OBD / Bootmode)
    def new_device(self):
        r = NewDeviceDialog(self).run()
        if not r:
            return
        name, prof, notiz = r
        args = ["geraet", "anlegen", name, "--profil", prof]
        if notiz:
            args += ["--notiz", notiz]
        self.run(args, on_done=lambda rc: self.refresh_devices(select=name))

    def do_import(self):
        path = ask_open(parent=self, title="Original importieren (BIN, SGO, EEPROM)",
                        filetypes=[("Flash/SGO/EEPROM", "*.bin *.BIN *.ori *.sgo *.SGO"), ("alle", "*")])
        if path:
            self.run(["import", self.g.name, path])

    def show_original(self):
        sel = self.orig_selected()
        if not sel:
            return
        o = sel[0]
        pfad = os.path.join(self.g.root, "original", o["datei"])
        if o["art"] == "eeprom":
            self.run(["eeprom", "zeige", pfad])
        elif o["art"] in ("sgo", "sgo_fremd"):
            self.run(["sgo", "info", pfad])
        else:
            self.run(["pruefsumme", "pruefen", pfad, "--profil", self.g.profile.key])

    def exportieren(self, wo):
        sel = self.orig_selected() if wo == "o" else self.selected()
        if not sel:
            return
        rec = sel[0]
        als = "original"
        if wo == "o" and rec["art"] in ("sgo", "sgo_fremd"):
            r = mb.askyesnocancel("Exportieren", "SGO als Flash-Abbild (BIN) entpacken?\n\nJa = BIN, Nein = SGO", parent=self)
            if r is None:
                return
            als = "bin" if r else "original"
        elif wo == "s":
            if rec.get("sgo"):
                r = mb.askyesnocancel("Exportieren", "Als SGO speichern?\n\nJa = SGO, Nein = BIN", parent=self)
                if r is None:
                    return
                als = "sgo" if r else "bin"
            else:
                als = "bin"
        ext = ".sgo" if als == "sgo" else ".bin"
        dst = ask_save(parent=self, title="Exportieren", defaultextension=ext,
                       initialfile=f"{self.g.name}_{rec['id']}{ext}")
        if dst:
            self.run(["export", self.g.name, rec["id"], dst, "--als", als])

    def entfernen(self, wo):
        if self.proc:
            return
        sel = self.orig_selected() if wo == "o" else self.selected()
        if not sel:
            return
        ref = sel[0]["id"]
        try:
            art, rec, hin, warnungen = self.g.entfernen_pruefen(ref)
        except WerkstattError as e:
            mb.showerror("Entfernen", str(e), parent=self)
            return
        was = f"Original {rec['id']}: {rec['datei']}" if art == "original" else f"Stand {rec['id']}: {rec['name']}"
        if hin:
            mb.showerror("Entfernen", was + "\n\n" + "\n".join(hin), parent=self)
            return
        text = was + ("\n\n" + "\n".join(warnungen) if warnungen else "") + "\n\nEndgueltig loeschen?"
        if any("EINZIGE" in w_ for w_ in warnungen):
            if ConfirmWordDialog(self, "Entfernen", text, "LOESCHEN").run():
                self.run(["entfernen", self.g.name, ref], stdin_text="LOESCHEN\n")
        elif mb.askyesno("Entfernen", text, parent=self):
            self.run(["entfernen", self.g.name, ref, "--ja"])

    def new_stand(self):
        args = NewStandDialog(self, self.g).run()
        if args:
            self.run(args)

    def build_sgo(self):
        s = self.selected()[0]
        p = self.g.profile
        v = self.g.sgo_vorlage()
        args = ["stand", "sgo", self.g.name, s["id"]]
        if v and v["art"] == "sgo_fremd" and not p.caps.sgo_builtin:
            if not mb.askyesno("Experimentell", "Keine passende Original-SGO - trotzdem bauen?", parent=self):
                return
            args.append("--experimentell")
        self.run(args)

    def do_diff(self):
        a, b = self.selected()
        self.run(["stand", "diff", self.g.name, a["id"], b["id"]])

    def show_stand(self):
        self.run(["stand", "zeige", self.g.name, self.selected()[0]["id"]])

    def fix_checksum(self):
        s = self.selected()[0]
        if mb.askyesno("Pruefsumme korrigieren", f"Neuen Stand aus {s['id']} '{s['name']}' mit korrigierter "
                       "Pruefsumme anlegen?", parent=self):
            self.run(["stand", "pruefsumme-korrigieren", self.g.name, s["id"], "--ja"])

    def diag(self, aktion):
        self.run(["diag", aktion, self.g.name] + self.conn_args())

    def diag_clear(self):
        if mb.askyesno("Fehlerspeicher loeschen", f"Fehlerspeicher von {self.g.name} loeschen?", parent=self):
            self.run(["diag", "loeschen", self.g.name, "--ja"] + self.conn_args())

    def obd_read(self):
        p = self.g.profile
        extra = ["--abschluss-erzwingen"] if (p.caps.abschluss_c5 and self.erzw.get()) else []
        if p.caps.bench_direct and self.direkt.get():
            extra.append("--direkt")
        self.run(["obd", "lesen", self.g.name] + extra + self.conn_args())

    def _write_gates(self, img):
        cs = self.g.pruefe(img)
        if cs["ok"] is False:
            txt = "Pruefsumme STIMMT NICHT:\n" + cs["text"] + "\n\nTrotzdem schreiben?"
            if not ConfirmWordDialog(self, "Pruefsumme falsch", txt, "TROTZDEM").run():
                return None
            return ["--pruefsumme-falsch-ok"]
        return []

    def _boot_gate(self, img):
        n = self.g.bootbereich_abweichung(img)
        if not n:
            return []
        if not ConfirmWordDialog(self, "Bootbereich geaendert",
                                 f"Bootbereich weicht in {n} Byte vom Original ab!\nTrotzdem?", "BOOTLOADER").run():
            return None
        return ["--bootloader-ok"]

    def obd_flash(self, dry=False):
        s = self.selected()[0]
        p = self.g.profile
        if dry:
            self.run(["obd", "flashen", self.g.name, s["id"], "--trocken"])
            return
        gates = self._write_gates(self.g.stand_image(s))
        if gates is None:
            return
        extra = ["--experimentell"] if not p.caps.obd_write else []
        if p.fast_chunk and self.modus.get() == "schnell":
            extra += ["--modus", "schnell"]
        if self.pruefen.get():
            extra.append("--pruefen")
        if p.caps.bench_direct and self.direkt.get():
            extra.append("--direkt")
        if ConfirmWordDialog(self, "Ueber OBD flashen",
                             f"Steuergeraet {self.g.name} ({p.title})\nStand {s['id']} '{s['name']}'\n\n"
                             "Programmbereich wird geloescht und neu beschrieben.", "FLASHEN").run():
            self.run(["obd", "flashen", self.g.name, s["id"]] + extra + gates + self.conn_args(),
                     stdin_text="FLASHEN\n")

    def obd_flash_file(self):
        path = ask_open(parent=self, title="SGO-Datei flashen", filetypes=[("SGO", "*.sgo *.SGO"), ("alle", "*")])
        if not path:
            return
        try:
            img, x, _ = self.g.sgo_bild(path)
        except (WerkstattError, ValueError) as e:
            mb.showerror("SGO-Datei", str(e), parent=self)
            return
        p = self.g.profile
        bl = "\n".join(f"  0x{b.start:06X}-0x{b.end:06X}" for b in x.blocks)
        args = ["obd", "flashen", self.g.name, "--sgo", path]
        if p.fast_chunk and self.modus.get() == "schnell":
            args += ["--modus", "schnell"]
        if not p.caps.obd_write:
            args.append("--experimentell")
        r = mb.askyesnocancel(
            "SGO-Datei", f"{os.path.basename(path)}\n{x.name}, Bloecke:\n{bl}\n\n"
            "Erst einen Trockenlauf gegen das simulierte Steuergeraet machen?\n"
            "Ja = Trockenlauf, Nein = jetzt echt flashen", parent=self)
        if r is None:
            return
        if r:
            self.run(args + ["--trocken"])
            return
        if not self.port.get().strip() or not self.env_ok("pyserial"):
            mb.showerror("Port", "Kein Port gewaehlt oder pyserial fehlt.", parent=self)
            return
        gates = self._write_gates(img)
        if gates is None:
            return
        extra = ["--direkt"] if (p.caps.bench_direct and self.direkt.get()) else []
        if self.pruefen.get():
            extra.append("--pruefen")
        if ConfirmWordDialog(self, "SGO-Datei flashen",
                             f"Steuergeraet {self.g.name} ({p.title})\nSGO: {os.path.basename(path)}\n\n"
                             "Die Bloecke werden geloescht und neu beschrieben.", "FLASHEN").run():
            self.run(args + gates + extra + self.conn_args(), stdin_text="FLASHEN\n")

    def obd_back(self):
        p = self.g.profile
        extra = ["--experimentell"] if not p.caps.obd_write else []
        if p.caps.bench_direct and self.direkt.get():
            extra.append("--direkt")
        if ConfirmWordDialog(self, "Original zurueckflashen",
                             f"Original-Software auf {self.g.name} zurueckflashen?", "FLASHEN").run():
            self.run(["obd", "zurueck", self.g.name] + extra + self.conn_args(), stdin_text="FLASHEN\n")

    def obd_4mv_virgin(self):
        self._obd_4mv_ee(["--virgin"], "95080-EEPROM in den WFS3-Auslieferungszustand (Virgin) versetzen")

    def obd_4mv_ee_file(self):
        path = ask_open(parent=self, title="4MV 95080-EEPROM-Datei (1024 Byte)",
                        filetypes=[("EEPROM-BIN", "*.bin *.BIN"), ("alle", "*")])
        if not path:
            return
        self._obd_4mv_ee(["--datei", path], f"95080-EEPROM mit {os.path.basename(path)} ueberschreiben")

    def _obd_4mv_ee(self, extra, besch):
        r = mb.askyesnocancel(
            "4MV EEPROM ueber K-Line",
            f"{self.g.name}: {besch}.\n\n"
            "Erst einen Trockenlauf (Sim4MV) machen?\n"
            "Ja = Trockenlauf, Nein = jetzt echt per K-Line schreiben",
            parent=self,
        )
        if r is None:
            return
        if r:
            self.run(["obd", "eeprom-schreiben", self.g.name] + extra + ["--trocken"])
            return
        ist_virgin = "--virgin" in extra
        warte_s = 5 if ist_virgin else 16
        if not ConfirmWordDialog(
            self, "4MV EEPROM ueber K-Line",
            f"{self.g.name}: {besch}.\n\n"
            "Phase 1: 8-KB-Helfer per --direkt flashen (~12 s)\n"
            f"Danach: 12 V 3 s AUS -> EIN (Timer {warte_s} s)\n"
            "Phase 2: Aktive 8 KB zurueckflashen (~12 s)",
            "EEPROM",
        ).run():
            return

        def start_phase1():
            self.run(["obd", "eeprom-schreiben", self.g.name] + extra + ["--phase", "1", "--ja"] + self.conn_args(),
                     on_done=nach_phase1)

        def nach_phase1(rc):
            self.load_device()
            if rc != 0:
                if rc not in (-15, -2) and mb.askretrycancel(
                    "Phase 1 fehlgeschlagen",
                    "Phase 1 (Boot4MV-Sync) wurde nicht abgeschlossen.\n\n"
                    "Steuergeraet 12 V fuer ~3 s AUSSCHALTEN und direkt erneut versuchen\n"
                    "(ohne die Datei neu waehlen zu muessen)?",
                    parent=self,
                ):
                    start_phase1()
                return
            if CountdownDialog(self, wait_s=warte_s, ist_virgin=ist_virgin).run():
                self.run(["obd", "eeprom-schreiben", self.g.name, "--phase", "2", "--ja"] + self.conn_args())

        start_phase1()

    def obd_4mv_ee_restore(self):
        extra = ["--direkt"] if self.direkt.get() else []
        if mb.askyesno("8-KB-Restore",
                       f"Aktive 8 KB (0x004000-0x005FFF) fuer {self.g.name} per K-Line wiederherstellen?",
                       parent=self):
            self.run(["obd", "eeprom-schreiben", self.g.name, "--nur-wiederherstellen", "--ja"] + extra + self.conn_args())

    def obd_med7_virgin(self):
        extra = ["--virgin"]
        if self.med7_ee_flreset.get():
            extra.append("--reset-flash-status")
        self._obd_med7_ee(extra, "95040-EEPROM in den WFS3-Auslieferungszustand (Virgin) versetzen")

    def obd_med7_ee_file(self):
        path = ask_open(parent=self, title="MED7 95040-EEPROM-Datei (512 Byte)",
                        filetypes=[("EEPROM-BIN", "*.bin *.BIN"), ("alle", "*")])
        if not path:
            return
        self._obd_med7_ee(["--datei", path], f"95040-EEPROM mit {os.path.basename(path)} ueberschreiben")

    def _obd_med7_ee(self, extra, besch):
        r = mb.askyesnocancel(
            "MED7 EEPROM ueber K-Line",
            f"{self.g.name}: {besch}.\n\n"
            "Erst einen Trockenlauf (SimBosch + C167-95040-Selbstpruefung) machen?\n"
            "Ja = Trockenlauf, Nein = jetzt echt per K-Line schreiben",
            parent=self,
        )
        if r is None:
            return
        if r:
            self.run(["obd", "eeprom-schreiben", self.g.name] + extra + ["--trocken"])
            return
        if not self.port.get().strip() or not self.env_ok("pyserial"):
            mb.showerror("Port", "Kein Port gewaehlt oder pyserial fehlt.", parent=self)
            return
        ist_virgin = "--virgin" in extra
        modus_args = ["--modus", self.modus.get()] if self.g.profile.fast_chunk else []
        if not ConfirmWordDialog(
            self, "MED7 EEPROM ueber K-Line",
            f"{self.g.name}: {besch}.\n\n"
            "Phase 1: C167-95040-Helfer (3 Sektoren = 192 KB, ~2-3 min) flashen\n"
            "Danach: 12 V 3 s AUS -> EIN (Timer 5 s - schreibt 95040 & startet Bootloader)\n"
            "Phase 2: Originale 3 Sektoren zurueckflashen (~2-3 min)\n\n"
            "Bootbereich 0x800000-0x80FFFF bleibt unberuehrt.",
            "EEPROM",
        ).run():
            return

        def start_phase1():
            self.run(["obd", "eeprom-schreiben", self.g.name] + extra + modus_args
                     + ["--phase", "1", "--ja"] + self.conn_args(), on_done=nach_phase1)

        def nach_phase1(rc):
            self.load_device()
            if rc != 0:
                if rc not in (-15, -2) and mb.askretrycancel(
                    "Phase 1 fehlgeschlagen",
                    "Phase 1 (C167-95040-Helfer) wurde nicht abgeschlossen.\n\n"
                    "Direkt erneut versuchen (ohne die Datei neu waehlen zu muessen)?",
                    parent=self,
                ):
                    start_phase1()
                return
            if CountdownDialog(
                self, wait_s=5, ist_virgin=ist_virgin,
                titel="Phase 1 fertig - jetzt 12 V aus/an (MED7 95040)",
                kopf="C167-95040-Helfer wurde erfolgreich geflasht!",
                hinweis="Danach laeuft ein Timer (5 s), waehrend der C167-Helfer das 95040-EEPROM schreibt "
                        "und direkt in den MED7-Bootloader springt.",
                status_aktiv="Bitte 12 V AN lassen! Der C167-Helfer schreibt gerade ins 95040-EEPROM ...",
                wait_fmt="95040-EEPROM wird geschrieben - noch {} s ...",
                fertig_text="Das 95040-EEPROM wurde geschrieben. Phase 2 stellt nun die 3 originalen Sektoren wieder her.",
                btn_go="Phase 2 starten (Flash-Restore)",
            ).run():
                self.run(["obd", "eeprom-schreiben", self.g.name, "--phase", "2", "--ja"]
                         + modus_args + self.conn_args())

        start_phase1()

    def obd_med7_ee_restore(self):
        modus_args = ["--modus", self.modus.get()] if self.g.profile.fast_chunk else []
        if mb.askyesno("MED7 Flash-Restore",
                       f"Aktive MED7-Flash-Sektoren fuer {self.g.name} per K-Line wiederherstellen?",
                       parent=self):
            self.run(["obd", "eeprom-schreiben", self.g.name, "--nur-wiederherstellen", "--ja"]
                     + modus_args + self.conn_args())

    def obd_me7_virgin(self):
        self._obd_me7_ee(["--virgin"], "ME7.1.1 EEPROM (95P08/95160) in den WFS3-Auslieferungszustand (Virgin) versetzen")

    def obd_me7_ee_file(self):
        path = ask_open(parent=self, title="ME7.1.1 EEPROM-Datei (95P08 1 KB / 95160 2 KB)",
                        filetypes=[("EEPROM-BIN", "*.bin *.BIN"), ("alle", "*")])
        if not path:
            return
        self._obd_me7_ee(["--datei", path], f"ME7.1.1 EEPROM mit {os.path.basename(path)} ueberschreiben")

    def _obd_me7_ee(self, extra, besch):
        r = mb.askyesnocancel(
            "ME7.1.1 (ST10) EEPROM ueber K-Line [EXPERIMENTELL]",
            f"{self.g.name}: {besch}.\n\n"
            "Erst einen Trockenlauf (SimBosch + ST10-SPI-Selbstpruefung) machen?\n"
            "Ja = Trockenlauf, Nein = jetzt echt per K-Line schreiben (EXPERIMENTELL)",
            parent=self,
        )
        if r is None:
            return
        if r:
            self.run(["obd", "eeprom-schreiben", self.g.name] + extra + ["--trocken"])
            return
        if not self.port.get().strip() or not self.env_ok("pyserial"):
            mb.showerror("Port", "Kein Port gewaehlt oder pyserial fehlt.", parent=self)
            return
        ist_virgin = "--virgin" in extra
        if not ConfirmWordDialog(
            self, "ME7.1.1 EEPROM ueber K-Line [EXPERIMENTELL]",
            f"[EXPERIMENTELL] {self.g.name}: {besch}.\n\n"
            "Phase 1: ST10-EEPROM-Helfer (2 externe Sektoren: 0x800000 & 0x8F0000) flashen\n"
            "Danach: 12 V 3 s AUS -> EIN (Timer 5 s)\n"
            "Phase 2: Originale 2 Sektoren zurueckflashen\n\n"
            "Interner ST10-Bootloader bleibt unberuehrt. Fallnetz: Bootmode.",
            "EEPROM",
        ).run():
            return

        def start_phase1():
            self.run(["obd", "eeprom-schreiben", self.g.name] + extra
                     + ["--phase", "1", "--experimentell", "--ja"] + self.conn_args(), on_done=nach_phase1)

        def nach_phase1(rc):
            self.load_device()
            if rc != 0:
                if rc not in (-15, -2) and mb.askretrycancel(
                    "Phase 1 fehlgeschlagen",
                    "Phase 1 (ME7.1.1 ST10-Helfer) wurde nicht abgeschlossen.\n\nDirekt erneut versuchen?",
                    parent=self,
                ):
                    start_phase1()
                return
            if CountdownDialog(
                self, wait_s=5, ist_virgin=ist_virgin,
                titel="Phase 1 fertig - jetzt 12 V aus/an (ME7.1.1 ST10)",
                kopf="ST10-EEPROM-Helfer wurde erfolgreich geflasht!",
                hinweis="Danach laeuft ein Timer (5 s), waehrend der ST10-Helfer das 95P08/95160 beschreibt "
                        "und direkt in den internen ST10-Bootloader zurueckkehrt.",
                status_aktiv="Bitte 12 V AN lassen! Der ST10-Helfer schreibt gerade ins EEPROM ...",
                wait_fmt="ME7.1.1-EEPROM wird geschrieben - noch {} s ...",
                fertig_text="Das EEPROM wurde geschrieben. Phase 2 stellt nun die 2 originalen Sektoren wieder her.",
                btn_go="Phase 2 starten (Flash-Restore)",
            ).run():
                self.run(["obd", "eeprom-schreiben", self.g.name, "--phase", "2", "--experimentell", "--ja"]
                         + self.conn_args())

        start_phase1()

    def obd_me7_ee_restore(self):
        if mb.askyesno("ME7.1.1 Flash-Restore",
                       f"Aktive ME7.1.1-Flash-Sektoren fuer {self.g.name} per K-Line wiederherstellen?",
                       parent=self):
            self.run(["obd", "eeprom-schreiben", self.g.name, "--nur-wiederherstellen", "--experimentell", "--ja"]
                     + self.conn_args())

    def obd_4mv_boot(self, nur_boot=False):
        path = ask_open(parent=self, title="Komplette 4MV-BIN (512 KB inkl. Bootloader 0x0000-0x3FFF)",
                        filetypes=[("4MV-BIN", "*.bin *.BIN *.ori"), ("alle", "*")])
        if not path:
            return
        extra = ["--bin", path] + (["--nur-boot"] if nur_boot else [])
        if self.direkt.get():
            extra.append("--direkt")
        r = mb.askyesnocancel(
            "4MV Bootloader / Sektor 0 (Experte+)",
            f"{self.g.name}: {os.path.basename(path)}\n\n"
            "Erst einen Trockenlauf (Sim4MV + Pruefsummen/Bootloader-Check) machen?\n"
            "Ja = Trockenlauf, Nein = jetzt echt ueber K-Line schreiben",
            parent=self,
        )
        if r is None:
            return
        if r:
            self.run(["obd", "boot-schreiben", self.g.name] + extra + ["--trocken"])
            return
        if not ConfirmWordDialog(
            self, "HOCHRISIKO: 4MV Sektor 0 (Bootloader)",
            f"{self.g.name}: Sektor 0 (Bootloader 0x0000-0x3FFF) aus {os.path.basename(path)} ueberschreiben!\n\n"
            "ACHTUNG: Waehrend der ~0,9 s beim Loeschen/Schreiben von Sektor 0 darf 12 V NIEMALS abfallen,\n"
            "sonst ist das Steuergeraet nur noch per BDM/Programmer rettbar!\n"
            "Phase 1: 48-KB-Helfer flashen (~55 s)\n"
            "Danach: 12 V 3 s AUS -> EIN (Timer 5 s)\n"
            "Phase 2: Sektor 0 verifizieren" + ("" if nur_boot else " + 496-KB-App flashen (~9-10 min)"),
            "BOOTLOADER",
        ).run():
            return

        def start_phase1():
            self.run(["obd", "boot-schreiben", self.g.name] + extra + ["--phase", "1", "--ja"] + self.conn_args(),
                     on_done=nach_phase1)

        def nach_phase1(rc):
            self.load_device()
            if rc != 0:
                if rc not in (-15, -2) and mb.askretrycancel(
                    "Phase 1 fehlgeschlagen",
                    "Phase 1 (48-KB-Sektor-0-Helfer) wurde nicht abgeschlossen.\n\n"
                    "Direkt erneut versuchen (ohne die Datei neu waehlen zu muessen)?",
                    parent=self,
                ):
                    start_phase1()
                return
            if CountdownDialog(self, wait_s=5, modus="boot_s0").run():
                p2 = [x for x in extra if x != "--direkt"]
                self.run(["obd", "boot-schreiben", self.g.name] + p2 + ["--phase", "2", "--ja"] + self.conn_args())

        start_phase1()

    def obd_bin(self):
        r = BinObdDialog(self, self.g).run()
        if not r:
            return
        datei, ident, pol, trocken, schreiben, chip, erzw = r
        args = ["obd", "flashen", self.g.name, "--bin", datei, "--ident", ident, "--pruefsumme", pol]
        if schreiben == "alles":
            args.append("--alles")
        if chip:
            args.append("--chiperase")
        if erzw:
            args.append("--abschluss-erzwingen")
        if trocken:
            self.run(args + ["--trocken"])
            return
        wort = "CHIPERASE" if chip else "FLASHEN"
        if ConfirmWordDialog(self, "BIN ueber OBD",
                             f"BIN {os.path.basename(datei)} auf {self.g.name} schreiben?", wort).run():
            self.run(args + self.conn_args(), stdin_text=f"{wort}\n")

    def boot_read(self):
        from a2ecu.gui.common import BOOT_HINWEIS
        if mb.askyesno("Bootmode", BOOT_HINWEIS + "\n\nBootmode aktiv?", parent=self):
            self.run(["boot", "lesen", self.g.name, "--port", self.port.get()])

    def boot_eeprom_read(self):
        from a2ecu.gui.common import BOOT_HINWEIS
        if mb.askyesno("Bootmode", BOOT_HINWEIS + "\n\nBootmode aktiv?", parent=self):
            self.run(["boot", "eeprom-lesen", self.g.name, "--port", self.port.get()])

    def boot_eeprom_write(self):
        r = EepromBootDialog(self, self.g).run()
        if not r:
            return
        extra, besch = r
        if ConfirmWordDialog(self, "EEPROM im Bootmode schreiben", besch, "EEPROM").run():
            self.run(["boot", "eeprom-schreiben", self.g.name, "--port", self.port.get()] + extra,
                     stdin_text="EEPROM\n")

    def boot_write(self):
        s = self.selected()[0]
        self._boot_write(self.g.stand_image(s), ["boot", "schreiben", self.g.name, s["id"]], f"Stand {s['id']}")

    def boot_write_file(self):
        path = ask_open(parent=self, title="Komplettes Flash-Image (BIN/SGO)",
                        filetypes=[("Flash/SGO", "*.bin *.BIN *.ori *.sgo *.SGO"), ("alle", "*")])
        if not path:
            return
        try:
            img = self.g._load_foreign(path)
        except (WerkstattError, ValueError) as e:
            mb.showerror("Datei", str(e), parent=self)
            return
        self._boot_write(img, ["boot", "schreiben", self.g.name, "--datei", path], os.path.basename(path))

    def _boot_write(self, img, args, was):
        gates = self._write_gates(img)
        if gates is None:
            return
        b = self._boot_gate(img)
        if b is None:
            return
        if ConfirmWordDialog(self, "Bootmode schreiben",
                             f"Bootmode: KOMPLETTER Flash von {self.g.name} mit {was} beschreiben?", "SCHREIBEN").run():
            self.run(args + gates + b + ["--port", self.port.get()], stdin_text="SCHREIBEN\n")


def main():
    app = App()
    app.mainloop()
