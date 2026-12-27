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


# ISO 14230-2: Keywords 2000-2031 = KWP2000 (KB2 0x8F, KB1 Bit 6 gesetzt, TP-Bits). med7diag kennt nur EF 8F;
# die 4MV antwortet 6B 8F (HB0 = 0: nur Kopf mit Ziel- und Quelladresse). Letzte Keys fuer Connection merken.
LETZTE_KEYS = {}
_protocol_of_med7diag = diag.protocol_of


def protocol_of(kb1, kb2):
    LETZTE_KEYS["kb"] = (kb1, kb2)
    if (kb2 & 0x7F) == 0x0F and (kb1 & 0x70) == 0x60:
        return "KWP2000"
    return _protocol_of_med7diag(kb1, kb2)


diag.protocol_of = protocol_of

# fehlende ISO-14230-Texte ergaenzen (med7diag bleibt unveraendert, NRC_TEXT ist ein Dict)
for _nrc, _txt in ((0x23, "routineNotComplete"), (0x35, "invalidKey"), (0x36, "exceededNumberOfAttempts"),
                   (0x37, "requiredTimeDelayNotExpired"), (0x40, "downloadNotAccepted"),
                   (0x42, "canNotDownloadToSpecifiedAddress"), (0x50, "uploadNotAccepted"),
                   (0x72, "generalProgrammingFailure")):
    diag.NRC_TEXT.setdefault(_nrc, _txt)

_dtc_name_med7diag = diag.dtc_name


def dtc_name(code):
    """MED7 liefert SAE-Codes (P0300 -> 0x0300). Die 4MV liefert direkt die
    fuenfstellige VAG-Nummer binaer (0x467B = 18043 = P1635); als SAE gelesen ergaebe das 'C067B'."""
    if 16384 <= code <= 20479 and code >> 14 == 1:
        rest = code - 16384
        if rest % 1024 < 1000:
            return f"VAG {code} (P{rest // 1024}{rest % 1024:03d})"
    if code >> 14 == 0:
        # SAE P-Code: VAG-Nummer = 16384 + 1024 x zweite Ziffer + letzte drei Ziffern (dezimal gelesen),
        # z.B. P0300 = 16684, P1570 = 17978. med7diag rechnet 16384 + vierstellig (P1635 -> 18019, falsch).
        ziffern = f"{code & 0xFFF:03X}"
        sae = f"P{(code >> 12) & 3}{ziffern}"
        if ziffern.isdigit():
            return f"{sae} / VAG {16384 + 1024 * ((code >> 12) & 3) + int(ziffern)}"
        return sae
    return _dtc_name_med7diag(code)


diag.dtc_name = dtc_name          # med7diag.connect/try_init schlagen es zur Laufzeit nach


def braucht_adresskopf(kb1):
    """KB1 Bit 2 (HB0) = 0: Kopf ohne Adressen wird nicht unterstuetzt."""
    return not (kb1 & 0x04)


class Baudwahl:
    """Baudraten-Suche: med7diag leert nach dem Senden der 5-Baud-Adresse den Empfangspuffer
    (send_5baud -> flush_input). Genau dort wird auf ziel_baud umgestellt - Sync-Byte, Keybytes und
    alles Weitere laufen dann mit der Rate des Steuergeraets."""
    ziel_baud = None
    baud_folge = None           # Raten je Initialisierung, z.B. [9575, 10205]: KWP1281, dann KWP2000
    baud_aktuell = 10400

    def flush_input(self):
        super().flush_input()
        if self.baud_folge:
            self.ziel_baud = self.baud_folge.pop(0) if len(self.baud_folge) > 1 else self.baud_folge[0]
        if self.ziel_baud and self.ziel_baud != self.baud_aktuell:
            self.set_baud(self.ziel_baud)
            self.trace("INFO", f"Empfang mit {self.ziel_baud} Baud")
            super().flush_input()

    def set_baud(self, baud):
        try:
            self.ser.baudrate = baud
        except Exception:
            if not hasattr(self.ser, "_set_special_baudrate"):
                raise
            self.ser.baudrate = 9600                  # Standardrate, dann frei per TCSETS2 (Linux)
            self.ser._set_special_baudrate(baud)
        self.baud_aktuell = baud


class KLineWin(Baudwahl, diag.KLine):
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


