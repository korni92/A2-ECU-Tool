#!/usr/bin/env python3
"""
med7diag - kleines K-Line-Diagnosetool fuer Bosch ME7/MED7 (VAG) unter Linux

Zweck: die K-Line-Verbindung zum Motorsteuergeraet testen und die
Grunddaten anzeigen. Das Tool arbeitet nur im normalen Diagnosebetrieb
(KWP2000 / KWP1281), ohne Programmier-Session, ohne Security Access und
ohne Speicherzugriff. Einzige schreibende Aktion ist "clear"
(Fehlerspeicher loeschen), und die fragt vorher nach.

Funktionen:
  info   Identifikation (Teilenummer, Bosch-HW/SW-Nummer, ...)
  dtc    Fehlerspeicher lesen
  clear  Fehlerspeicher loeschen (mit Rueckfrage)
  eeprom 95040 ueber den KWP2000-Spiegel lesen und als .bin speichern
         (Development-Session, ReadMemoryByAddress, kein Login, liest nur)
  eeprom 95040 ueber den KWP2000-Spiegel lesen und als .bin speichern
         --shadow ergaenzt die zurueckgehaltenen Seiten aus dem RAM-Schatten
  readflash [groesse] [datei]  Flash ueber OBD lesen (Programmier-Session,
         Security-Access-Login, RequestUpload). Setzt das Programmier-Flag;
         der Status wird vorher und nachher angezeigt. Standardgroesse 1 MB.
         Zum schnellen Test: readflash 0x10000  (nur 64 KB)
  readmem ADRESSE GROESSE [datei]  beliebigen Speicher ueber 0x23 lesen
         (Development-Session, kein Login, kein Programmier-Flag),
         z.B.  readmem 0x800000 0x100  (Flash)   readmem 0x380000 0x8000 (RAM)
  raw    beliebige KWP2000-Anfrage senden, z.B.  raw 1A 9B

Verbindung (nach NefMoto-Doku, docs/KWP2000.md und ME7-K-line-addresses.md):
  - Slow Init (5 Baud) auf Adresse 0x11: direkt KWP2000 (Keys EF 8F).
  - Fallback 0x01: je nach Software erst KWP1281 (Keys 01 8A). Dann liest
    das Tool die KWP1281-Identbloecke, beendet KWP1281 und macht einen
    zweiten Slow Init auf 0x01, der mit KWP2000 antwortet (nur bei
    Motor aus).
  - Danach 10400 Baud, 1-Byte-Header, Echo der K-Line wird geprueft.

Hardware:
  - "Dummes" KKL- bzw. K+DCAN-Kabel (FTDI oder CH340), keine
    Protokollumsetzung. Am Tisch: +12 V Dauer, Zuendung, Masse, K-Line.
  - Im Auto ueber die OBD-Buchse funktioniert es grundsaetzlich auch, das
    Kombiinstrument (Gateway) kann sich beim A2 aber einmischen.

Linux-Vorbereitung:
  pip install pyserial
  sudo usermod -aG dialout $USER     (danach neu anmelden)
  Das Tool versucht, den FTDI-Latency-Timer auf 1 ms zu setzen. Gelingt
  das nicht, gibt es den passenden Befehl aus. Mit 16 ms (Standard) kann
  das W4-Zeitfenster beim Slow Init knapp werden.

Beispiele:
  python3 med7diag.py --port /dev/ttyUSB0
  python3 med7diag.py --port /dev/ttyUSB0 info dtc -v
  python3 med7diag.py --port /dev/ttyUSB0 --address 0x01 info
  python3 med7diag.py --port /dev/ttyUSB0 raw 1A 9B
  python3 med7diag.py --port /dev/ttyUSB0 clear
  python3 med7diag.py --port /dev/ttyUSB0 eeprom -o teststg_eeprom.bin

Lizenz: GPL-3.0-or-later (passend zu NefMotoOpenSource).
"""

import argparse
import hashlib
import os
import select
import sys
import time

try:
    import serial
except ImportError:  # erst bei echter Nutzung noetig, Tests laufen ohne
    serial = None


# ---------------------------------------------------------------------------
# Hilfsfunktionen und Fehlerklassen
# ---------------------------------------------------------------------------

class LinkError(Exception):
    """Fehler auf der K-Line (Echo, Pruefsumme, unerwartete Bytes)."""


class NoResponse(LinkError):
    """Steuergeraet antwortet nicht."""


NRC_TEXT = {
    0x10: "generalReject",
    0x11: "serviceNotSupported",
    0x12: "subFunctionNotSupported / invalidFormat",
    0x21: "busyRepeatRequest",
    0x22: "conditionsNotCorrect",
    0x31: "requestOutOfRange",
    0x33: "securityAccessDenied",
    0x78: "responsePending",
    0x80: "serviceNotSupportedInActiveSession",
}


class NegativeResponse(Exception):
    def __init__(self, sid, nrc):
        self.sid = sid
        self.nrc = nrc
        super().__init__(
            f"Negative Antwort auf 0x{sid:02X}: NRC 0x{nrc:02X} "
            f"({NRC_TEXT.get(nrc, 'unbekannt')})"
        )


def hexs(data):
    return " ".join(f"{b:02X}" for b in data)


def sleep_until(t):
    d = t - time.monotonic()
    if d > 0:
        time.sleep(d)


def busy_wait_until(t):
    """Praezises Warten fuer zeitkritische Stellen (W4)."""
    d = t - time.monotonic() - 0.003
    if d > 0:
        time.sleep(d)
    while time.monotonic() < t:
        pass


class Trace:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.t0 = time.monotonic()

    def __call__(self, tag, msg):
        if self.enabled:
            dt = (time.monotonic() - self.t0) * 1000
            print(f"[{dt:9.1f} ms] {tag:5s} {msg}", file=sys.stderr)


# ---------------------------------------------------------------------------
# K-Line-Transport (serielle Schnittstelle, Echo, Break)
# ---------------------------------------------------------------------------

def set_low_latency(port, ser, trace):
    """FTDI-Latency-Timer auf 1 ms. Gibt einen Hinweistext zurueck oder None."""
    try:
        ser.set_low_latency_mode(True)
    except Exception:
        pass
    name = os.path.basename(os.path.realpath(port))
    path = f"/sys/bus/usb-serial/devices/{name}/latency_timer"
    if not os.path.exists(path):
        return None  # kein FTDI (z.B. CH340) oder anderes System
    try:
        with open(path) as f:
            value = int(f.read().strip())
        if value > 1:
            with open(path, "w") as f:
                f.write("1")
            value = 1
        trace("INFO", f"Latency-Timer {path} = {value} ms")
        return None
    except PermissionError:
        return (f"Hinweis: Latency-Timer konnte nicht gesetzt werden. Fuer "
                f"zuverlaessiges Timing einmalig ausfuehren:\n"
                f"  sudo sh -c 'echo 1 > {path}'")
    except (OSError, ValueError):
        return None


