"""
OBD-Flashen und -Lesen ueber KWP2000 nach dem VAG-Ablauf, gesteuert durch eine SGO.

Ablauf Schreiben (je Block der SGO):
  10 85                         Programmier-Session
  27 01 / 27 02 <Key>           Login, Key per SA2-Skript der SGO
  31 C4 Start Ende [Kennung]    Loeschen, Ergebnis per 33 C4 abfragen
  34 Adr Format Groesse         Download anmelden (Antwort 74 <max. Blocklaenge>)
  36 <Daten> ...                Uebertragen (Strom genau wie in der SGO)
  37                            Uebertragung beenden
  31 C5 Start Ende Summe        Pruefung, Ergebnis per 33 C5 -> 73 C5 00
  82                            Kommunikation beenden

Fuer den 4MV ist jeder Schritt im Bootloader belegt (profiles.PROFILES["4mv"].notes).
Jeder unerwartete Schritt bricht ab; jede Botschaft wird ins Protokoll geschrieben.
"""
import json
import time

from .sa2 import run as sa2_run


class FlashAbort(Exception):
    pass


class Nrc(Exception):
    """Negative Antwort; kompatibel zu med7diag.NegativeResponse ueber .sid/.nrc."""

    def __init__(self, sid, nrc):
        self.sid, self.nrc = sid, nrc
        super().__init__(f"NRC 0x{nrc:02X} auf 0x{sid:02X}")


def _nrc_of(exc):
    return getattr(exc, "nrc", None)


