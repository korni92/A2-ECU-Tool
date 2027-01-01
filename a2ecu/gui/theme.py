"""Modernes Audi-Cockpit-Designsystem (Dark & Werkstatt-Light), Live-UI-Zoom, Scroll-Karten & Icon-Sidebar.

Laeuft komplett ohne externe Pakete auf Standard-Tkinter/ttk ('clam'-Engine) und speichert
Theme-/Zoom-Praeferenzen lokal in ~/.a2ecutool_ui.json.
"""
import json
import os
import tkinter as tk
from tkinter import font as tkfont, ttk


PREFS_PATH = os.path.expanduser("~/.a2ecutool_ui.json")
ZOOM_LEVELS = (85, 100, 115, 130)

PALETTES = {
    "dark": {
        "name": "dark",
        "bg": "#111318",
        "sidebar": "#0c0e12",
        "header": "#151921",
        "surface": "#181d25",
        "surface_alt": "#1f2631",
        "input": "#11151c",
        "hover": "#252d3b",
        "border": "#2a3342",
        "border_soft": "#202734",
        "fg": "#eef2f8",
        "fg_sub": "#9aa6ba",
        "muted": "#6e7b91",
        "accent": "#e63946",
        "accent_hover": "#f24b58",
        "accent_fg": "#ffffff",
        "accent_soft": "#2d171c",
        "info": "#38bdf8",
        "ok": "#22c55e",
        "warn": "#f59e0b",
        "danger": "#f87171",
        "term_bg": "#0b0d11",
        "term_fg": "#d7e1ef",
        "select_bg": "#2b3950",
        "select_fg": "#ffffff",
        "gauge_bg": "#11141a",
        "plot_bg": "#131820",
    },
    "light": {
        "name": "light",
        "bg": "#f2f5f9",
        "sidebar": "#e6ebf2",
        "header": "#ffffff",
        "surface": "#ffffff",
        "surface_alt": "#edf1f7",
        "input": "#ffffff",
        "hover": "#e1e7f0",
        "border": "#cbd5e1",
        "border_soft": "#dce3ee",
        "fg": "#141a24",
        "fg_sub": "#475569",
        "muted": "#64748b",
        "accent": "#d62839",
        "accent_hover": "#b91c2c",
        "accent_fg": "#ffffff",
        "accent_soft": "#fde8ea",
        "info": "#0284c7",
        "ok": "#15803d",
        "warn": "#b45309",
        "danger": "#dc2626",
        "term_bg": "#f8fafc",
        "term_fg": "#1e293b",
        "select_bg": "#dbeafe",
        "select_fg": "#0f172a",
        "gauge_bg": "#151920",
        "plot_bg": "#171c24",
    },
}


def load_ui_prefs() -> dict:
    defaults = {"theme": "dark", "zoom": 100, "log_open": True}
    try:
        with open(PREFS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if raw.get("theme") in PALETTES:
            defaults["theme"] = raw["theme"]
        if int(raw.get("zoom", 100)) in ZOOM_LEVELS:
            defaults["zoom"] = int(raw["zoom"])
        if isinstance(raw.get("log_open"), bool):
            defaults["log_open"] = raw["log_open"]
    except Exception:
        pass
    return defaults


def save_ui_prefs(prefs: dict):
    try:
        with open(PREFS_PATH, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "theme": prefs.get("theme", "dark"),
                    "zoom": int(prefs.get("zoom", 100)),
                    "log_open": bool(prefs.get("log_open", True)),
                },
                f,
                indent=2,
            )
    except Exception:
        pass


def _pick_ui_font() -> str:
    avail = set(tkfont.families())
    for fam in ("Inter", "Segoe UI", "Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans", "Liberation Sans"):
        if fam in avail:
            return fam
    return "TkDefaultFont"


def _pick_mono_font() -> str:
    avail = set(tkfont.families())
    for fam in ("JetBrains Mono", "Cascadia Mono", "Consolas", "Ubuntu Mono", "DejaVu Sans Mono", "Liberation Mono"):
        if fam in avail:
            return fam
    return "Monospace"