class KLineLinux(Baudwahl, diag.KLine):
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

    P1_MAX = 0.020          # ISO 14230: Pause zwischen zwei Bytes einer Antwort bis 20 ms (4MV nutzt das aus)

    def receive(self, timeout):
        """Wie med7diag, aber Datenteil mit ISO-P1-Zeiten: die 4MV sendet ihre Bytes mit Pausen, lange
        Antworten (z.B. 1A 9B, 48 Byte) kamen mit med7diags 0,1 s + 2 ms/Byte abgeschnitten an."""
        fmt = self.link.read_byte(timeout)
        if fmt is None:
            return None
        hdr = bytearray([fmt])
        mode = fmt & 0xC0
        n_addr = 2 if mode in (0x80, 0xC0) else 1 if mode == 0x40 else 0
        if n_addr:
            addr = self.link.read(n_addr, 0.05 + n_addr * self.P1_MAX)
            if len(addr) != n_addr:
                raise diag.LinkError("Header unvollstaendig")
            hdr += addr
        length = fmt & 0x3F
        if length == 0:
            lb = self.link.read(1, 0.05 + self.P1_MAX)
            if len(lb) != 1:
                raise diag.LinkError("Laengenbyte fehlt")
            hdr += lb
            length = lb[0]
        rest = self.link.read(length + 1, 0.1 + (length + 1) * (self.P1_MAX + 0.0011))
        if len(rest) != length + 1:
            raise diag.LinkError(f"Antwort unvollstaendig: {diag.hexs(hdr + rest)}")
        data, cs = rest[:-1], rest[-1]
        if (sum(hdr) + sum(data)) & 0xFF != cs:
            raise diag.LinkError(f"Pruefsummenfehler: {diag.hexs(hdr + rest)}")
        self.last_rx = time.monotonic()
        return bytes(data)

    def clear_dtcs(self):
        """med7diag: 14 00 00 (MED7). Die 4MV lehnt das ab (7F .. 12) und will die ISO-Form
        14 FF 00 (groupOfDTC FF00 = alle). Bei Kopf mit Adressen zuerst FF 00."""
        varianten = [[0x14, 0x00, 0x00], [0x14, 0xFF, 0x00]]
        if self.addressed:
            varianten.reverse()
        fehler = None
        for anfrage in varianten:
            try:
                return self.request(anfrage, timeout=3.0)
            except (diag.NoResponse, diag.NegativeResponse) as e:
                fehler = e
                self.trace("INFO", f"Loeschen mit {diag.hexs(bytes(anfrage))}: {e}")
                time.sleep(0.1)
        raise fehler

    def request(self, data, timeout=1.0):
        """4MV (Kopf mit Adressen): negative Antworten tragen dort teils eine falsche SID
        (18 00 00 00 -> 7F 10 12). Da nur eine Anfrage unterwegs ist, gilt jedes 7F als Antwort."""
        if not self.addressed:
            return super().request(data, timeout)
        data = bytes(data)
        sid = data[0]
        diag.sleep_until(self.last_rx + self.P3_MIN)
        self.link.write(self.frame(data))
        while True:
            resp = self.receive(timeout)
            if resp is None:
                raise diag.NoResponse(f"Keine Antwort auf 0x{sid:02X}")
            if len(resp) >= 3 and resp[0] == 0x7F:
                if resp[2] == 0x78 and resp[1] == sid:
                    timeout = 5.0
                    continue
                if resp[1] != sid:
                    self.trace("WARN", f"Negative Antwort mit SID 0x{resp[1]:02X} statt 0x{sid:02X}")
                raise diag.NegativeResponse(sid, resp[2])
            if resp and resp[0] == (sid | 0x40):
                return resp
            self.trace("WARN", f"Unerwartete Antwort ignoriert: {diag.hexs(resp)}")

    def read_dtcs(self):
        """Wie med7diag (18 00 00 00, MED7/NefMoto); antwortet das Steuergeraet darauf nicht oder lehnt ab,
        die bei VAG-KWP2000 ueblichen Varianten (18 02 FF 00 = alle Status/Gruppen, 18 00 FF 00)."""
        fehler = None
        varianten = [[0x18, 0x00, 0x00, 0x00], [0x18, 0x02, 0xFF, 0x00], [0x18, 0x00, 0xFF, 0x00]]
        if self.addressed:          # 4MV: 18 00 00 00 -> "7F 10 12", 18 02 FF 00 geht (im Auto belegt)
            varianten.insert(0, varianten.pop(1))
        for anfrage in varianten:
            try:
                resp = self.request(anfrage, timeout=1.5)
            except (diag.NoResponse, diag.NegativeResponse) as e:
                fehler = e
                self.trace("INFO", f"Fehlerspeicher mit {diag.hexs(bytes(anfrage))}: {e}")
                time.sleep(0.1)
                continue
            if len(resp) < 2:
                return []
            count = resp[1]
            raw = bytearray(resp[2:])
            while len(raw) // 3 < count:
                more = self.receive_more(0x18)
                if more is None:
                    break
                raw += more[1:]
            return [(raw[i] << 8 | raw[i + 1], raw[i + 2]) for i in range(0, len(raw) - 2, 3)]
        raise fehler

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
    """Kontextmanager: offene K-Line + KWP2000-Sitzung.
    bauds: Baudraten, die nacheinander versucht werden (die erste, die klappt, kommt nach vorn);
    merken(baud) wird nach erfolgreicher Verbindung aufgerufen.
    direkt_4mv: Boot4MV-Direkteinstieg beim Einschalten (0x80 -> 0x55 -> 'JV' -> Fast-Init 0x81),
    bleibt ohne Anwendung/WFS direkt im Bootloader (RAM 0xE8068 = 0x00, Bit 1 = 0)."""

    def __init__(self, port, addresses=(0x11, 0x01), addressed=False, verbose=False, status=print, p3=None,
                 bauds=(10400,), merken=None, ziele=(0x01, 0x10), direkt_4mv=False, boot4mv_aktiv=False):
        self.port, self.addresses, self.addressed = port, addresses, addressed
        self.ziele = list(ziele)     # Zieladressen fuer den Adresskopf, falls das Steuergeraet ihn verlangt
        self.ziel = None
        self.p3 = p3                 # Pause nach jeder Antwort (None = med7diag-Standard 55 ms)
        self.trace = diag.Trace(verbose)
        self.status = status
        self.bauds = list(bauds) or [10400]
        self.merken = merken
        self.direkt_4mv = direkt_4mv
        self.boot4mv_aktiv = boot4mv_aktiv
        self.baud = None
        self.texts = []
        self.link = None
        self.kwp = None
        self.how = ""

    def __enter__(self):
        self.link = make_link(self.port, self.trace)
        if self.link.hint:
            self.status(self.link.hint)
        if self.direkt_4mv:
            self._connect_direkt_4mv()
        elif self.boot4mv_aktiv:
            self._connect_boot4mv_aktiv()
        else:
            self.reconnect()
        return self

    def _connect_boot4mv_aktiv(self):
        baud = self.bauds[0] if (len(self.bauds) == 1 and isinstance(self.bauds[0], int)) else 10400
        self.kwp, self.how = boot4mv_connect_active(self.link, self.trace, baud=baud, status=self.status)
        if self.p3 is not None:
            self.kwp.P3_MIN = self.p3
        self.baud = self.link.baud_aktuell
        self.ziel = self.kwp.target
        self.bauds = [self.baud]

    def _connect_direkt_4mv(self):
        # 10400 Baud fuer 0x80/0x55/'JV' (0,77 ms LOW -> K-Line-Flankenzeit ~25-30 us macht < 4%,
        # genug Abstand vor dem naechsten 0x80; explizites --kline-baud wird uebernommen). Fast-Init: 10400 Baud.
        baud = self.bauds[0] if (len(self.bauds) == 1 and isinstance(self.bauds[0], int)) else 10400
        self.kwp, self.how = boot4mv_direkt(self.link, self.trace, baud=baud, status=self.status)
        if self.p3 is not None:
            self.kwp.P3_MIN = self.p3
        self.baud = self.link.baud_aktuell
        self.ziel = self.kwp.target
        self.bauds = [self.baud]

    def reconnect(self):
        fehler = None
        for baud in list(self.bauds):
            folge = list(baud) if isinstance(baud, (tuple, list)) else [baud]
            self.link.baud_folge = list(folge)
            self.link.ziel_baud = folge[0]
            if len(self.bauds) > 1:
                self.status(f"  Baudrate {'/'.join(map(str, folge))} ...")
            try:
                LETZTE_KEYS.pop("kb", None)
                kwp, texts, how = diag.connect(self.link, list(self.addresses), self.trace,
                                               status=lambda s: self.status("  " + s))
            except diag.LinkError as e:
                fehler = e
                continue
            self.texts = texts or self.texts
            if kwp is None:
                info = ("; KWP1281-Ident: " + " | ".join(t for t in texts if t)) if texts else ""
                raise diag.LinkError(f"KWP2000 nicht verfuegbar (laeuft der Motor?){info}")
            self.baud = self.link.baud_aktuell          # Rate der KWP2000-Sitzung
            self.link.baud_folge = None
            self.link.ziel_baud = self.baud
            self.bauds.remove(baud)
            if self.merken:
                self.merken(baud)
            # neu verbinden (z.B. Bootloader nach 10 85): zuerst die Rate der KWP2000-Sitzung allein
            self.bauds = [self.baud] + [b for b in [baud] + self.bauds if b != self.baud]
            kb = LETZTE_KEYS.get("kb")
            self.kwp = self._kwp_mit_kopf(kb)
            if self.p3 is not None:
                self.kwp.P3_MIN = self.p3
            self.how = how + ("" if self.baud == 10400 else f", {self.baud} Baud")
            return self.kwp
        raise fehler or diag.LinkError("Keine Verbindung")

    def _kwp_mit_kopf(self, kb):
        """Kopf ohne Adressen, ausser das Steuergeraet verlangt ihn laut KB1 (oder --adressiert):
        dann die Zieladresse per Tester Present (3E) ermitteln (gemerkte zuerst)."""
        if not self.addressed and not (kb and braucht_adresskopf(kb[0])):
            return Kwp(self.link, self.trace)
        if kb and braucht_adresskopf(kb[0]):
            self.status(f"  Keys {kb[0]:02X} {kb[1]:02X}: Kopf mit Ziel- und Quelladresse")
        ziele = ([self.ziel] if self.ziel is not None else []) + [z for z in self.ziele if z != self.ziel]
        for z in ziele:
            k = Kwp(self.link, self.trace, addressed=True, target=z)
            try:
                # Timeout < 250 ms (Boot4MV r06 P3max = 250 ms), sonst schliesst Boot4MV vor dem zweiten Ziel
                k.request([0x3E], timeout=0.15)
            except diag.NegativeResponse:
                pass                                   # Antwort kam - Adresse stimmt
            except diag.LinkError:
                self.trace("INFO", f"Ziel 0x{z:02X}: keine Antwort")
                time.sleep(0.02)
                continue
            self.ziel = z
            self.status(f"  Zieladresse 0x{z:02X}")
            return k
        raise diag.LinkError("Kopf mit Adressen: keine Zieladresse beantwortet ("
                             + ", ".join(f"0x{z:02X}" for z in ziele) + ")")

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