class KLine:
    """Halbduplex-K-Line ueber ein KKL-Kabel. Jedes gesendete Byte kommt als
    Echo zurueck und wird hier direkt gelesen und geprueft."""

    def __init__(self, port, baud=10400, trace=None):
        if serial is None:
            sys.exit("pyserial fehlt: pip install pyserial")
        self.trace = trace or Trace(False)
        # timeout=0 und select(): ser.timeout nie wieder setzen. Jede Aenderung
        # wuerde unter Linux bei 10400 Baud den FTDI neu programmieren.
        self.ser = serial.Serial(port, baud, timeout=0)
        self.hint = set_low_latency(port, self.ser, self.trace)

    def close(self):
        try:
            self.ser.break_condition = False
        finally:
            self.ser.close()

    def set_break(self, on):
        self.ser.break_condition = on

    def flush_input(self):
        self.ser.reset_input_buffer()

    def read(self, n, timeout):
        buf = bytearray()
        deadline = time.monotonic() + timeout
        fd = self.ser.fileno()
        while len(buf) < n:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([fd], [], [], remaining)
            if ready:
                buf += self.ser.read(n - len(buf))
        if buf:
            self.trace("RX", hexs(buf))
        return bytes(buf)

    def read_byte(self, timeout):
        b = self.read(1, timeout)
        return b[0] if b else None

    def write(self, data):
        data = bytes(data)
        self.trace("TX", hexs(data))
        self.ser.write(data)
        self.ser.flush()
        # ~1 ms pro Byte bei 10400 Baud, plus USB-Latenz
        echo = self.read(len(data), 0.05 + 0.002 * len(data))
        if echo != data:
            raise LinkError(f"Echo stimmt nicht: gesendet {hexs(data)}, "
                            f"empfangen {hexs(echo) or '(nichts)'}. "
                            f"K-Line-Verbindung pruefen.")


# ---------------------------------------------------------------------------
# Slow Init (5 Baud)
# ---------------------------------------------------------------------------

KEYS_KWP2000 = (0x6F, 0x0F)   # EF 8F ohne Paritaetsbit
KEYS_KWP1281 = (0x01, 0x0A)   # 01 8A ohne Paritaetsbit

W4_DEFAULT = 0.035           # Mitte des Fensters 25-50 ms
W4_RETRY = (0.035, 0.029, 0.044)


def send_5baud(link, address):
    """Adressbyte mit 5 Baud per Break-Umschaltung senden.
    8N1 wie NefMoto: ME7 prueft keine Paritaet, Bit 7 muss 0 sein."""
    bits = [0] + [(address >> i) & 1 for i in range(8)]  # Startbit + 8 Daten
    t0 = time.monotonic()
    for i, bit in enumerate(bits):
        link.set_break(bit == 0)
        sleep_until(t0 + (i + 1) * 0.2)
    link.set_break(False)        # Stoppbit / Ruhepegel
    time.sleep(0.02)
    link.flush_input()           # Muell, den der Break im Empfaenger erzeugt


def slow_init(link, address, trace, w4=W4_DEFAULT):
    """Kompletter Slow Init. Gibt (kb1, kb2) roh zurueck.
    KWP2000: ECU antwortet nach ~KB2 mit dem Adresskomplement.
    KWP1281: kein Komplement, das ECU beginnt direkt mit dem ersten Block."""
    trace("INIT", f"5-Baud-Adresse 0x{address:02X}, W4 {w4 * 1000:.0f} ms")
    send_5baud(link, address)

    # W1: bis 450 ms auf 0x55 warten, Null-Bytes vom Break ignorieren
    deadline = time.monotonic() + 0.6
    sync = None
    while time.monotonic() < deadline:
        b = link.read_byte(deadline - time.monotonic())
        if b is None:
            break
        if b == 0x55:
            sync = b
            break
    if sync is None:
        raise NoResponse(f"Kein Sync-Byte 0x55 auf Adresse 0x{address:02X}")

    kb = link.read(2, 0.1)
    t_kb2 = time.monotonic()
    if len(kb) != 2:
        raise NoResponse("Keybytes unvollstaendig")
    kb1, kb2 = kb[0], kb[1]

    busy_wait_until(t_kb2 + w4)
    gap = (time.monotonic() - t_kb2) * 1000
    link.write([(~kb2) & 0xFF])
    trace("INIT", f"~KB2 gesendet {gap:.1f} ms nach Empfang von KB2")

    if protocol_of(kb1, kb2) == "KWP1281":
        return kb1, kb2

    comp = link.read_byte(0.1)
    expected = (~address) & 0xFF
    if comp != expected:
        late = link.read(8, 0.4)   # zur Diagnose: kommt spaeter noch etwas?
        got = "nichts" if comp is None else f"0x{comp:02X}"
        if late:
            got += f", danach {hexs(late)}"
        raise LinkError(
            f"Adresskomplement fehlt: erwartet 0x{expected:02X}, empfangen {got} "
            f"(~KB2 nach {gap:.0f} ms gesendet)")
    trace("INIT", f"Keys {kb1:02X} {kb2:02X}, Komplement 0x{comp:02X}")
    return kb1, kb2


def protocol_of(kb1, kb2):
    keys = (kb1 & 0x7F, kb2 & 0x7F)
    if keys == KEYS_KWP2000:
        return "KWP2000"
    if keys == KEYS_KWP1281:
        return "KWP1281"
    return f"unbekannt ({kb1:02X} {kb2:02X})"


# ---------------------------------------------------------------------------
# KWP2000 (ISO 14230)
# ---------------------------------------------------------------------------

# VAG ME7 Security-Access: Seed/Key fuer die Programmier-Session.
# Tabelle und Algorithmus aus NefMotoOpenSource (GPL-3.0),
# GenerateVAGExternalRAMSendKey. Index 0x3F gilt fuer VW/Audi 2000-2003.
SEEDKEY_TABLE = (
    0x0A221289, 0x144890A1, 0x24212491, 0x290A0285, 0x42145091, 0x504822C1, 0x0A24C4C1, 0x14252229,
    0x24250525, 0x2510A491, 0x28488863, 0x29148885, 0x422184A5, 0x49128521, 0x50844A85, 0x620CC211,
    0x124452A9, 0x18932251, 0x2424A459, 0x29149521, 0x42352621, 0x4A512289, 0x52A48911, 0x11891475,
    0x22346523, 0x4A3118D1, 0x64497111, 0x0AE34529, 0x15398989, 0x22324A67, 0x2D12B489, 0x132A4A75,
    0x19B13469, 0x25D2C453, 0x4949349B, 0x524E9259, 0x1964CA6B, 0x24F5249B, 0x28979175, 0x352A5959,
    0x3A391749, 0x51D44EA9, 0x564A4F25, 0x6AD52649, 0x76493925, 0x25DE52C9, 0x332E9333, 0x68D64997,
    0x494947FB, 0x33749ACF, 0x5AD55B5D, 0x7F272A4F, 0x35BD5B75, 0x3F5AD55D, 0x5B5B6DAD, 0x6B5DAD6B,
    0x75B57AD5, 0x5DBAD56F, 0x6DBF6AAD, 0x75775EB5, 0x5AEDFED5, 0x6B5F7DD5, 0x6F757B6B, 0x5FBD5DBD,
)
SEEDKEY_INDEX = 0x3F
SEEDKEY_LOOPS = 5