def apply_theme(root: tk.Tk, mode: str = "dark", zoom: int = 100) -> dict:
    """Wendet das Audi-Cockpit-Theme (Dark/Light) & den Live-UI-Zoom auf alle ttk-/Tk-Widgets an."""
    pal = PALETTES["light" if mode == "light" else "dark"]
    scale = max(0.80, min(1.40, float(zoom) / 100.0))
    fam = _pick_ui_font()
    mono = _pick_mono_font()
    sz = max(8, int(round(10 * scale)))
    sz_sm = max(7, int(round(9 * scale)))
    sz_hd = max(9, int(round(11 * scale)))
    sz_tl = max(11, int(round(13 * scale)))
    sz_mo = max(8, int(round(9 * scale)))

    for fname, fsize, weight in (
        ("TkDefaultFont", sz, "normal"),
        ("TkTextFont", sz, "normal"),
        ("TkHeadingFont", sz_hd, "bold"),
        ("TkMenuFont", sz, "normal"),
        ("TkFixedFont", sz_mo, "normal"),
    ):
        try:
            f = tkfont.nametofont(fname)
            f.configure(family=(mono if fname == "TkFixedFont" else fam), size=fsize, weight=weight)
        except tk.TclError:
            pass

    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass

    root.configure(bg=pal["bg"])
    # Combobox-Dropdown-Listen & klassische Tk-Optionen an das Theme anpassen
    root.option_add("*TCombobox*Listbox*Background", pal["surface"])
    root.option_add("*TCombobox*Listbox*Foreground", pal["fg"])
    root.option_add("*TCombobox*Listbox*selectBackground", pal["accent"])
    root.option_add("*TCombobox*Listbox*selectForeground", pal["accent_fg"])
    root.option_add("*TCombobox*Listbox*Font", (fam, sz))
    root.option_add("*Menu*Background", pal["surface"])
    root.option_add("*Menu*Foreground", pal["fg"])
    root.option_add("*Menu*activeBackground", pal["accent"])
    root.option_add("*Menu*activeForeground", pal["accent_fg"])

    pad_btn = (int(round(11 * scale)), int(round(6 * scale)))
    pad_sm = (int(round(8 * scale)), int(round(4 * scale)))

    st.configure(".", background=pal["bg"], foreground=pal["fg"], bordercolor=pal["border"],
                 darkcolor=pal["border"], lightcolor=pal["border_soft"], troughcolor=pal["input"],
                 focuscolor=pal["accent"], font=(fam, sz))

    # Frames & Container
    st.configure("TFrame", background=pal["bg"])
    st.configure("Surface.TFrame", background=pal["surface"])
    st.configure("Header.TFrame", background=pal["header"])
    st.configure("Sidebar.TFrame", background=pal["sidebar"])
    st.configure("StatusBar.TFrame", background=pal["surface"])
    st.configure("TPanedwindow", background=pal["border_soft"])
    st.configure("Sash", sashthickness=5, gripcount=0, background=pal["border_soft"])
    st.configure("TSeparator", background=pal["border"])

    # Karten (LabelFrames)
    st.configure("TLabelframe", background=pal["surface"], bordercolor=pal["border"],
                 lightcolor=pal["border"], darkcolor=pal["border"], relief="solid", borderwidth=1)
    st.configure("TLabelframe.Label", background=pal["surface"], foreground=pal["fg"],
                 font=(fam, sz, "bold"))
    st.configure("Danger.TLabelframe", background=pal["surface"], bordercolor=pal["danger"],
                 lightcolor=pal["danger"], darkcolor=pal["danger"], relief="solid", borderwidth=1)
    st.configure("Danger.TLabelframe.Label", background=pal["surface"], foreground=pal["danger"],
                 font=(fam, sz, "bold"))

    # Labels
    st.configure("TLabel", background=pal["bg"], foreground=pal["fg"])
    st.configure("Surface.TLabel", background=pal["surface"], foreground=pal["fg"])
    st.configure("Header.TLabel", background=pal["header"], foreground=pal["fg"])
    st.configure("HeaderMuted.TLabel", background=pal["header"], foreground=pal["fg_sub"], font=(fam, sz_sm))
    st.configure("Brand.TLabel", background=pal["header"], foreground=pal["fg"], font=(fam, sz_tl, "bold"))
    st.configure("BrandSub.TLabel", background=pal["header"], foreground=pal["muted"], font=(fam, sz_sm))
    st.configure("Head.TLabel", background=pal["bg"], foreground=pal["fg"], font=(fam, sz_hd, "bold"))
    st.configure("PageTitle.TLabel", background=pal["bg"], foreground=pal["fg"], font=(fam, sz_tl, "bold"))
    st.configure("PageSub.TLabel", background=pal["bg"], foreground=pal["fg_sub"], font=(fam, sz_sm))
    st.configure("Hint.TLabel", background=pal["bg"], foreground=pal["fg_sub"], font=(fam, sz_sm))
    st.configure("Warn.TLabel", background=pal["bg"], foreground=pal["warn"], font=(fam, sz_sm, "bold"))
    st.configure("Danger.TLabel", background=pal["bg"], foreground=pal["danger"], font=(fam, sz_sm, "bold"))
    st.configure("Ok.TLabel", background=pal["bg"], foreground=pal["ok"], font=(fam, sz_sm, "bold"))
    st.configure("Card.Head.TLabel", background=pal["surface"], foreground=pal["fg"], font=(fam, sz_hd, "bold"))
    st.configure("Card.Hint.TLabel", background=pal["surface"], foreground=pal["fg_sub"], font=(fam, sz_sm))
    st.configure("Card.Warn.TLabel", background=pal["surface"], foreground=pal["warn"], font=(fam, sz_sm, "bold"))
    st.configure("Card.Danger.TLabel", background=pal["surface"], foreground=pal["danger"], font=(fam, sz_sm, "bold"))
    st.configure("Card.Ok.TLabel", background=pal["surface"], foreground=pal["ok"], font=(fam, sz_sm, "bold"))
    st.configure("Badge.TLabel", background=pal["surface_alt"], foreground=pal["fg"],
                 font=(fam, sz_sm, "bold"), padding=(8, 3))

    # Buttons
    st.configure("TButton", background=pal["surface_alt"], foreground=pal["fg"],
                 bordercolor=pal["border"], lightcolor=pal["surface_alt"], darkcolor=pal["border"],
                 padding=pad_btn, relief="flat", borderwidth=1, focusthickness=1)
    st.map("TButton",
           background=[("disabled", pal["surface"]), ("pressed", pal["border"]), ("active", pal["hover"])],
           foreground=[("disabled", pal["muted"]), ("active", pal["fg"])],
           bordercolor=[("focus", pal["accent"]), ("active", pal["info"])])

    st.configure("Accent.TButton", background=pal["accent"], foreground=pal["accent_fg"],
                 bordercolor=pal["accent"], lightcolor=pal["accent"], darkcolor=pal["accent"],
                 padding=pad_btn, relief="flat", borderwidth=1, font=(fam, sz, "bold"))
    st.map("Accent.TButton",
           background=[("disabled", pal["surface_alt"]), ("pressed", pal["accent"]), ("active", pal["accent_hover"])],
           foreground=[("disabled", pal["muted"]), ("active", pal["accent_fg"])])

    st.configure("Danger.TButton", background=pal["accent_soft"], foreground=pal["danger"],
                 bordercolor=pal["danger"], padding=pad_btn, relief="flat", borderwidth=1, font=(fam, sz, "bold"))
    st.map("Danger.TButton",
           background=[("disabled", pal["surface"]), ("active", pal["danger"])],
           foreground=[("disabled", pal["muted"]), ("active", "#ffffff")])

    st.configure("Header.TButton", background=pal["surface_alt"], foreground=pal["fg"],
                 bordercolor=pal["border"], padding=pad_sm, relief="flat", borderwidth=1)
    st.map("Header.TButton",
           background=[("disabled", pal["header"]), ("active", pal["hover"])],
           foreground=[("disabled", pal["muted"])])

    st.configure("TMenubutton", background=pal["surface_alt"], foreground=pal["fg"],
                 bordercolor=pal["border"], padding=pad_sm, relief="flat", borderwidth=1)
    st.map("TMenubutton", background=[("active", pal["hover"])])

    # Eingaben & Auswahl
    st.configure("TEntry", fieldbackground=pal["input"], foreground=pal["fg"],
                 insertcolor=pal["fg"], bordercolor=pal["border"], lightcolor=pal["border"],
                 darkcolor=pal["border"], padding=(6, 4))
    st.map("TEntry",
           fieldbackground=[("disabled", pal["surface_alt"])],
           foreground=[("disabled", pal["muted"])],
           bordercolor=[("focus", pal["accent"])])

    st.configure("TCombobox", fieldbackground=pal["input"], background=pal["surface_alt"],
                 foreground=pal["fg"], arrowcolor=pal["fg_sub"], bordercolor=pal["border"],
                 padding=(6, 4))
    st.map("TCombobox",
           fieldbackground=[("readonly", pal["input"]), ("disabled", pal["surface_alt"])],
           foreground=[("readonly", pal["fg"]), ("disabled", pal["muted"])],
           background=[("active", pal["hover"])],
           bordercolor=[("focus", pal["accent"])])

    st.configure("TSpinbox", fieldbackground=pal["input"], background=pal["surface_alt"],
                 foreground=pal["fg"], arrowcolor=pal["fg_sub"], bordercolor=pal["border"],
                 padding=(5, 3))
    st.map("TSpinbox",
           fieldbackground=[("disabled", pal["surface_alt"])],
           foreground=[("disabled", pal["muted"])],
           bordercolor=[("focus", pal["accent"])])

    st.configure("TCheckbutton", background=pal["bg"], foreground=pal["fg"],
                 indicatorbackground=pal["input"], indicatorforeground=pal["accent"],
                 indicatorcolor=pal["input"], padding=(2, 2))
    st.map("TCheckbutton",
           background=[("active", pal["bg"])],
           indicatorcolor=[("selected", pal["accent"]), ("active", pal["hover"])],
           foreground=[("disabled", pal["muted"])])
    st.configure("Card.TCheckbutton", background=pal["surface"], foreground=pal["fg"],
                 indicatorbackground=pal["input"], indicatorforeground=pal["accent"],
                 indicatorcolor=pal["input"], padding=(2, 2))
    st.map("Card.TCheckbutton",
           background=[("active", pal["surface"])],
           indicatorcolor=[("selected", pal["accent"]), ("active", pal["hover"])],
           foreground=[("disabled", pal["muted"])])

    st.configure("TRadiobutton", background=pal["bg"], foreground=pal["fg"],
                 indicatorbackground=pal["input"], indicatorcolor=pal["input"], padding=(2, 2))
    st.map("TRadiobutton",
           background=[("active", pal["bg"])],
           indicatorcolor=[("selected", pal["accent"]), ("active", pal["hover"])],
           foreground=[("disabled", pal["muted"])])
    st.configure("Card.TRadiobutton", background=pal["surface"], foreground=pal["fg"],
                 indicatorbackground=pal["input"], indicatorcolor=pal["input"], padding=(2, 2))
    st.map("Card.TRadiobutton",
           background=[("active", pal["surface"])],
           indicatorcolor=[("selected", pal["accent"]), ("active", pal["hover"])],
           foreground=[("disabled", pal["muted"])])

    # Sub-Notebook (im VDO-Tacho-Tab)
    st.configure("TNotebook", background=pal["bg"], borderwidth=0, tabmargins=(0, 0, 0, 4))
    st.configure("TNotebook.Tab", background=pal["surface"], foreground=pal["fg_sub"],
                 bordercolor=pal["border"], padding=(int(round(14 * scale)), int(round(7 * scale))),
                 font=(fam, sz, "bold"))
    st.map("TNotebook.Tab",
           background=[("selected", pal["accent"]), ("active", pal["hover"])],
           foreground=[("selected", pal["accent_fg"]), ("active", pal["fg"])])

    # Tabellen (Treeview)
    row_h = max(22, int(round(26 * scale)))
    st.configure("Treeview", background=pal["input"], fieldbackground=pal["input"],
                 foreground=pal["fg"], bordercolor=pal["border"], rowheight=row_h, font=(fam, sz))
    st.configure("Treeview.Heading", background=pal["surface_alt"], foreground=pal["fg"],
                 bordercolor=pal["border"], relief="flat", padding=(6, 5), font=(fam, sz_sm, "bold"))
    st.map("Treeview",
           background=[("selected", pal["select_bg"])],
           foreground=[("selected", pal["select_fg"])])
    st.map("Treeview.Heading", background=[("active", pal["hover"])])

    # Fortschritt, Slider & Scrollbar
    st.configure("TProgressbar", background=pal["accent"], troughcolor=pal["input"],
                 bordercolor=pal["border"], lightcolor=pal["accent"], darkcolor=pal["accent"], thickness=10)
    st.configure("TScale", background=pal["bg"], troughcolor=pal["input"], bordercolor=pal["border"])
    st.configure("Card.TScale", background=pal["surface"], troughcolor=pal["input"], bordercolor=pal["border"])
    st.configure("TScrollbar", background=pal["surface_alt"], troughcolor=pal["bg"],
                 bordercolor=pal["bg"], arrowcolor=pal["fg_sub"], gripcount=0, width=11)
    st.map("TScrollbar", background=[("active", pal["hover"])])

    pal_out = dict(pal)
    pal_out["font_family"] = fam
    pal_out["mono_family"] = mono
    pal_out["font_size"] = sz
    pal_out["mono_size"] = sz_mo
    pal_out["scale"] = scale
    pal_out["icon_px"] = max(14, int(round(17 * scale)))
    return pal_out


