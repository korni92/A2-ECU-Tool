"""
Simulierte Steuergeraete fuer Trockenlaeufe.

Sim4MV bildet das Verhalten des 4MV-Bootloaders nach, so wie es aus dem Code
(Boot4MV r06) gelesen wurde: Login mit SA2, Loeschbereich 0x4000..0x7FFFF,
Download mit 8-Byte-Schluessel und Entschluesselung, Pruefsumme = Bytesumme,
'busy' (NRC 0x21) beim ersten Abfragen, Upload mit 58 Byte je Block.

SimBosch ist eine Annahme fuer ME7/MED7 (BCB/GEHEIM, CRC32-Summe), nicht belegt.
"""
import random
import zlib

from .flash import Nrc
from .sa2 import ref_4mv, ref_me7
from .sgo import mv4_decrypt_block, bosch_split, bosch_xor, bcb_decode


class _SimBase:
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
    def __init__(self, image, seed=None):
        super().__init__(image, 0, ref_4mv, (0x4000, 0x7FFFF), seed)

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
    """ANNAHME fuer ME7/MED7 - nicht durch ein echtes Steuergeraet belegt."""

    def __init__(self, image, base=0x800000, protected_end=0x80FFFF, seed=None):
        super().__init__(image, base, ref_me7, (protected_end + 1, base + len(image) - 1), seed)

    def _req_download(self, d):
        addr = int.from_bytes(d[1:4], "big")
        fmt = d[4]
        size = int.from_bytes(d[5:8], "big")
        if fmt != 0x11:
            raise Nrc(0x34, 0x41)
        self.dl = {"addr": addr, "size": size, "buf": bytearray()}
        return bytes([0x74, self.max_dl])

    def _finish_download(self):
        text, body = bosch_split(bytes(self.dl["buf"]))
        plain, _ = bcb_decode(bosch_xor(body))
        if len(plain) != self.dl["size"]:
            raise Nrc(0x37, 0x72)
        a = self.dl["addr"] - self.base
        self.mem[a:a + len(plain)] = plain

    def _checksum(self, data):
        return zlib.crc32(data) & 0xFFFF