# --------------------------------------------------------------------------- 4MV: EEPROM (2C/21) & Bootloader-Direkteinstieg

def read_eeprom_4mv(kwp, status=print, progress=None, chunk=48):
    """Liest den aktiven 95080-EEPROM-Spiegel der 4MV aus dem RAM (0x0E446C..0x0E4801 = EEPROM 0x000..0x395)
    ueber KWP2000 0x2C (DynamicallyDefineLocalIdentifier) + 0x21 (ReadDataByLocalIdentifier), ohne Login
    und ohne WFS-Freigabe. Gibt (1024-Byte-Abbild, gelesene_bytes) zurueck; 0x396..0x3FF (ungenutzt) = 0xFF."""
    from a2ecu.ecu.mv4 import mv4eeprom as eemod
    base = eemod.MV4_RAM_BASE
    total = eemod.MV4_MIRROR_LEN
    try:
        kwp.request([0x2C, 0x80, 0x04], timeout=2.0)      # dynamische LID 0x80 leeren
    except Exception:
        pass
    out = bytearray(b"\xff" * eemod.MV4_SIZE)
    off = 0
    while off < total:
        n = min(chunk, total - off)
        addr = base + off
        r = kwp.request([0x2C, 0x80, 0x03, 0x00, n, (addr >> 16) & 0xFF, (addr >> 8) & 0xFF, addr & 0xFF],
                        timeout=2.0)
        if not r or r[:2] != b"\x6c\x80":
            raise diag.LinkError(f"4MV-EEPROM 0x2C bei 0x{addr:06X}: unerwartete Antwort {diag.hexs(r or b'')}")
        r = kwp.request([0x21, 0x80], timeout=2.0)
        if not r or r[:2] != b"\x61\x80" or len(r) < 2 + n:
            raise diag.LinkError(f"4MV-EEPROM 0x21 bei 0x{addr:06X}: unerwartete Antwort {diag.hexs(r or b'')}")
        out[off:off + n] = r[2:2 + n]
        off += n
        if progress:
            progress(off, total)
    try:
        kwp.request([0x2C, 0x80, 0x04], timeout=1.0)      # sauber aufraeumen
    except Exception:
        pass
    if status:
        status(f"  4MV-EEPROM-Spiegel 0x{base:06X}-0x{base + total - 1:06X} ({total} Byte = EEPROM 0x000-0x{total - 1:03X}) gelesen")
    return bytes(out), total


