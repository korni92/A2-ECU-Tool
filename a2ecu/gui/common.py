"""Gemeinsame GUI-Bausteine, Uebersetzung, Eingabepruefung und Basis-Dialoge."""
import os
import re
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from a2ecu import pfade, sprache
from a2ecu.sprache import T

MONO = ("Consolas", 9) if os.name == "nt" else ("Monospace", 9)
NAME_RE = re.compile(r"[A-Za-z0-9_.-]+")
HEX_RE = re.compile(r"(0x)?[0-9A-Fa-f]+")

BOOT_HINWEIS = (
    "Bootmode starten: Steuergeraet stromlos, Pin 24 des Flash ueber 1 kOhm auf Masse bruecken, "
    "Strom einschalten und die Bruecke halten, bis der Bootmode laeuft. Danach kann die Bruecke weg; "
    "mehrere Bootmode-Aktionen nacheinander gehen bis zum naechsten Neustart."
)


def werkstatt_root():
    return pfade.werkstatt_standard()


class mb:
    """messagebox mit Uebersetzung von Titel und Text."""
    @staticmethod
    def _t(args, kw):
        args = [T(a) if isinstance(a, str) else a for a in args]
        for k in ("title", "message", "detail"):
            if k in kw:
                kw[k] = T(kw[k])
        return args, kw

    @staticmethod
    def askyesno(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.askyesno(*a, **kw)

    @staticmethod
    def askyesnocancel(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.askyesnocancel(*a, **kw)

    @staticmethod
    def showerror(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.showerror(*a, **kw)

    @staticmethod
    def showwarning(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.showwarning(*a, **kw)

    @staticmethod
    def showinfo(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.showinfo(*a, **kw)

    @staticmethod
    def askretrycancel(*a, **kw):
        a, kw = mb._t(a, kw)
        return messagebox.askretrycancel(*a, **kw)


def ask_open(**kw):
    if "title" in kw:
        kw["title"] = T(kw["title"])
    return filedialog.askopenfilename(**kw)


def ask_save(**kw):
    if "title" in kw:
        kw["title"] = T(kw["title"])
    return filedialog.asksaveasfilename(**kw)


# Reload-sichere Uebersetzung fuer dynamische ttk.Label.config(text=...)
_label_configure = getattr(ttk.Label, "_a2_orig_configure", ttk.Label.configure)
ttk.Label._a2_orig_configure = _label_configure


def _label_cfg(self, cnf=None, **kw):
    if isinstance(kw.get("text"), str):
        kw["text"] = T(kw["text"])
    return _label_configure(self, cnf, **kw)


ttk.Label.configure = ttk.Label.config = _label_cfg


def uebersetze(w):
    """Alle festen Beschriftungen eines Fensters in die aktuelle Sprache (rekursiv)."""
    if sprache.aktuell() == "de":
        return
    try:
        t = w.cget("text")
        if isinstance(t, str) and t.strip():
            w.configure(text=T(t))
    except tk.TclError:
        pass
    if isinstance(w, ttk.Treeview):
        for c in ("#0",) + tuple(w["columns"]):
            try:
                h = w.heading(c, "text")
                if h:
                    w.heading(c, text=T(h))
            except tk.TclError:
                pass
    if isinstance(w, ttk.Notebook):
        for tab in w.tabs():
            txt = w.tab(tab, "text")
            w.tab(tab, text=f"  {T(txt.strip())}  ")
    if isinstance(w, tk.Menu):
        end = w.index("end")
        for i in range(0 if end is None else end + 1):
            try:
                w.entryconfigure(i, label=T(w.entrycget(i, "label")))
            except tk.TclError:
                pass
    if isinstance(w, ttk.Menubutton):
        try:
            uebersetze(w.nametowidget(w["menu"]))
        except (tk.TclError, KeyError):
            pass
    for c in w.winfo_children():
        uebersetze(c)


# --------------------------------------------------------------------------- Eingabepruefung

def parse_int(text):
    t = text.strip()
    if not t:
        raise ValueError("leer")
    if not re.fullmatch(r"0x[0-9A-Fa-f]+|\d+", t):
        raise ValueError(f"'{t}' ist keine Zahl (hex mit 0x, z.B. 0x57EB5)")
    return int(t, 0)


def parse_bytes(text):
    parts = [p for p in re.split(r"[\s,]+", text.strip()) if p]
    if not parts:
        raise ValueError("keine Werte")
    out = []
    for p in parts:
        if not HEX_RE.fullmatch(p):
            raise ValueError(f"'{p}' ist kein Hex-Byte")
        v = int(p, 16)
        if v > 0xFF:
            raise ValueError(f"'{p}' ist groesser als ein Byte")
        out.append(v)
    return out


def cs_text(st):
    c = st.get("pruefsumme") or {}
    if "ok" in c:
        t = {True: "stimmt", False: "FALSCH", None: "nicht pruefbar"}[c["ok"]]
    else:
        t = c.get("status", "-")
    if st.get("bootbereich_abweichend"):
        t += ", BOOT geaendert"
    return t


def zeilen_zerlegen(buf, ende=False):
    out = []
    while True:
        i = min((x for x in (buf.find(b"\n"), buf.find(b"\r")) if x >= 0), default=-1)
        if i < 0:
            break
        if buf[i:i + 1] == b"\r":
            if i + 1 == len(buf) and not ende:
                break
            if buf[i + 1:i + 2] == b"\n":
                out.append(("line", buf[:i]))
                buf = buf[i + 2:]
                continue
            out.append(("cr", buf[:i]))
        else:
            out.append(("line", buf[:i]))
        buf = buf[i + 1:]
    if ende and buf:
        out.append(("line", buf))
        buf = b""
    out.append(("rest", buf))
    return out


def check_range(profile, adr, n, boot_ok=False):
    base = profile.image_base
    off = adr - base if adr >= base else adr
    if off < 0 or off + n > profile.image_size:
        return off, f"ausserhalb des Images (0x{base:06X}-0x{base + profile.image_size - 1:06X})"
    ps, pe = profile.protected[0] - base, profile.protected[1] - base
    if not boot_ok and not (off + n - 1 < ps or off > pe):
        return off, f"im geschuetzten Bootbereich 0x{profile.protected[0]:06X}-0x{profile.protected[1]:06X}"
    return off, None


# --------------------------------------------------------------------------- Basis-Dialoge

class Dialog(tk.Toplevel):
    def __init__(self, master, title, *, width=None, height=None, resizable=None):
        super().__init__(master)
        self.title(T(title))
        self.transient(master)
        if resizable is None:
            self.resizable(True, bool(height))
        elif isinstance(resizable, tuple):
            self.resizable(bool(resizable[0]), bool(resizable[1]))
        else:
            self.resizable(bool(resizable), bool(resizable))
        if width and height:
            self.geometry(f"{int(width)}x{int(height)}")
        pal = getattr(master, "palette", None)
        if pal:
            self.configure(bg=pal["bg"])
        self.result = None
        self.body = ttk.Frame(self, padding=12)
        self.body.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda e: self.destroy())

    def buttons(self, ok_text="OK"):
        f = ttk.Frame(self, padding=(12, 0, 12, 12))
        f.pack(fill="x")
        self.ok_btn = ttk.Button(f, text=ok_text, style="Accent.TButton", command=self.on_ok)
        self.ok_btn.pack(side="right")
        ttk.Button(f, text="Abbrechen", command=self.destroy).pack(side="right", padx=6)

    def run(self):
        uebersetze(self)
        self.grab_set()
        self.wait_window()
        return self.result


class ConfirmWordDialog(Dialog):
    def __init__(self, master, title, text, word):
        super().__init__(master, title)
        self.word = word
        ttk.Label(self.body, text=text, justify="left", wraplength=520).pack(anchor="w")
        ttk.Label(self.body, text=f"\nZum Fortfahren '{word}' eintippen:").pack(anchor="w")
        self.v = tk.StringVar()
        e = ttk.Entry(self.body, textvariable=self.v, width=20)
        e.pack(anchor="w")
        e.focus_set()
        self.buttons("Starten")
        self.ok_btn.state(["disabled"])
        self.v.trace_add("write", lambda *a: self.ok_btn.state(["!disabled"] if self.v.get() == word else ["disabled"]))

    def on_ok(self):
        self.result = self.v.get() == self.word
        self.destroy()


class EnvDialog(Dialog):
    def __init__(self, master, pkt):
        super().__init__(master, "Umgebung")
        tv = ttk.Treeview(self.body, columns=("status", "text", "wofuer", "abhilfe"), show="tree headings", height=12)
        for c, t, w in (("#0", "Punkt", 150), ("status", "Status", 60), ("text", "Befund", 260),
                        ("wofuer", "gebraucht fuer", 200), ("abhilfe", "Abhilfe", 320)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor="w")
        pal = getattr(master, "palette", None) or {"danger": "#ef4444", "warn": "#f59e0b", "ok": "#22c55e"}
        tv.tag_configure("fehlt", foreground=pal["danger"])
        tv.tag_configure("warn", foreground=pal["warn"])
        tv.tag_configure("ok", foreground=pal["ok"])
        for p in pkt:
            tv.insert("", "end", text=T(p.name), values=(T(p.status), T(p.text), T(p.wofuer),
                                                         "" if p.status == "ok" else T(p.abhilfe)),
                      tags=(p.status,))
        tv.pack(fill="both", expand=True)
        self.resizable(True, True)
        self.geometry("1150x340")
        f = ttk.Frame(self, padding=(10, 0, 10, 10))
        f.pack(fill="x")
        ttk.Button(f, text="Schliessen", command=self.destroy).pack(side="right")
        uebersetze(self)


def btn_icon(app, btn, name: str, accent: bool = False):
    """Weist einem ttk.Button sauber ein Open-Source-Lucide-Icon (und optional Accent-Stil) zu."""
    icons = getattr(app, "icons", None)
    pal = getattr(app, "palette", None)
    if accent:
        try:
            btn.configure(style="Accent.TButton")
        except tk.TclError:
            pass
    if icons is not None and pal is not None:
        col = pal["accent_fg"] if accent else pal["fg"]
        ic = icons.get(name, size=max(13, pal.get("icon_px", 16) - 2), color=col)
        txt = str(btn.cget("text"))
        if txt and not txt.startswith(" "):
            txt = " " + txt
        btn.configure(text=txt, image=ic, compound="left")
        btn._img = ic
    return btn


def zeile(parent, r, text, cmd, desc="", width=24):
    b = ttk.Button(parent, text=text, command=cmd, width=width)
    b.grid(row=r, column=0, sticky="w", pady=2)
    if desc:
        ttk.Label(parent, text=desc, style="Hint.TLabel", wraplength=440,
                  justify="left").grid(row=r, column=1, sticky="w", padx=(10, 0))
    return b
