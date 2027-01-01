"""Open-Source Vektor-Icon-Engine auf Basis von Lucide Icons (ISC-Lizenz, https://lucide.dev).

Rendert gestochen scharfe 24x24-Vektor-Icons in beliebiger Groesse und Farbe (HiDPI- & Theme-faehig).
Nutzt Pillow (4x-Supersampling + LANCZOS -> PNG-Bytes direkt an tk.PhotoImage, ohne PIL.ImageTk-Abhaengigkeit)
und faellt ohne Pillow sauber auf einen reinen Python-PhotoImage-Renderer zurueck (0 Pflicht-Zusatzpakete).
"""
import base64
import io
import math
import tkinter as tk

try:
    from PIL import Image, ImageDraw
    _HAS_PIL = True
except Exception:
    _HAS_PIL = False


# Authentische Lucide-Vektorgeometrie (24x24 ViewBox, Strichstaerke 2.0, ISC-Lizenz: https://lucide.dev)
# Primitiven:
#   ("line", x1, y1, x2, y2)
#   ("poly", [(x, y), ...], closed_bool)
#   ("circle", cx, cy, r)
#   ("arc", x0, y0, x1, y1, start_deg, end_deg)  (0=rechts, Uhrzeigersinn wie PIL)
#   ("rect", x0, y0, x1, y1, radius)
LUCIDE_ICONS = {
    "activity": [
        ("poly", [(2, 12), (6, 12), (9, 3), (15, 21), (18, 12), (22, 12)], False),
    ],
    "download": [
        ("poly", [(21, 15), (21, 19), (19.5, 20.5), (4.5, 20.5), (3, 19), (3, 15)], False),
        ("poly", [(7, 10), (12, 15), (17, 10)], False),
        ("line", 12, 15, 12, 3),
    ],
    "zap": [
        ("poly", [(13, 2), (3, 14), (12, 14), (11, 22), (21, 10), (12, 10)], True),
    ],
    "wrench": [
        ("poly", [(14.7, 6.3), (17.7, 9.3), (20.8, 6.2), (21.5, 9.5), (18.5, 13.5), (14.5, 13.5),
                  (7, 21), (4, 21), (3, 20), (3, 17), (10.5, 9.5), (10.5, 5.5), (14.5, 2.5), (17.8, 3.2)], True),
    ],
    "key-round": [
        ("circle", 7.5, 15.5, 4.5),
        ("line", 10.8, 12.2, 21, 2),
        ("line", 18, 5, 21, 8),
        ("line", 15, 8, 17.5, 10.5),
    ],
    "gauge": [
        ("arc", 2, 2, 22, 22, 145, 395),
        ("line", 12, 14, 16.5, 9.5),
        ("circle", 12, 14, 1.5),
    ],
    "cpu": [
        ("rect", 5, 5, 19, 19, 2),
        ("rect", 9, 9, 15, 15, 1),
        ("line", 9, 2, 9, 5), ("line", 15, 2, 15, 5),
        ("line", 9, 19, 9, 22), ("line", 15, 19, 15, 22),
        ("line", 2, 9, 5, 9), ("line", 2, 15, 5, 15),
        ("line", 19, 9, 22, 9), ("line", 19, 15, 22, 15),
    ],
    "plug": [
        ("line", 12, 22, 12, 17),
        ("line", 9, 8, 9, 2),
        ("line", 15, 8, 15, 2),
        ("poly", [(6, 8), (18, 8), (18, 12), (15, 17), (9, 17), (6, 12)], True),
    ],
    "refresh-cw": [
        ("arc", 3, 3, 21, 21, 200, 340),
        ("poly", [(21, 3), (21, 8), (16, 8)], False),
        ("arc", 3, 3, 21, 21, 20, 160),
        ("poly", [(3, 21), (3, 16), (8, 16)], False),
    ],
    "sliders": [
        ("line", 4, 21, 4, 14), ("line", 4, 10, 4, 3),
        ("line", 12, 21, 12, 12), ("line", 12, 8, 12, 3),
        ("line", 20, 21, 20, 16), ("line", 20, 12, 20, 3),
        ("line", 2, 14, 6, 14), ("line", 10, 8, 14, 8), ("line", 18, 16, 22, 16),
    ],
    "sun": [
        ("circle", 12, 12, 4),
        ("line", 12, 2, 12, 4), ("line", 12, 20, 12, 22),
        ("line", 4.9, 4.9, 6.3, 6.3), ("line", 17.7, 17.7, 19.1, 19.1),
        ("line", 2, 12, 4, 12), ("line", 20, 12, 22, 12),
        ("line", 6.3, 17.7, 4.9, 19.1), ("line", 19.1, 4.9, 17.7, 6.3),
    ],
    "moon": [
        ("arc", 3, 3, 21, 21, 15, 255),
        ("arc", 8, 2, 22, 16, 85, 195),
    ],
    "shield-check": [
        ("poly", [(12, 2), (20, 5), (20, 11.5), (17.5, 17), (12, 22), (6.5, 17), (4, 11.5), (4, 5)], True),
        ("poly", [(9, 12), (11, 14), (15.5, 9.5)], False),
    ],
    "terminal": [
        ("poly", [(4, 17), (10, 11), (4, 5)], False),
        ("line", 12, 19, 20, 19),
    ],
    "folder-open": [
        ("poly", [(3, 19), (3, 6), (5, 4), (9.5, 4), (11.5, 6.5), (19, 6.5), (20, 8), (20, 10)], False),
        ("poly", [(3, 19), (6, 10.5), (21.5, 10.5), (18.5, 19)], True),
    ],
    "save": [
        ("poly", [(4, 3), (17, 3), (21, 7), (21, 20), (19.5, 21), (4.5, 21), (3, 20), (3, 4.5)], True),
        ("rect", 7, 13, 17, 21, 0),
        ("rect", 7, 3, 15, 8, 0),
    ],
    "play": [
        ("poly", [(6, 4), (20, 12), (6, 20)], True),
    ],
    "power": [
        ("line", 12, 2, 12, 12),
        ("arc", 4, 4, 20, 20, -45, 225),
    ],
    "box": [
        ("poly", [(12, 2), (21, 7), (21, 17), (12, 22), (3, 17), (3, 7)], True),
        ("poly", [(3, 7), (12, 12), (21, 7)], False),
        ("line", 12, 12, 12, 22),
    ],
    "sparkles": [
        ("poly", [(12, 2), (14, 9), (21, 11), (14, 13), (12, 20), (10, 13), (3, 11), (10, 9)], True),
        ("line", 19, 3, 19, 7), ("line", 17, 5, 21, 5),
    ],
    "rotate-ccw": [
        ("arc", 3, 3, 21, 21, -45, 210),
        ("poly", [(3, 3), (3, 9), (9, 9)], False),
    ],
    "git-compare": [
        ("circle", 18, 18, 3), ("circle", 6, 6, 3),
        ("poly", [(13, 6), (18, 6), (18, 15)], False),
        ("poly", [(11, 18), (6, 18), (6, 9)], False),
    ],
    "trash-2": [
        ("line", 3, 6, 21, 6),
        ("poly", [(8, 6), (9, 3), (15, 3), (16, 6)], False),
        ("poly", [(19, 6), (18, 20), (16.5, 21), (7.5, 21), (6, 20), (5, 6)], False),
        ("line", 10, 11, 10, 17), ("line", 14, 11, 14, 17),
    ],
    "plus": [
        ("line", 12, 5, 12, 19),
        ("line", 5, 12, 19, 12),
    ],
    "chevron-down": [
        ("poly", [(6, 9), (12, 15), (18, 9)], False),
    ],
    "chevron-up": [
        ("poly", [(18, 15), (12, 9), (6, 15)], False),
    ],
    "zoom-in": [
        ("circle", 11, 11, 7),
        ("line", 21, 21, 16.2, 16.2),
        ("line", 11, 8, 11, 14), ("line", 8, 11, 14, 11),
    ],
    "search": [
        ("circle", 11, 11, 7.5),
        ("line", 21, 21, 16.65, 16.65),
    ],
    "check": [
        ("poly", [(4, 12), (9.5, 17.5), (20, 6.5)], False),
    ],
}