def read_lock_timer_4mv(kwp):
    """Liest den 4MV-Login-Sperrtimer aus dem KWP2000-RAM (0x0E5F48..0x0E5F55: Subtimer 0x3A in ms,
    Rest-Ticks 0x42, Startwert 0x46 = 0x001C = 28 Ticks a 65,536 s ~= 30,6 min).
    Gibt (rest_ticks, start_ticks, rest_sekunden) oder None zurueck, falls Layout abweicht."""
    addr = 0x0E5F48
    try:
        try:
            kwp.request([0x2C, 0x80, 0x04], timeout=1.5)
        except Exception:
            pass
        r = kwp.request([0x2C, 0x80, 0x03, 0x00, 14, (addr >> 16) & 0xFF, (addr >> 8) & 0xFF, addr & 0xFF], timeout=1.5)
        if not r or r[:2] != b"\x6c\x80":
            return None
        r = kwp.request([0x21, 0x80], timeout=1.5)
        try:
            kwp.request([0x2C, 0x80, 0x04], timeout=1.0)
        except Exception:
            pass
        if not r or r[:2] != b"\x61\x80" or len(r) < 16:
            return None
        buf = r[2:16]
        sub = int.from_bytes(buf[0:2], "big")      # 0x3A(a1) in ms, 16-Bit-Ueberlauf alle 65,536 s
        rest = int.from_bytes(buf[8:10], "big")    # 0x42(a1)
        start = int.from_bytes(buf[12:14], "big")  # 0x46(a1) = 0x001C
        if start != 0x001C or rest > start:
            return None
        tick_s = 65.536
        rest_s = max(0.0, (rest - 1) * tick_s + ((65536 - sub) / 1000.0)) if rest > 0 else 0.0
        return rest, start, rest_s
    except Exception:
        return None


