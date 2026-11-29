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


class KLineWin(diag.KLine):
    """Windows: pyserial-Ports haben dort kein fileno(), select() geht nicht. Gelesen wird durch Abfragen
    von in_waiting mit kurzen Pausen (Python ab 3.11 schlaeft unter Windows millisekundengenau).
    Slow Init (Break), Echo-Pruefung und alles Weitere kommen unveraendert aus med7diag.KLine."""

    def __init__(self, port, baud=10400, trace=None):
        if diag.serial is None:
            sys.exit("pyserial fehlt: pip install pyserial")
        self.trace = trace or diag.Trace(False)
        self.ser = diag.serial.Serial(port, baud, timeout=0)
        self.hint = latenz_hinweis_windows(port)

    def read(self, n, timeout):
        buf = bytearray()
        deadline = time.monotonic() + timeout
        while len(buf) < n:
            waiting = self.ser.in_waiting
            if waiting:
                buf += self.ser.read(min(waiting, n - len(buf)))
                continue
            if time.monotonic() >= deadline:
                break
            time.sleep(0.0005)
        if buf:
            self.trace("RX", diag.hexs(buf))
        return bytes(buf)


def latenz_hinweis_windows(port):
    """FTDI unter Windows: Latency Timer steht ab Werk auf 16 ms (Geraete-Manager). Fuer den Slow Init
    und die Echo-Pruefung sind 1 ms noetig. Gibt einen Hinweistext zurueck oder None."""
    val = ftdi_latenz_windows(port)
    if val is None or val <= 2:
        return None
    return (f"Hinweis: FTDI-Latency-Timer von {port} steht auf {val} ms. Geraete-Manager -> Anschluesse -> "
            f"{port} -> Eigenschaften -> Anschlusseinstellungen -> Erweitert -> Wartezeit (Latency Timer) = 1 ms")


def ftdi_latenz_windows(port):
    """Liest den Latency Timer eines FTDI-Ports aus der Registry (None = unbekannt/kein FTDI)."""
    if os.name != "nt":
        return None
    try:
        import winreg
        base = r"SYSTEM\CurrentControlSet\Enum\FTDIBUS"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                dev = winreg.EnumKey(k, i)
                try:
                    with winreg.OpenKey(k, dev + r"\0000\Device Parameters") as dp:
                        if winreg.QueryValueEx(dp, "PortName")[0].upper() == port.upper():
                            return int(winreg.QueryValueEx(dp, "LatencyTimer")[0])
                except OSError:
                    continue
    except Exception:
        return None
    return None


class KLineLinux(diag.KLine):
    """Linux: wie med7diag.KLine. Lehnt das System 10400 Baud ueber pyserial ab (termios EINVAL - neuere
    glibc nimmt BOTHER in tcsetattr nicht mehr an, z.B. in der Einzeldatei, die gegen eine aeltere glibc
    gebaut ist), wird mit 9600 Baud geoeffnet und die Baudrate direkt per TCSETS2 gesetzt."""

    def __init__(self, port, baud=10400, trace=None):
        try:
            super().__init__(port, baud, trace)
            return
        except Exception as e:                      # termios.error / SerialException mit EINVAL
            if "Invalid argument" not in str(e) and "22" not in str(e):
                raise
            fehler = e
        self.trace = trace or diag.Trace(False)
        self.ser = diag.serial.Serial(port, 9600, timeout=0)
        try:
            self.ser._set_special_baudrate(baud)
        except Exception as e:
            self.ser.close()
            raise diag.LinkError(f"Baudrate {baud} nicht einstellbar ({fehler}; TCSETS2: {e})")
        self.trace("INFO", f"Baudrate {baud} per TCSETS2 gesetzt (pyserial: {fehler})")
        self.hint = diag.set_low_latency(port, self.ser, self.trace)


def make_link(port, trace):
    return KLineWin(port, trace=trace) if os.name == "nt" else KLineLinux(port, trace=trace)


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
        self.link = make_link(self.port, self.trace)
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
