"""
Simulierte Steuergeraete fuer Trockenlaeufe.

Sim4MV bildet das Verhalten des 4MV-Bootloaders nach, so wie es aus dem Code
(Boot4MV r06) gelesen wurde: Login mit SA2, Loeschbereich 0x4000..0x7FFFF,
Download mit 8-Byte-Schluessel und Entschluesselung, Pruefsumme = Bytesumme,
'busy' (NRC 0x21) beim ersten Abfragen, Upload mit 58 Byte je Block.

SimBosch bildet den MED7.5.11-Bootloader nach (aus dem Code des Bootbereichs gelesen).
"""
import random
import zlib

from .flash import Nrc
from .sa2 import ref_4mv, ref_me7
from .sgo import mv4_decrypt_block, bosch_split, bosch_xor, bcb_decode


class _SimBase:
    simulated = True
    max_dl = 0xC8
    max_ul = 0x3F
    ul_chunk = 0x3A

    def __init__(self, image: bytes, base: int, keyfn, erase_range, seed=None):
        self.mem = bytearray(image)
        self.base = base
        self.keyfn = keyfn
        self.erase_range = erase_range
        self.rng = random.Random(seed)
        self.session = 0x81
        self.logged_in = False
        self.seed = None
        self.dl = None
        self.ul = None
        self.busy = {}
        self.result = {}
        self.calls = []

    def _busy_once(self, rid):
        if self.busy.get(rid):
            self.busy[rid] = False
            raise Nrc(0x33, 0x21)

    def request(self, data, timeout=1.0):
        d = bytes(data)
        self.calls.append(d[:8])
        sid = d[0]
        if sid == 0x10:
            self.session = d[1]
            return bytes([0x50, d[1]])
        if sid == 0x27:
            if d[1] == 0x01:
                self.seed = self.rng.getrandbits(32) or 1
                return bytes([0x67, 0x01]) + self.seed.to_bytes(4, "big")
            if d[1] == 0x02:
                if self.seed is None or int.from_bytes(d[2:6], "big") != self.keyfn(self.seed):
                    raise Nrc(0x27, 0x35)
                self.logged_in = True
                return bytes([0x67, 0x02, 0x34])
        if sid in (0x31, 0x33, 0x34, 0x35, 0x36, 0x37) and not self.logged_in:
            raise Nrc(sid, 0x33)
        if sid == 0x31:
            return self._routine(d)
        if sid == 0x33:
            self._busy_once(d[1])
            r = self.result.get(d[1])
            if r is None:
                raise Nrc(0x33, 0x22)
            if r is False:
                raise Nrc(0x33, 0x40)
            return bytes([0x73, d[1], 0x00])
        if sid == 0x34:
            return self._req_download(d)
        if sid == 0x35:
            addr = int.from_bytes(d[1:4], "big")
            size = int.from_bytes(d[5:8], "big")
            if d[4] != 0 or addr + size - 1 > self.base + len(self.mem) - 1:
                raise Nrc(0x35, 0x52)
            self.ul = [addr - self.base, size]
            return bytes([0x75, self.max_ul])
        if sid == 0x36:
            if self.dl is not None:
                self.dl["buf"] += d[1:]
                if len(d) - 1 > self.max_dl - 1:
                    raise Nrc(0x36, 0x71)
                return b"\x76"
            if self.ul is not None:
                off, rest = self.ul
                n = min(self.ul_chunk, rest)
                self.ul = [off + n, rest - n]
                return b"\x76" + bytes(self.mem[off:off + n])
            raise Nrc(0x36, 0x24)
        if sid == 0x37:
            if self.dl is not None:
                self._finish_download()
                self.dl = None
            self.ul = None
            return b"\x77"
        if sid == 0x82:
            return b"\xC2"
        raise Nrc(sid, 0x11)

    def _routine(self, d):
        rid = d[1]
        start = int.from_bytes(d[2:5], "big")
        end = int.from_bytes(d[5:8], "big")
        if rid == 0xC4:
            lo, hi = self.erase_range
            if not (lo <= start < end <= hi):
                raise Nrc(0x31, 0x31)
            self._check_erase_extra(d[8:])
            self.mem[start - self.base:end - self.base + 1] = b"\xff" * (end - start + 1)
            self.result[0xC4] = True
            self.busy[0xC4] = True
            return bytes([0x71, 0xC4])
        if rid == 0xC5:
            cs = int.from_bytes(d[8:10], "big")
            self.result[0xC5] = self._checksum(bytes(self.mem[start - self.base:end - self.base + 1])) == cs
            self.busy[0xC5] = True
            return bytes([0x71, 0xC5])
        raise Nrc(0x31, 0x12)

    def _check_erase_extra(self, extra):
        pass