def fast_init_kwp(link, trace, target=0x10, source=0xF1, baud=10400):
    """ISO 14230 Fast Init (25 ms LOW, 25 ms HIGH, dann 81 StartCommunication).
    4MV-Bootloader (Boot4MV r06, 0x1C26..0x1CA8): erkennt den Break, setzt SCBR 0x4C (10400 Baud)
    und antwortet auf 81 mit C1 6B 8F."""
    if hasattr(link, "set_baud") and getattr(link, "baud_aktuell", baud) != baud:
        link.set_baud(baud)
    link.flush_input()
    t0 = time.monotonic()
    link.ser.break_condition = True
    diag.busy_wait_until(t0 + 0.025)
    link.ser.break_condition = False
    diag.busy_wait_until(t0 + 0.050)
    link.flush_input()
    kwp = Kwp(link, trace, addressed=True, target=target, source=source)
    r = kwp.request([0x81], timeout=1.5)
    if len(r) >= 3 and r[0] == 0xC1:
        LETZTE_KEYS["kb"] = (r[1], r[2])
    return kwp, r


def _read_available(link, timeout):
    """Liest sofort alle verfuegbaren Bytes (kehrt beim ersten Byte zurueck, wartet nicht auf feste Laenge)."""
    ser = link.ser
    if hasattr(ser, "in_waiting") and os.name == "nt":
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            w = ser.in_waiting
            if w:
                return ser.read(w)
            time.sleep(0.0002)
        return b""
    if hasattr(ser, "fileno"):
        import select
        ready, _, _ = select.select([ser.fileno()], [], [], max(0.0, timeout))
        if ready:
            return ser.read(64)
        return b""
    # Fallback fuer Mock-Links im Test
    return link.read(16, timeout)


BOOT4MV_W4 = (0.025, 0.020, 0.030, 0.015)   # Boot4MV r06 (0x1AAC): harter 50-ms-Timeout fuer ~KB2, kein Minimum


def boot4mv_connect_active(link, trace, baud=10400, rounds=2, status=print):
    """Verbindet sich mit einem BEREITS in Boot4MV r06 (0x34F6) wartenden Steuergeraet (ohne 12-V-Neustart).
    Nutzt Fast-Init + 5-Baud 0x01 @ 10400 mit Boot4MV-W4-Zeiten (< 50 ms) und Zieladresse 0x10 direkt."""
    last_err = None
    for runde in range(1, rounds + 1):
        if runde > 1:
            status(f"  Boot4MV noch nicht bereit ({last_err}) - warte kurz und versuche erneut ({runde}/{rounds}) ...")
            time.sleep(0.6)
        # 1) Schneller Fast-Init-Versuch (150 ms)
        try:
            kwp, r = fast_init_kwp(link, trace, target=0x10, source=0xF1, baud=baud)
            keys = f"{r[1]:02X} {r[2]:02X}" if len(r) >= 3 else r.hex(" ")
            return kwp, f"Boot4MV direkt (Fast-Init, Keys {keys}, Ziel 0x10)"
        except Exception as e:
            trace("INFO", f"Boot4MV Fast-Init Runde {runde}: {e}")
        # 2) Zuverlaessiger 5-Baud-Init 0x01 @ 10400 mit W4 < 50 ms (Boot4MV r06 0x1AAC)
        if hasattr(link, "set_baud"):
            link.set_baud(baud)
        link.baud_folge = None
        link.ziel_baud = baud
        LETZTE_KEYS.pop("kb", None)
        try:
            kwp_raw, _, how = diag.connect(link, [0x01], trace, status=lambda s: status("  " + s),
                                           w4_values=BOOT4MV_W4)
            if kwp_raw is not None:
                kwp = Kwp(link, trace, addressed=True, target=0x10, source=0xF1)
                kwp.request([0x3E], timeout=0.25)
                return kwp, f"Boot4MV direkt ({how}, Ziel 0x10)"
            last_err = "Steuergeraet meldete kein KWP2000 (laeuft Anwendung statt Boot4MV?)"
        except Exception as e:
            last_err = e
    raise diag.LinkError(f"Boot4MV ohne Neustart nicht erreicht ({last_err})")


