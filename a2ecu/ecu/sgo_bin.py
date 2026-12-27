"""
SGO-Container (VAG "SGML Object File", Version 2) lesen und schreiben,
mit den Datenformaten:

  0x00  Klartext
  0x01  Marelli 4MV: erster 8-Byte-Block = Schluessel, dann byteweise
        Positions-/Rotations-/Additionsverfahren (4MV-Bootloader 0x2F9E)
  0x11  Bosch ME7/MED7: Textkopf, BCB-Type1-Lauflaengenkodierung, XOR "GEHEIM"

Alle Verfahren sind an echten Dateien byte-genau bestaetigt (siehe tests/).
Der gesamte Dateninhalt eines Blocks ist im Container bitweise invertiert.
"""
import re
import struct
import zlib
from dataclasses import dataclass, field

MAGIC = b"SGML Object File\x00"


def inv(b: bytes) -> bytes:
    return bytes(255 - c for c in b)


def rd3(b, o):
    return (b[o] << 16) | (b[o + 1] << 8) | b[o + 2]


def wr3(v):
    return bytes(((v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF))


def file_checksum(b: bytes) -> int:
    """Bytesumme ohne das Pruefsummenfeld (0x15..0x18), minus 1 (an 6 SGOs bestaetigt)."""
    return (sum(b[:0x15]) + sum(b[0x19:]) - 1) & 0xFFFFFFFF


# --------------------------------------------------------------------------- Format 0x01 (4MV)

def _rotl8(b, r):
    return ((b << r) | (b >> (8 - r))) & 0xFF


def _rotr8(b, r):
    return ((b >> r) | (b << (8 - r))) & 0xFF


def mv4_decrypt_block(blk: bytes, key: bytes) -> bytes:
    out = bytearray(blk)
    for k in key:
        pos, rot = k & 7, (k >> 3) & 7
        b = blk[pos] ^ (0xFF if k & 0x40 else 0)
        b = _rotl8(b, rot) if k & 0x80 else _rotr8(b, rot)
        out[pos] = (b + k) & 0xFF
    return bytes(out)


def mv4_encrypt_block(blk: bytes, key: bytes) -> bytes:
    out = bytearray(blk)
    for k in key:
        pos, rot = k & 7, (k >> 3) & 7
        b = (blk[pos] - k) & 0xFF
        b = _rotr8(b, rot) if k & 0x80 else _rotl8(b, rot)
        out[pos] = b ^ (0xFF if k & 0x40 else 0)
    return bytes(out)


def mv4_check_key(key: bytes):
    if len(key) != 8 or sorted(k & 7 for k in key) != list(range(8)):
        raise ValueError("4MV-Schluessel ungueltig: die unteren 3 Bits muessen jede Position 0..7 genau einmal treffen")


def mv4_decode(stream: bytes, size: int) -> bytes:
    """stream = Daten wie zum Steuergeraet uebertragen (Schluessel + verschluesselte Bloecke)."""
    key, enc = stream[:8], stream[8:]
    mv4_check_key(key)
    return b"".join(mv4_decrypt_block(enc[i:i + 8], key) for i in range(0, size, 8))


def mv4_encode(plain: bytes, key: bytes) -> bytes:
    mv4_check_key(key)
    if len(plain) % 8:
        raise ValueError("4MV-Daten muessen ein Vielfaches von 8 Byte sein")
    return key + b"".join(mv4_encrypt_block(plain[i:i + 8], key) for i in range(0, len(plain), 8))


# --------------------------------------------------------------------------- Format 0x11 (Bosch)

BOSCH_KEY = b"GEHEIM"
BCB_MAXN = 0x3FFF


def bosch_xor(p: bytes) -> bytes:
    """Versionsbyte (p[0]) bleibt, ab p[1] XOR GEHEIM. Selbstinvers."""
    return bytes([p[0]]) + bytes(c ^ BOSCH_KEY[(i - 1) % 6] for i, c in enumerate(p) if i > 0)


def bcb_decode(x: bytes):
    """x = Strom nach XOR inkl. Versionsbyte. Gibt (klartext, summe24) zurueck."""
    i, out = 1, bytearray()
    while True:
        t = (x[i] << 8) | x[i + 1]
        typ, n = t >> 14, t & BCB_MAXN
        if typ == 0:
            out += x[i + 2:i + 2 + n]
            i += 2 + n
        elif typ == 1:
            out += bytes([x[i + 2]]) * n
            i += 3
        elif typ == 3 and n == 0:
            return bytes(out), int.from_bytes(x[i + 2:i + 5], "big")
        else:
            raise ValueError(f"BCB: unbekanntes Token {t:04X} bei {i}")


def bcb_encode(p: bytes, version=1, minrun=5) -> bytes:
    """Reproduziert die Bosch-Kodierung byte-genau (Laeufe ab 5 gleichen Bytes)."""
    out = bytearray([version])
    i = lit = 0
    n = len(p)

    def flush(a, b):
        while a < b:
            k = min(BCB_MAXN, b - a)
            out.extend(((k >> 8) & 0x3F, k & 0xFF))
            out.extend(p[a:a + k])
            a += k

    while i < n:
        j = i
        while j < n and p[j] == p[i]:
            j += 1
        if j - i >= minrun:
            flush(lit, i)
            r = j - i
            while r > 0:
                k = min(BCB_MAXN, r)
                out.extend((0x40 | (k >> 8), k & 0xFF, p[i]))
                r -= k
            lit = j
        i = j
    flush(lit, n)
    out.extend((0xC0, 0x00))
    out.extend((sum(p) & 0xFFFFFF).to_bytes(3, "big"))
    return bytes(out)


def bosch_split(stream: bytes):
    h = stream.index(b"\x1a") + 1
    return stream[:h], stream[h:]


def bosch_decode(stream: bytes) -> bytes:
    text, body = bosch_split(stream)
    plain, s24 = bcb_decode(bosch_xor(body))
    if s24 != sum(plain) & 0xFFFFFF:
        raise ValueError("BCB-Pruefsumme stimmt nicht")
    return plain


def bosch_encode(plain: bytes, template_stream: bytes) -> bytes:
    """Textkopf der Vorlage uebernehmen, [CHECKSUM] aktualisieren."""
    text, body = bosch_split(template_stream)
    t = text.decode("latin1")
    s24 = sum(plain) & 0xFFFFFF
    t2 = re.sub(r"(\[CHECKSUM\]\n)[0-9A-Fa-f]+", lambda m: m.group(1) + f"{s24:06X}", t, count=1)
    if len(t2) != len(t):
        raise ValueError("Textkopf-Laenge wuerde sich aendern")
    return t2.encode("latin1") + bosch_xor(bcb_encode(plain, version=body[0]))


# --------------------------------------------------------------------------- Container

@dataclass
class Block:
    start: int
    fmt: int
    size: int
    erase: tuple
    check: tuple
    checksum: int          # 16 Bit, wie im SGO-Blockkopf (MSB zuerst)
    stream: bytes          # Daten wie zum Steuergeraet uebertragen (nicht invertiert)

    @property
    def end(self):
        return self.start + self.size - 1


@dataclass
class Sgo:
    raw: bytes
    name: str
    version: str
    sa2: bytes
    acp: bytes
    baud: bytes
    rei: bytes
    blocks: list = field(default_factory=list)

    # ------------------------------------------------------------------ lesen
    @classmethod
    def parse(cls, raw: bytes) -> "Sgo":
        if raw[:17] != MAGIC:
            raise ValueError("keine SGO-Datei")
        if struct.unpack_from("<I", raw, 0x11)[0] != 2:
            raise ValueError("nur SGO-Version 2 unterstuetzt")
        if struct.unpack_from("<I", raw, 0x15)[0] != file_checksum(raw):
            raise ValueError("Dateipruefsumme der SGO stimmt nicht")
        idx_ident, idx_baud, idx_rei, idx_acp, idx_sa2, idx_blocks = struct.unpack_from("<6I", raw, 0x19)
        ident = inv(raw[idx_ident:idx_baud])
        name = ident.split(b"\xff")[0].decode("latin1")
        m = re.search(rb"(\d{4})\xff", ident[0x100:])
        version = m.group(1).decode() if m else ""
        n_sa2 = struct.unpack_from("<I", raw, idx_sa2)[0]
        sa2 = raw[idx_sa2 + 4:idx_sa2 + 4 + n_sa2]
        n = struct.unpack_from("<I", raw, idx_blocks)[0]
        blocks = []
        for o in struct.unpack_from(f"<{n}I", raw, idx_blocks + 4):
            dlen = struct.unpack_from("<I", raw, o + 21)[0]
            blocks.append(Block(start=rd3(raw, o), fmt=raw[o + 3], size=rd3(raw, o + 4),
                                erase=(rd3(raw, o + 7), rd3(raw, o + 10)),
                                check=(rd3(raw, o + 13), rd3(raw, o + 16)),
                                checksum=struct.unpack_from(">H", raw, o + 19)[0],
                                stream=inv(raw[o + 25:o + 25 + dlen])))
        return cls(raw=raw, name=name, version=version, sa2=sa2, acp=raw[idx_acp:idx_sa2],
                   baud=raw[idx_baud:idx_rei], rei=raw[idx_rei:idx_acp], blocks=blocks)

    @classmethod
    def load(cls, path):
        with open(path, "rb") as f:
            return cls.parse(f.read())

    def plain(self, blk: Block) -> bytes:
        if blk.fmt == 0x00:
            return blk.stream[:blk.size]
        if blk.fmt == 0x01:
            return mv4_decode(blk.stream, blk.size)
        if blk.fmt == 0x11:
            return bosch_decode(blk.stream)
        raise ValueError(f"Datenformat 0x{blk.fmt:02X} nicht unterstuetzt")

    def image(self, base: int, size: int, fill=0xFF) -> bytearray:
        img = bytearray([fill]) * size
        for b in self.blocks:
            if base <= b.start and b.end < base + size:
                img[b.start - base:b.start - base + b.size] = self.plain(b)
        return img

    # ------------------------------------------------------------------ schreiben
    def rebuild(self, image: bytes, base: int, block_checksum) -> "Sgo":
        """Neue SGO: alle Bloecke, die im Image liegen, aus dem Image neu erzeugen.
        block_checksum(klartext, block) -> 16-Bit-Wert fuer den Blockkopf."""
        raw = self.raw
        idx_blocks = struct.unpack_from("<I", raw, 0x2D)[0]
        n = struct.unpack_from("<I", raw, idx_blocks)[0]
        offs = struct.unpack_from(f"<{n}I", raw, idx_blocks + 4)
        out = bytearray(raw[:offs[0]])
        new_offs = []
        for o, b in zip(offs, self.blocks):
            hdr = bytearray(raw[o:o + 25])
            in_img = base <= b.start and b.end < base + len(image)
            if not in_img:
                data = raw[o + 25:o + 25 + struct.unpack_from("<I", raw, o + 21)[0]]
            else:
                plain = bytes(image[b.start - base:b.start - base + b.size])
                if b.fmt == 0x00:
                    stream = plain
                elif b.fmt == 0x01:
                    stream = mv4_encode(plain, b.stream[:8])
                elif b.fmt == 0x11:
                    stream = bosch_encode(plain, b.stream)
                else:
                    raise ValueError(f"Datenformat 0x{b.fmt:02X} nicht unterstuetzt")
                data = inv(stream)
                hdr[19:21] = struct.pack(">H", block_checksum(plain, b))
                hdr[21:25] = struct.pack("<I", len(data))
            new_offs.append(len(out))
            out += hdr + data
        out += struct.pack("<I", n) + b"".join(struct.pack("<I", x) for x in new_offs)
        struct.pack_into("<I", out, 0x2D, len(out) - 4 * (n + 1))
        struct.pack_into("<I", out, 0x15, file_checksum(out))
        return Sgo.parse(bytes(out))


# Block-Pruefsummen je Hersteller (an echten SGOs bestaetigt)
def checksum_sum16(plain: bytes, blk: Block) -> int:
    """Marelli 4MV: 16-Bit-Bytesumme des Klartexts."""
    return sum(plain) & 0xFFFF


def checksum_crc32lo(plain: bytes, blk: Block) -> int:
    """Bosch ME7: untere 16 Bit von CRC32 (zlib) des Klartexts."""
    return zlib.crc32(plain) & 0xFFFF


CHECKSUM_BY_FORMAT = {0x01: checksum_sum16, 0x11: checksum_crc32lo}


def default_block_checksum(plain, blk):
    return CHECKSUM_BY_FORMAT.get(blk.fmt, checksum_sum16)(plain, blk)


# --------------------------------------------------------------------------- neue SGO aus Vorlage

def synthesize(template: "Sgo", name: str, version: str, blocks, block_checksum=None) -> "Sgo":
    """Neue SGO mit eigener Blockaufteilung.

    template : Sgo, deren Kopf (Baudraten, KWP-Parameter, SA2) uebernommen wird
    name     : z.B. '036906013F_4628.sgm'
    version  : 4 Zeichen, z.B. '4628'
    blocks   : Liste (start, plain, fmt) - Loesch- und Pruefbereich = Blockbereich
    Fuer Format 0x11 wird der Bosch-Textkopf des ersten Vorlagenblocks mit neuen
    Adressen erzeugt. EXPERIMENTELL: ob ein Bootloader diese Aufteilung annimmt,
    ist nur durch einen Versuch mit Fallnetz zu klaeren.
    """
    block_checksum = block_checksum or default_block_checksum
    raw = template.raw
    idx_ident, idx_baud = struct.unpack_from("<2I", raw, 0x19)
    head = bytearray(raw[:struct.unpack_from("<I", raw, 0x2D)[0]])
    # Bloecke beginnen direkt hinter dem SA2-Abschnitt -> Kopf bis zum ersten Block
    first = struct.unpack_from("<I", raw, struct.unpack_from("<I", raw, 0x2D)[0] + 4)[0]
    head = bytearray(raw[:first])
    ident = bytearray(inv(raw[idx_ident:idx_baud]))
    nb = name.encode("latin1")
    if len(nb) > 0x100:
        raise ValueError("Name zu lang")
    ident[:0x100] = nb + b"\xff" * (0x100 - len(nb))
    m = re.search(rb"\d{4}\xff", bytes(ident[0x100:]))
    if m and len(version) == 4:
        p = 0x100 + m.start()
        ident[p:p + 4] = version.encode()
    head[idx_ident:idx_baud] = inv(bytes(ident))
    tmpl_text = None
    for b in template.blocks:
        if b.fmt == 0x11:
            tmpl_text = bosch_split(b.stream)
            break
    out = bytearray(head)
    offs = []
    for start, plain, fmt in blocks:
        end = start + len(plain) - 1
        if fmt == 0x01:
            key = next(b.stream[:8] for b in template.blocks if b.fmt == 0x01)
            stream = mv4_encode(plain, key)
        elif fmt == 0x11:
            if tmpl_text is None:
                raise ValueError("Vorlage hat keinen Bosch-Block")
            t = tmpl_text[0].decode("latin1")
            t = re.sub(r"(\[START_ADDRESS\]\n)[0-9A-Fa-f]+", lambda m_: m_.group(1) + f"{start:X}", t)
            t = re.sub(r"(\[END_ADDRESS\]\n)[0-9A-Fa-f]+", lambda m_: m_.group(1) + f"{end:X}", t)
            t = re.sub(r"(\[CHECKSUM\]\n)[0-9A-Fa-f]+", lambda m_: m_.group(1) + f"{sum(plain) & 0xFFFFFF:06X}", t)
            stream = t.encode("latin1") + bosch_xor(bcb_encode(plain, version=tmpl_text[1][0]))
        elif fmt == 0x00:
            stream = plain
        else:
            raise ValueError(f"Format 0x{fmt:02X} nicht unterstuetzt")
        blk = Block(start, fmt, len(plain), (start, end), (start, end), 0, stream)
        cs = block_checksum(plain, blk)
        data = inv(stream)
        hdr = wr3(start) + bytes([fmt]) + wr3(len(plain)) + wr3(start) + wr3(end) + wr3(start) + wr3(end) \
            + struct.pack(">H", cs) + struct.pack("<I", len(data))
        offs.append(len(out))
        out += hdr + data
    n = len(blocks)
    out += struct.pack("<I", n) + b"".join(struct.pack("<I", x) for x in offs)
    struct.pack_into("<I", out, 0x2D, len(out) - 4 * (n + 1))
    struct.pack_into("<I", out, 0x15, file_checksum(out))
    return Sgo.parse(bytes(out))


# --------------------------------------------------------------------------- eingebaute Vorlagen (MED7, 4MV)
# Kopf einer SGO ohne importierte Vorlage. Der A2-Flasher braucht davon nur das SA2-Skript; die
# uebrigen Felder liest ein Werkstatttester (Name, Version, Baudraten-/KWP-Parameter).
EINGEBAUT = {
    "med7": dict(
        baud=bytes.fromhex("03000000cecfd3cb00000000000000a028000014cecdca000000000000000048e8010087cdcbc6d3c9"
                           "00000000000000cf0300a7" + "00" * 32),
        rei=bytes.fromhex("01000000020000000300000000000000" + "00" * 16),
        acp=bytes.fromhex("0028020800"),
        sa2=bytes.fromhex("6805814a05875fbd5dbd494c"),      # 5 Runden, Konstante 0x5FBD5DBD
        fmt=0x11,
    ),
    "me7": dict(
        # Bosch ME7.1.1 (022906032LP ST10F275: SA2-Konstante 0x5FBD5DBD bei 0x00CEB4 bestaetigt, Format 0x11)
        baud=bytes.fromhex("03000000cecfd3cb00000000000000a028000014cecdca000000000000000048e8010087cdcbc6d3c9"
                           "00000000000000cf0300a7" + "00" * 32),
        rei=bytes.fromhex("01000000020000000300000000000000" + "00" * 16),
        acp=bytes.fromhex("0028020800"),
        sa2=bytes.fromhex("6805814a05875fbd5dbd494c"),
        fmt=0x11,
    ),
    "4mv": dict(
        # Exakte Kopf-Parameter aus originaler 4MV-SGO (036906034CA_5949.sgo): 10400 Baud (0x28A0), 84 Byte
        baud=bytes.fromhex("01000000cecfd3cb00000000000000a028000014" + "00" * 64),
        rei=bytes.fromhex("01000000020000000300000000000000" + "00" * 16),
        acp=bytes.fromhex("0602020800"),
        sa2=bytes.fromhex("68059302e1423a81818734611200814a06828706a3f203870a456428494c"),   # Boot4MV r06 0x1612
        fmt=0x01,
        key=bytes.fromhex("da677839f65b1594"),              # Schluessel aus originaler 4MV-SGO (Positionen 0..7)
    ),
}
BOSCH_TEXT = (" " * 208 + "\r\n[SOURCE]\nA2-ECU-Tool\n[CHECKSUM]\n000000\n[FORMAT]\n"
              "BCB Type1 (C) R. Bosch GmbH 2000 K3/EMW3-Ws\n[START_ADDRESS]\n0\n[END_ADDRESS]\n0\n\x1a")


def ident_aus_image(img: bytes):
    """Liest Teilenummer und 4-stellige SW-Version aus einem 4MV/MED7-Flash-Image (oder ('A2ECU', '0000'))."""
    # 4MV: z.B. b"036906034CA  MARELLI 4MV       5949"
    m = re.search(rb"(036906034[A-Z0-9]{1,2})\s+MARELLI 4MV\s+(\d{4})", bytes(img))
    if m:
        tn, ver = m.group(1).decode("ascii"), m.group(2).decode("ascii")
        return f"{tn}_{ver}.sgm", ver
    # MED7: z.B. b"036906013F" + 4-stellige SW-Version im Ident-Bereich 0x18000..0x18200 / 0x10B00..0x10C00
    m = re.search(rb"(036906013[A-Z0-9]{1,2})", bytes(img))
    if m:
        tn = m.group(1).decode("ascii")
        vm = re.search(rb"(\d{4})", bytes(img[0x10B70:0x10B90])) if len(img) > 0x10B90 else None
        ver = vm.group(1).decode("ascii") if vm else "0000"
        return f"{tn}_{ver}.sgm", ver
    return "A2ECU.sgm", "0000"


def build_for_profile(profile, img: bytes, template=None, name=None, version=None):
    """Baut eine SGO aus einem Flash-Image fuer ein Profil (4mv/med7).
    Mit Vorlage-SGO: uebernimmt deren Kopf/Layout (bevorzugt).
    Ohne Vorlage-SGO: nutzt die eingebaute Vorlage + profile.sgo_layout.
    Gibt (Sgo, ist_eingebaut) zurueck."""
    if len(img) != profile.image_size:
        raise ValueError(f"Image hat {len(img)} Byte, {profile.key} erwartet {profile.image_size}")
    if template is not None:
        return template.rebuild(img, profile.image_base, default_block_checksum), False
    tmpl = eingebaute_vorlage(profile.key)
    if tmpl is None or not profile.sgo_layout:
        raise ValueError(f"Fuer Profil {profile.key} gibt es keine eingebaute SGO-Vorlage - bitte Vorlage-SGO angeben")
    auto_name, auto_ver = ident_aus_image(img)
    blocks = [(s, bytes(img[s - profile.image_base:e - profile.image_base + 1]), profile.sgo_format)
              for s, e in profile.sgo_layout]
    return synthesize(tmpl, name or auto_name, version or auto_ver, blocks, default_block_checksum), True


def eingebaute_vorlage(profil_key, name="A2ECU.sgm", version="0000"):
    """Vorlage ohne importierte SGO (MED7 und 4MV). Gibt Sgo zurueck oder None."""
    k = EINGEBAUT.get(profil_key)
    if k is None:
        return None
    ident = name.encode("latin1")[:0x100].ljust(0x100, b"\xff") + b"\xff" * 4 + version.encode()[:4].ljust(4, b"0") \
        + b"\xff" * 5
    plain = b"\xff" * 16
    if k["fmt"] == 0x01:
        stream = mv4_encode(plain, k["key"])
    else:
        stream = BOSCH_TEXT.encode("latin1") + bosch_xor(bcb_encode(plain, version=1))
    out = bytearray(MAGIC) + struct.pack("<I", 2) + b"\x00" * 4 + b"\x00" * 24
    idx = [len(out)]
    out += inv(ident)
    idx.append(len(out))
    out += k["baud"]
    idx.append(len(out))
    out += k["rei"]
    idx.append(len(out))
    out += k["acp"]
    idx.append(len(out))
    out += struct.pack("<I", len(k["sa2"])) + k["sa2"]
    first = len(out)
    data = inv(stream)
    out += wr3(0) + bytes([k["fmt"]]) + wr3(len(plain)) + wr3(0) + wr3(len(plain) - 1) + wr3(0) \
        + wr3(len(plain) - 1) + struct.pack(">H", 0) + struct.pack("<I", len(data)) + data
    idx.append(len(out))
    out += struct.pack("<I", 1) + struct.pack("<I", first)
    struct.pack_into("<6I", out, 0x19, *idx)
    struct.pack_into("<I", out, 0x15, file_checksum(out))
    return Sgo.parse(bytes(out))