class Sim4MV(_SimBase):
    def __init__(self, image, seed=None, eeprom=None):
        super().__init__(image, 0, ref_4mv, (0x4000, 0x7FFFF), seed)
        self.eeprom_mem = bytearray(eeprom) if eeprom is not None else bytearray(b"\xff" * 1024)
        self.dyn_slots = [(0, 0)] * 20

    def request(self, data, timeout=1.0):
        d = bytes(data)
        if d[:2] == b"\x2c\x80":
            self.calls.append(d[:8])
            mode = d[2] if len(d) > 2 else 0
            if mode == 0x04 and len(d) == 3:
                self.dyn_slots = [(0, 0)] * 20
                return b"\x6c\x80"
            if mode == 0x03 and len(d) == 8:
                slot, sz = d[3], d[4]
                addr = int.from_bytes(d[5:8], "big")
                if slot > 19:
                    raise Nrc(0x2C, 0x75)
                if not (0x0E4000 <= addr <= 0x0E78A5):
                    raise Nrc(0x2C, 0x74)
                self.dyn_slots[slot] = (sz, addr)
                return b"\x6c\x80"
            raise Nrc(0x2C, 0x12)
        if d[:2] == b"\x21\x80":
            self.calls.append(d[:8])
            if not self.dyn_slots[0][0]:
                raise Nrc(0x21, 0x75)
            out = bytearray(b"\x61\x80")
            for sz, addr in self.dyn_slots:
                if not sz:
                    break
                if 0x0E446C <= addr and addr + sz <= 0x0E446C + len(self.eeprom_mem):
                    off = addr - 0x0E446C
                    out += self.eeprom_mem[off:off + sz]
                else:
                    out += b"\x00" * sz
            return bytes(out)
        return super().request(data, timeout)

    def _check_erase_extra(self, extra):
        if len(extra) != 6 or not any(extra):
            raise Nrc(0x31, 0x33)

    def _req_download(self, d):
        addr = int.from_bytes(d[1:4], "big")
        fmt = d[4]
        size = int.from_bytes(d[5:8], "big")
        if not (0x4000 <= addr <= 0x7FFFF):
            raise Nrc(0x34, 0x42)
        if fmt != 0x01:
            raise Nrc(0x34, 0x41)
        if addr + size - 1 > 0x7FFFF:
            raise Nrc(0x34, 0x43)
        self.dl = {"addr": addr, "size": size, "buf": bytearray()}
        return bytes([0x74, self.max_dl])

    def _finish_download(self):
        buf, size, addr = self.dl["buf"], self.dl["size"], self.dl["addr"]
        if len(buf) != size + 8:
            raise Nrc(0x37, 0x72)
        key, enc = bytes(buf[:8]), bytes(buf[8:])
        plain = b"".join(mv4_decrypt_block(enc[i:i + 8], key) for i in range(0, size, 8))
        self.mem[addr:addr + size] = plain

    def _checksum(self, data):
        return sum(data) & 0xFFFF