def boot4mv_direkt(link, trace, baud=10400, timeout=15.0, retries=3, status=print):
    """Boot4MV r06 Direkteinstieg beim Einschalten (Code 0x003AAA..0x003C00):
      1. Sendet wiederholt 0x80 ohne tcdrain/flush (bei 10400 Baud: 0,77 ms LOW = 8 Bitzeiten ->
         CTM4 FCSM12 / 8 = SCCR0, Flankenfehler < 4%; ~3,5 ms Abstand -> 3 Pulse im ~11-ms-Fenster)
      2. Kehrt sofort beim ersten Empfangsbyte zurueck: bei 0x55 unverzueglich 'JV' (0x4A 0x56) senden
      3. Bis zu 3 automatische Versuche (je 15 s) ohne Abbruch, falls das Einschalt-Timing verfehlt wurde
      4. Bootloader bleibt ohne Start der Anwendung (RAM 0xE8068 = 0x00, kein WFS-Bit 1!) in der
         KWP2000-Schleife (0x0034F6) -> Fast-Init / 5-Baud 0x01 @ 10400 mit Boot4MV-W4 (< 50 ms).
    """
    if hasattr(link, "set_baud"):
        link.set_baud(baud)
    fremd = bytearray()
    pulse_gap = (24.0 / baud) + 0.0012                  # 10400: 3,5 ms -> 3 volle 0x80-Pulse im ~11-ms-Resetfenster
    versuche = max(1, int(retries))
    letzter_fehler = None
    for versuch in range(1, versuche + 1):
        if hasattr(link, "set_baud"):
            link.set_baud(baud)
        link.flush_input()
        fremd.clear()
        got_55 = False
        if versuch == 1:
            status(f"4MV-Bootloader-Direkteinstieg ({baud} Baud, Versuch 1/{versuche}): Steuergeraet erst ~3 s "
                   f"stromlos lassen, JETZT einschalten (12 V an) - warte bis {timeout:.0f} s auf Sync 0x55 ...")
        else:
            status(f"  Versuch {versuch - 1}/{versuche} ohne Bootloader-Verbindung - bitte 12 V fuer ~3 s AUSSCHALTEN "
                   f"und erneut EINSCHALTEN (Versuch {versuch}/{versuche}, {timeout:.0f} s) ...")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            t_tx = time.monotonic()
            link.ser.write(b"\x80")     # KEIN ser.flush()/tcdrain() - blockiert bei FTDI unter Linux 15-30 ms!
            t_end = t_tx + pulse_gap
            while True:
                rem = t_end - time.monotonic()
                if rem <= 0:
                    break
                rx = _read_available(link, rem)
                if not rx:
                    break
                if b"\x55" in rx:
                    got_55 = True
                    trace("RX", diag.hexs(rx))
                    break
                for b in rx:
                    if b != 0x80:
                        trace("RX", f"{b:02X}")
                        if len(fremd) < 32:
                            fremd.append(b)
            if got_55:
                break
        if not got_55:
            extra = f" (empfangene Bytes ungleich 0x80: {diag.hexs(fremd)})" if fremd else " (nur 0x80-Echo, keine Antwort)"
            letzter_fehler = f"Kein Boot4MV-Sync 0x55{extra}"
            continue
        trace("INFO", "Boot4MV Sync 0x55 empfangen -> sende 'JV' (4A 56)")
        link.ser.write(b"JV")
        link.read(4, 0.03)              # Echo von 'JV' abholen
        status("  Boot4MV-Sync 0x55 -> 'JV' gesendet, verbinde mit Bootloader (5-Baud 0x01 @ 10400 Baud) ...")
        time.sleep(0.10)                # Bootloader kopiert Flash-/ISR-Routinen ins RAM (0x2BA2)
        try:
            kwp, r = fast_init_kwp(link, trace, target=0x10, source=0xF1, baud=10400)
            keys = f"{r[1]:02X} {r[2]:02X}" if len(r) >= 3 else r.hex(" ")
            return kwp, f"Boot4MV Direkteinstieg (JV + Fast-Init, Keys {keys})"
        except Exception as e:
            trace("INFO", f"Fast-Init nach 'JV': {e} -> versuche 5-Baud 0x01 @ 10400 Baud")
        if hasattr(link, "set_baud"):
            link.set_baud(10400)
        link.baud_folge = None
        link.ziel_baud = 10400
        LETZTE_KEYS.pop("kb", None)
        try:
            kwp_raw, _, how = diag.connect(link, [0x01], trace, status=lambda s: status("  " + s),
                                           w4_values=BOOT4MV_W4)
            if kwp_raw is not None:
                kwp = Kwp(link, trace, addressed=True, target=0x10, source=0xF1)
                kwp.request([0x3E], timeout=1.0)
                return kwp, f"Boot4MV Direkteinstieg (JV + {how}, Ziel 0x10)"
            letzter_fehler = "Boot4MV nach 'JV' nicht im KWP2000-Modus"
        except Exception as e:
            letzter_fehler = str(e)
    raise diag.LinkError(f"Boot4MV-Direkteinstieg nach {versuche} Versuchen gescheitert ({letzter_fehler}) "
                         "- Steuergeraet waehrend der Wartezeit eingeschaltet? FTDI-Latenz 1 ms?")


# --------------------------------------------------------------------------- VAG KWP1281 (steuergeraeteuebergreifend)
# Gemeinsame KWP1281-Diagnose fuer Motor (0x01), Kombiinstrument (0x17), ABS (0x03), Klima (0x08) ...
# Dienste: Ident (0xF6), DTC lesen/loeschen (0x07/0x05), Messwertblock (0x29), Grundeinstellung (0x28),
# Login (0x2B), Codierung (0x10), Anpassung lesen/testen/speichern (0x21/0x22/0x2A, z.B. Kanal 50 WFS3).

