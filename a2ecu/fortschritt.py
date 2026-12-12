"""
Ablaufplan mit Gesamtfortschritt, wie ihn ein Werkstatt-Tester zeigt
("Block 1/2: Loeschen", "Gesamt 37 %").

Ausgabeformat (die GUI liest es mit):
  [Plan i/n] Text          einmal zu Beginn fuer jeden Schritt
  [Schritt i/n] Text       wenn ein Schritt beginnt
  \\r  Gesamt NN % | Schritt i/n NN % | noch ca. X min     laufend (Zeile wird ueberschrieben)
  [Fertig] / [Abbruch] Text
"""
import time

_ZEILE_OFFEN = [False]      # laufende Fortschrittszeile ohne Zeilenende auf stdout


def zeile_schliessen(out=None):
    """Vor einer normalen Meldung: offene Fortschrittszeile mit Zeilenende abschliessen
    (sonst klebt z.B. 'Pruefroutine ...' hinten an 'noch ca. 21.0 min')."""
    if _ZEILE_OFFEN[0]:
        _ZEILE_OFFEN[0] = False
        (out or (lambda s, end="\n": print(s, end=end, flush=True)))("")


class Plan:
    def __init__(self, steps, out=None, min_interval=0.5):
        """steps: Liste (Text, Gewicht). Gewicht ~ erwartete Sekunden."""
        self.steps = [(t, max(float(w), 0.01)) for t, w in steps]
        self.total = sum(w for _, w in self.steps)
        self.out = out or (lambda s, end="\n": print(s, end=end, flush=True))
        self.cur = -1
        self.frac = 0.0
        self.t0 = None
        self.last = 0.0
        self.last_pct = -1
        self.min_interval = min_interval

    def __len__(self):
        return len(self.steps)

    def show(self):
        n = len(self.steps)
        for i, (t, _) in enumerate(self.steps, 1):
            self.out(f"  [Plan {i}/{n}] {t}")
        self.t0 = time.monotonic()

    def index(self, text_start):
        for i, (t, _) in enumerate(self.steps):
            if t.startswith(text_start):
                return i
        raise KeyError(text_start)

    def start(self, i):
        if self.t0 is None:
            self.t0 = time.monotonic()
        if 0 <= self.cur < i:
            self.frac = 1.0
        self.cur, self.frac = i, 0.0
        zeile_schliessen(self.out)
        self.out(f"  [Schritt {i + 1}/{len(self.steps)}] {self.steps[i][0]}")
        self._line(force=True)

    def part(self, frac):
        self.frac = min(max(frac, 0.0), 1.0)
        self._line()

    def overall(self):
        if self.cur < 0:
            return 0.0
        done = sum(w for _, w in self.steps[:self.cur])
        return (done + self.steps[self.cur][1] * self.frac) / self.total

    def _line(self, force=False):
        now = time.monotonic()
        pct = int(self.overall() * 100)
        if not force and now - self.last < self.min_interval and pct == self.last_pct:
            return
        self.last, self.last_pct = now, pct
        eta = ""
        o = self.overall()
        if self.t0 and o > 0.03:
            rest = (now - self.t0) * (1 - o) / o
            eta = f" | noch ca. {rest / 60:4.1f} min"
        self.out(f"\r  Gesamt {pct:3d} % | Schritt {self.cur + 1}/{len(self.steps)} {int(self.frac * 100):3d} %{eta}",
                 end="")
        _ZEILE_OFFEN[0] = True
        if force:
            self.out("")
            _ZEILE_OFFEN[0] = False

    def finish(self, ok=True, text=""):
        if ok:
            self.cur, self.frac = len(self.steps) - 1, 1.0
            self._line(force=True)
            self.out(f"  [Fertig] {text}".rstrip())
        else:
            self.out("")
            _ZEILE_OFFEN[0] = False
            self.out(f"  [Abbruch] {text}".rstrip())


def plan_sgo(sgo, profile, sec_per_byte=None, blocks=None, abschluss=True, extra=()):
    """Schritte fuer das Flashen einer SGO (Gewichte = geschaetzte Sekunden)."""
    chunk = profile.transfer_chunk
    spb = sec_per_byte or (0.289 / 250 if chunk >= 200 else 0.219 / 128)
    sel = [b for b in sgo.blocks if blocks is None or b.start in blocks]
    n = len(sel)
    steps = [("Verbindung und Programmier-Session", 3), ("Login (Seed/Key)", 1)] + list(extra)
    for k, b in enumerate(sel, 1):
        kb = b.size // 1024
        steps += [(f"Block {k}/{n}: Loeschen 0x{b.erase[0]:06X}-0x{b.erase[1]:06X}", 1 + b.size / 0x10000 * 0.6),
                  (f"Block {k}/{n}: Uebertragen {kb} KB", len(b.stream) * spb),
                  (f"Block {k}/{n}: Pruefen (Summe {b.checksum:04X})", 1 + b.size / 0x10000 * 1.1)]
    if abschluss and getattr(profile, "abschluss_c5", 0):
        steps.append(("Abschluss (Programmierung im Steuergeraet abschliessen)", 1))
    steps.append(("Kommunikation beenden", 1))
    return Plan(steps)


def plan_lesen(size, sec_per_byte=0.0014, abschluss=False):
    """Schritte fuer OBD-Lesen ueber RequestUpload (abschluss: danach erzwungen abschliessen)."""
    steps = [("Verbindung und Programmier-Session", 3), ("Login (Seed/Key)", 1),
             (f"Flash lesen {size // 1024} KB", size * sec_per_byte)]
    if abschluss:
        steps.append(("Abschluss erzwingen (EEPROM 0x1E8 Bit 7 loeschen)", 3))
    steps.append(("Kommunikation beenden", 1))
    return Plan(steps)


def plan_sektoren(sgo, profile, vorher=(), chip_erase=False, abschluss=True, sec_per_byte=None):
    # Abschluss-Schritt steht auch dann im Plan, wenn er bei 'nichts geschrieben' ausfaellt
    """Schritte fuer sektorweises Flashen (BIN ueber OBD): je Block ein Schritt
    (vergleichen bzw. loeschen, uebertragen, pruefen)."""
    chunk = profile.transfer_chunk
    spb = sec_per_byte or (0.289 / 250 if chunk >= 200 else 0.219 / 128)
    n = len(sgo.blocks)
    steps = [("Verbindung und Programmier-Session", 3), ("Login (Seed/Key)", 1)] + list(vorher)
    if chip_erase:
        steps.append(("CHIP-ERASE: gesamten Flash inkl. Bootloader loeschen", 30))
    for k, b in enumerate(sgo.blocks, 1):
        steps.append((f"Block {k}/{n}: 0x{b.start:06X}-0x{b.end:06X} ({b.size // 1024} KB)",
                      len(b.stream) * spb + 1 + b.size / 0x10000 * 1.7))
    if abschluss and getattr(profile, "abschluss_c5", 0):
        steps.append(("Abschluss (Programmierung im Steuergeraet abschliessen)", 1))
    steps.append(("Kommunikation beenden", 1))
    return Plan(steps)