def sync_card_backgrounds(widget, pal: dict):
    """Setzt Labels/Frames/Checkbuttons innerhalb von LabelFrames passend auf die Kartenfarbe (surface)."""
    _LBL_MAP = {
        "": "Surface.TLabel",
        "Surface.TLabel": "Surface.TLabel",
        "Hint.TLabel": "Card.Hint.TLabel",
        "Warn.TLabel": "Card.Warn.TLabel",
        "Danger.TLabel": "Card.Danger.TLabel",
        "Ok.TLabel": "Card.Ok.TLabel",
        "Head.TLabel": "Card.Head.TLabel",
    }

    def _walk(w, in_card: bool):
        cls = w.winfo_class()
        now_card = in_card or cls in ("TLabelframe", "Labelframe")
        if in_card:
            try:
                cur_st = str(w.cget("style")) if hasattr(w, "cget") and cls.startswith("T") else ""
                if cls == "TFrame" and not cur_st:
                    w.configure(style="Surface.TFrame")
                elif cls == "TLabel" and cur_st in _LBL_MAP:
                    w.configure(style=_LBL_MAP[cur_st])
                elif cls == "TCheckbutton" and not cur_st:
                    w.configure(style="Card.TCheckbutton")
                elif cls == "TRadiobutton" and not cur_st:
                    w.configure(style="Card.TRadiobutton")
                elif cls == "TScale" and not cur_st:
                    w.configure(style="Card.TScale")
            except tk.TclError:
                pass
        for ch in w.winfo_children():
            _walk(ch, now_card)

    _walk(widget, False)


