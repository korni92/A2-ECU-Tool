"""
K-Line-Anbindung: nutzt den erprobten Transport aus med7diag.py (Slow Init,
KWP2000, KWP1281-Fallback, Echo-Pruefung) und ergaenzt:

  - Header mit Adressen (Format 0x80|Laenge, Ziel 0x10, Quelle 0xF1), wie ihn
    der 4MV-Bootloader auswertet; per Profil/Option umschaltbar
  - Wiederverbinden, falls das Steuergeraet nach 10 85 in den Bootloader springt
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import med7diag as diag  # noqa: E402


class Kwp(diag.KWP2000):
    def __init__(self, link, trace, addressed=False, target=0x10, source=0xF1):
        super().__init__(link, trace)
        self.addressed, self.target, self.source = addressed, target, source

    def frame(self, data):
        data = bytes(data)
        if not self.addressed:
            return diag.KWP2000.frame(data)
        if len(data) <= 63:
            hdr = bytes([0x80 | len(data), self.target, self.source])
        else:
            hdr = bytes([0x80, self.target, self.source, len(data)])
        msg = hdr + data
        return msg + bytes([sum(msg) & 0xFF])


class Connection:
    """Kontextmanager: offene K-Line + KWP2000-Sitzung."""

    def __init__(self, port, addresses=(0x11, 0x01), addressed=False, verbose=False, status=print, p3=None):
        self.port, self.addresses, self.addressed = port, addresses, addressed
        self.p3 = p3                 # Pause nach jeder Antwort (None = med7diag-Standard 55 ms)
        self.trace = diag.Trace(verbose)
        self.status = status
        self.link = None
        self.kwp = None
        self.how = ""

    def __enter__(self):
        self.link = diag.KLine(self.port, trace=self.trace)
        if self.link.hint:
            self.status(self.link.hint)
        self.reconnect()
        return self

    def reconnect(self):
        kwp, texts, how = diag.connect(self.link, list(self.addresses), self.trace,
                                       status=lambda s: self.status("  " + s))
        if kwp is None:
            raise diag.LinkError("KWP2000 nicht verfuegbar (laeuft der Motor?)")
        self.kwp = Kwp(self.link, self.trace, addressed=self.addressed)
        if self.p3 is not None:
            self.kwp.P3_MIN = self.p3
        self.how = how
        return self.kwp

    def __exit__(self, *exc):
        try:
            if self.kwp is not None:
                self.kwp.stop()
        finally:
            if self.link is not None:
                self.link.close()


class ReconnectingKwp:
    """Reicht request() durch; antwortet das Steuergeraet nach dem Sprung in den
    Bootloader nicht mehr, wird einmal neu initialisiert und die Anfrage wiederholt."""

    def __init__(self, conn: Connection, status=print):
        self.conn, self.status = conn, status
        self.reconnected = False

    def request(self, data, timeout=1.0):
        try:
            return self.conn.kwp.request(data, timeout=timeout)
        except diag.NoResponse:
            # nur beim Sessionwechsel; mitten im Download niemals still wiederholen
            if self.reconnected or bytes(data)[:1] != b"\x10":
                raise
            self.status("  keine Antwort - neuer Verbindungsaufbau (Bootloader?) ...")
            time.sleep(1.0)
            self.conn.reconnect()
            self.reconnected = True
            return self.conn.kwp.request(data, timeout=timeout)