def compute_key(seed, index=SEEDKEY_INDEX, loops=SEEDKEY_LOOPS):
    """Verschiebe-und-XOR-Schleife wie im Steuergeraet (32-Bit)."""
    key = seed & 0xFFFFFFFF
    for _ in range(loops):
        if key & 0x80000000:
            key = ((key << 1) & 0xFFFFFFFF) | 1
            key ^= SEEDKEY_TABLE[index]
        else:
            key = (key << 1) & 0xFFFFFFFF
    return key & 0xFFFFFFFF


SESSION_PROGRAMMING = 0x85
FLASH_ADDR = 0x800000

# Vorbedingungen fuer die Programmier-Session (Ident 0x9C, 4. Datenbyte)
PROG_PRECONDITIONS = {
    0x01: "Motor laeuft",
    0x02: "Wegfahrsperre nicht authentifiziert (am Tisch ohne Kombiinstrument normal)",
    0x04: "Security-Lockout-Countdown laeuft",
    0x08: "Vorbedingung 3",
    0x10: "Vorbedingung 4",
    0x20: "Vorbedingung 5",
    0x40: "Vorbedingung 6",
    0x80: "Vorbedingung 7",
}


def decode_preconditions(byte):
    hits = [t for bit, t in PROG_PRECONDITIONS.items() if byte & bit]
    return hits


class KWP2000:
    P3_MIN = 0.055     # Pause zwischen Antwort und naechster Anfrage

    def __init__(self, link, trace):
        self.link = link
        self.trace = trace
        self.last_rx = time.monotonic()

    @staticmethod
    def frame(data):
        data = bytes(data)
        if len(data) <= 63:
            hdr = bytes([len(data)])          # 1-Byte-Header, keine Adressen
        else:
            hdr = bytes([0x00, len(data)])    # separates Laengenbyte
        msg = hdr + data
        return msg + bytes([sum(msg) & 0xFF])

    def receive(self, timeout):
        fmt = self.link.read_byte(timeout)
        if fmt is None:
            return None
        hdr = bytearray([fmt])
        mode = fmt & 0xC0
        if mode in (0x80, 0xC0):
            addr = self.link.read(2, 0.05)
            if len(addr) != 2:
                raise LinkError("Header unvollstaendig")
            hdr += addr
        elif mode == 0x40:
            addr = self.link.read(1, 0.05)
            if len(addr) != 1:
                raise LinkError("Header unvollstaendig")
            hdr += addr
        length = fmt & 0x3F
        if length == 0:
            lb = self.link.read(1, 0.05)
            if len(lb) != 1:
                raise LinkError("Laengenbyte fehlt")
            hdr += lb
            length = lb[0]
        rest = self.link.read(length + 1, 0.1 + 0.002 * length)
        if len(rest) != length + 1:
            raise LinkError(f"Antwort unvollstaendig: {hexs(hdr + rest)}")
        data, cs = rest[:-1], rest[-1]
        if (sum(hdr) + sum(data)) & 0xFF != cs:
            raise LinkError(f"Pruefsummenfehler: {hexs(hdr + rest)}")
        self.last_rx = time.monotonic()
        return bytes(data)

    def request(self, data, timeout=1.0):
        """Sendet eine Anfrage und gibt die positive Antwort zurueck."""
        data = bytes(data)
        sid = data[0]
        sleep_until(self.last_rx + self.P3_MIN)
        self.link.write(self.frame(data))
        while True:
            resp = self.receive(timeout)
            if resp is None:
                raise NoResponse(f"Keine Antwort auf 0x{sid:02X}")
            if len(resp) >= 3 and resp[0] == 0x7F and resp[1] == sid:
                if resp[2] == 0x78:          # responsePending
                    timeout = 5.0
                    continue
                raise NegativeResponse(sid, resp[2])
            if resp and resp[0] == (sid | 0x40):
                return resp
            self.trace("WARN", f"Unerwartete Antwort ignoriert: {hexs(resp)}")

    def receive_more(self, sid, timeout=0.3):
        """Weitere Antwortframes desselben Dienstes (z.B. viele DTCs)."""
        resp = self.receive(timeout)
        if resp and resp[0] == (sid | 0x40):
            return resp
        return None

    # -- Dienste --------------------------------------------------------

    def read_ident(self, option):
        resp = self.request([0x1A, option])
        if len(resp) < 2 or resp[1] != option:
            raise LinkError(f"Unerwartete Ident-Antwort: {hexs(resp)}")
        return resp[2:]

    def read_dtcs(self):
        # wie NefMoto: Status 0x00, Gruppe 0x0000
        resp = self.request([0x18, 0x00, 0x00, 0x00])
        if len(resp) < 2:
            return []
        count = resp[1]
        raw = bytearray(resp[2:])
        while len(raw) // 3 < count:
            more = self.receive_more(0x18)
            if more is None:
                break
            raw += more[1:]
        dtcs = [(raw[i] << 8 | raw[i + 1], raw[i + 2])
                for i in range(0, len(raw) - 2, 3)]
        if len(dtcs) < count:
            self.trace("WARN", f"{count} DTCs angekuendigt, {len(dtcs)} erhalten")
        return dtcs

    def start_session(self, session):
        resp = self.request([0x10, session])
        if len(resp) < 2 or resp[1] != session:
            raise LinkError(f"Unerwartete Session-Antwort: {hexs(resp)}")

    def read_memory(self, address, size, progress=None):
        """ReadMemoryByAddress (0x23): 3 Byte Adresse, 1 Byte Laenge.
        progress(done, total) wird nach jedem Block aufgerufen."""
        out = bytearray()
        while len(out) < size:
            a = address + len(out)
            n = min(size - len(out), 0xFC)  # 0x63 + max 252 Datenbyte = 253 <= 255
            resp = self.request([0x23, (a >> 16) & 0xFF, (a >> 8) & 0xFF, a & 0xFF, n])
            chunk = resp[1:]
            if not chunk:
                raise LinkError(f"Leere Antwort beim Lesen von 0x{a:06X}")
            out += chunk[:n]
            if progress:
                progress(len(out), size)
        return bytes(out)

    def security_access(self, request_seed=0x01):
        """Login per Seed/Key. request_seed muss ungerade sein, Key folgt mit +1."""
        resp = self.request([0x27, request_seed], timeout=2.0)
        seed_bytes = resp[2:]
        if len(seed_bytes) < 4:
            if seed_bytes and not any(seed_bytes):
                return  # Seed 0 -> bereits freigeschaltet
            raise LinkError(f"Unerwartete Seed-Laenge: {hexs(resp)}")
        seed = int.from_bytes(seed_bytes[:4], "big")
        if seed == 0:
            return
        key = compute_key(seed)
        self.request([0x27, request_seed + 1, *key.to_bytes(4, "big")], timeout=2.0)

    def request_upload(self, address, size, fmt=0x00):
        """RequestUpload (0x35): 3 Byte Adresse, Format, 3 Byte Groesse."""
        self.request([0x35,
                      (address >> 16) & 0xFF, (address >> 8) & 0xFF, address & 0xFF,
                      fmt,
                      (size >> 16) & 0xFF, (size >> 8) & 0xFF, size & 0xFF], timeout=3.0)

    def transfer_upload(self, size, progress=None):
        """Holt per TransferData (0x36) 'size' Byte vom Steuergeraet."""
        out = bytearray()
        while len(out) < size:
            resp = self.request([0x36], timeout=2.0)
            chunk = resp[1:]
            if not chunk:
                raise LinkError("Leere TransferData-Antwort")
            out += chunk
            if progress:
                progress(min(len(out), size), size)
        return bytes(out[:size])

    def request_transfer_exit(self):
        self.request([0x37], timeout=2.0)

    def flash_status(self):
        """FlashInconsistent-Bit (Programmier-Flag) aus Ident 0x9C, oder None."""
        try:
            data = self.read_ident(0x9C)
        except NegativeResponse:
            return None
        return bool(data and (data[0] & 0x80))

    def prog_preconditions(self):
        """4. Byte von Ident 0x9C: Bits, die die Programmier-Session blockieren.
        Gibt (byte, liste) zurueck oder (None, []) wenn nicht lesbar."""
        try:
            data = self.read_ident(0x9C)
        except NegativeResponse:
            return None, []
        if len(data) < 4:
            return None, []
        return data[3], decode_preconditions(data[3])

    def clear_dtcs(self):
        self.request([0x14, 0x00, 0x00], timeout=3.0)

    def stop(self):
        try:
            self.request([0x82], timeout=0.5)
        except (LinkError, NegativeResponse):
            pass