class ScrollFrame(ttk.Frame):
    """Responsiver, vertikal scrollbarer Inhaltsbereich (verhindert Abschneiden bei kleinem Display / Zoom)."""

    def __init__(self, master, bg: str = "#111318", padding=(12, 10)):
        super().__init__(master)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_yscroll)
        self.vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.inner = ttk.Frame(self.canvas, padding=padding)
        self._win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._sync_size)
        self.canvas.bind("<Configure>", self._sync_size)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)

    def set_bg(self, bg: str):
        self.canvas.configure(bg=bg)

    def _on_yscroll(self, lo, hi):
        self.vsb.set(lo, hi)
        if float(lo) <= 0.0 and float(hi) >= 1.0:
            self.vsb.pack_forget()
        elif not self.vsb.winfo_ismapped():
            self.vsb.pack(side="right", fill="y", before=self.canvas)

    def _sync_size(self, _e=None):
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        req_h = self.inner.winfo_reqheight()
        h = max(req_h, ch)
        self.canvas.itemconfigure(self._win_id, width=cw, height=h)
        self.canvas.configure(scrollregion=(0, 0, cw, h))

    def _on_wheel(self, e):
        if self.vsb.winfo_ismapped():
            if getattr(e, "num", None) == 4:
                self.canvas.yview_scroll(-3, "units")
            elif getattr(e, "num", None) == 5:
                self.canvas.yview_scroll(3, "units")
            elif getattr(e, "delta", 0):
                self.canvas.yview_scroll(int(-1 * (e.delta / 120)) * 3, "units")

    def _bind_wheel(self, _e=None):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        self.canvas.bind_all("<Button-4>", self._on_wheel)
        self.canvas.bind_all("<Button-5>", self._on_wheel)

    def _unbind_wheel(self, _e=None):
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")