class VagKwp1281(diag.KWP1281):
    """Erweiterte KWP1281-Sitzung fuer allgemeine VAG-Diagnose, Login, Codierung und Anpassung."""

    TITLE_CLEAR_DTC = 0x05
    TITLE_READ_DTC = 0x07
    TITLE_NACK = 0x0A
    TITLE_RECODE = 0x10
    TITLE_ADAPT_READ = 0x21
    TITLE_ADAPT_TEST = 0x22
    TITLE_BASIC_SETTING = 0x28
    TITLE_READ_GROUP = 0x29
    TITLE_ADAPT_SAVE = 0x2A
    TITLE_LOGIN = 0x2B
    TITLE_ADAPT_RESP = 0xE6
    TITLE_GROUP_RESP = 0xE7
    TITLE_BASIC_RESP = 0xF4
    TITLE_DTC_RESP = 0xFC

    def read_ident(self) -> list:
        """Liest alle ASCII-Identbloecke (0xF6) nach Slow-Init und laesst die Sitzung OFFEN."""
        texts = []
        for _ in range(16):
            title, data = self.recv_block()
            if title == self.TITLE_ASCII:
                texts.append(data.decode("latin-1", "replace").strip())
                self.send_block(self.TITLE_ACK)
            elif title == self.TITLE_ACK:
                break
            else:
                self.send_block(self.TITLE_ACK)
        return texts

    def ack(self):
        self.send_block(self.TITLE_ACK)
        return self.recv_block()

    def end(self):
        try:
            self.send_block(self.TITLE_END)
        except Exception:
            pass

    def read_dtcs(self) -> list:
        """Liest Fehlerspeicher (0x07). Gibt Liste (code_16bit, status_byte) zurueck."""
        self.send_block(self.TITLE_READ_DTC)
        dtcs = []
        for _ in range(32):
            title, data = self.recv_block()
            if title == self.TITLE_ACK:
                break
            if title == self.TITLE_DTC_RESP:
                for i in range(0, len(data) - 2, 3):
                    code = (data[i] << 8) | data[i + 1]
                    st = data[i + 2]
                    if code != 0xFFFF:
                        dtcs.append((code, st))
                self.send_block(self.TITLE_ACK)
            else:
                break
        return dtcs

    def clear_dtcs(self) -> bool:
        self.send_block(self.TITLE_CLEAR_DTC)
        title, _ = self.recv_block()
        return title == self.TITLE_ACK

    def login(self, code: int, wsc: int = 0) -> bool:
        """KWP1281 Login (0x2B): 5-stelliger Code (0..65535), z.B. PIN/SKC 02994 oder 11463.
        Gibt True bei ACK (0x09), False bei NACK (0x0A) zurueck."""
        if not (0 <= code <= 0xFFFF):
            raise ValueError(f"Login-Code {code} ausserhalb 0..65535")
        payload = bytes([(code >> 8) & 0xFF, code & 0xFF, (wsc >> 16) & 0xFF, (wsc >> 8) & 0xFF, wsc & 0xFF])
        self.send_block(self.TITLE_LOGIN, payload)
        title, _ = self.recv_block()
        if title == self.TITLE_ACK:
            return True
        if title == self.TITLE_NACK:
            return False
        raise diag.LinkError(f"KWP1281 Login: unerwarteter Blocktitel 0x{title:02X}")

    def read_group_raw(self, group: int) -> bytes:
        """Messwertblock roh lesen (0x29). Liefert die Nutzdaten der 0xE7-Antwort (oder 0xF4 bei Gruppe 000)."""
        if not (0 <= group <= 255):
            raise ValueError("Gruppe 0..255 erwartet")
        self.send_block(self.TITLE_READ_GROUP, bytes([group]))
        title, data = self.recv_block()
        if title == self.TITLE_NACK:
            raise diag.LinkError(f"Messwertblock {group:03d} nicht verfuegbar (NACK)")
        if title not in (self.TITLE_GROUP_RESP, self.TITLE_BASIC_RESP):
            raise diag.LinkError(f"Messwertblock {group:03d}: unerwarteter Titel 0x{title:02X}")
        return data

    def read_group(self, group: int) -> list:
        """Messwertblock lesen (0x29). Gibt Liste (k_typ, a, b) je Zelle zurueck."""
        data = self.read_group_raw(group)
        return [(data[i], data[i + 1], data[i + 2]) for i in range(0, len(data) - 2, 3)]

    def read_mwb_ascii(self, group: int) -> str:
        """Liest einen ASCII-Messwertblock (z.B. MWB 081: Typbyte 0x3F/0x5F + FIN + WFS-Kennung)."""
        data = self.read_group_raw(group)
        if not data:
            return ""
        # VAG KWP1281: Typ 0x3F (4MV/MED7 MWB 081) oder 0x5F kennzeichnet reinen ASCII-Text
        raw = data[1:] if data[0] in (0x3F, 0x5F) else data
        return raw.decode("latin-1", "replace").strip()

    def basic_setting(self, group: int) -> bytes:
        """Grundeinstellung (0x28, z.B. Gruppe 60 Drosselklappe)."""
        self.send_block(self.TITLE_BASIC_SETTING, bytes([group]))
        title, data = self.recv_block()
        if title == self.TITLE_NACK:
            raise diag.LinkError(f"Grundeinstellung {group:03d} abgelehnt (NACK)")
        return data

    def _parse_adapt_resp(self, title: int, data: bytes, channel: int, aktion: str) -> int:
        if title == self.TITLE_NACK:
            raise diag.LinkError(f"Anpassung {aktion} K{channel:02d} nicht verfuegbar/abgelehnt (NACK)")
        if title == self.TITLE_ADAPT_RESP:
            if len(data) >= 3:
                return (data[1] << 8) | data[2]
            if len(data) == 2:
                return (data[0] << 8) | data[1]
        raise diag.LinkError(f"Anpassung {aktion} K{channel:02d}: Antwort 0x{title:02X} {data.hex(' ')}")

    def read_adaptation(self, channel: int) -> int:
        """Anpassungskanal lesen (0x21). Gibt 16-Bit-Wert zurueck."""
        if not (0 <= channel <= 255):
            raise ValueError("Kanal 0..255 erwartet")
        self.send_block(self.TITLE_ADAPT_READ, bytes([channel]))
        title, data = self.recv_block()
        return self._parse_adapt_resp(title, data, channel, "lesen")

    def test_adaptation(self, channel: int, value: int) -> int:
        """Anpassungskanal testen (0x22). Gibt vom Steuergeraet bestaetigten 16-Bit-Wert zurueck."""
        if not (0 <= channel <= 255 and 0 <= value <= 0xFFFF):
            raise ValueError("Kanal 0..255 und Wert 0..65535 erwartet")
        self.send_block(self.TITLE_ADAPT_TEST, bytes([channel, (value >> 8) & 0xFF, value & 0xFF]))
        title, data = self.recv_block()
        return self._parse_adapt_resp(title, data, channel, f"testen={value}")

    def save_adaptation(self, channel: int, value: int, wsc: int = 0) -> int:
        """Anpassungskanal speichern (0x2A, z.B. Kanal 50 WFS3-Anpassung mit Tacho-PIN)."""
        if not (0 <= channel <= 255 and 0 <= value <= 0xFFFF):
            raise ValueError("Kanal 0..255 und Wert 0..65535 erwartet")
        payload = bytes([channel, (value >> 8) & 0xFF, value & 0xFF,
                         (wsc >> 16) & 0xFF, (wsc >> 8) & 0xFF, wsc & 0xFF])
        self.send_block(self.TITLE_ADAPT_SAVE, payload)
        title, data = self.recv_block()
        return self._parse_adapt_resp(title, data, channel, f"speichern={value}")

    def recode(self, coding: int, wsc: int = 0) -> list:
        """Steuergeraete-Codierung schreiben (0x10). Gibt aktualisierte Ident-Texte zurueck."""
        if not (0 <= coding <= 32767):
            raise ValueError(f"Codierung {coding} ausserhalb 0..32767")
        c = coding << 1
        payload = bytes([(c >> 8) & 0xFF, c & 0xFF, (wsc >> 16) & 0xFF, (wsc >> 8) & 0xFF, wsc & 0xFF])
        self.send_block(self.TITLE_RECODE, payload)
        return self.read_ident()