# ---------------------------------------------------------------------------
# KWP1281 (nur Identbloecke lesen und Verbindung sauber beenden)
# ---------------------------------------------------------------------------

class KWP1281:
    """Jedes Byte ausser dem Blockende 0x03 wird vom Empfaenger mit seinem
    Komplement quittiert. Block: Laenge, Zaehler, Titel, Daten..., 0x03."""

    TITLE_ACK = 0x09
    TITLE_ASCII = 0xF6
    TITLE_END = 0x06

    def __init__(self, link, trace):
        self.link = link
        self.trace = trace
        self.counter = 0

    def _recv(self, timeout, ack=True):
        b = self.link.read_byte(timeout)
        if b is None:
            raise NoResponse("KWP1281: Timeout")
        if ack:
            time.sleep(0.002)
            self.link.write([(~b) & 0xFF])
        return b

    def _send(self, b, ack=True):
        self.link.write([b])
        if ack:
            c = self.link.read_byte(0.1)
            if c != (~b) & 0xFF:
                raise LinkError(f"KWP1281: Quittung fuer 0x{b:02X} fehlt/falsch")
            time.sleep(0.002)

    def recv_block(self):
        length = self._recv(1.5)
        self.counter = self._recv(0.1)
        title = self._recv(0.1)
        data = bytes(self._recv(0.1) for _ in range(length - 3))
        end = self._recv(0.1, ack=False)
        if end != 0x03:
            raise LinkError(f"KWP1281: Blockende 0x03 erwartet, 0x{end:02X} erhalten")
        self.trace("1281", f"Block Titel 0x{title:02X}: {hexs(data)}")
        return title, data

    def send_block(self, title, data=b""):
        self.counter = (self.counter + 1) & 0xFF
        time.sleep(0.01)
        for b in [len(data) + 3, self.counter, title, *data]:
            self._send(b)
        self._send(0x03, ack=False)

    def read_ident_and_end(self):
        texts = []
        for _ in range(16):  # Schutz gegen Endlosschleife
            title, data = self.recv_block()
            if title == self.TITLE_ASCII:
                texts.append(data.decode("latin-1"))
                self.send_block(self.TITLE_ACK)
            elif title == self.TITLE_ACK:
                break
            else:
                self.send_block(self.TITLE_ACK)
        self.send_block(self.TITLE_END)
        return texts


# ---------------------------------------------------------------------------
# Verbindungsaufbau
# ---------------------------------------------------------------------------

IDLE_BEFORE_INIT = 2.6   # NefMoto: >= 2,6 s Ruhe zwischen Verbindungsversuchen


def try_init(link, address, trace, w4_values, status):
    last_error = None
    for w4 in w4_values:
        status(f"Slow Init auf Adresse 0x{address:02X} (W4 {w4 * 1000:.0f} ms) ...")
        time.sleep(IDLE_BEFORE_INIT)
        try:
            return slow_init(link, address, trace, w4), w4
        except NoResponse as e:
            status(f"  keine Verbindung: {e}")
            raise   # ECU reagiert gar nicht: andere W4-Werte helfen nicht
        except LinkError as e:
            last_error = e
            status(f"  keine Verbindung: {e}")
    raise last_error


