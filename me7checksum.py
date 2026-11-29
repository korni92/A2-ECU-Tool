"""ME7 Flash-Pruefsummen: Multipoint-Block pruefen und korrigieren.
Algorithmus nach ME7Sum (360trev/nyet, BSD): 16-Bit-Wortsumme ueber jeden
Bereich, Deskriptor = {start(4), end(4), v(4), iv(4)} little-endian, v == ~iv.
Validiert gegen bekannten Gutstand (alle 64 Deskriptoren reproduziert)."""
import struct

FLASH_BASE = 0x800000


def _wordsum(data, fs, fe):
    """16-Bit-Wortsumme ueber Datei-Offsets [fs..fe] inklusive, 32-Bit-Akku."""
    total = 0
    for i in range(fs // 2, fe // 2 + 1):
        total += data[2 * i] | (data[2 * i + 1] << 8)
    return total & 0xFFFFFFFF


def _is_descriptor(data, off):
    if off + 16 > len(data):
        return None
    s, e, v, iv = struct.unpack_from("<IIII", data, off)
    if (v ^ iv) != 0xFFFFFFFF:
        return None
    if not (FLASH_BASE <= s < e <= FLASH_BASE + 0x100000):
        return None
    if e - FLASH_BASE >= len(data):
        return None
    return (s, e, v, iv)


def find_multipoint_block(data):
    """Laengsten zusammenhaengenden Lauf gueltig strukturierter Deskriptoren
    finden (ueber v==~iv und plausible Ranges, NICHT ueber die Pruefsumme,
    damit es auch bei schon bearbeitetem Flash funktioniert).
    Gibt (start_offset, anzahl) oder (None, 0)."""
    best = (None, 0)
    off = 0
    while off + 16 <= len(data):
        if _is_descriptor(data, off):
            n = 0
            o = off
            while _is_descriptor(data, o):
                n += 1
                o += 16
            if n > best[1]:
                best = (off, n)
            off = o
        else:
            off += 2
    return best


def verify(data):
    """Gibt (block_start, ok_liste, bad_liste) zurueck.
    bad_liste: (index, start, end, gespeichert, berechnet)."""
    start, count = find_multipoint_block(data)
    ok, bad = [], []
    if start is None:
        return None, ok, bad
    for i in range(count):
        s, e, v, iv = struct.unpack_from("<IIII", data, start + i * 16)
        calc = _wordsum(data, s - FLASH_BASE, e - FLASH_BASE)
        (ok if calc == v else bad).append((i, s, e, v, calc))
    return start, ok, bad


def correct(data):
    """Korrigiert alle Multipoint-Pruefsummen. Fixpunkt-Iteration, weil der
    Deskriptorblock selbst in einem gepruefabrten Bereich liegt.
    Gibt (neue_bytes, anzahl_geaendert) zurueck; wirft bei Nicht-Konvergenz."""
    buf = bytearray(data)
    start, count = find_multipoint_block(buf)
    if start is None:
        raise ValueError("Kein Multipoint-Block gefunden")
    changed_total = 0
    for _ in range(12):
        changed = 0
        for i in range(count):
            s, e, _, _ = struct.unpack_from("<IIII", buf, start + i * 16)
            calc = _wordsum(buf, s - FLASH_BASE, e - FLASH_BASE)
            cur_v, = struct.unpack_from("<I", buf, start + i * 16 + 8)
            if cur_v != calc:
                struct.pack_into("<II", buf, start + i * 16 + 8,
                                 calc, (~calc) & 0xFFFFFFFF)
                changed += 1
        changed_total += changed
        if changed == 0:
            break
    else:
        raise ValueError("Pruefsummen konvergieren nicht (ungewoehnliche Struktur)")
    # Selbst-Reverify: danach muss alles stimmen
    _, ok, bad = verify(buf)
    if bad:
        raise ValueError(f"Nach Korrektur noch {len(bad)} ungueltig")
    return bytes(buf), changed_total