class Kwp1281Session:
    """Kontextmanager fuer eine offene VAG-KWP1281-Diagnosesitzung (Adresse 0x01 Motor, 0x17 Tacho ...).
    Unterstuetzt eine einzelne Baudrate (baud=...) oder eine geordnete Liste (bauds=(9800, 10400, 9600))."""

    def __init__(self, port, address=0x01, baud=9800, bauds=None, verbose=False, status=print):
        self.port, self.address, self.verbose, self.status = port, address, verbose, status
        self.bauds = list(bauds) if bauds else [baud]
        self.baud = self.bauds[0]
        self.link = None
        self.kwp = None
        self.ident = []

    def __enter__(self):
        trace = diag.Trace(self.verbose)
        self.link = make_link(self.port, trace)
        if getattr(self.link, "hint", None):
            self.status(self.link.hint)
        letzter = None
        try:
            for b in self.bauds:
                if len(self.bauds) > 1:
                    self.status(f"  KWP1281 Baudrate {b} ...")
                if hasattr(self.link, "set_baud"):
                    self.link.set_baud(b)
                self.link.ziel_baud = b
                self.link.baud_folge = None
                try:
                    (kb1, kb2), _ = diag.try_init(self.link, self.address, trace, diag.W4_RETRY,
                                                  lambda s: self.status("  " + s))
                except Exception as e:
                    letzter = e
                    time.sleep(0.3)
                    continue
                if diag.protocol_of(kb1, kb2) != "KWP1281":
                    letzter = diag.LinkError(
                        f"Steuergeraet 0x{self.address:02X} meldete Keys {kb1:02X} {kb2:02X} (kein KWP1281)"
                    )
                    time.sleep(0.3)
                    continue
                self.baud = b
                self.kwp = VagKwp1281(self.link, trace)
                self.ident = self.kwp.read_ident()
                return self
        except Exception:
            if self.link is not None:
                self.link.close()
                self.link = None
            raise
        if self.link is not None:
            self.link.close()
            self.link = None
        raise letzter or diag.LinkError(f"Keine KWP1281-Verbindung zu 0x{self.address:02X}")

    def __exit__(self, *exc):
        try:
            if self.kwp is not None:
                self.kwp.end()
        finally:
            if self.link is not None:
                self.link.close()
                self.link = None