def connect(link, addresses, trace, status=print, w4_values=W4_RETRY):
    """Gibt (kwp2000_or_None, kwp1281_ident_texts, info_text) zurueck."""
    last_error = None
    for address in addresses:
        try:
            (kb1, kb2), w4 = try_init(link, address, trace, w4_values, status)
        except LinkError as e:
            last_error = e
            continue

        proto = protocol_of(kb1, kb2)
        status(f"  verbunden, Keys {kb1:02X} {kb2:02X} -> {proto}")
        if proto == "KWP2000":
            return KWP2000(link, trace), [], f"KWP2000 ueber 0x{address:02X}"

        if proto == "KWP1281":
            texts = KWP1281(link, trace).read_ident_and_end()
            status("  KWP1281-Ident gelesen, wechsle zu KWP2000 ...")
            time.sleep(0.4)
            try:
                kb1, kb2 = slow_init(link, address, trace, w4)
            except LinkError as e:
                last_error = e
                status(f"  zweiter Init fehlgeschlagen: {e}")
                return None, texts, "nur KWP1281"
            proto = protocol_of(kb1, kb2)
            if proto == "KWP2000":
                return (KWP2000(link, trace), texts,
                        f"KWP2000 ueber 0x{address:02X} (nach KWP1281)")
            # Motor laeuft: 0x01 bleibt KWP1281
            KWP1281(link, trace).read_ident_and_end()
            return None, texts, "nur KWP1281 (laeuft der Motor?)"

        last_error = LinkError(f"Unbekannte Keys {kb1:02X} {kb2:02X}")
    raise last_error or NoResponse("Keine Verbindung")


# ---------------------------------------------------------------------------
# EEPROM 95040 (ME7-Seitenlayout und Pruefsumme nach NefMoto,
# Communication/Me7Eeprom95040Checksum.cs)
# ---------------------------------------------------------------------------

EEPROM_MIRROR = 0x600000
EEPROM_SIZE = 512
PAGE_SIZE = 16
SESSION_DEFAULT = 0x81
SESSION_DEVELOPMENT = 0x86

# Seitenbeschreibung je Seite: Bit 0x0001 = Pruefsumme vorhanden,
# Bit 0x0040 = Pruefsumme um 1 versetzt. Tabelle stammt aus ME7-Images;
# bei der MED7.5 kann die Software eine eigene Tabelle haben.
PAGE_DESCRIPTORS = (
    0xFF18, 0x0017, 0x0117, 0x0207, 0x0307, 0x0437, 0x0533, 0x06B7,
    0x06F7, 0x07B3, 0x07F3, 0x08B7, 0x08F7, 0x09B3, 0x09F3, 0x0AB3,
    0x0AF3, 0x0B32, 0x0B10, 0x0B10, 0x0B10, 0x0C37, 0x0D33, 0x0E33,
    0x0F33, 0x1033, 0x1133, 0x1233, 0x1235, 0x1235, 0x13B7, 0x13F7,
)
PAGE20_FLAGS = 0x0037


def page_checksum(page_bytes, page, descriptor):
    total = sum(page_bytes[:14]) + page
    if descriptor & 0x0040:
        total -= 1
    return (-total) & 0xFFFF