class SidebarNav:
    """Vertikale Icon-Sidebar + Seitenstapel mit 100%-kompatibler .select(i) / .index('current')-API."""

    def __init__(self, parent, icons, pal: dict, on_change=None):
        self.icons = icons
        self.pal = pal
        self.on_change = on_change
        self.items = []       # list of dicts: title, subtitle, icon, page_scroll, inner, row_widgets
        self._current = 0

        self.root = ttk.Frame(parent)
        self.root.pack(fill="both", expand=True)

        w_sb = max(175, int(round(212 * pal.get("scale", 1.0))))
        self.sidebar = tk.Frame(self.root, bg=pal["sidebar"], width=w_sb, highlightthickness=0)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        # Feine Trennlinie zwischen Sidebar und Arbeitsbereich
        self.sep = tk.Frame(self.root, bg=pal["border_soft"], width=1)
        self.sep.pack(side="left", fill="y")

        # Rechter Arbeitsbereich (Seiten-Kopf + Scroll-Inhalt)
        self.stage = ttk.Frame(self.root)
        self.stage.pack(side="left", fill="both", expand=True)

        self.page_hdr = ttk.Frame(self.stage, padding=(14, 10, 14, 4))
        self.page_hdr.pack(fill="x")
        self.page_icon_lbl = ttk.Label(self.page_hdr)
        self.page_icon_lbl.pack(side="left", padx=(0, 8))
        tf = ttk.Frame(self.page_hdr)
        tf.pack(side="left", fill="x", expand=True)
        self.page_title_lbl = ttk.Label(tf, text="", style="PageTitle.TLabel")
        self.page_title_lbl.pack(anchor="w")
        self.page_sub_lbl = ttk.Label(tf, text="", style="PageSub.TLabel")
        self.page_sub_lbl.pack(anchor="w")
        ttk.Separator(self.stage, orient="horizontal").pack(fill="x", padx=14, pady=(2, 0))

        self.stack = ttk.Frame(self.stage)
        self.stack.pack(fill="both", expand=True)

        # Navigations-Abschnitts-Ueberschrift in der Sidebar
        self.nav_hdr = tk.Label(
            self.sidebar, text="MODULE", bg=pal["sidebar"], fg=pal["muted"],
            font=(pal["font_family"], max(7, pal["font_size"] - 2), "bold"), anchor="w", padx=16, pady=10,
        )
        self.nav_hdr.pack(fill="x")

    def add_page(self, title: str, subtitle: str, icon_name: str, scrollable: bool = True):
        idx = len(self.items)
        pal = self.pal
        # Sidebar-Eintrag: linker Akzentbalken + Icon + Titel/Untertitel
        row = tk.Frame(self.sidebar, bg=pal["sidebar"], cursor="hand2")
        row.pack(fill="x", padx=8, pady=2)
        bar = tk.Frame(row, bg=pal["sidebar"], width=3)
        bar.pack(side="left", fill="y", pady=4)
        body = tk.Frame(row, bg=pal["sidebar"], padx=10, pady=8)
        body.pack(side="left", fill="both", expand=True)

        ic_lbl = tk.Label(body, bg=pal["sidebar"], bd=0)
        ic_lbl.pack(side="left", padx=(0, 10))
        tx = tk.Frame(body, bg=pal["sidebar"])
        tx.pack(side="left", fill="x", expand=True)
        t_lbl = tk.Label(tx, text=title, bg=pal["sidebar"], fg=pal["fg_sub"],
                         font=(pal["font_family"], pal["font_size"], "bold"), anchor="w")
        t_lbl.pack(fill="x")
        s_lbl = tk.Label(tx, text=subtitle, bg=pal["sidebar"], fg=pal["muted"],
                         font=(pal["font_family"], max(7, pal["font_size"] - 2)), anchor="w")
        s_lbl.pack(fill="x")

        for w in (row, bar, body, ic_lbl, tx, t_lbl, s_lbl):
            w.bind("<Button-1>", lambda _e, i=idx: self.select(i))
            w.bind("<Enter>", lambda _e, i=idx: self._hover(i, True))
            w.bind("<Leave>", lambda _e, i=idx: self._hover(i, False))

        if scrollable:
            sf = ScrollFrame(self.stack, bg=pal["bg"], padding=(14, 10))
            container, inner = sf, sf.inner
        else:
            container = ttk.Frame(self.stack, padding=(14, 10))
            inner = container

        self.items.append({
            "title": title, "subtitle": subtitle, "icon": icon_name,
            "row": row, "bar": bar, "body": body, "ic_lbl": ic_lbl,
            "tx": tx, "t_lbl": t_lbl, "s_lbl": s_lbl,
            "container": container, "inner": inner, "scrollable": scrollable,
        })
        self._paint_item(idx, active=(idx == self._current), hover=False)
        if idx == 0:
            self.select(0)
        return inner

    def _paint_item(self, idx: int, active: bool, hover: bool):
        it = self.items[idx]
        pal = self.pal
        bg = pal["surface_alt"] if active else (pal["hover"] if hover else pal["sidebar"])
        fg_t = pal["fg"] if (active or hover) else pal["fg_sub"]
        fg_s = pal["fg_sub"] if active else pal["muted"]
        bar_col = pal["accent"] if active else bg
        ic_col = pal["accent"] if active else (pal["fg"] if hover else pal["fg_sub"])
        icon = self.icons.get(it["icon"], size=pal["icon_px"], color=ic_col)
        it["ic_lbl"].configure(image=icon, bg=bg)
        it["ic_lbl"]._img = icon
        for w in (it["row"], it["body"], it["tx"]):
            w.configure(bg=bg)
        it["bar"].configure(bg=bar_col)
        it["t_lbl"].configure(bg=bg, fg=fg_t)
        it["s_lbl"].configure(bg=bg, fg=fg_s)

    def _hover(self, idx: int, entering: bool):
        if idx != self._current:
            self._paint_item(idx, active=False, hover=entering)

    def select(self, idx: int):
        if not self.items:
            return
        idx = max(0, min(len(self.items) - 1, int(idx)))
        prev = self._current
        self._current = idx
        for i, it in enumerate(self.items):
            if i == idx:
                it["container"].pack(fill="both", expand=True)
            else:
                it["container"].pack_forget()
        if prev != idx and 0 <= prev < len(self.items):
            self._paint_item(prev, active=False, hover=False)
        self._paint_item(idx, active=True, hover=False)
        cur = self.items[idx]
        ic = self.icons.get(cur["icon"], size=int(round(self.pal["icon_px"] * 1.25)), color=self.pal["accent"])
        self.page_icon_lbl.configure(image=ic)
        self.page_icon_lbl._img = ic
        self.page_title_lbl.configure(text=cur["title"])
        self.page_sub_lbl.configure(text=cur["subtitle"])
        if callable(self.on_change):
            self.on_change(idx)

    def index(self, which="current") -> int:
        return self._current