def a3(v):
    return [(v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF]


class Logger:
    def __init__(self, path=None, echo=None):
        self.path, self.echo = path, echo
        self.f = open(path, "a", encoding="utf-8") if path else None

    def __call__(self, kind, **kw):
        rec = {"t": round(time.time(), 3), "art": kind, **kw}
        if self.f:
            self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.f.flush()
        if self.echo:
            self.echo(rec)

    def close(self):
        if self.f:
            self.f.close()


class VagFlasher:
    def __init__(self, kwp, profile, log=None, status=print, poll_timeout=300.0):
        self.kwp, self.p = kwp, profile
        sim = getattr(kwp, "simulated", False)
        # Boot4MV r06 (0x3F2E) hat P3max = 250 ms -> Pausen muessen unter 250 ms bleiben
        self.first_delay = 0.0 if sim else (0.08 if profile.key == "4mv" else 1.0)
        self.poll_delay = 0.0 if sim else (0.10 if profile.key == "4mv" else 0.5)
        self.c5_ok = 0               # erfolgreiche 33-C5-Abfragen in dieser Sitzung
        self.c5_ctr = 0              # Abbild von [1BB5] im Bootloader
        self.c5_letztes_ok = None
        self.c5_guter_block = None
        self.writes = 0              # Downloads in dieser Sitzung
        self.abschluss_nach = -1     # nach wie vielen Downloads der Abschluss zuletzt lief
        self.boot_frei = False       # Chip-Erase-Modus: Bootbereich darf geschrieben werden
        self.upload_done = False     # nach 0x35 laesst der MED7-Bootloader den Abschluss aus
        self.abschluss = True
        self.plan = None             # fortschritt.Plan: Schritte und Gesamtfortschritt
        self._step = -1
        self.log = log or Logger()
        self.status = status
        self.poll_timeout = poll_timeout
        self.erase_sent = False      # ab hier ist der Inhalt im Steuergeraet nicht mehr sicher

    def _next(self):
        if self.plan is not None:
            self._step += 1
            self.plan.start(self._step)

    def _part(self, frac):
        if self.plan is not None:
            self.plan.part(frac)

    # -------------------------------------------------------------- Grundlagen
    def req(self, data, timeout=2.0, what=""):
        data = bytes(data)
        self.log("tx", what=what, data=data[:24].hex(" ") + (" ..." if len(data) > 24 else ""), n=len(data))
        try:
            resp = self.kwp.request(data, timeout=timeout)
        except Exception as e:
            self.log("fehler", what=what, err=str(e), nrc=_nrc_of(e))
            raise
        self.log("rx", what=what, data=resp[:24].hex(" ") + (" ..." if len(resp) > 24 else ""), n=len(resp))
        return resp

    def poll(self, data, what, expect, first_delay=None):
        """Ergebnis abfragen, solange das Steuergeraet 'busy' meldet (Profil: busy_nrcs).

        MED7: 7F 33 23 = laeuft noch. 7F 33 10 heisst 'nicht gestartet' ODER 'fehlgeschlagen' -
        der Bootloader loescht das Fehlerbit beim Melden, eine Wiederholung saehe danach wie
        Erfolg aus. Deshalb wird 0x10 nie wiederholt, und die erste Abfrage kommt erst nach
        first_delay Sekunden (dann laeuft der Auftrag sicher)."""
        busy = tuple(getattr(self.p, "busy_nrcs", (0x21,)))
        first_delay = self.first_delay if first_delay is None else first_delay
        if first_delay:
            time.sleep(first_delay)
        t0 = time.monotonic()
        while True:
            try:
                resp = self.req(data, timeout=5.0, what=what)
            except Exception as e:
                if _nrc_of(e) in busy and time.monotonic() - t0 < self.poll_timeout:
                    if self.poll_delay:
                        time.sleep(self.poll_delay)
                    continue
                raise
            if resp[:len(expect)] != bytes(expect):
                raise FlashAbort(f"{what}: unerwartete Antwort {resp.hex(' ')}")
            return resp

    # -------------------------------------------------------------- Schritte
    def status_9c(self):
        """6. Byte der Antwort auf 1A 9C (4MV: Status, Bit 2 = Sperre laeuft) oder None."""
        try:
            r = self.req([0x1A, 0x9C], timeout=2.0, what="status")
        except Exception:
            return None
        return r[5] if len(r) > 5 and r[:2] == b"\x5a\x9c" else None

    def login_erlaubt_pruefen(self, wo):
        """4MV: Meldet das Steuergeraet Bit 1 im Status, beantwortet der Bootloader 27 01 nicht mit einem Seed,
        sondern setzt Sperrzeit und Marke im EEPROM. Dann gar nicht erst einloggen."""
        bit = getattr(self.p, "login_verbot_bit", 0)
        if not bit or getattr(self.kwp, "simulated", False):
            return
        st = self.status_9c()
        self.log("info", what="status_9c", wo=wo, status=None if st is None else f"{st:02X}")
        if st is not None and st & bit:
            raise FlashAbort(f"Steuergeraet meldet Status 0x{st:02X} ({wo}): Bit 1 gesetzt (WFS3 nicht freigegeben) - "
                             "der Bootloader wuerde auf 27 01 keinen Seed geben, sondern die Login-Sperre setzen. "
                             "Abgebrochen vor dem Login (auf dem Tisch --direkt nutzen oder im Auto mit angelerntem "
                             "Schluessel/Kombiinstrument)")

    def programming_session(self):
        self.login_erlaubt_pruefen("Anwendung, vor 10 85")
        self.status("Programmier-Session (10 85) ...")
        r = self.req([0x10, 0x85], timeout=3.0, what="session")
        if r[:2] != b"\x50\x85":
            raise FlashAbort(f"Session: Antwort {r.hex(' ')}")

    def sperre_abwarten(self, max_s=2400.0):
        """4MV: Login-Sperrzeit nach einem frueheren falschen Key (0x1C = 28 Ticks).
        Waehrend sie laeuft, darf KEIN 27 01 kommen (startet sie neu). Boot4MV r06 hat P3max = 250 ms
        (0x3F4A = 0x00FA), deshalb wird 3E alle ~100 ms gesendet (nicht alle 2 s!). Abbruch sofort,
        wenn der Bootloader nicht mehr antwortet."""
        bit = getattr(self.p, "login_sperre_bit", 0)
        if not bit or getattr(self.kwp, "simulated", False):
            return False

        def gesperrt():
            r = self.req([0x1A, 0x9C], timeout=1.0, what="status")
            if len(r) <= 5 or r[:2] != b"\x5a\x9c":
                raise FlashAbort(f"Status 1A 9C: unerwartete Antwort {r.hex(' ')}")
            st = r[5]
            return bool(st & bit), st

        try:
            g, st = gesperrt()
        except Exception:
            return False
        if not g:
            return False
        self.status("  Login-Sperrzeit laeuft (frueherer falscher Key, Marke im EEPROM). Halte Bootloader mit 3E "
                    "(alle ~100 ms, P3max=250 ms) ohne 27 01 ...")
        t0 = last = last_min = time.monotonic()
        fehler = 0
        ok_3e = 0
        bestaetigt = False
        while True:
            time.sleep(0.05)
            now = time.monotonic()
            try:
                if now - last >= 10.0:
                    last = now
                    g, st = gesperrt()
                    fehler = 0
                    if not g:
                        self.status(f"  Sperrzeit abgelaufen nach {now - t0:.0f} s (Status 0x{st:02X}, {ok_3e}x 3E->7E)")
                        self.log("info", what="sperrzeit", sekunden=round(now - t0), ok_3e=ok_3e, status=f"{st:02X}")
                        return True
                    if not bestaetigt:
                        bestaetigt = True
                        self.status(f"  ... Bootloader aktiv ({ok_3e}x 3E->7E, 1A 9C Status 0x{st:02X}) - "
                                    f"Sperrzeit laeuft ({now - t0:.0f} s)")
                    elif now - last_min >= 60.0:
                        last_min = now
                        self.status(f"  ... Sperrzeit laeuft noch ({(now - t0) / 60:.1f} min, "
                                    f"{ok_3e}x 3E->7E, Status 0x{st:02X})")
                else:
                    # Kurzer Timeout (120 ms < P3max=250 ms): beim Ablauf des Timers blockiert Boot4MV 0x27EE
                    # fuer ~10 ms beim Loeschen von EEPROM 0x05A; ein verschlucktes 3E wird so rechtzeitig wiederholt.
                    r = self.kwp.request(b"\x3e", timeout=0.12)
                    if r[:1] != b"\x7e":
                        raise FlashAbort(f"TesterPresent: unerwartete Antwort {r.hex(' ')}")
                    ok_3e += 1
                    if ok_3e == 1:
                        self.log("info", what="tester_present", rx=r.hex(" "))
                    fehler = 0
            except Exception as e:
                fehler += 1
                self.log("fehler", what="sperre_keepalive", err=str(e), versuch=fehler, ok_3e=ok_3e)
                if fehler >= 5:
                    raise FlashAbort(f"Verbindung zum Bootloader waehrend der Sperrzeit verloren ({e}) - "
                                     "Steuergeraet hat den Bootloader verlassen")
            if now - t0 > max_s:
                raise FlashAbort(f"Login-Sperrzeit nach {max_s / 60:.0f} min nicht abgelaufen - Zuendung aus, "
                                 "spaeter erneut versuchen")

    def bootloader_pruefen(self):
        """4MV: Bootloader-Kennung (1A 9B) mit der Version vergleichen, fuer die das SA2 geprueft ist.
        Ein falscher Key setzt die Sperr-Marke im EEPROM - lieber vor dem Login aufhoeren."""
        soll = getattr(self.p, "bootloader_kennung", b"")
        if not soll or getattr(self.kwp, "simulated", False):
            return
        try:
            r = self.req([0x1A, 0x9B], timeout=2.0, what="bootloader_ident")
        except Exception as e:
            self.status(f"  Bootloader-Kennung nicht lesbar ({e}) - weiter")
            return
        txt = bytes(r[2:]).decode("latin-1", "replace")
        self.log("info", what="bootloader", ident=txt)
        if soll in r:
            self.status(f"  Bootloader: {soll.decode()}")
            return
        # Bei Einstieg ueber 10 85 aus der Anwendung liefert 1A 9B die Kalibrier-Ident und 1A D0 den Bootloader
        try:
            r2 = self.req([0x1A, 0xD0], timeout=2.0, what="bootloader_ident_d0")
            if soll in r2:
                self.log("info", what="bootloader_d0", ident=bytes(r2[2:]).decode("latin-1", "replace"))
                self.status(f"  Bootloader: {soll.decode()}")
                return
            r = r2 if (soll.split(b" r")[0] in r2) else r
        except Exception:
            pass
        familie = soll.split(b" r")[0]
        if familie in r:
            raise FlashAbort(f"Bootloader-Version unbekannt ({txt.strip()!r}, geprueft ist {soll.decode()!r}) - "
                             "Login abgebrochen: ein falscher Key wuerde die Login-Sperre im EEPROM setzen")
        self.status(f"  Bootloader-Kennung ohne bekannte Version: {txt.strip()!r} - weiter")

    def login(self, sa2_script):
        self.status("Login (27 01 / 27 02) ...")
        self.bootloader_pruefen()
        self.login_erlaubt_pruefen("Bootloader, vor 27 01")
        self.sperre_abwarten()
        try:
            r = self.req([0x27, 0x01], timeout=3.0, what="seed")
        except Exception as e:
            if _nrc_of(e) != 0x37 or not getattr(self.p, "login_sperre_bit", 0):
                raise
            if not self.sperre_abwarten():
                raise
            r = self.req([0x27, 0x01], timeout=3.0, what="seed")
        seed_b = r[2:6]
        if len(seed_b) < 4:
            raise FlashAbort(f"Seed unvollstaendig: {r.hex(' ')}")
        seed = int.from_bytes(seed_b, "big")
        if seed == 0:
            self.status("  bereits freigeschaltet (Seed 0)")
            return
        key = sa2_run(sa2_script, seed)
        self.log("info", what="key", seed=f"{seed:08X}", key=f"{key:08X}")
        r = self.req([0x27, 0x02, *key.to_bytes(4, "big")], timeout=3.0, what="key")
        if r[:2] != b"\x67\x02":
            raise FlashAbort(f"Login abgelehnt: {r.hex(' ')}")

    def check_range(self, start, end):
        if self.boot_frei:
            return
        ps, pe = self.p.protected
        if not (end < ps or start > pe):
            raise FlashAbort(f"Bereich 0x{start:06X}-0x{end:06X} beruehrt den geschuetzten Bootbereich "
                             f"0x{ps:06X}-0x{pe:06X}")

    def erase(self, start, end, fingerprint=b""):
        self.check_range(start, end)
        self.status(f"Loeschen 0x{start:06X}-0x{end:06X} ...")
        data = [0x31, 0xC4, *a3(start), *a3(end)]
        if self.p.erase_fingerprint:
            if len(fingerprint) != 6 or not any(fingerprint):
                raise FlashAbort("Loeschkennung: 6 Byte, nicht alle 0")
            data += list(fingerprint)
        self.erase_sent = True
        r = self.req(data, timeout=10.0, what="erase")
        if r[:2] != b"\x71\xC4":
            raise FlashAbort(f"Loeschen: Antwort {r.hex(' ')}")
        self.poll([0x33, 0xC4], "erase-ergebnis", [0x73, 0xC4])

    def request_download(self, addr, fmt, size):
        self.check_range(addr, addr + size - 1)
        self.status(f"RequestDownload 0x{addr:06X}, Format 0x{fmt:02X}, {size} Byte ...")
        r = self.req([0x34, *a3(addr), fmt, *a3(size)], timeout=5.0, what="requestdownload")
        if r[:1] != b"\x74":
            raise FlashAbort(f"RequestDownload: Antwort {r.hex(' ')}")
        maxlen = r[1] if len(r) > 1 else 0
        chunk = min(self.p.transfer_chunk, maxlen - 1) if maxlen else self.p.transfer_chunk
        self.log("info", what="blocklaenge", max=maxlen, chunk=chunk)
        return chunk

    def transfer(self, stream, chunk, progress=None):
        self.status(f"Uebertrage {len(stream)} Byte (Bloecke zu {chunk} Byte) ...")
        off = 0
        while off < len(stream):
            part = stream[off:off + chunk]
            r = self.req([0x36, *part], timeout=5.0, what="transfer")
            if r[:1] != b"\x76":
                raise FlashAbort(f"TransferData bei {off}: Antwort {r.hex(' ')}")
            off += len(part)
            self._part(off / len(stream))
            if progress:
                progress(off, len(stream))
        r = self.req([0x37], timeout=5.0, what="transferexit")
        if r[:1] != b"\x77":
            raise FlashAbort(f"TransferExit: Antwort {r.hex(' ')}")
        self.writes += 1

    def download(self, addr, fmt, size, stream, progress=None):
        self.check_range(addr, addr + size - 1)
        self.status(f"Download 0x{addr:06X}, Format 0x{fmt:02X}, {size} Byte ({len(stream)} Byte Strom) ...")
        chunk = self.request_download(addr, fmt, size)
        self.transfer(stream, chunk, progress)

    # ---- Ergebnis-Zaehler wie im MED7-Bootloader ([1BB5], Code 0xA4B8/0xA544):
    # jede erfolgreiche 33-C5-Abfrage zaehlt hoch, die dritte schliesst ab (ROMSYS-Pruefung, EEPROM),
    # jede fehlgeschlagene setzt auf 0 zurueck.
    def _c5_ergebnis(self, ok, block=None):
        self.c5_letztes_ok = ok
        if ok:
            self.c5_ok += 1
            if block is not None:
                self.c5_guter_block = block
            if self.c5_ctr == 2:
                self.c5_ctr = 0
                self.abschluss_nach = self.writes      # Abschluss lief nach so vielen Downloads
            else:
                self.c5_ctr += 1
        else:
            self.c5_ctr = 0

    def check(self, start, end, cs):
        self.status(f"Pruefroutine 0x{start:06X}-0x{end:06X}, Summe {cs:04X} ...")
        r = self.req([0x31, 0xC5, *a3(start), *a3(end), (cs >> 8) & 0xFF, cs & 0xFF], timeout=10.0, what="check")
        if r[:2] != b"\x71\xC5":
            raise FlashAbort(f"Pruefroutine: Antwort {r.hex(' ')}")
        try:
            r = self.poll([0x33, 0xC5], "check-ergebnis", [0x73, 0xC5])
        except Exception as e:
            if _nrc_of(e) == 0x77:
                self._c5_ergebnis(False)
            raise
        if len(r) > 2 and r[2] != 0x00:
            self._c5_ergebnis(False)
            raise FlashAbort(f"Pruefung fehlgeschlagen: {r.hex(' ')}")
        self._c5_ergebnis(True, (start, end, cs))

    def vergleichen(self, start, end, cs, zweck="vergleich"):
        """Steht im Steuergeraet schon genau das? (31 C5 mit der Summe der Datei, ohne zu loeschen).
        True = gleich, False = verschieden (Bootloader: 7F 33 77)."""
        try:
            self.check(start, end, cs)
            self.log("info", what=zweck, start=f"0x{start:06X}", ergebnis="gleich")
            return True
        except Exception as e:
            if _nrc_of(e) == 0x77:
                self.log("info", what=zweck, start=f"0x{start:06X}", ergebnis="verschieden")
                return False
            raise

    def _zaehler_schonen(self, letzter):
        """Verhindert, dass der Bootloader mitten im Ablauf abschliesst (dritte erfolgreiche Pruefung
        in Folge): steht [1BB5] auf 2 und folgt nicht der letzte Schritt, setzt eine absichtlich falsche
        Pruefung ueber 2 Byte eines bekannten Blocks den Zaehler auf 0 (Code 0xA544). Sonst zaehlte
        jeder Zwischenabschluss EEPROM 0x1EA hoch."""
        if letzter and self.abschluss:
            return
        if self.c5_ctr != 2 or not getattr(self.p, "abschluss_c5", 0) or not self.c5_guter_block:
            return
        import zlib
        s0 = self.c5_guter_block[0]
        b = next((x for x in self._sgo_ref.blocks if x.start <= s0 <= x.end), None)
        if b is None:
            return
        o = s0 - b.start
        cs = zlib.crc32(self._sgo_ref.plain(b)[o:o + 2]) & 0xFFFF
        self.status("  Zwischenabschluss verhindern (absichtlich falsche Pruefung ueber 2 Byte)")
        if self.vergleichen(s0, s0 + 1, cs ^ 0xA5A5, zweck="zaehler-reset (absichtlich falsch)"):
            self.log("info", what="zaehler", text="unerwartet gleich")
        self.log("info", what="zaehler", ctr=self.c5_ctr)

    def finish(self):
        """Abschluss wie ein offizieller Tester (MED7: Code 0xA4B8; NefMoto macht es genauso mit drei
        passenden 0xC5). Der Bootloader schliesst bei der dritten erfolgreichen 33-C5-Abfrage in Folge ab:
        ROMSYS-Pruefung, bei Erfolg EEPROM 0x1E8 = 0 und 0x1EA +1. Antwort in beiden Faellen 73 C5 00."""
        n = getattr(self.p, "abschluss_c5", 0)
        if not n or not self.abschluss or not self.c5_ok:
            return 0
        if self.upload_done:
            self.log("info", what="abschluss", text="nach Upload in derselben Sitzung nicht moeglich")
            return 0
        self._next()
        if self.abschluss_nach == self.writes:
            self.status("Abschluss: bereits mit der letzten Pruefung erfolgt")
            return 0
        extra = 0
        if not self.c5_letztes_ok and self.c5_guter_block:
            self.status("Abschluss: frische Pruefung eines geschriebenen/gleichen Blocks ...")
            self.check(*self.c5_guter_block)
            extra += 1
        self.status("Abschluss (Ergebnisabfragen 33 C5) ...")
        while self.abschluss_nach != self.writes:
            r = self.poll([0x33, 0xC5], "abschluss", [0x73, 0xC5], first_delay=0)
            if len(r) > 2 and r[2] != 0x00:
                raise FlashAbort(f"Abschluss: {r.hex(' ')}")
            self._c5_ergebnis(True)
            extra += 1
        self.log("info", what="abschluss", extra=extra, c5_ok=self.c5_ok)
        return extra

    def abschluss_erzwingen(self, start, daten):
        """Abschluss ohne Programmierung (Option, MED7): loescht EEPROM 0x1E8 Bit 7 nach Login ohne
        Schreiben (z.B. Lesen ueber OBD, BIN 'nur Aenderungen' ohne Abweichung). Zaehlt 0x1EA +1, obwohl
        nichts programmiert wurde. Ablauf: absichtlich falsche Pruefung ueber 2 Byte (Zaehler [1BB5] = 0),
        richtige Pruefung ueber 'daten' (bekannter Inhalt bei 'start'), dann 33 C5 bis zur dritten
        erfolgreichen Abfrage. Der Bootloader prueft dabei ROMSYS; ist sie falsch, bleibt Bit 7 stehen."""
        import zlib
        if not getattr(self.p, "abschluss_c5", 0):
            raise FlashAbort(f"{self.p.key}: kein Abschluss-Schritt bekannt")
        if self.upload_done:
            raise FlashAbort("Abschluss nach offenem Upload nicht moeglich (37 fehlt)")
        self._next()
        end = start + len(daten) - 1
        cs = zlib.crc32(bytes(daten)) & 0xFFFF
        falsch = (zlib.crc32(bytes(daten[:2])) & 0xFFFF) ^ 0xA5A5
        self.status("Abschluss erzwingen (ohne Programmierung): Zaehler auf 0 ...")
        if self.vergleichen(start, start + 1, falsch, zweck="zaehler-reset (absichtlich falsch)"):
            raise FlashAbort("Zaehler-Reset: Pruefung unerwartet gleich")
        self.status(f"  Referenzpruefung 0x{start:06X}-0x{end:06X}, Summe {cs:04X} ...")
        if not self.vergleichen(start, end, cs, zweck="abschluss-referenz"):
            raise FlashAbort(f"Referenzbereich 0x{start:06X}-0x{end:06X} passt nicht zum Inhalt im Steuergeraet")
        self.status("  Abschluss (Ergebnisabfragen 33 C5) ...")
        ziel = self.writes
        self.abschluss_nach = -1
        n = 0
        while self.abschluss_nach != ziel:
            r = self.poll([0x33, 0xC5], "abschluss", [0x73, 0xC5], first_delay=0)
            if len(r) > 2 and r[2] != 0x00:
                raise FlashAbort(f"Abschluss: {r.hex(' ')}")
            self._c5_ergebnis(True)
            n += 1
        self.log("info", what="abschluss", text="erzwungen", extra=n, start=f"0x{start:06X}")
        return n

    def erase_chip(self, fingerprint=b"A2ECU\x01"):
        """Chip-Erase (31 C4 00E001-00E002): loescht den GANZEN Flash inkl. Bootloader und Ident-Sicherung.
        Der Bootloader laeuft aus dem RAM weiter; danach muss alles neu geschrieben werden."""
        if len(fingerprint) != 6 or not any(fingerprint):
            raise FlashAbort("Loeschkennung: 6 Byte, nicht alle 0")
        self.status("CHIP-ERASE: gesamter Flash inkl. Bootloader ...")
        self.erase_sent = True
        r = self.req([0x31, 0xC4, 0x00, 0xE0, 0x01, 0x00, 0xE0, 0x02, *fingerprint], timeout=10.0, what="chip-erase")
        if r[:2] != b"\x71\xC4":
            raise FlashAbort(f"Chip-Erase: Antwort {r.hex(' ')}")
        self.poll([0x33, 0xC4], "chip-erase-ergebnis", [0x73, 0xC4])

    def upload(self, addr, size, progress=None):
        self.status(f"Upload 0x{addr:06X}, {size} Byte ...")
        self.upload_done = True
        r = self.req([0x35, *a3(addr), 0x00, *a3(size)], timeout=5.0, what="requestupload")
        if r[:1] != b"\x75":
            raise FlashAbort(f"RequestUpload: Antwort {r.hex(' ')}")
        out = bytearray()
        while len(out) < size:
            r = self.req([0x36], timeout=5.0, what="upload")
            if r[:1] != b"\x76" or len(r) < 2:
                raise FlashAbort(f"Upload bei {len(out)}: Antwort {r.hex(' ')}")
            out += r[1:]
            self._part(min(len(out), size) / size)
            if progress:
                progress(min(len(out), size), size)
        try:
            r = self.req([0x37], timeout=5.0, what="transferexit")
            if r[:1] == b"\x77":
                self.upload_done = False   # MED7: 37 nach Upload loescht die Sperre [9B32] (Code 0xBB9A)
        except Exception as e:
            self.log("info", what="transferexit-upload", err=str(e))
        return bytes(out[:size])

    def end(self):
        try:
            self.req([0x82], timeout=1.0, what="stop")
        except Exception as e:
            self.log("info", what="stop", err=str(e))

    # -------------------------------------------------------------- Ablaeufe
    def flash_sgo(self, sgo, fingerprint=b"A2ECU\x01", progress=None, blocks=None):
        for b in sgo.blocks:
            if blocks is not None and b.start not in blocks:
                continue
            self.check_range(b.erase[0], b.erase[1])
        self._next()
        self.programming_session()
        self._next()
        self.login(sgo.sa2)
        self.flash_blocks(sgo, fingerprint, progress, blocks)

    def flash_blocks(self, sgo, fingerprint=b"A2ECU\x01", progress=None, blocks=None):
        """Loeschen/Uebertragen/Pruefen je Block, Abschluss, Ende - Sitzung und Login muessen stehen."""
        for b in sgo.blocks:
            if blocks is None or b.start in blocks:
                self.check_range(b.erase[0], b.erase[1])
        for b in sgo.blocks:
            if blocks is not None and b.start not in blocks:
                continue
            if self.p.key == "4mv":
                # Boot4MV r06 (Code 0x0ED2 -> 0x2F50): 33 C4 kopiert 0x82(a1) (= Adresse aus 0x34)
                # in den Flash-Schreibzeiger 0x0E8938 und setzt Zustand 0x80(a1) = 8 fuer 0x36!
                # Deshalb MUSS 0x34 RequestDownload bei 4MV VOR 31 C4 / 33 C4 gesendet werden.
                self._next()
                chunk = self.request_download(b.start, b.fmt, b.size)
                self.erase(b.erase[0], b.erase[1], fingerprint)
                self._next()
                self.transfer(b.stream, chunk, None if self.plan else progress)
            else:
                self._next()
                self.erase(b.erase[0], b.erase[1], fingerprint)
                self._next()
                self.download(b.start, b.fmt, b.size, b.stream, None if self.plan else progress)
            self._next()
            self.check(b.check[0], b.check[1], b.checksum)
        self.finish()
        self._next()
        self.end()
        if self.plan is not None:
            self.plan.finish(True, "Flashen abgeschlossen")

    def flash_sektoren(self, sgo, nur_aenderungen=True, fingerprint=b"A2ECU\x01", chip_erase=False,
                       erzwingen=False):
        """Je Block (Sektor): bei nur_aenderungen erst vergleichen (31 C5), gleiche ueberspringen,
        sonst loeschen, uebertragen, pruefen. chip_erase: einmal alles loeschen, dann nur schreiben.
        erzwingen: auch ohne Schreiben abschliessen (Bit 7 weg, 0x1EA +1).
        Ein Plan-Schritt je Block. Gibt (geschrieben, uebersprungen) zurueck."""
        for b in sgo.blocks:
            self.check_range(b.erase[0], b.erase[1])
        geschrieben, gleich = [], []
        self._sgo_ref = sgo
        if chip_erase:
            self._next()
            self.erase_chip(fingerprint)
        last = len(sgo.blocks) - 1
        for i, b in enumerate(sgo.blocks):
            self._next()
            if nur_aenderungen and not chip_erase:
                self._zaehler_schonen(False)     # Vergleich: nie hier abschliessen lassen
                if self.vergleichen(b.check[0], b.check[1], b.checksum):
                    self.status(f"  0x{b.start:06X}-0x{b.end:06X}: gleich - uebersprungen")
                    gleich.append(b.start)
                    self._part(1.0)
                    continue
            if not chip_erase:
                self.erase(b.erase[0], b.erase[1], fingerprint)
            self.download(b.start, b.fmt, b.size, b.stream)
            self._zaehler_schonen(i == last)
            self.check(b.check[0], b.check[1], b.checksum)
            geschrieben.append(b.start)
        if geschrieben:
            self.finish()
        elif erzwingen and self.abschluss and getattr(self.p, "abschluss_c5", 0):
            b = sgo.blocks[-1]
            o = b.check[0] - b.start
            self.abschluss_erzwingen(b.check[0], sgo.plain(b)[o:o + 0x100])
        else:
            self.status("Nichts geschrieben - kein Abschluss (EEPROM 0x1E8 Bit 7 vom Login bleibt bis zur "
                        "naechsten Programmierung)")
            self.log("info", what="abschluss", text="nichts geschrieben")
            if self.plan is not None and self.abschluss and getattr(self.p, "abschluss_c5", 0):
                self._next()
        self._next()
        self.end()
        if self.plan is not None:
            self.plan.finish(True, f"{len(geschrieben)} geschrieben, {len(gleich)} unveraendert")
        return geschrieben, gleich

    def read_flash(self, sa2_script, addr, size, progress=None, erzwingen=False, ref=None):
        """erzwingen: danach Abschluss ohne Programmierung (MED7: Bit 7 vom Login wieder weg).
        ref = (start, laenge) des Referenzbereichs im gelesenen Abbild."""
        self._next()
        self.programming_session()
        self._next()
        self.login(sa2_script)
        self._next()
        data = self.upload(addr, size, None if self.plan else progress)
        if erzwingen:
            rs, rn = ref or (addr + size - 0x100, 0x100)
            self.abschluss_erzwingen(rs, data[rs - addr:rs - addr + rn])
        self._next()
        self.end()
        if self.plan is not None:
            self.plan.finish(True, "Lesen abgeschlossen")
        return data