def check_eeprom(image, missing=()):
    """Gibt (ok_pages, bad_pages, checked) zurueck. Fehlende Seiten zaehlen nicht."""
    ok, bad = [], []
    for page in range(EEPROM_SIZE // PAGE_SIZE):
        if page in missing:
            continue
        pb = image[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        stored = pb[14] | (pb[15] << 8)
        desc = PAGE_DESCRIPTORS[page]
        if page == 20:
            # Seite 20 traegt je nach Software eine Pruefsumme oder nicht
            if stored != page_checksum(pb, page, PAGE20_FLAGS):
                continue
            desc = PAGE20_FLAGS
        if not desc & 0x0001:
            continue
        (ok if stored == page_checksum(pb, page, desc) else bad).append(page)
    return ok, bad


RAM_SHADOW_ADDR = 0x380000
RAM_SHADOW_SIZE = 0x8000


def record_id(page):
    return PAGE_DESCRIPTORS[page] >> 8


def _slot_checksum_ok(ram, slot, page):
    desc = PAGE_DESCRIPTORS[page]
    if not (desc & 1) or page in (28, 29) or slot + 16 > len(ram):
        return False
    pb = ram[slot:slot + 16]
    return page_checksum(pb, page, desc) == (pb[14] | (pb[15] << 8))


def fill_from_shadow(image, have, ram):
    """Ergaenzt zurueckgehaltene Seiten aus dem EEPROM-Schatten im RAM.
    Vorgehen wie NefMoto: Schatten-Basis anhand bekannter Seiten finden,
    dann fehlende Seiten nur mit gueltiger Pruefsumme uebernehmen.
    Gibt (gefuellte_seiten, meldung) zurueck."""
    known = [p for p in range(32)
             if have[p] and record_id(p) != 0xFF
             and len(set(image[p * 16:p * 16 + 16])) >= 4]

    def slot_matches(page, off):
        return 0 <= off and off + 16 <= len(ram) and \
            image[page * 16:page * 16 + 16] == ram[off:off + 16]

    def score(base):
        return sum(1 for p in known if slot_matches(p, base + record_id(p) * 16))

    cands = set()
    for p in known:
        for half in range((len(ram) - 16) // 2 + 1):
            if slot_matches(p, half * 2):
                base = half * 2 - record_id(p) * 16
                if base >= 0:
                    cands.add(base)
    ranked = sorted(((score(b), b) for b in cands), reverse=True)[:2]
    if not ranked or ranked[0][0] < 4 or (len(ranked) > 1 and ranked[1][0] == ranked[0][0]):
        return [], "EEPROM-Schatten im RAM nicht gefunden, Seiten bleiben FF."

    base = ranked[0][1]
    filled, rejected = [], []
    for page in range(32):
        if have[page] or record_id(page) == 0xFF:
            continue
        slot = base + record_id(page) * 16
        if slot + 16 > len(ram):
            continue
        if _slot_checksum_ok(ram, slot, page):
            image[page * 16:page * 16 + 16] = ram[slot:slot + 16]
            have[page] = True
            filled.append(page)
        else:
            rejected.append(page)
    msg = f"EEPROM-Schatten bei 0x{RAM_SHADOW_ADDR + base:06X} ({ranked[0][0]} Seiten stimmen ueberein)."
    if filled:
        msg += f" Ergaenzt: Seite {', '.join(map(str, filled))} (Pruefsumme gueltig)."
    if rejected:
        msg += f" Seite {', '.join(map(str, rejected))} ohne gueltige Pruefsumme, bleibt FF."
    return filled, msg


FLAG_PAGE = 30
FLAG_BYTE = 0x1E8          # Flash-"programmiert"-Flag, Bit 0x80 (0 = sauber)


def reset_flash_flag(image):
    """Loescht das Flash-Flag (0x1E8 Bit 0x80) und zieht die Seiten-30-Pruefsumme
    nach. Gibt (neue_bytes, geaendert) zurueck."""
    d = bytearray(image)
    if len(d) != EEPROM_SIZE:
        raise ValueError(f"EEPROM muss {EEPROM_SIZE} Byte haben")
    if not (d[FLAG_BYTE] & 0x80):
        return bytes(d), False
    d[FLAG_BYTE] &= ~0x80
    pb = d[FLAG_PAGE * 16:FLAG_PAGE * 16 + 16]
    c = page_checksum(pb, FLAG_PAGE, PAGE_DESCRIPTORS[FLAG_PAGE])
    d[FLAG_PAGE * 16 + 14] = c & 0xFF
    d[FLAG_PAGE * 16 + 15] = (c >> 8) & 0xFF
    return bytes(d), True


def read_eeprom(kwp, status=print, shadow=False):
    """Liest alle 32 Seiten. Verweigerte Seiten bleiben 0xFF."""
    kwp.start_session(SESSION_DEVELOPMENT)
    image = bytearray(b"\xff" * EEPROM_SIZE)
    missing = {}
    for page in range(EEPROM_SIZE // PAGE_SIZE):
        addr = EEPROM_MIRROR + page * PAGE_SIZE
        try:
            image[page * PAGE_SIZE:(page + 1) * PAGE_SIZE] = kwp.read_memory(addr, PAGE_SIZE)
        except NegativeResponse as e:
            if e.nrc in (0x11, 0x80) and page == 0:
                raise LinkError("Das Steuergeraet stellt den EEPROM-Spiegel in der "
                                "Development-Session nicht bereit (NRC "
                                f"0x{e.nrc:02X}).")
            missing[page] = e.nrc
        status(f"\r  Seite {page + 1:2d}/32", end="")
    status("")
    if shadow and missing:
        status(f"  lese RAM-Schatten 0x{RAM_SHADOW_ADDR:06X} "
               f"({RAM_SHADOW_SIZE // 1024} KB, dauert ueber K-Line ca. 45 s) ...")
        t0 = time.monotonic()

        def ram_progress(done, total):
            dt = time.monotonic() - t0
            rate = done / dt if dt > 0 else 0
            rest = (total - done) / rate if rate > 0 else 0
            status(f"\r    {done:5d}/{total} Byte ({100 * done // total:3d} %), "
                   f"noch ca. {rest:4.0f} s", end="")
        try:
            ram = kwp.read_memory(RAM_SHADOW_ADDR, RAM_SHADOW_SIZE, progress=ram_progress)
            status("")
            have = [image[p * 16:p * 16 + 16] != b"\xff" * 16 for p in range(32)]
            filled, msg = fill_from_shadow(image, have, bytearray(ram))
            status("  " + msg)
            for p in filled:
                missing.pop(p, None)
        except (LinkError, NegativeResponse) as e:
            status(f"\n  RAM-Schatten nicht lesbar ({e}), Seiten bleiben FF.")
    try:
        kwp.start_session(SESSION_DEFAULT)
    except (LinkError, NegativeResponse):
        pass
    return bytes(image), missing


def cmd_eeprom(kwp, outfile, shadow=False):
    print("\n== EEPROM (95040 ueber KWP2000-Spiegel 0x600000) ==")
    image, missing = read_eeprom(kwp, status=lambda *a, **k: print(*a, **k, flush=True),
                                 shadow=shadow)

    if os.path.exists(outfile):
        base, ext = os.path.splitext(outfile)
        outfile = f"{base}_{time.strftime('%Y%m%d_%H%M%S')}{ext or '.bin'}"
    with open(outfile, "wb") as f:
        f.write(image)

    print(f"  Gespeichert:    {outfile} ({len(image)} Byte)")
    print(f"  SHA-256:        {hashlib.sha256(image).hexdigest()}")
    if missing:
        txt = ", ".join(f"{p} (0x{p * PAGE_SIZE:03X}, NRC 0x{n:02X})"
                        for p, n in sorted(missing.items()))
        print(f"  Verweigert:     Seite {txt} -> in der Datei 0xFF")
    else:
        print("  Verweigert:     keine, alle 32 Seiten gelesen")

    ok, bad = check_eeprom(image, missing)
    print(f"  Pruefsummen:    {len(ok)} ok, {len(bad)} falsch"
          + (f" (Seiten {', '.join(map(str, bad))})" if bad else ""))
    if bad:
        print("                  Hinweis: Seitentabelle stammt von ME7; bei MED7.5 "
              "koennen einzelne Seiten anders belegt sein.")

    part = image[0x1C2:0x1C2 + 11]
    if all(0x20 <= b < 0x7F for b in part):
        print(f"  Teilenummer:    {part.decode('ascii').strip()} (Offset 0x1C2)")
    else:
        print(f"  Teilenummer:    bei 0x1C2 nicht lesbar [{hexs(part)}]")
    if image == b"\xff" * EEPROM_SIZE or image == bytes(EEPROM_SIZE):
        print("  WARNUNG: Datei ist leer (nur FF bzw. 00), Inhalt nicht verwertbar.")
    print("  Zur Kontrolle ein zweites Mal lesen und vergleichen:  cmp datei1.bin datei2.bin")


# ---------------------------------------------------------------------------
# Ausgabe
# ---------------------------------------------------------------------------

IDENT_OPTIONS = [
    (0x9B, "Kalibrierungs-Ident (VAG)"),
    (0x87, "VAG-Teilenummer"),
    (0x91, "VAG-Hardwarenummer"),
    (0x88, "VAG-Softwarenummer"),
    (0x89, "VAG-Softwareversion"),
    (0x92, "Bosch-Hardwarenummer"),
    (0x94, "Bosch-Softwarenummer"),
    (0x8A, "Systemlieferant"),
    (0x8C, "Seriennummer"),
    (0x90, "Fahrgestellnummer"),
    (0x97, "System / Motor"),
    (0x9C, "Flash-Status (roh)"),
]


def format_value(data):
    stripped = data.rstrip(b"\x00\xff ")
    if stripped and all(0x20 <= b < 0x7F for b in stripped):
        return stripped.decode("ascii").strip()
    # gemischte Daten: lesbare Abschnitte (ab 3 Zeichen) zeigen, Rest als Hex
    runs, cur = [], ""
    for b in data:
        if 0x20 <= b < 0x7F:
            cur += chr(b)
        else:
            if len(cur.strip()) >= 3:
                runs.append(cur.strip())
            cur = ""
    if len(cur.strip()) >= 3:
        runs.append(cur.strip())
    text = " | ".join(runs)
    return f"{text}\n{'':32s} [{hexs(data)}]" if text else f"[{hexs(data)}]"


def dtc_name(code):
    letter = "PCBU"[code >> 14]
    sae = f"{letter}{(code >> 12) & 3}{code & 0xFFF:03X}"
    digits = f"{code & 0x3FFF:04X}"
    vag = f" / VAG {16384 + int(digits)}" if letter == "P" and digits.isdigit() else ""
    return sae + vag


DTC_STATUS_BITS = [
    (0x01, "aktuell (pending)"),
    (0x02, "in diesem Zyklus (pending)"),
    (0x04, "Test laeuft"),
    (0x08, "Test gesperrt"),
    (0x10, "Test unvollstaendig"),
    (0x20, "gespeichert"),
    (0x40, "aktuell bestaetigt"),
    (0x80, "in diesem Zyklus bestaetigt"),
]


def dtc_status(st):
    return ", ".join(t for bit, t in DTC_STATUS_BITS if st & bit) or "-"


def cmd_info(kwp):
    print("\n== Identifikation ==")
    for opt, label in IDENT_OPTIONS:
        try:
            print(f"  {label:28s} {format_value(kwp.read_ident(opt))}")
        except NegativeResponse as e:
            print(f"  {label:28s} (nicht unterstuetzt, NRC 0x{e.nrc:02X})")


def cmd_dtc(kwp):
    print("\n== Fehlerspeicher ==")
    dtcs = kwp.read_dtcs()
    if not dtcs:
        print("  Keine Fehler gespeichert.")
    for code, st in dtcs:
        print(f"  {dtc_name(code):18s} Status 0x{st:02X}: {dtc_status(st)}")


def cmd_clear(kwp, assume_yes):
    print("\n== Fehlerspeicher loeschen ==")
    if not assume_yes:
        ans = input("  Fehlerspeicher wirklich loeschen? Vorher lesen und notieren! [j/N] ")
        if ans.strip().lower() not in ("j", "ja", "y", "yes"):
            print("  Abgebrochen.")
            return
    kwp.clear_dtcs()
    print("  Geloescht.")


def read_flash(kwp, address, size, status=print, progress=None, method="upload"):
    """Flash ueber OBD lesen. method:
    'upload' = Programmier-Session, Login, RequestUpload (0x35) -> setzt das Flag.
    'read23' = Programmier-Session, Login, dann ReadMemoryByAddress (0x23) OHNE 0x35.
               Hypothese: die Session weitet die 0x23-Freigabe auf den Flash aus und
               das Flag bleibt klar. Unbestaetigt; kann weiter NRC 0x12 liefern."""
    status("  oeffne Programmier-Session und logge ein ...")
    kwp.start_session(SESSION_PROGRAMMING)
    kwp.security_access()
    if method == "read23":
        status("  Login ok. Lese Flash ueber 0x23 (kein RequestUpload) ...")
        return kwp.read_memory(address, size, progress=progress)
    status("  Login ok. RequestUpload ...")
    kwp.request_upload(address, size)
    data = kwp.transfer_upload(size, progress=progress)
    kwp.request_transfer_exit()
    return data


def cmd_readflash(kwp, size, outfile, method="upload"):
    label = "ReadMemoryByAddress 0x23, kein 0x35 [Hypothese]" if method == "read23" \
        else "RequestUpload 0x35"
    print(f"\n== Flash ueber OBD lesen ({label}) ==")
    before = kwp.flash_status()
    print(f"  Programmier-Flag vorher: {_flag_text(before)}")
    pc_byte, pc_list = kwp.prog_preconditions()
    if pc_byte:
        print("  Programmier-Session blockiert durch:")
        for t in pc_list:
            print(f"    - {t}")
        if pc_byte == 0x02:
            print("  => Dieses Steuergeraet gibt den Flash ueber OBD nur im Auto her\n"
                  "     (Zuendung an, Kombiinstrument angeschlossen). Am Tisch: Bootmode.")
        return
    dur = size / (10400 / 10) + size / 200 * 0.06
    print(f"  Lese 0x{size:X} Byte bei 10400 Baud, das dauert ca. {dur / 60:.0f}-{dur / 60 + 3:.0f} min.")
    t0 = time.monotonic()

    def prog(done, total):
        dt = time.monotonic() - t0
        rate = done / dt if dt > 0 else 0
        rest = (total - done) / rate if rate > 0 else 0
        print(f"\r    0x{done:06X}/0x{total:06X} ({100 * done // total:3d} %), "
              f"noch ca. {rest / 60:4.1f} min", end="", flush=True)
    try:
        data = read_flash(kwp, FLASH_ADDR, size, progress=prog, method=method)
    except NegativeResponse as e:
        print(f"\n  Abgelehnt: NRC 0x{e.nrc:02X} ({NRC_TEXT.get(e.nrc, '?')}).")
        if method == "read23" and e.nrc in (0x11, 0x12, 0x31):
            print("  0x23 gibt den Flash auch in der Programmier-Session nicht her.\n"
                  "  Die Hypothese trifft fuer dieses Steuergeraet nicht zu; nimm 0x35 oder Bootmode.")
        if e.nrc == 0x22:
            print("  Bedingung nicht erfuellt: laeuft der Motor? Am Tisch Pin 121 auf +12 V noetig?")
        try:
            kwp.start_session(SESSION_DEFAULT)
        except (LinkError, NegativeResponse):
            pass
        return
    print()

    if os.path.exists(outfile):
        base, ext = os.path.splitext(outfile)
        outfile = f"{base}_{time.strftime('%Y%m%d_%H%M%S')}{ext or '.bin'}"
    with open(outfile, "wb") as f:
        f.write(data)
    print(f"  Gespeichert:    {outfile} ({len(data)} Byte)")
    print(f"  SHA-256:        {hashlib.sha256(data).hexdigest()}")

    try:
        kwp.start_session(SESSION_DEFAULT)
    except (LinkError, NegativeResponse):
        pass
    after = kwp.flash_status()
    print(f"  Programmier-Flag nachher: {_flag_text(after)}")
    if after:
        print("  Hinweis: Der Flash-Konsistenz-Flag ist jetzt gesetzt und das Steuergeraet\n"
              "  hat seinen Programmierzaehler im EEPROM erhoeht (0x1E8/0x1E9). Der Flash-\n"
              "  INHALT bleibt unveraendert. Ein P0602 entsteht dadurch nicht, solange der\n"
              "  Flash konsistent ist. Fuer ein unberuehrtes EEPROM im Bootmode zuruecksetzen.")


def _flag_text(v):
    return "unbekannt" if v is None else ("gesetzt" if v else "nicht gesetzt")


def cmd_readmem(kwp, address, size, outfile=None):
    print(f"\n== readmem 0x{address:06X}, {size} Byte (ReadMemoryByAddress 0x23) ==")
    kwp.start_session(SESSION_DEVELOPMENT)
    try:
        data = kwp.read_memory(address, size)
    except NegativeResponse as e:
        print(f"  Abgelehnt: NRC 0x{e.nrc:02X} ({NRC_TEXT.get(e.nrc, '?')}). "
              "Dieser Bereich wird ueber 0x23 nicht herausgegeben.")
        if address >= FLASH_ADDR:
            print("  Hinweis: Das war die Development-Session. Den Flash ueber 0x23 in der\n"
                  "  Programmier-Session testest du mit 'readflash --via23' (Menue o, Methode 2).")
        return
    finally:
        try:
            kwp.start_session(SESSION_DEFAULT)
        except (LinkError, NegativeResponse):
            pass
    print(f"  Gelesen: {len(data)} Byte, SHA-256 {hashlib.sha256(data).hexdigest()}")
    preview = data[:64]
    for i in range(0, len(preview), 16):
        row = preview[i:i + 16]
        text = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in row)
        print(f"  {address + i:06X}  {hexs(row):<47s}  {text}")
    if outfile:
        if os.path.exists(outfile):
            base, ext = os.path.splitext(outfile)
            outfile = f"{base}_{time.strftime('%Y%m%d_%H%M%S')}{ext or '.bin'}"
        with open(outfile, "wb") as f:
            f.write(data)
        print(f"  Gespeichert: {outfile}")


def cmd_raw(kwp, hexbytes):
    data = bytes(int(h, 16) for h in hexbytes)
    print(f"\n== Raw: {hexs(data)} ==")
    try:
        print(f"  Antwort: {hexs(kwp.request(data))}")
    except NegativeResponse as e:
        print(f"  {e}")


# ---------------------------------------------------------------------------
# Hauptprogramm
# ---------------------------------------------------------------------------

def parse_args(argv):
    ap = argparse.ArgumentParser(
        description="K-Line-Diagnose fuer Bosch ME7/MED7 (VAG) unter Linux")
    ap.add_argument("--port", required=True, help="z.B. /dev/ttyUSB0")
    ap.add_argument("--address", type=lambda s: int(s, 0), action="append",
                    help="Slow-Init-Adresse (Standard: 0x11, dann 0x01)")
    ap.add_argument("--w4", type=float, default=None,
                    help="W4 in ms fest vorgeben (Standard: 35, dann 29 und 44)")
    ap.add_argument("--via23", action="store_true",
                    help="readflash: Flash in der Programmier-Session ueber 0x23 lesen "
                         "(ohne 0x35, Hypothese, flag-frei) statt RequestUpload")
    ap.add_argument("--shadow", action="store_true",
                    help="eeprom: zurueckgehaltene Seiten aus dem RAM-Schatten ergaenzen")
    ap.add_argument("-o", "--out", default=None,
                    help="Dateiname fuer eeprom (Standard: eeprom_<Datum>.bin)")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="keine Rueckfrage beim Loeschen")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="alle Bytes mit Zeitstempel auf stderr ausgeben")
    ap.add_argument("commands", nargs="*",
                    help="info, dtc, clear, eeprom, raw <hex...> (Standard: info dtc)")
    # Store-true-Flags vorab herausziehen, damit ihre Position zwischen den
    # Befehls-Token egal ist (argparse mischt sie sonst nicht mit nargs="*").
    pre = {f: (f in argv) for f in ("--via23", "--shadow")}
    argv = [a for a in argv if a not in pre]
    args = ap.parse_args(argv)
    args.via23 = args.via23 or pre["--via23"]
    args.shadow = args.shadow or pre["--shadow"]

    cmds, raw, i = [], [], 0
    args.readmem = None
    args.readflash = None
    c = args.commands or ["info", "dtc"]
    while i < len(c):
        if c[i] == "raw":
            raw = c[i + 1:]
            if not raw:
                ap.error("raw braucht Hex-Bytes, z.B. raw 1A 9B")
            cmds.append("raw")
            break
        if c[i] == "readflash":
            try:
                sz = int(c[i + 1], 0) if len(c) > i + 1 and not c[i + 1].endswith(
                    (".bin", ".ori")) else 0x100000
                fn = None
                for a in c[i + 1:]:
                    if a.endswith((".bin", ".ori")):
                        fn = a
                args.readflash = (sz, fn)
            except ValueError:
                ap.error("readflash: Groesse ungueltig")
            cmds.append("readflash")
            break
        if c[i] == "readmem":
            if len(c) < i + 3:
                ap.error("readmem braucht ADRESSE und GROESSE, z.B. readmem 0x800000 0x100")
            try:
                args.readmem = (int(c[i + 1], 0), int(c[i + 2], 0),
                                c[i + 3] if len(c) > i + 3 else None)
            except ValueError:
                ap.error("readmem: Adresse/Groesse ungueltig")
            cmds.append("readmem")
            break
        if c[i] not in ("info", "dtc", "clear", "eeprom"):
            ap.error(f"unbekannter Befehl: {c[i]}")
        cmds.append(c[i])
        i += 1
    args.cmds, args.raw = cmds, raw
    return args


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    trace = Trace(args.verbose)

    try:
        link = KLine(args.port, trace=trace)
    except Exception as e:
        msg = f"Port {args.port} konnte nicht geoeffnet werden: {e}"
        if "Permission" in str(e):
            msg += "\nTipp: sudo usermod -aG dialout $USER  (danach neu anmelden)"
        print(msg)
        return 2
    if link.hint:
        print(link.hint)

    kwp = None
    try:
        w4_values = (args.w4 / 1000,) if args.w4 else W4_RETRY
        kwp, texts1281, how = connect(link, args.address or [0x11, 0x01], trace,
                                      w4_values=w4_values)
        print(f"\nVerbindung: {how}")
        if texts1281:
            print("\n== KWP1281-Ident ==")
            for t in texts1281:
                print(f"  {t.strip()}")
        if kwp is None:
            print("\nKWP2000 nicht verfuegbar; Fehlerspeicher hier nur ueber KWP2000.")
            return 1
        for cmd in args.cmds:
            if cmd == "info":
                cmd_info(kwp)
            elif cmd == "dtc":
                cmd_dtc(kwp)
            elif cmd == "clear":
                cmd_clear(kwp, args.yes)
            elif cmd == "eeprom":
                cmd_eeprom(kwp, args.out or
                           f"eeprom_{time.strftime('%Y%m%d_%H%M%S')}.bin",
                           shadow=args.shadow)
            elif cmd == "readmem":
                cmd_readmem(kwp, *args.readmem)
            elif cmd == "readflash":
                sz, fn = args.readflash
                cmd_readflash(kwp, sz, fn or f"flash_{time.strftime('%Y%m%d_%H%M%S')}.bin",
                              method="read23" if args.via23 else "upload")
            elif cmd == "raw":
                cmd_raw(kwp, args.raw)
        return 0
    except (LinkError, NegativeResponse) as e:
        print(f"\nFehler: {e}")
        print("Mit -v siehst du jedes Byte; das hilft bei der Fehlersuche.")
        return 1
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
        return 1
    finally:
        if kwp is not None:
            kwp.stop()
        link.close()


if __name__ == "__main__":
    sys.exit(main())