class SimBosch(_SimBase):
    """MED7.5.11-Bootloader, so wie er aus dem Code (Bootbereich 0x800000-0x80FFFF) gelesen wurde.

    Belegt: 31 C4 genau 14 Byte mit 6 Byte Kennung (nicht alle 0); Ergebnis per 33 C4,
    7F 33 23 solange der Auftrag laeuft, 7F 33 10 bei Fehler (und vor dem Start).
    Loeschgrenzen = Sektorgrenzen des 29F800BB; 0x810000-0x81FFFF eigener Weg (Bereich
    0x818000-0x81818E wird gesichert und zurueckgeschrieben); ab 0x820000 nur ganz oberhalb
    0x81FFFF. Bootbereich: hier nie (der echte Bootloader kennt Sonderwege, die a2ecu nicht nutzt).
    34: Adresse 0x800000-0x8FFFFF, Format mit beiden Halbbytes != 0, Antwort 74 FB.
    36/37: Strom = SGO-Strom (Text bis 0x1A, Version 01, BCB XOR GEHEIM).
    Programmieren wie AMD-Flash: Bits nur 1->0, sonst Fehler bei 37.
    31 C5 genau 10 Byte, Summe = untere 16 Bit CRC32; 33 C5 -> 73 C5 00 oder 7F 33 77.
    """
    max_dl = 0xFB
    SECTORS = [0x0, 0x4000, 0x6000, 0x8000] + list(range(0x10000, 0x100001, 0x10000))
    KEEP = (0x818000, 0x81818E)
    BACKUP = (0x80FC00, 0x80FD8E)

    def __init__(self, image, base=0x800000, protected_end=0x80FFFF, seed=None, header_ok=True):
        super().__init__(image, base, ref_me7, (protected_end + 1, base + len(image) - 1), seed)
        self.header_ok = header_ok
        self.romsys_ok = True   # Ergebnis der ROMSYS-Pruefung im Abschluss-Schritt
        self.jobs = {}          # rid -> ["busy"|"ok"|"fail", busy_count]
        self.fingerprints = []
        self.eeprom = {0x1E8: 0x00, 0x1E9: 0x06, 0x1EA: 0x01}
        self.c5_count = 0       # [1BB5]
        self.uploaded = False   # [9B32]
        self.chip_erased = False

    def request(self, data, timeout=1.0):
        d = bytes(data)
        if d[:2] == b"\x27\x02":
            was = self.logged_in
            r = super().request(data, timeout)
            if not was:                                  # Code 0xB0F8: Zaehler + Bit 7
                self.eeprom[0x1E9] = min(0xFF, self.eeprom[0x1E9] + 1)
                self.eeprom[0x1E8] |= 0x80
            return r
        if d[:1] == b"\x35" and self.logged_in:
            self.uploaded = True
        if d[:1] == b"\x37" and self.ul is not None:     # Code 0xBB9A: Upload beendet
            self.uploaded = False
        if d[:1] == b"\x33" and self.logged_in:
            self.calls.append(d[:8])
            return self._result(d[1])
        if d[:1] == b"\x36" and self.dl is not None and len(d) - 1 > self.max_dl - 1:
            self.calls.append(d[:8])
            raise Nrc(0x36, 0x71)
        return super().request(data, timeout)

    def _result(self, rid):
        j = self.jobs.get(rid)
        if j is None:
            raise Nrc(0x33, 0x10)
        if j[1] > 0:
            j[1] -= 1
            raise Nrc(0x33, 0x23)
        state = j[0]
        if state == "fail":
            del self.jobs[rid]       # wie im Bootloader: Fehlerbit wird beim Melden geloescht
            if rid == 0xC5:
                self.c5_count = 0
            raise Nrc(0x33, 0x10 if rid == 0xC4 else 0x77)
        if rid == 0xC5 and not self.uploaded:     # Code 0xA4B8
            if self.c5_count == 2:
                self.c5_count = 0
                if self.romsys_ok:
                    self.eeprom[0x1EA] = min(0xFF, self.eeprom[0x1EA] + 1)
                    self.eeprom[0x1E8] = 0x00
            else:
                self.c5_count += 1
        return bytes([0x73, rid, 0x00])

    def _sector_index(self, off):
        return self.SECTORS.index(off) if off in self.SECTORS else None

    def _routine(self, d):
        rid = d[1]
        if rid == 0xC4:
            if len(d) != 14:
                raise Nrc(0x31, 0x10)
            fp = d[8:14]
            if not any(fp):
                raise Nrc(0x31, 0x33)
            self.fingerprints.append(bytes(fp))
            start = int.from_bytes(d[2:5], "big")
            end = int.from_bytes(d[5:8], "big")
            ok = self._erase(start, end)
            self.jobs[0xC4] = ["ok" if ok else "fail", 2]
            return bytes([0x71, 0xC4])
        if rid == 0xC5:
            if len(d) != 10:
                raise Nrc(0x31, 0x10)
            start = int.from_bytes(d[2:5], "big")
            end = int.from_bytes(d[5:8], "big")
            cs = int.from_bytes(d[8:10], "big")
            data = bytes(self.mem[start - self.base:end - self.base + 1])
            self.jobs[0xC5] = ["ok" if self._checksum(data) == cs else "fail", 1]
            return bytes([0x71, 0xC5])
        raise Nrc(0x31, 0x12)

    def _erase(self, start, end):
        b = self.base
        if (start, end) == (0xE001, 0xE002):            # Chip-Erase (Code 0x6CD8): alles, inkl. Bootloader
            self.mem[:] = b"\xff" * len(self.mem)
            self.chip_erased = True
            return True
        si = self._sector_index(start - b)
        ei = self._sector_index((end & ~1) - (b - 2))
        if si is None or ei is None or ei - 1 < si:
            return False
        if start <= self.erase_range[0] - 1:            # Bootbereich: nie
            return False
        if self.erase_range[0] == b:                    # ST10 ME7.1.1: gesamter externer 1-MB-Flash 0x800000-0x8FFFFF loeschbar
            self.mem[start - b:end - b + 1] = b"\xff" * (end - start + 1)
            return True
        if 0x810000 <= start and end <= 0x81FFFF:       # Datensektor mit Sicherung (Code 0x68DC/0x69A4)
            ka, ke = self.KEEP[0] - b, self.KEEP[1] - b + 1
            ba, be = self.BACKUP[0] - b, self.BACKUP[1] - b + 1
            if all(x == 0xFF for x in self.mem[ba:be]):  # Sicherung leer -> erst sichern
                self.mem[ba:be] = self.mem[ka:ke]
            self.mem[start - b:end - b + 1] = b"\xff" * (end - start + 1)
            self.mem[ka:ke] = self.mem[ba:be]            # Ident kommt immer aus der Sicherung zurueck
            return True
        if start > 0x81FFFE and end > 0x81FFFE and self.header_ok:
            self.mem[start - b:end - b + 1] = b"\xff" * (end - start + 1)
            return True
        return False

    def _req_download(self, d):
        if len(d) != 8:
            raise Nrc(0x34, 0x10)
        addr = int.from_bytes(d[1:4], "big")
        fmt = d[4]
        size = int.from_bytes(d[5:8], "big")
        if not (0x800000 <= addr <= 0x8FFFFF):
            raise Nrc(0x34, 0x42)
        if addr + size - 1 > 0x8FFFFF:
            raise Nrc(0x34, 0x43)
        if not (fmt & 0x0F and fmt & 0xF0):
            raise Nrc(0x34, 0x40)
        self.dl = {"addr": addr, "size": size, "buf": bytearray()}
        return bytes([0x74, self.max_dl])

    def _finish_download(self):
        buf = bytes(self.dl["buf"])
        text, body = bosch_split(buf)
        if body[:1] != b"\x01":
            raise Nrc(0x37, 0x72)
        plain, _ = bcb_decode(bosch_xor(body))
        if len(plain) != self.dl["size"]:
            raise Nrc(0x37, 0x72)
        a = self.dl["addr"] - self.base
        old = self.mem[a:a + len(plain)]
        new = bytes(x & y for x, y in zip(old, plain))      # AMD: nur 1 -> 0
        self.mem[a:a + len(plain)] = new
        if new != plain:
            raise Nrc(0x37, 0x72)

    def _checksum(self, data):
        return zlib.crc32(data) & 0xFFFF