def _hex_to_rgba(col: str) -> tuple:
    s = col.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)


def _render_pil_png(name: str, size: int, color: str, stroke: float = 2.0) -> bytes:
    ss = 4
    dim = max(8, int(size)) * ss
    sc = dim / 24.0
    w = max(2, int(round(stroke * sc)))
    rgba = _hex_to_rgba(color)
    im = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def _cap(x, y):
        r = w / 2.0
        d.ellipse((x - r, y - r, x + r, y + r), fill=rgba)

    for item in LUCIDE_ICONS.get(name, ()):
        kind = item[0]
        if kind == "line":
            x1, y1, x2, y2 = item[1] * sc, item[2] * sc, item[3] * sc, item[4] * sc
            d.line((x1, y1, x2, y2), fill=rgba, width=w)
            _cap(x1, y1)
            _cap(x2, y2)
        elif kind == "poly":
            pts = [(x * sc, y * sc) for x, y in item[1]]
            closed = item[2]
            if closed:
                pts = pts + [pts[0]]
            d.line(pts, fill=rgba, width=w, joint="curve")
            for px, py in pts:
                _cap(px, py)
        elif kind == "circle":
            cx, cy, r = item[1] * sc, item[2] * sc, item[3] * sc
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=rgba, width=w)
        elif kind == "arc":
            x0, y0, x1, y1, a0, a1 = item[1] * sc, item[2] * sc, item[3] * sc, item[4] * sc, item[5], item[6]
            d.arc((x0, y0, x1, y1), start=a0, end=a1, fill=rgba, width=w)
        elif kind == "rect":
            x0, y0, x1, y1, rad = item[1] * sc, item[2] * sc, item[3] * sc, item[4] * sc, item[5] * sc
            if rad > 0:
                d.rounded_rectangle((x0, y0, x1, y1), radius=rad, outline=rgba, width=w)
            else:
                d.rectangle((x0, y0, x1, y1), outline=rgba, width=w)

    out_im = im.resize((size, size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out_im.save(buf, format="PNG")
    return buf.getvalue()


def _render_fallback_photo(master, name: str, size: int, color: str) -> tk.PhotoImage:
    """Reiner Stdlib-Vektor-Fallback ohne Pillow (zeichnet direkt in tk.PhotoImage)."""
    img = tk.PhotoImage(master=master, width=size, height=size)
    sc = size / 24.0

    def _dot(x, y):
        ix, iy = int(round(x)), int(round(y))
        for dx in (0, 1):
            for dy in (0, 1):
                px, py = ix + dx, iy + dy
                if 0 <= px < size and 0 <= py < size:
                    img.put(color, (px, py))

    def _seg(x1, y1, x2, y2):
        n = max(1, int(math.hypot(x2 - x1, y2 - y1) * 1.5))
        for i in range(n + 1):
            t = i / n
            _dot(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)

    for item in LUCIDE_ICONS.get(name, ()):
        kind = item[0]
        if kind == "line":
            _seg(item[1] * sc, item[2] * sc, item[3] * sc, item[4] * sc)
        elif kind == "poly":
            pts = item[1] + ([item[1][0]] if item[2] else [])
            for a, b in zip(pts, pts[1:]):
                _seg(a[0] * sc, a[1] * sc, b[0] * sc, b[1] * sc)
        elif kind == "circle":
            cx, cy, r = item[1] * sc, item[2] * sc, item[3] * sc
            steps = max(16, int(r * 6))
            for i in range(steps):
                a = 2 * math.pi * i / steps
                _dot(cx + r * math.cos(a), cy + r * math.sin(a))
        elif kind == "arc":
            cx = (item[1] + item[3]) * 0.5 * sc
            cy = (item[2] + item[4]) * 0.5 * sc
            rx = (item[3] - item[1]) * 0.5 * sc
            ry = (item[4] - item[2]) * 0.5 * sc
            a0, a1 = item[5], item[6]
            steps = max(16, int(abs(a1 - a0) / 8))
            for i in range(steps + 1):
                a = math.radians(a0 + (a1 - a0) * i / steps)
                _dot(cx + rx * math.cos(a), cy + ry * math.sin(a))
        elif kind == "rect":
            x0, y0, x1, y1 = item[1] * sc, item[2] * sc, item[3] * sc, item[4] * sc
            _seg(x0, y0, x1, y0); _seg(x1, y0, x1, y1); _seg(x1, y1, x0, y1); _seg(x0, y1, x0, y0)
    return img


class IconBank:
    """Cached, theme- und zoom-faehiger Icon-Provider fuer ein Tk-Hauptfenster."""

    def __init__(self, master):
        self.master = master
        self._cache = {}

    def clear(self):
        self._cache.clear()

    def get(self, name: str, size: int = 16, color: str = "#f0f3f8", stroke: float = 2.0) -> tk.PhotoImage:
        key = (name, int(size), color, round(stroke, 2))
        img = self._cache.get(key)
        if img is not None:
            return img
        if _HAS_PIL:
            png = _render_pil_png(name, int(size), color, stroke=stroke)
            img = tk.PhotoImage(master=self.master, data=base64.b64encode(png).decode("ascii"))
        else:
            img = _render_fallback_photo(self.master, name, int(size), color)
        self._cache[key] = img
        return img

    def brand_badge(self, size: int = 28, accent: str = "#e63946", fg: str = "#ffffff") -> tk.PhotoImage:
        """Rundes Audi-Cockpit-Emblem fuer Kopfzeile / Sidebar."""
        key = ("__brand__", int(size), accent, fg)
        if key in self._cache:
            return self._cache[key]
        if _HAS_PIL:
            ss = 4
            dim = size * ss
            im = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((0, 0, dim - 1, dim - 1), radius=int(dim * 0.24), fill=_hex_to_rgba(accent))
            sc = dim / 24.0
            w = max(2, int(round(2.2 * sc)))
            fcol = _hex_to_rgba(fg)
            d.arc((4 * sc, 4 * sc, 20 * sc, 20 * sc), start=145, end=395, fill=fcol, width=w)
            d.line((12 * sc, 13.5 * sc, 16.5 * sc, 8.5 * sc), fill=fcol, width=w)
            r = 1.8 * sc
            d.ellipse((12 * sc - r, 13.5 * sc - r, 12 * sc + r, 13.5 * sc + r), fill=fcol)
            out_im = im.resize((size, size), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            out_im.save(buf, format="PNG")
            img = tk.PhotoImage(master=self.master, data=base64.b64encode(buf.getvalue()).decode("ascii"))
        else:
            img = self.get("gauge", size=size, color=accent)
        self._cache[key] = img
        return img
