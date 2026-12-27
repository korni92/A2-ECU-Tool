"""Audi A2 VDO Kombiinstrument (8Z0 920 xxx, D04-D06, EEPROM 93C86 = 2048 Byte).

Alle Offsets und Presets sind direkt gegen 6 echte Audi-A2-VDO-Dumps verifiziert:
  - 8Z0 920 900 N (W1D05, 1.4 Benzin, ohne FIS, 34 L alt)
  - 8Z0 920 900 T (W1D04, 1.4 TDI 90 PS, ohne FIS, 42 L neu inv.)
  - 8Z0 920 930 P (W1D06, 1.4 AUA, FIS, 34 L alt)
  - 8Z0 920 931 D (W1D04, 1.2 TDI, FIS, 200 km/h, 34 L inv.)
  - 8Z0 920 931 G (W1D04, 1.6 FSI BAD, FIS, 42 L neu inv.)
  - 8Z0 920 950 J (W1D05, 1.4 AUA UK mph, ohne FIS, 34 L alt)

Speicheraufbau (A2 VDO 93C86, 2048 Byte, 16-Bit Little-Endian):
  0x042-0x051 : km-Stand (NUR LESEND angezeigt - keine Bearbeitung!)
  0x0C6-0x0D3 : Tachoskala X (7x U16 LE in 1/16 km/h)
  0x0D6-0x0E3 : Tachoskala Y (7x U16 LE Schrittmotor-Position, ~4135 = Vollanschlag)
  0x108       : Motor-Typ-Flag (0x01 = Benzin, 0x03 = Diesel)
  0x10C       : Drehzahl-Kennung (0x20 = Benzin, 0x1E = Diesel)
  0x10E-0x111 : Drehzahlmesser X (2x U16 LE Stuetzstellen: TDI 2975/4955, 1.4 3966/6935, FSI 3966/7925)
  0x112-0x117 : Drehzahlmesser Y (3x U16 LE Zeigerwinkel-Stuetzstellen)
  0x12A-0x12B, 0x136, 0x145 : FSI-Sonderbytes (FSI: E4 00 / 98 / 98; sonst 28 01 / 20 / 20)
  0x158-0x15B : Tank-Reserve-/Volumen-Konstanten (34 L: 20 14 00 1C; 42 L: 20 28 00 30)
  0x15E-0x16D : Tankgeber ADC-/Ohm-Stuetzstellen (8x U16 LE)
  0x16E-0x17D : Tankinhalt-Kennlinie Geber -> 1/8 Liter (8x U16 LE; alt steigend, neu/1.2TDI fallend)
  0x180-0x18F : Tankanzeige-Skala 1/8 Liter -> Zeiger (8x U16 LE; 34 L: 0..160, 42 L: 0..336)
  0x32A-0x38D : 100-Byte VDO ROM-Patch-Slot (D05 oft leer; D04/D06 enthalten 2 Werks-Patches 0x32A-0x35F!)
  0x718-0x724 : Teilenummer + SW-Stand (z.B. '8Z0931G W1D04')
  0x726-0x74F : WFS3-Kennung (3x 14 Byte identisch)
  0x7B6-0x7C6 : Fahrgestellnummer / FIN (17 Zeichen)
  0x7E2-0x7E7 : WFS3-PIN / Login (3x U16 LE identisch)
"""
import re
import struct

VDO_SIZE = 2048

_RE_A2_TN = re.compile(rb"8Z09[0-9]{2}[A-Z0-9]\s+W1D[0-9]{2}")
_RE_VDO_TN = re.compile(rb"[0-9][A-Z][0-9]920[0-9]{3}[A-Z0-9 ]{0,2}")
_RE_VIN = re.compile(rb"(?:WAU|WVW|VSS|TMB|TRU|WUA)[A-HJ-NPR-Z0-9]{14}")
_RE_IMMO = re.compile(rb"(?<![A-Z0-9])(?:AUZ|VWZ|SEZ|SKZ)[0-9][0-9A-Z]{10}")

# PIN-Drilling Offsets (A2 0x7E2 zuerst, danach Golf 4 / Passat Fallback)
_PIN_OFFSETS = (0x7E2, 0x0CC, 0x0DC, 0x110)

# --------------------------------------------------------------------------- Verifizierte Presets (aus 6 A2-Dumps)

DREHZAHL_PRESETS = {
    "tdi_5000": {
        "titel": "Diesel TDI (Skala bis 5.000 /min, z.B. 1.2 / 1.4 TDI)",
        "flag_108": 0x03,
        "flag_10c": 0x1E,
        "rpm_pts": (2975, 4955),          # 9F 0B 5B 13
        "needle_pts": (0, 640, 2402),     # 00 00 80 02 62 09
        "extra_092": b"\x00\x00",
        "extra_12a": b"\x28\x01",
        "extra_136": 0x20,
        "extra_145": 0x20,
    },
    "benzin_14_7000": {
        "titel": "Benzin 1.4 AUA/BBY (Skala bis 7.000 /min)",
        "flag_108": 0x01,
        "flag_10c": 0x20,
        "rpm_pts": (3966, 6935),          # 7E 0F 17 1B
        "needle_pts": (12, 470, 2303),    # 0C 00 D6 01 FF 08
        "extra_092": None,
        "extra_12a": b"\x28\x01",
        "extra_136": 0x20,
        "extra_145": 0x20,
    },
    "benzin_16fsi_8000": {
        "titel": "Benzin 1.6 FSI BAD (Skala bis 8.000 /min, 931 G)",
        "flag_108": 0x01,
        "flag_10c": 0x20,
        "rpm_pts": (3966, 7925),          # 7E 0F F5 1E
        "needle_pts": (8, 407, 2005),     # 08 00 97 01 D5 07
        "extra_092": None,
        "extra_12a": b"\xE4\x00",
        "extra_136": 0x98,
        "extra_145": 0x98,
    },
}

TANK_PRESETS = {
    "34l_alt": {
        "titel": "34 L Tank ALT (MJ00-MJ02, nicht invertiert, z.B. 930 P / 900 N)",
        "reserve_158": bytes.fromhex("2014001c"),
        "adc_15e": (266, 300, 335, 383, 470, 536, 588, 588),
        "inhalt_16e": (0, 8, 20, 40, 80, 120, 160, 160),
        "anzeige_180": (0, 8, 20, 40, 80, 120, 160, 160),
    },
    "34l_12tdi_inv": {
        "titel": "34 L Tank 1.2 TDI (invertiert, z.B. 931 D)",
        "reserve_158": bytes.fromhex("2014001c"),
        "adc_15e": (269, 310, 366, 446, 523, 543, 560, 579),
        "inhalt_16e": (160, 160, 120, 80, 40, 20, 8, 0),
        "anzeige_180": (0, 8, 20, 40, 80, 120, 160, 160),
    },
    "42l_neu_inv": {
        "titel": "42 L Tank NEU (MJ03-MJ05, Geber F invertiert, z.B. 931 G / 900 T)",
        "reserve_158": bytes.fromhex("20280030"),
        "adc_15e": (261, 278, 342, 434, 521, 554, 573, 594),
        "inhalt_16e": (336, 336, 256, 176, 88, 40, 16, 0),
        "anzeige_180": (0, 16, 40, 88, 176, 256, 336, 336),
    },
}

TACHO_PRESETS = {
    "eu_240": {
        "titel": "240 km/h EU (Standard 1.4 / 1.6 FSI / 1.4 TDI)",
        "kmh_x16": (55, 1254, 1389, 1869, 2795, 3699, 3847),
        "steps": (136, 2007, 2132, 2507, 3256, 4005, 4131),
    },
    "tdi12_200": {
        "titel": "200 km/h EU (1.2 TDI 3L, 931 D)",
        "kmh_x16": (59, 1258, 1396, 1875, 2495, 3105, 3255),
        "steps": (143, 2285, 2428, 2856, 3427, 3998, 4141),
    },
    "uk_150mph": {
        "titel": "150 mph UK (Meilentacho, 950 J)",
        "kmh_x16": (94, 474, 1761, 2511, 3004, 3731, 3851),
        "steps": (142, 541, 1872, 2671, 3203, 4001, 4134),
    },
}

# 100-Byte VDO ROM-Patch-Fenster (0x32A..0x38D, direkt vor 0x38E: 7A 16 ...)
PATCH_SLOT_START = 0x32A
PATCH_SLOT_LEN = 100

# Verifizierte Audi A2 D04/D06 Werks-Patches in 0x32A-0x35F (54 Byte):
#   Block 1 (26 B, 0x32A-0x343): Sub-MCU-Patch (0x00:85DA -> JMP $11DC, B0=0xC9)
#   Block 2 (28 B, 0x344-0x35F): Haupt-MCU-Patch (0x00:8EC0 -> JMP $107F: STZ $0CA7; LDA #$03; TSB $0CA8; RTS, B0=0x0A)
FACTORY_PATCH_1_A2 = bytes.fromhex(
    "c90e0800adaa02291b4cdd850085da4c0085dbdc0085dc11000f"
)
FACTORY_PATCH_2_A2 = bytes.fromhex(
    "0a0e0a009ca70ca9030ca80c6000008ec04c008ec17f008ec210000f"
)
FACTORY_PATCH_A2 = FACTORY_PATCH_1_A2 + FACTORY_PATCH_2_A2
FACTORY_PATCH_2_CODE = bytes.fromhex("9ca70ca9030ca80c60")  # 9 Byte (ohne 00-Padding)
FACTORY_PATCH_2_HOOK = 0x8EC0

# SW7300 Zeigerwischen / Staging Patch (100 Byte @ 0x32A..0x38D: 4 B Null + 80 B Patch + 16 B Null, Hook auf ROM $6F51)
STAGING_PATCH_SW7300 = bytes.fromhex(
    "000000008a0e3e00a5632940f024e008d023ada510c958b01ceea51038e908c928a007a900b003b99d1099d6128810f3"
    "80039ca5107cd8784843504caf0fcd05ca05261000ea006f514c006f5269006f5310000f"
    "00000000000000000000000000000000"
)
assert len(STAGING_PATCH_SW7300) == PATCH_SLOT_LEN

# Aus dem 192-KB-ROM-Dump (8Z0920931G SW 73.00) verifizierte Adressen der ROM-Patch-Engine (0xAF60-0xB1BF):
SW7300_RAM_BASE = 0x1061          # EEPROM 0x032A wird 1:1 ab RAM $1061 geladen
SW7300_STEPPER_HOOK = 0x6F51      # Originalbefehl im Mask-ROM: 7C D8 78 (JMP ($78D8,X))
SW7300_JT_RUN_HOOK = 0x78E0       # Sprungtabelle $78D8[X=0x08] -> 0x7086 (Kl.15 EIN, 4-Zeiger-Task)
SW7300_JT_OFF_HOOK = 0x78F0       # Sprungtabelle $78D8[X=0x18] -> 0x7184 (Kl.15 AUS-Uebergang)
SW7300_FREE_ZP = 0xEF             # Im kompletten 192-KB-ROM unbenutzte Zero-Page-Zelle fuer Zaehler

STAGING_MAX_SPLIT = 0x1F          # Legacy-Sentinel -> entspricht A2-Skalenende 3988 (0x0F94)
STAGING_A2_TARGET_BIG = 3988      # Am echten Audi A2 (240 km/h + 8000 /min) verifiziertes Skalenende (0x0F94)
STAGING_A2_TARGET_SMALL = 1478    # Am echten Audi A2 verifiziertes Skalenende fuer Tank (Voll) & Temp (Heiss)
STAGING_A2_TARGETS = (3988, 1478, 1478, 3988)  # (RPM $12D6, Tank $12D8, Temp $12DA, Tacho $12DC)
STAGING_CLASSIC_TARGETS = (4015, 1485, 1482, 4134)  # Originaler Netz-Patch: (RPM $12D6, Tank $12D8, Temp $12DA, Tacho $12DC)
STAGING_TICK_SEC = 0.02           # ~20 ms je Stepper-Task-Tick (0x28 = 40 Ticks ~ 0,80 s)

STAGING_MAX_PRESETS = {
    STAGING_MAX_SPLIT: "Split: Tacho 0x10 (240 exakt) / RPM 0x0F (kein Ueberschlag)",
    0x0E: "Sanft (0x0E ~ 3605 Schr. / ~87 % Tacho, ~90 % RPM)",
    0x0F: "Zurueckhaltend (0x0F ~ 3861 Schr. / ~93 % Tacho, ~96 % RPM)",
    0x10: "Vollausschlag (0x10 ~ 4117 Schr. / ~99,5 % Tacho = 240, RPM +2,5 %)",
}
STAGING_DAUER_PRESETS = {
    0x1C: "Sehr schnell: 0,55 s (0x1C)",
    0x20: "Schnell: 0,65 s (0x20)",
    0x28: "Standard: 0,80 s (0x28)",
    0x34: "Langsam: 1,05 s (0x34)",
    0x44: "Sehr langsam: 1,35 s (0x44)",
    0x58: "Maximal: 1,75 s (0x58)",
}
SW7300_STEPPER_ZERO_OFFSET = 0x15  # ROM 0x7743 addiert +21 (0x15) Schritte auf $12D6..$12DD!


def parse_staging_duration(text: str) -> int:
    """Parst eine Staging-Hochlaufdauer aus Vorauswahl, Sekunden ('0.8', '1,2 s'), Ticks ('40') oder Hex ('0x28').

    Gibt die Tick-Anzahl up_ticks im erlaubten Bereich 0x10..0x60 (~0,32 s .. 1,92 s) zurueck.
    """
    s = str(text or "").strip()
    if not s:
        return 0x28
    m_hex = re.search(r"0[xX]([0-9A-Fa-f]+)", s)
    if m_hex:
        val = int(m_hex.group(1), 16)
    else:
        low = s.lower().replace("sekunden", "s").replace("sek", "s").replace("sec", "s").strip()
        is_sec = low.endswith("s")
        num_str = low[:-1].strip() if is_sec else low
        num_str = num_str.replace(",", ".")
        try:
            fval = float(num_str)
        except ValueError:
            raise ValueError(
                f"Ungueltige Staging-Dauer '{s}' (erlaubt z.B. 0.8 s, 40 Ticks oder 0x28)"
            )
        if is_sec or "." in num_str or fval < 10.0:
            val = int(round(fval / STAGING_TICK_SEC))
        else:
            val = int(round(fval))
    if not (0x10 <= val <= 0x60):
        raise ValueError(
            f"Staging-Dauer ausserhalb 0,32-1,92 s bzw. 16-96 Ticks / 0x10-0x60 (berechnet: {val} = 0x{val:02X})"
        )
    return val


TEMP_PRESETS = {
    "plateau_100": {
        "titel": "Original 90-Grad-Plateau (1.4 / TDI: 80-100 degC = 90 degC)",
        "degc_x8": (240, 480, 640, 800, 976, 1040),       # 30, 60, 80, 100, 122, 130 degC
        "steps_rel": (0.0, 0.0, 0.50, 0.50, 0.85, 1.00),  # skaliert auf individuelle 0x14B/0x155 Endpunkte
    },
    "plateau_115": {
        "titel": "Original 90-Grad-Plateau (1.6 FSI: 80-115 degC = 90 degC)",
        "degc_x8": (240, 480, 640, 920, 976, 1040),       # 30, 60, 80, 115, 122, 130 degC
        "steps_rel": (0.0, 0.0, 0.50, 0.50, 0.85, 1.00),
    },
    "linear_echt": {
        "titel": "Linear / Echte Temperatur (60-120 degC exakt zur A2-Skala)",
        "degc_x8": (240, 480, 600, 720, 840, 960),        # 30, 60, 75, 90, 105, 120 degC
        "steps_rel": (0.0, 0.0, 0.25, 0.50, 0.75, 1.00),  # 60=0%, 75=25%, 90=50%, 105=75%, 120=100%
    },
}


def calc_a2_staging_targets(data: bytes, pct: int = 100) -> tuple:
    """Berechnet aus dem geladenen A2-EEPROM die exakten 16-Bit-Skalenendwerte (RPM, Tank, Temp, Tacho).

    Hardware-Register-Reihenfolge im VDO SW7300 RAM:
      - $12D6:$12D7 = Motor 0: Drehzahlmesser (Skalenende @ 0x118, z.B. 3995)
      - $12D8:$12D9 = Motor 1: Tankanzeige    (Skalenende @ 0x19C, z.B. 1499)
      - $12DA:$12DB = Motor 2: Wassertemp     (Skalenende @ 0x155, z.B. 1457)
      - $12DC:$12DD = Motor 3: Tacho          (gedrucktes Skalenende 240/200/150 @ 0x0E0 = steps_8[6], z.B. 3994;
                                               0x0E2 = steps_8[7] ~4119 liegt wegen EU-Voreilung ~10 km/h dahinter!)
    """
    _check_len(data)
    rpm_end = struct.unpack_from("<H", data, 0x118)[0]
    tank_end = struct.unpack_from("<H", data, 0x19C)[0]
    temp_end = struct.unpack_from("<H", data, 0x155)[0]
    tacho_end = struct.unpack_from("<H", data, 0x0E0)[0]
    if not (2500 <= rpm_end <= 4300):
        rpm_end = 4000
    if not (1000 <= tank_end <= 1700):
        tank_end = 1478
    if not (1000 <= temp_end <= 1700):
        temp_end = 1460
    if not (3000 <= tacho_end <= 4300):
        tacho_end = 4000
    f = max(50, min(102, int(pct))) / 100.0
    rpm = max(0, int(round(rpm_end * f)))
    tank = max(0, int(round(tank_end * f)))
    temp = max(0, int(round(temp_end * f)))
    tacho = max(0, int(round(tacho_end * f)))
    return (rpm, tank, temp, tacho)


def sw7300_record_checksum(body_from_b1: bytes) -> int:
    """Exakte 8-Bit-Pruefsumme B0 des VDO-SW7300-Patch-Loaders (ROM 0xB186-0xB1BF)."""
    if not body_from_b1:
        raise ValueError("Leerer Patch-Body")
    s = sum(body_from_b1) & 0xFF
    if s == body_from_b1[0]:
        s ^= 0xFF
    return s


def build_sw7300_record(code: bytes, rom_patches: list) -> bytes:
    """Baut einen vollstaendigen VDO-SW7300-Hardware-ROM-Patch-Block [B0, B1, len_lo, len_hi, code..., descs..., mask].

    rom_patches: Liste aus (bank, addr_16bit, ersatz_byte) fuer die Hardware-Patch-Register $1E64-$1E69 (1..15 Stueck).
    """
    n = len(rom_patches)
    if not (1 <= n <= 15):
        raise ValueError(f"SW7300 unterstuetzt 1..15 Hardware-ROM-Patch-Bytes (erhalten: {n})")
    code_b = bytes(code)
    if len(code_b) % 2 != 0:
        code_b += b"\x00"  # ROM-Loader 0xB0E2 verlangt gerade Gesamtnutzlaenge (93C86 16-Bit-Worte)
    b1 = 4 * n + 2
    descs = bytearray()
    for bank, addr, val in rom_patches:
        descs += bytes([bank & 0xFF, (addr >> 8) & 0xFF, addr & 0xFF, val & 0xFF])
    enable_mask = (1 << (n + 1)) - 1  # Bit 0 = Global-Enable, Bits 1..N = Patch-Slots
    body = bytes([b1]) + struct.pack("<H", len(code_b)) + code_b + bytes(descs) + struct.pack(">H", enable_mask)
    b0 = sw7300_record_checksum(body)
    return bytes([b0]) + body


def parse_sw7300_slot(slot: bytes) -> dict:
    """Prueft und zerlegt das 100-Byte-Patch-Fenster 0x32A-0x38D exakt wie ROM 0xAF60-0xB1BF."""
    if len(slot) != PATCH_SLOT_LEN:
        raise ValueError(f"Patch-Slot muss exakt {PATCH_SLOT_LEN} Bytes lang sein")

    def _parse_one(pos: int):
        if pos + 4 > len(slot):
            return {"status": "fehler", "grund": "Header abgeschnitten"}
        b0, b1 = slot[pos], slot[pos + 1]
        if b0 == b1:
            return {"status": "leer", "pos": pos, "ram": SW7300_RAM_BASE + pos, "size": 4, "patches": [], "code": b""}
        if (b1 & 0x03) != 0x02 or (b1 >> 2) == 0:
            return {"status": "fehler", "grund": f"ungueltiges B1=0x{b1:02X}"}
        n_patches = b1 >> 2
        code_len = struct.unpack_from("<H", slot, pos + 2)[0]
        payload_len = b1 + code_len
        if payload_len == 0 or (payload_len % 2) != 0 or pos + 4 + payload_len > len(slot):
            return {"status": "fehler", "grund": f"ungueltige Laenge {payload_len} ab +{pos}"}
        raw = slot[pos:pos + 4 + payload_len]
        soll_b0 = sw7300_record_checksum(raw[1:])
        if b0 != soll_b0:
            return {"status": "fehler", "grund": f"Pruefsumme B0=0x{b0:02X} != Soll 0x{soll_b0:02X}"}
        code = raw[4:4 + code_len]
        desc_off = 4 + code_len
        patches = []
        for i in range(n_patches):
            bank, hi, lo, val = raw[desc_off + i * 4:desc_off + (i + 1) * 4]
            patches.append((bank, (hi << 8) | lo, val))
        mask = struct.unpack_from(">H", raw, desc_off + n_patches * 4)[0]
        return {
            "status": "ok",
            "pos": pos,
            "ram": SW7300_RAM_BASE + pos,
            "code_ram": SW7300_RAM_BASE + pos + 4,
            "size": len(raw),
            "b0": b0,
            "b1": b1,
            "code": code,
            "patches": patches,
            "mask": mask,
            "raw": raw,
        }

    r1 = _parse_one(0)
    if r1["status"] == "fehler":
        return {"ok": False, "block1": r1, "block2": None}
    b2_pos = 4 if r1["status"] == "leer" else r1["size"]
    r2 = _parse_one(b2_pos)
    if r2["status"] == "fehler":
        return {"ok": False, "block1": r1, "block2": r2}
    return {"ok": True, "block1": r1, "block2": r2}


def _build_compact_staging_code(up_ticks: int = 0x28, target: int = STAGING_A2_TARGET_BIG) -> bytes:
    """Erzeugt exakt 35 Byte 65C02-Staging-Code fuer den am echten Tacho belegten Opcode-Hook $6F51 (6 ROM-Slots).

    Nutzt den ROM-eigenen Kl.15-EIN-Timer $12E1 (0x7140/0x7180 laden bei jedem Kl.15-EIN 0x1E = 30;
    0x6F25-0x6F38 zaehlen alle 4 Ticks -1 bis 0). Dadurch passen:
      - BEIDE originalen A2-D04/D06-Werks-ROM-Patches (Block 1: 26 B + Block 2 FP2: 9 B + 3 Slots)
      - der am echten A2-Cluster verifizierte Opcode-Fetch-Hook $6F51 (3 Slots -> 6 Slots gesamt)
      - ein FREI EINSTELLBARER 16-Bit-Endpunkt (z.B. 3988 = 0x0F94) fuer Drehzahl UND Tacho
      - vollstaendiges Schreiben ALLER 4 Bytes ($12D6, $12D7, $12DC, $12DD) auf Zielwert bzw. 0x0000
        (X bleibt 0x08 fuer JMP ($78D8,X); Y wird von $7086 sofort neu geladen!)
    auf das Byte genau in 100 / 100 Bytes (26 + 6 + 24 + 44 = 100 Byte)!
    """
    if not (0x10 <= up_ticks <= 0x60):
        raise ValueError("up_ticks muss zwischen 0x10 und 0x60 liegen")
    target = int(target)
    if not (0x0800 <= target <= 0x1100):
        raise ValueError(f"Endpunkt muss zwischen 2048 und 4352 Schritten liegen (erhalten: {target})")
    up_steps = max(4, min(20, int(round(up_ticks / 4.0))))   # 4..20 * 4 Ticks = 16..80 Ticks (~0,32..1,60 s)
    up_thresh = 30 - up_steps + 1                            # $12E1 in [up_thresh..30] -> UP, [1..up_thresh-1] -> DOWN
    t_lo = target & 0xFF
    t_hi = (target >> 8) & 0xFF
    code = bytes([
        0xE0, 0x08,              # 00: CPX #$08          Normalbetrieb Kl.15 EIN?
        0xD0, 0x1C,              # 02: BNE +28 (->20)    nein -> JMP ($78D8,X) ($12E1 unberuehrt!)
        0xAD, 0xE1, 0x12,        # 04: LDA $12E1         30..1 nach jedem Kl.15-EIN, 0 = fertig
        0xF0, 0x17,              # 07: BEQ +23 (->20)    0 -> Staging beendet -> JMP ($78D8,X)
        0xC9, up_thresh,         # 09: CMP #up_thresh    >= up_thresh -> C=1 (UP), sonst C=0 (DOWN)
        0xA9, 0x00,              # 0B: LDA #$00          DOWN: A = 0x00 (C unveraendert!)
        0xA8,                    # 0D: TAY               DOWN: Y = 0x00 (C unveraendert, X bleibt 0x08!)
        0x90, 0x04,              # 0E: BCC +4 (->14)     DOWN -> direkt 0x0000 schreiben
        0xA9, t_lo,              # 10: LDA #target_lo    UP:   A = target_lo (z.B. 0x94 fuer 3988)
        0xA0, t_hi,              # 12: LDY #target_hi    UP:   Y = target_hi (z.B. 0x0F fuer 3988)
        0x8D, 0xD6, 0x12,        # 14: STA $12D6         RPM-Lowbyte    = target_lo / 0x00
        0x8C, 0xD7, 0x12,        # 17: STY $12D7         RPM-Highbyte   = target_hi / 0x00
        0x8D, 0xDC, 0x12,        # 1A: STA $12DC         Tacho-Lowbyte  = target_lo / 0x00
        0x8C, 0xDD, 0x12,        # 1D: STY $12DD         Tacho-Highbyte = target_hi / 0x00
        0x7C, 0xD8, 0x78,        # 20: JMP ($78D8,X)     Original-Dispatcher (X==0x08 -> $7086!)
    ])
    assert len(code) == 35
    return code


def verify_staging_65c02(slot: bytes) -> dict:
    """Fuehrt einen echten 65C02-Befehls-Selbsttest fuer ein erzeugtes 100-Byte-SW7300-Patch-Fenster aus.

    Prueft ROM-Loader-Regeln (0xAF60-0xB1BF), Block-2-Werkspatch (falls vorhanden) und den Staging-Ablauf
    (Kl.15 AUS -> Reset, X!=8 -> Durchlauf, X==8 -> Hochlauf bis Maximum, Ruecklauf auf 0, Abschluss).
    """
    parsed = parse_sw7300_slot(slot)
    if not parsed["ok"]:
        raise ValueError(f"SW7300-Patch-Loader-Pruefung fehlgeschlagen: {parsed}")
    r2 = parsed["block2"]
    if not r2 or r2["status"] != "ok":
        raise ValueError("Block 2 fehlt oder ist ungueltig")

    mem = bytearray(0x10000)
    mem[SW7300_STEPPER_HOOK:SW7300_STEPPER_HOOK + 3] = bytes([0x7C, 0xD8, 0x78])
    mem[FACTORY_PATCH_2_HOOK:FACTORY_PATCH_2_HOOK + 4] = bytes([0x9C, 0xA7, 0x0C, 0x60])
    for x in range(0, 32, 2):
        struct.pack_into("<H", mem, 0x78D8 + x, 0x7099)
    struct.pack_into("<H", mem, SW7300_JT_RUN_HOOK, 0x7086)
    struct.pack_into("<H", mem, SW7300_JT_OFF_HOOK, 0x7184)
    mem[r2["ram"]:r2["ram"] + r2["size"]] = r2["raw"]
    for bank, addr, val in r2["patches"]:
        if bank == 0:
            mem[addr] = val

    def _run(pc_start: int, x_in: int = 8, max_steps: int = 200):
        pc, a, x, y = pc_start, 0, x_in, 0
        fl = {"C": 0, "Z": 0, "V": 0, "N": 0}
        def _nz(v):
            v &= 0xFF
            fl["Z"] = int(v == 0)
            fl["N"] = int((v & 0x80) != 0)
            return v
        def _rel(off):
            return off - 256 if off >= 128 else off
        for _ in range(max_steps):
            if pc in (0x7099, 0x7086):
                return "stepper_ok", pc
            if pc == 0x7184:
                return "off_ok", pc
            op = mem[pc]
            pc = (pc + 1) & 0xFFFF
            if op == 0x60:
                return "rts", pc
            elif op == 0x4C:
                pc = mem[pc] | (mem[pc + 1] << 8)
            elif op == 0x7C:
                ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF
                pc = mem[ea] | (mem[ea + 1] << 8)
            elif op == 0x24:
                v = mem[mem[pc]]; pc += 1
                fl["Z"] = int((a & v) == 0); fl["V"] = int((v & 0x40) != 0); fl["N"] = int((v & 0x80) != 0)
            elif op == 0xA5:
                a = _nz(mem[mem[pc]]); pc += 1
            elif op == 0xAD:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                a = _nz(mem[ea])
            elif op == 0xA9:
                a = _nz(mem[pc]); pc += 1
            elif op == 0xA2:
                x = _nz(mem[pc]); pc += 1
            elif op == 0xAA:
                x = _nz(a)
            elif op == 0xA8:
                y = _nz(a)
            elif op == 0xB9:
                ea = ((mem[pc] | (mem[pc + 1] << 8)) + y) & 0xFFFF; pc += 2
                a = _nz(mem[ea])
            elif op == 0xA0:
                y = _nz(mem[pc]); pc += 1
            elif op == 0x29:
                a = _nz(a & mem[pc]); pc += 1
            elif op == 0x38:
                fl["C"] = 1
            elif op == 0xE9:
                imm = mem[pc]; pc += 1
                res = a - imm - (1 - fl["C"])
                fl["C"] = int(res >= 0)
                a = _nz(res)
            elif op == 0xC9:
                imm = mem[pc]; pc += 1
                fl["C"] = int(a >= imm); _nz(a - imm)
            elif op == 0xE0:
                imm = mem[pc]; pc += 1
                fl["C"] = int(x >= imm); _nz(x - imm)
            elif op == 0x64:
                mem[mem[pc]] = 0; pc += 1
            elif op == 0x9C:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                mem[ea] = 0
            elif op == 0x8D:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                mem[ea] = a
            elif op == 0x8E:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                mem[ea] = x
            elif op == 0x8C:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                mem[ea] = y
            elif op == 0x99:
                ea = ((mem[pc] | (mem[pc + 1] << 8)) + y) & 0xFFFF; pc += 2
                mem[ea] = a
            elif op == 0xE6:
                ea = mem[pc]; pc += 1
                mem[ea] = _nz(mem[ea] + 1)
            elif op == 0xEE:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                mem[ea] = _nz(mem[ea] + 1)
            elif op == 0x88:
                y = _nz(y - 1)
            elif op == 0x8A:
                a = _nz(x)
            elif op == 0x0C:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                fl["Z"] = int((mem[ea] & a) == 0)
                mem[ea] |= a
            elif op == 0x80:
                off = _rel(mem[pc]); pc = (pc + 1 + off) & 0xFFFF
            elif op == 0xF0:
                off = _rel(mem[pc]); pc += 1
                if fl["Z"]: pc = (pc + off) & 0xFFFF
            elif op == 0xD0:
                off = _rel(mem[pc]); pc += 1
                if not fl["Z"]: pc = (pc + off) & 0xFFFF
            elif op == 0xB0:
                off = _rel(mem[pc]); pc += 1
                if fl["C"]: pc = (pc + off) & 0xFFFF
            elif op == 0x90:
                off = _rel(mem[pc]); pc += 1
                if not fl["C"]: pc = (pc + off) & 0xFFFF
            elif op == 0x10:
                off = _rel(mem[pc]); pc += 1
                if not fl["N"]: pc = (pc + off) & 0xFFFF
            elif op == 0x30:
                off = _rel(mem[pc]); pc += 1
                if fl["N"]: pc = (pc + off) & 0xFFFF
            elif op == 0x70:
                off = _rel(mem[pc]); pc += 1
                if fl["V"]: pc = (pc + off) & 0xFFFF
            elif op == 0x50:
                off = _rel(mem[pc]); pc += 1
                if not fl["V"]: pc = (pc + off) & 0xFFFF
            else:
                raise RuntimeError(f"Unbekannter 65C02-Opcode 0x{op:02X} @ 0x{pc - 1:04X}")
        raise RuntimeError("65C02-Selbsttest: Schrittlimit ueberschritten")

    patch_addrs = {addr for bank, addr, _ in r2["patches"] if bank == 0}
    has_fp2 = FACTORY_PATCH_2_HOOK in patch_addrs
    if has_fp2:
        mem[0x0CA7] = 0x55
        mem[0x0CA8] = 0x10
        st, _ = _run(FACTORY_PATCH_2_HOOK)
        if st != "rts" or mem[0x0CA7] != 0x00 or mem[0x0CA8] != 0x13:
            raise ValueError("Werkspatch-2-Selbsttest fehlgeschlagen")

    use_jt = SW7300_JT_RUN_HOOK in patch_addrs
    if not use_jt and SW7300_STEPPER_HOOK not in patch_addrs:
        raise ValueError("Staging-Hook 0x6F51 / 0x78E0 fehlt in Block 2")
    def _rom_tick_timers():
        # Exaktes ROM-Verhalten 0x6F25-0x6F38: $12DE zaehlt 3..0, bei 0 wird $12E1 um 1 dekrementiert
        if mem[0x12DE] == 0:
            mem[0x12DE] = 3
            if mem[0x12E1] > 0:
                mem[0x12E1] -= 1
        else:
            mem[0x12DE] -= 1

    mem[0x63] = 0x00
    mem[0x12D6:0x12DE] = bytes(8)
    st, _ = _run(SW7300_STEPPER_HOOK, x_in=0x18)
    if st != "off_ok" or any(mem[0x12D6:0x12DE]):
        raise ValueError("Staging-Selbsttest (Kl.15 AUS, X=0x18) fehlgeschlagen")
    # Kl.15 EIN: ROM 0x7140/0x7180 setzen $12E1 = 0x1E (30) und $12DE = 3 beim Eintritt in Normalbetrieb
    mem[0x63] = 0x40
    mem[0x12E1] = 0x1E
    mem[0x12DE] = 0x03
    st, _ = _run(SW7300_STEPPER_HOOK, x_in=4)
    if st != "stepper_ok" or any(mem[0x12D6:0x12DE]):
        raise ValueError("Staging-Selbsttest (X!=8) fehlgeschlagen")
    peak_rpm = 0
    peak_temp = 0
    peak_fuel = 0
    peak_speed = 0
    for _ in range(260):
        _rom_tick_timers()
        st, _ = _run(SW7300_STEPPER_HOOK, x_in=8)
        if st != "stepper_ok":
            raise ValueError("Staging-Selbsttest: Sprungziel verfehlt")
        rp, fl_v, tp, sp = struct.unpack_from("<4H", mem, 0x12D6)  # $12D6=RPM, $12D8=Tank, $12DA=Temp, $12DC=Tacho
        peak_rpm = max(peak_rpm, rp)
        peak_fuel = max(peak_fuel, fl_v)
        peak_temp = max(peak_temp, tp)
        peak_speed = max(peak_speed, sp)
    if not (0x0800 <= peak_rpm <= 0x1200) or not (0x0800 <= peak_speed <= 0x1200):
        raise ValueError(
            f"Staging-Selbsttest: Ausschlag ausserhalb Bereich (rpm=0x{peak_rpm:04X}, speed=0x{peak_speed:04X})"
        )
    if struct.unpack_from("<H", mem, 0x12D6)[0] != 0 or struct.unpack_from("<H", mem, 0x12DC)[0] != 0:
        raise ValueError("Staging-Selbsttest: Zeiger kehren nicht auf 0 zurueck")
    struct.pack_into("<H", mem, 0x12D6, 0x0456)
    struct.pack_into("<H", mem, 0x12DC, 0x0789)
    _rom_tick_timers()
    _run(SW7300_STEPPER_HOOK, x_in=8)
    if struct.unpack_from("<H", mem, 0x12D6)[0] != 0x0456 or struct.unpack_from("<H", mem, 0x12DC)[0] != 0x0789:
        raise ValueError("Staging-Selbsttest: Staging beendet sich nicht sauber")
    # Schnell-Neustart-Test mit laufendem Motor (Kl.15 AUS -> X=0x18 -> Kl.15 EIN ($12E1=0x1E) + Leerlauf 0x01E5!)
    mem[0x63] = 0x00
    _run(SW7300_STEPPER_HOOK, x_in=0x18)
    mem[0x63] = 0x40
    mem[0x12E1] = 0x1E
    mem[0x12DE] = 0x03
    saw_up = False
    saw_down_zero = False
    for _ in range(260):
        _rom_tick_timers()
        struct.pack_into("<H", mem, 0x12D6, 0x01E5)  # simuliert aktiven Leerlauf (~950 /min) waehrend Staging!
        _run(SW7300_STEPPER_HOOK, x_in=8)
        rp_now = struct.unpack_from("<H", mem, 0x12D6)[0]
        if rp_now >= 0x0800:
            if rp_now > peak_rpm:
                raise ValueError(
                    f"Staging-Selbsttest: Leerlauf-Lowbyte-Ueberschlag (0x{rp_now:04X} > 0x{peak_rpm:04X})"
                )
            saw_up = True
        elif saw_up and rp_now == 0x0000:
            saw_down_zero = True
            break
    if not saw_up or not saw_down_zero:
        raise ValueError("Staging-Selbsttest: Reset oder sauberer 0x0000-Ruecklauf bei laufendem Motor fehlgeschlagen")

    return {
        "ok": True,
        "hat_werkspatch_1": parsed["block1"]["status"] == "ok",
        "hat_werkspatch_2": has_fp2,
        "block2_b0": r2["b0"],
        "block2_slots": len(r2["patches"]),
        "peak_rpm": peak_rpm,
        "peak_temp": peak_temp,
        "peak_fuel": peak_fuel,
        "peak_speed": peak_speed,
    }


def build_staging_slot(existing_slot: bytes, mode: str = "kompakt", up_ticks: int = 0x28,
                       max_hi: int = None, overwrite_factory: bool = False,
                       targets: tuple = None, target: int = None) -> tuple:
    """Generiert ein 100-Byte-Patch-Fenster (0x32A-0x38D) inkl. 65C02-Selbsttest.

    mode:
      - 'kompakt' : Drehzahl + Tacho mit frei waehlbarem 16-Bit-Endpunkt `target` (Standard: 3988);
                    behaelt auf A2 D04/D06 BEIDE originalen Werks-Patches (Block 1 + Block 2) in 100/100 B!
      - 'alle4'   : SW7300-Patch fuer alle 4 Zeiger mit frei waehlbaren 16-Bit-Zielschritten targets=(rpm,tank,temp,tacho).
    Gibt (slot_100b, selfcheck_info) zurueck.
    """
    if len(existing_slot) != PATCH_SLOT_LEN:
        raise ValueError(f"Patch-Slot muss {PATCH_SLOT_LEN} Bytes lang sein")
    if mode not in ("kompakt", "alle4"):
        raise ValueError(f"Unbekannter Staging-Modus '{mode}' (erlaubt: kompakt, alle4)")

    parsed = parse_sw7300_slot(existing_slot)
    has_fp1 = parsed["ok"] and parsed["block1"]["status"] == "ok"
    has_fp2 = (parsed["ok"] and parsed["block2"]["status"] == "ok"
               and any(addr == FACTORY_PATCH_2_HOOK for _, addr, _ in parsed["block2"]["patches"]))

    if mode == "kompakt":
        if target is None:
            if max_hi is None or max_hi == STAGING_MAX_SPLIT:
                target = STAGING_A2_TARGET_BIG
            else:
                target = int(max_hi) << 8
        stag_code = _build_compact_staging_code(up_ticks=up_ticks, target=target)
        if has_fp1 and has_fp2:
            b1_raw = parsed["block1"]["raw"]
            if len(b1_raw) != 26:
                raise ValueError(f"Unbekannter Block-1-Werkspatch ({len(b1_raw)} B) - nur 26-B-A2-Werkspatch kombinierbar")
            b2_ram_code = SW7300_RAM_BASE + len(b1_raw) + 4
            fp2_entry = b2_ram_code
            stag_entry = b2_ram_code + len(FACTORY_PATCH_2_CODE)
            code = FACTORY_PATCH_2_CODE + stag_code  # 9 + 35 = 44 Byte (gerade!) -> exakt 100 / 100 B (6 ROM-Slots)!
            patches = [
                (0x00, FACTORY_PATCH_2_HOOK, 0x4C),
                (0x00, FACTORY_PATCH_2_HOOK + 1, fp2_entry & 0xFF),
                (0x00, FACTORY_PATCH_2_HOOK + 2, (fp2_entry >> 8) & 0xFF),
                (0x00, SW7300_STEPPER_HOOK, 0x4C),
                (0x00, SW7300_STEPPER_HOOK + 1, stag_entry & 0xFF),
                (0x00, SW7300_STEPPER_HOOK + 2, (stag_entry >> 8) & 0xFF),
            ]
            b2_raw = build_sw7300_record(code, patches)
            combined = b1_raw + b2_raw
        else:
            b1_raw = b"\x00\x00\x00\x00"
            stag_entry = SW7300_RAM_BASE + 8
            patches = [
                (0x00, SW7300_STEPPER_HOOK, 0x4C),
                (0x00, SW7300_STEPPER_HOOK + 1, stag_entry & 0xFF),
                (0x00, SW7300_STEPPER_HOOK + 2, (stag_entry >> 8) & 0xFF),
            ]
            b2_raw = build_sw7300_record(stag_code, patches)
            combined = b1_raw + b2_raw
    else:
        if (has_fp1 or has_fp2) and not overwrite_factory:
            raise ValueError(
                "Patch-Slot 0x32A-0x38D enthaelt bereits A2-Werks-ROM-Patches (54 B). "
                "Fuer alle 4 Zeiger reicht der 100-B-Platz nicht gleichzeitig -> entweder Modus 'kompakt' "
                "(erhaelt BEIDE Werks-Patches!) oder overwrite_factory=True verwenden."
            )
        if not (0x10 <= up_ticks <= 0x60):
            raise ValueError("up_ticks muss zwischen 0x10 und 0x60 liegen")
        total_ticks = min(0xF0, up_ticks * 2 + 8)
        if up_ticks == 0x28 and targets is None:
            combined = STAGING_PATCH_SW7300
        else:
            b2_orig = bytearray(STAGING_PATCH_SW7300[4:84])
            assert b2_orig[17] == 0xC9 and b2_orig[27] == 0xC9
            b2_orig[18] = total_ticks   # Operand von CMP #total_ticks
            b2_orig[28] = up_ticks      # Operand von CMP #up_ticks
            if targets is not None:
                if len(targets) != 4:
                    raise ValueError("targets braucht exakt 4 Werte: (RPM, Temp, Tank, Tacho)")
                for v in targets:
                    if not (0 <= int(v) <= 0x1200):
                        raise ValueError(f"Ziel-Schrittwert {v} ausserhalb 0..4608")
                # $109D..$10A4 liegt bei Offset 0x38 im Block 2 (4 B Header + 52 B Code/Tag)
                struct.pack_into("<4H", b2_orig, 0x38, *(int(v) for v in targets))
            b2_orig[0] = sw7300_record_checksum(bytes(b2_orig[1:]))
            combined = b"\x00\x00\x00\x00" + bytes(b2_orig)

    if len(combined) > PATCH_SLOT_LEN:
        raise ValueError(f"Generierter Patch ({len(combined)} B) ueberschreitet 100-Byte-Fenster 0x32A-0x38D")
    slot = combined + bytes(PATCH_SLOT_LEN - len(combined))
    sc = verify_staging_65c02(slot)
    return slot, sc


# --------------------------------------------------------------------------- Analyse (nur lesend)

def _check_len(data: bytes):
    if len(data) != VDO_SIZE:
        raise ValueError(f"VDO-93C86-EEPROM muss exakt {VDO_SIZE} Byte gross sein (gefunden: {len(data)} Byte)")


def _detect_drehzahl(data: bytes) -> str:
    f108, f10c = data[0x108], data[0x10C]
    rpm = struct.unpack_from("<2H", data, 0x10E)
    for k, p in DREHZAHL_PRESETS.items():
        if f108 == p["flag_108"] and f10c == p["flag_10c"] and rpm == p["rpm_pts"]:
            return k
    return "custom"


def _detect_tank(data: bytes) -> str:
    inh = struct.unpack_from("<8H", data, 0x16E)
    anz = struct.unpack_from("<8H", data, 0x180)
    for k, p in TANK_PRESETS.items():
        if inh == p["inhalt_16e"] and anz == p["anzeige_180"]:
            return k
    return "custom"


def _detect_tacho(data: bytes) -> str:
    kmh = struct.unpack_from("<7H", data, 0x0C6)
    for k, p in TACHO_PRESETS.items():
        if kmh == p["kmh_x16"]:
            return k
    return "custom"


def _detect_patch_slot(data: bytes) -> dict:
    slot = data[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_SLOT_LEN]
    if all(b == 0 for b in slot):
        return {
            "status": "leer",
            "text": "Patch-Slot 0x32A-0x38D komplett leer (100 Byte frei, z.B. D05 ohne FIS)",
            "frei_bytes": PATCH_SLOT_LEN,
            "hat_werks_patch": False,
        }
    if slot == STAGING_PATCH_SW7300:
        return {
            "status": "staging_sw7300",
            "text": "SW7300 Staging-Patch (alle 4 Zeiger, klassisch) aktiv bei 0x32A",
            "frei_bytes": 0,
            "hat_werks_patch": False,
        }
    if slot.startswith(FACTORY_PATCH_A2) and all(b == 0 for b in slot[len(FACTORY_PATCH_A2):]):
        rest_frei = PATCH_SLOT_LEN - len(FACTORY_PATCH_A2)
        return {
            "status": "werks_patches",
            "text": f"2 originale A2-Werks-ROM-Patches aktiv (0x32A-0x35F, {len(FACTORY_PATCH_A2)} B; "
                    f"mit Kompakt-Generator bleiben BEIDE erhalten!)",
            "frei_bytes": rest_frei,
            "hat_werks_patch": True,
        }
    parsed = parse_sw7300_slot(slot)
    if parsed["ok"] and parsed["block2"]["status"] == "ok":
        addrs = {addr for bank, addr, _ in parsed["block2"]["patches"] if bank == 0}
        has_stag = (SW7300_STEPPER_HOOK in addrs) or (SW7300_JT_RUN_HOOK in addrs)
        has_fp1 = parsed["block1"]["status"] == "ok"
        has_fp2 = FACTORY_PATCH_2_HOOK in addrs
        if has_stag and has_fp1 and has_fp2:
            return {
                "status": "staging_mit_werkspatch",
                "text": f"SW7300 Staging (Tacho+Drehzahl) + BEIDE originale A2-Werks-Patches aktiv "
                        f"(B0=0x{parsed['block2']['b0']:02X}, {len(parsed['block2']['patches'])} ROM-Slots, 100/100 B)",
                "frei_bytes": 0,
                "hat_werks_patch": True,
            }
        if has_stag:
            return {
                "status": "staging_sw7300",
                "text": f"SW7300 Staging-Patch aktiv bei 0x32A (B0=0x{parsed['block2']['b0']:02X}, "
                        f"{len(parsed['block2']['patches'])} ROM-Slots)",
                "frei_bytes": max(0, PATCH_SLOT_LEN - (parsed["block2"]["pos"] + parsed["block2"]["size"])),
                "hat_werks_patch": has_fp1 or has_fp2,
            }
    nz = sum(1 for b in slot if b != 0)
    return {
        "status": "belegt",
        "text": f"Patch-Slot 0x32A-0x38D enthaelt unbekannte Daten ({nz} Bytes != 0x00)",
        "frei_bytes": 0,
        "hat_werks_patch": True,
    }


def _detect_temp(data: bytes) -> str:
    deg = struct.unpack_from("<6H", data, 0x13F)
    stp = struct.unpack_from("<6H", data, 0x14B)
    if deg == (240, 480, 640, 800, 976, 1040) and stp[2] == stp[3]:
        return "plateau_100"
    if deg == (240, 480, 640, 920, 976, 1040) and stp[2] == stp[3]:
        return "plateau_115"
    if stp[2] < stp[3] < stp[4] < stp[5]:
        return "linear_echt"
    return "custom"


def eval_piecewise(xs, ys, x: float) -> float:
    """Stueckweise lineare Interpolation wie im VDO-Tacho (fuer steigende oder fallende X-Achse)."""
    if not xs or len(xs) != len(ys):
        return 0.0
    if xs[0] <= xs[-1]:
        if x <= xs[0]:
            return float(ys[0])
        if x >= xs[-1]:
            return float(ys[-1])
        for i in range(len(xs) - 1):
            x0, x1 = float(xs[i]), float(xs[i + 1])
            if x0 <= x <= x1:
                if x1 == x0:
                    return float(ys[i + 1])
                return float(ys[i]) + (x - x0) * (float(ys[i + 1]) - float(ys[i])) / (x1 - x0)
        return float(ys[-1])
    # fallende X-Achse (z.B. 0x132 NTC 130->30 degC oder invertierter Tankgeber)
    return eval_piecewise(list(reversed(xs)), list(reversed(ys)), x)


def gauge_steps_for_values(data: bytes, rpm: float = 0.0, temp_c: float = 60.0,
                           fuel_l: float = 0.0, kmh: float = 0.0) -> dict:
    """Berechnet die realen Zeiger-Schritte fuer alle 4 Instrumente direkt aus den EEPROM-Kennlinien."""
    _check_len(data)
    info = analyze(data)
    # 1. Tacho (8-Punkt-Kurve 0x0C4 km/h*16 -> 0x0D4 Schritte)
    sp_xs = [v / 16.0 for v in info["tacho"]["kmh_x16_8"]]
    sp_ys = list(info["tacho"]["steps_8"])
    tacho_st = eval_piecewise(sp_xs, sp_ys, kmh)

    # 2. Drehzahlmesser (0x10E: [mid_rpm, max_rpm], 0x112: [zero, idle, mid_st, max_st])
    mid_rpm, max_rpm = info["drehzahl"]["rpm_pts"]
    z_st, i_st, m_st, e_st = info["drehzahl"]["needle_pts_4"]
    idle_rpm = max(500.0, mid_rpm * 0.20)
    rpm_st = eval_piecewise([0.0, idle_rpm, float(mid_rpm), float(max_rpm)],
                            [float(z_st), float(i_st), float(m_st), float(e_st)], rpm)

    # 3. Kuehlmitteltemperatur (6-Punkt-Plateau 0x13F degC*8 -> 0x14B Schritte)
    t_xs = [v / 8.0 for v in info["temp"]["disp_degc_x8"]]
    t_ys = list(info["temp"]["disp_steps"])
    temp_st = eval_piecewise(t_xs, t_ys, temp_c)

    # 4. Tank (Liter -> 1/8 L -> Schritte 0x180 -> 0x190)
    f_xs = [v / 8.0 for v in info["tank"]["anzeige_180"]]
    f_ys = list(info["tank"]["steps_190"])
    tank_st = eval_piecewise(f_xs, f_ys, fuel_l)

    return {
        "rpm": rpm_st, "rpm_max": float(e_st or 4000),
        "temp": temp_st, "temp_min": float(t_ys[0]), "temp_max": float(t_ys[-1] or 1460),
        "tank": tank_st, "tank_min": float(f_ys[0]), "tank_max": float(f_ys[-1] or 1479),
        "tacho": tacho_st, "tacho_max": float(sp_ys[-1] or 4130),
    }


def simulate_staging_frames(data: bytes, ticks: int = 260) -> list:
    """Simuliert den realen 65C02-Staging-Code im Patch-Slot 0x32A-0x38D Tick fuer Tick.

    Gibt eine Liste von (rpm, tank, temp, tacho)-Tupeln in der echten VDO-RAM-Reihenfolge ($12D6..$12DD) zurueck.
    """
    _check_len(data)
    slot = data[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_SLOT_LEN]
    parsed = parse_sw7300_slot(slot)
    if not parsed["ok"] or not parsed["block2"] or parsed["block2"]["status"] != "ok":
        return []
    r2 = parsed["block2"]
    r2_addrs = {a for b, a, _ in r2["patches"] if b == 0}
    if SW7300_STEPPER_HOOK not in r2_addrs and SW7300_JT_RUN_HOOK not in r2_addrs:
        return []

    mem = bytearray(0x10000)
    mem[SW7300_STEPPER_HOOK:SW7300_STEPPER_HOOK + 3] = bytes([0x7C, 0xD8, 0x78])
    for x in range(0, 32, 2):
        struct.pack_into("<H", mem, 0x78D8 + x, 0x7099)
    struct.pack_into("<H", mem, SW7300_JT_RUN_HOOK, 0x7086)
    struct.pack_into("<H", mem, SW7300_JT_OFF_HOOK, 0x7184)
    mem[r2["ram"]:r2["ram"] + r2["size"]] = r2["raw"]
    for bank, addr, val in r2["patches"]:
        if bank == 0:
            mem[addr] = val

    def _step_tick():
        pc, a, x, y = SW7300_STEPPER_HOOK, 0, 8, 0
        fl = {"C": 0, "Z": 0, "V": 0, "N": 0}
        def _nz(v):
            v &= 0xFF; fl["Z"] = int(v == 0); fl["N"] = int((v & 0x80) != 0); return v
        def _rel(o):
            return o - 256 if o >= 128 else o
        for _ in range(200):
            if pc in (0x7099, 0x7086, 0x7184):
                return
            op = mem[pc]; pc = (pc + 1) & 0xFFFF
            if op == 0x4C: pc = mem[pc] | (mem[pc + 1] << 8)
            elif op == 0x7C:
                ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF
                pc = mem[ea] | (mem[ea + 1] << 8)
            elif op == 0x24:
                v = mem[mem[pc]]; pc += 1
                fl["Z"] = int((a & v) == 0); fl["V"] = int((v & 0x40) != 0); fl["N"] = int((v & 0x80) != 0)
            elif op == 0xA5: a = _nz(mem[mem[pc]]); pc += 1
            elif op == 0xAD: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; a = _nz(mem[ea])
            elif op == 0xA9: a = _nz(mem[pc]); pc += 1
            elif op == 0xA2: x = _nz(mem[pc]); pc += 1
            elif op == 0xAA: x = _nz(a)
            elif op == 0xA8: y = _nz(a)
            elif op == 0xB9: ea = ((mem[pc] | (mem[pc + 1] << 8)) + y) & 0xFFFF; pc += 2; a = _nz(mem[ea])
            elif op == 0xA0: y = _nz(mem[pc]); pc += 1
            elif op == 0x29: a = _nz(a & mem[pc]); pc += 1
            elif op == 0x38: fl["C"] = 1
            elif op == 0xE9:
                imm = mem[pc]; pc += 1; res = a - imm - (1 - fl["C"]); fl["C"] = int(res >= 0); a = _nz(res)
            elif op == 0xC9: imm = mem[pc]; pc += 1; fl["C"] = int(a >= imm); _nz(a - imm)
            elif op == 0xE0: imm = mem[pc]; pc += 1; fl["C"] = int(x >= imm); _nz(x - imm)
            elif op == 0x64: mem[mem[pc]] = 0; pc += 1
            elif op == 0x9C: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = 0
            elif op == 0x8D: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = a
            elif op == 0x8E: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = x
            elif op == 0x8C: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = y
            elif op == 0x99: ea = ((mem[pc] | (mem[pc + 1] << 8)) + y) & 0xFFFF; pc += 2; mem[ea] = a
            elif op == 0xE6: ea = mem[pc]; pc += 1; mem[ea] = _nz(mem[ea] + 1)
            elif op == 0xEE: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = _nz(mem[ea] + 1)
            elif op == 0x88: y = _nz(y - 1)
            elif op == 0x8A: a = _nz(x)
            elif op == 0x80: pc = (pc + 1 + _rel(mem[pc])) & 0xFFFF
            elif op == 0xF0: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if fl["Z"] else pc
            elif op == 0xD0: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if not fl["Z"] else pc
            elif op == 0xB0: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if fl["C"] else pc
            elif op == 0x90: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if not fl["C"] else pc
            elif op == 0x10: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if not fl["N"] else pc
            elif op == 0x30: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if fl["N"] else pc
            elif op == 0x70: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if fl["V"] else pc
            elif op == 0x50: o = _rel(mem[pc]); pc += 1; pc = (pc + o) & 0xFFFF if not fl["V"] else pc
            else:
                return

    # Kl.15 EIN -> ROM 0x7140/0x7180 setzen $12E1 = 0x1E (30) & $12DE = 3; 0x6F25-0x6F38 zaehlen alle 4 Ticks -1
    mem[0x63] = 0x40
    mem[0x12E1] = 0x1E
    mem[0x12DE] = 0x03
    cur = [0.0, 0.0, 0.0, 0.0]
    vel_max = (145.0, 62.0, 62.0, 145.0)  # typische VDO-Schrittmotor-Rampengeschwindigkeit je Tick
    frames = []
    has_moved = False
    settle = 0
    for _ in range(ticks):
        if mem[0x12DE] == 0:
            mem[0x12DE] = 3
            if mem[0x12E1] > 0:
                mem[0x12E1] -= 1
        else:
            mem[0x12DE] -= 1
        _step_tick()
        raw_t = struct.unpack_from("<4H", mem, 0x12D6)
        # $12D6..$12DD liegen 1:1 im Schritt-Koordinatensystem der EEPROM-Tabellen (0x7743 addiert +21 fuer alle gleich)
        eff_t = [float(v) for v in raw_t]
        for idx in range(4):
            diff = eff_t[idx] - cur[idx]
            step = max(-vel_max[idx], min(vel_max[idx], diff))
            cur[idx] += step
        if any(c > 100.0 for c in cur):
            has_moved = True
        frames.append(tuple(cur))
        if has_moved and all(c <= 0.5 for c in cur) and all(v == 0 for v in raw_t):
            settle += 1
            if settle >= 5:
                break
    # Auslauf auf 0 sicherstellen
    for _ in range(35):
        if all(c <= 0.5 for c in cur):
            break
        for idx in range(4):
            cur[idx] = max(0.0, cur[idx] - vel_max[idx])
        frames.append(tuple(cur))
    return frames


def analyze(data: bytes) -> dict:
    """Wertet ein 2048-Byte-VDO-Tacho-EEPROM (Audi A2 8Z0 920 D04-D06) vollstaendig aus."""
    _check_len(data)
    m_a2 = _RE_A2_TN.search(data[0x710:0x730])
    ist_a2 = bool(m_a2)
    if ist_a2:
        tn_raw = data[0x718:0x725].decode("ascii", "replace").strip()
        tn = f"{tn_raw[:3]} 920 {tn_raw[3:6]} {tn_raw[6:7]} ({tn_raw[7:].strip()})".strip()
        sw = tn_raw[7:].strip()
    else:
        m_tn = _RE_VDO_TN.search(data)
        tn = m_tn.group(0).decode("ascii", "replace").strip() if m_tn else ""
        sw = ""

    m_vin = _RE_VIN.search(data)
    m_immo = _RE_IMMO.search(data)
    fgn = m_vin.group(0).decode("ascii", "replace") if m_vin else ""
    immo_id = m_immo.group(0).decode("ascii", "replace") if m_immo else ""
    immo_kopien_ok = False
    if ist_a2 and immo_id:
        c1, c2, c3 = data[0x726:0x734], data[0x734:0x742], data[0x742:0x750]
        immo_kopien_ok = (c1 == c2 == c3)

    klartext = bool(fgn or immo_id)
    pin = None
    pin_quelle = ""
    if klartext:
        for off in _PIN_OFFSETS:
            for endian, tag in (("<", "LE"), (">", "BE")):
                c1, c2, c3 = struct.unpack_from(f"{endian}HHH", data, off)
                if c1 == c2 == c3 and 1 <= c1 <= 9999:
                    pin = c1
                    pin_quelle = f"0x{off:03X} (3x {tag})"
                    break
            if pin is not None:
                break

    # Immo-Status NUR LESEND (3x wiederholtes Byte 11 Bytes vor der FIN bzw. bei 0x7AB-0x7AD: 0x04=Neu, 0x06=Angelernt)
    immo_modus = None
    immo_modus_text = ""
    m_off = (m_vin.start() - 11) if (m_vin and m_vin.start() >= 11) else (0x7AB if ist_a2 else None)
    if m_off is not None:
        m1, m2, m3 = data[m_off:m_off + 3]
        if m1 == m2 == m3 and m1 in (4, 6):
            immo_modus = m1
            immo_modus_text = {4: "Mode 4 (Neuzustand)", 6: "Mode 6 (Angelernt)"}.get(m1, f"Mode {m1}")

    # km-Stand NUR LESEND anzeigen (VDO 93C86: 8x invertiertes 16-Bit LE @ 0x042-0x051, 2-km-Aufloesung)
    km_stand = None
    if ist_a2:
        odo_words = struct.unpack_from("<8H", data, 0x042)
        vals = [(~w) & 0xFFFF for w in odo_words]
        if max(vals) - min(vals) <= 1 and max(vals) * 16 < 999999:
            km_stand = min(vals) * 16 + vals.count(max(vals)) * 2
        else:
            km_stand = vals[0] * 16

    return {
        "ist_a2": ist_a2,
        "klartext": klartext,
        "teilenummer": tn,
        "sw": sw,
        "fgn": fgn,
        "immo_id": immo_id,
        "immo_kopien_ok": immo_kopien_ok,
        "immo_modus": immo_modus,
        "immo_modus_text": immo_modus_text,
        "pin": pin,
        "pin_text": f"{pin:05d}" if pin is not None else "",
        "pin_quelle": pin_quelle,
        "km_stand": km_stand,
        "drehzahl_preset": _detect_drehzahl(data),
        "drehzahl": {
            "flag_108": data[0x108],
            "flag_10c": data[0x10C],
            "rpm_pts": struct.unpack_from("<2H", data, 0x10E),
            "needle_pts": struct.unpack_from("<3H", data, 0x112),
            "needle_pts_4": struct.unpack_from("<4H", data, 0x112),
            "extra_12a": data[0x12A:0x12C].hex(" ").upper(),
            "extra_136": data[0x136],
            "extra_145": data[0x145],
        },
        "tacho_preset": _detect_tacho(data),
        "tacho": {
            "kmh_x16": struct.unpack_from("<7H", data, 0x0C6),
            "steps": struct.unpack_from("<7H", data, 0x0D6),
            "kmh_x16_8": struct.unpack_from("<8H", data, 0x0C4),
            "steps_8": struct.unpack_from("<8H", data, 0x0D4),
        },
        "temp_preset": _detect_temp(data),
        "temp": {
            "adc_126": struct.unpack_from("<6H", data, 0x126),
            "sensor_degc_x8": struct.unpack_from("<6H", data, 0x132),
            "disp_degc_x8": struct.unpack_from("<6H", data, 0x13F),
            "disp_steps": struct.unpack_from("<6H", data, 0x14B),
        },
        "tank_preset": _detect_tank(data),
        "tank": {
            "reserve_158": data[0x158:0x15C],
            "adc_15e": struct.unpack_from("<8H", data, 0x15E),
            "inhalt_16e": struct.unpack_from("<8H", data, 0x16E),
            "anzeige_180": struct.unpack_from("<8H", data, 0x180),
            "steps_190": struct.unpack_from("<8H", data, 0x190),
        },
        "patch_slot": _detect_patch_slot(data),
    }


def report_lines(data: bytes) -> list:
    """Gibt einen kompakten, menschenlesbaren Zustandsbericht fuer CLI/GUI zurueck."""
    i = analyze(data)
    out = [
        f"  Teilenummer:     {i['teilenummer'] or 'unbekannt'}",
        f"  FIN:             {i['fgn'] or '-'}",
        f"  WFS3-Kennung:    {i['immo_id'] or '-'}"
        + ("  (3x identisch)" if i["immo_kopien_ok"] else ""),
        f"  WFS3-PIN / SKC:  {i['pin_text'] or 'nicht erkannt'}"
        + (f"  (@ {i['pin_quelle']})" if i["pin_quelle"] else ""),
    ]
    if i.get("immo_modus_text"):
        out.append(f"  WFS3-Status:     {i['immo_modus_text']}  (nur lesend)")
    if i["km_stand"] is not None:
        out.append(f"  km-Stand (Info): ~{i['km_stand']:,d} km (nur lesend)".replace(",", "."))
    dp = DREHZAHL_PRESETS.get(i["drehzahl_preset"], {}).get("titel", "benutzerdefiniert")
    tp = TANK_PRESETS.get(i["tank_preset"], {}).get("titel", "benutzerdefiniert")
    sp = TACHO_PRESETS.get(i["tacho_preset"], {}).get("titel", "benutzerdefiniert")
    out += [
        f"  Drehzahlmesser:  {dp}  (RPM {i['drehzahl']['rpm_pts']}, Zeiger {i['drehzahl']['needle_pts']})",
        f"  Tankkennlinie:   {tp}  (Inhalt 1/8 L: {i['tank']['inhalt_16e'][0]}..{i['tank']['inhalt_16e'][-1]})",
        f"  Tachoskala:      {sp}  (Endwert {i['tacho']['kmh_x16'][-1] / 16:.1f} km/h)",
        f"  Patch-Slot 32A:  {i['patch_slot']['text']}",
    ]
    return out


# --------------------------------------------------------------------------- Bearbeitungs-Funktionen (geben neue bytes zurueck)

def apply_drehzahl_preset(data: bytes, preset_key: str, apply_fsi_extras: bool = True) -> bytes:
    """Stellt Drehzahlmesser-Skala & Motor-Typ-Bytes (TDI / 1.4 Benzin / 1.6 FSI) um."""
    _check_len(data)
    if preset_key not in DREHZAHL_PRESETS:
        raise ValueError(f"Unbekanntes Drehzahl-Preset '{preset_key}'")
    p = DREHZAHL_PRESETS[preset_key]
    out = bytearray(data)
    out[0x108] = p["flag_108"]
    out[0x10C] = p["flag_10c"]
    struct.pack_into("<2H", out, 0x10E, *p["rpm_pts"])
    struct.pack_into("<3H", out, 0x112, *p["needle_pts"])
    if apply_fsi_extras:
        if p["extra_092"] is not None:
            out[0x092:0x094] = p["extra_092"]
        out[0x12A:0x12C] = p["extra_12a"]
        out[0x136] = p["extra_136"]
        out[0x145] = p["extra_145"]
    return bytes(out)


def apply_tank_preset(data: bytes, preset_key: str) -> bytes:
    """Stellt die komplette Tankkennlinie (34 L alt / 34 L 1.2 TDI inv. / 42 L neu inv.) um."""
    _check_len(data)
    if preset_key not in TANK_PRESETS:
        raise ValueError(f"Unbekanntes Tank-Preset '{preset_key}'")
    p = TANK_PRESETS[preset_key]
    out = bytearray(data)
    out[0x158:0x15C] = p["reserve_158"]
    struct.pack_into("<8H", out, 0x15E, *p["adc_15e"])
    struct.pack_into("<8H", out, 0x16E, *p["inhalt_16e"])
    struct.pack_into("<8H", out, 0x180, *p["anzeige_180"])
    return bytes(out)


def apply_temp_preset(data: bytes, preset_key: str) -> bytes:
    """Stellt die Kuehlmitteltemperatur-Anzeigekurve (0x13F degC*8 -> 0x14B Schritte) um (Plateau vs. echt linear)."""
    _check_len(data)
    if preset_key not in TEMP_PRESETS:
        raise ValueError(f"Unbekanntes Temperatur-Preset '{preset_key}'")
    p = TEMP_PRESETS[preset_key]
    cur_steps = struct.unpack_from("<6H", data, 0x14B)
    lo = cur_steps[0] if 0 <= cur_steps[0] <= 200 else 83
    hi = cur_steps[-1] if 1000 <= cur_steps[-1] <= 1700 else 1460
    new_steps = tuple(int(round(lo + r * (hi - lo))) for r in p["steps_rel"])
    out = bytearray(data)
    out[0x13E] = 0x06
    struct.pack_into("<6H", out, 0x13F, *p["degc_x8"])
    struct.pack_into("<6H", out, 0x14B, *new_steps)
    return bytes(out)


def set_temp_curve(data: bytes, degc_x8: tuple, steps: tuple) -> bytes:
    """Schreibt manuelle 6-Punkt-Kuehlmitteltemperaturkurve (0x13F degC*8, 0x14B Schritte)."""
    _check_len(data)
    if len(degc_x8) != 6 or len(steps) != 6:
        raise ValueError("Kuehlmitteltemp-Kurve benoetigt exakt 6 Temperatur- (1/8 degC) und 6 Schrittwerte")
    for v in (*degc_x8, *steps):
        if not (0 <= int(v) <= 0xFFFF):
            raise ValueError(f"Wert {v} ausserhalb 0..65535")
    out = bytearray(data)
    out[0x13E] = 0x06
    struct.pack_into("<6H", out, 0x13F, *(int(v) for v in degc_x8))
    struct.pack_into("<6H", out, 0x14B, *(int(v) for v in steps))
    return bytes(out)


def apply_tacho_preset(data: bytes, preset_key: str) -> bytes:
    """Stellt die Tachoskala (240 km/h EU / 200 km/h 1.2 TDI / 150 mph UK) um."""
    _check_len(data)
    if preset_key not in TACHO_PRESETS:
        raise ValueError(f"Unbekanntes Tacho-Preset '{preset_key}'")
    p = TACHO_PRESETS[preset_key]
    out = bytearray(data)
    struct.pack_into("<7H", out, 0x0C6, *p["kmh_x16"])
    struct.pack_into("<7H", out, 0x0D6, *p["steps"])
    return bytes(out)


def set_tacho_scale(data: bytes, kmh_x16: tuple, steps: tuple) -> bytes:
    """Schreibt manuelle 7-Punkt-Tachoskala (0x0C6..0x0D3 Geschwindigkeit 1/16 km/h, 0x0D6..0x0E3 Schritte)."""
    _check_len(data)
    if len(kmh_x16) != 7 or len(steps) != 7:
        raise ValueError("Tachoskala benoetigt exakt 7 Werte fuer Geschwindigkeit und 7 Werte fuer Schritte")
    for v in (*kmh_x16, *steps):
        if not (0 <= int(v) <= 0xFFFF):
            raise ValueError(f"Wert {v} ausserhalb 0..65535")
    out = bytearray(data)
    struct.pack_into("<7H", out, 0x0C6, *(int(v) for v in kmh_x16))
    struct.pack_into("<7H", out, 0x0D6, *(int(v) for v in steps))
    return bytes(out)


def set_drehzahl_scale(data: bytes, flag_108: int, flag_10c: int, rpm_pts: tuple, needle_pts: tuple) -> bytes:
    """Schreibt manuelle Drehzahlmesser-Parameter (0x108, 0x10C, 2x RPM @ 0x10E, 3x Zeiger @ 0x112)."""
    _check_len(data)
    if len(rpm_pts) != 2 or len(needle_pts) != 3:
        raise ValueError("Drehzahlskala benoetigt 2 RPM-Stuetzstellen und 3 Zeigerpunkte")
    if not (0 <= int(flag_108) <= 0xFF and 0 <= int(flag_10c) <= 0xFF):
        raise ValueError("Flags 0x108 / 0x10C muessen 0..255 sein")
    for v in (*rpm_pts, *needle_pts):
        if not (0 <= int(v) <= 0xFFFF):
            raise ValueError(f"Wert {v} ausserhalb 0..65535")
    out = bytearray(data)
    out[0x108] = int(flag_108)
    out[0x10C] = int(flag_10c)
    struct.pack_into("<2H", out, 0x10E, *(int(v) for v in rpm_pts))
    struct.pack_into("<3H", out, 0x112, *(int(v) for v in needle_pts))
    return bytes(out)


def set_tank_scale(data: bytes, adc_pts: tuple, inhalt_pts: tuple, anzeige_pts: tuple,
                   reserve_158: bytes = None) -> bytes:
    """Schreibt manuelle 8-Punkt-Tankkennlinie (ADC 0x15E, Inhalt 1/8 L 0x16E, Anzeige 1/8 L 0x180)."""
    _check_len(data)
    if len(adc_pts) != 8 or len(inhalt_pts) != 8 or len(anzeige_pts) != 8:
        raise ValueError("Tankkennlinie benoetigt jeweils exakt 8 Werte (ADC, Inhalt, Anzeige)")
    for v in (*adc_pts, *inhalt_pts, *anzeige_pts):
        if not (0 <= int(v) <= 0xFFFF):
            raise ValueError(f"Wert {v} ausserhalb 0..65535")
    out = bytearray(data)
    if reserve_158 is not None:
        if len(reserve_158) != 4:
            raise ValueError("reserve_158 muss exakt 4 Byte lang sein")
        out[0x158:0x15C] = reserve_158
    struct.pack_into("<8H", out, 0x15E, *(int(v) for v in adc_pts))
    struct.pack_into("<8H", out, 0x16E, *(int(v) for v in inhalt_pts))
    struct.pack_into("<8H", out, 0x180, *(int(v) for v in anzeige_pts))
    return bytes(out)


def apply_staging_patch(data: bytes, overwrite_factory: bool = False, mode: str = "alle4",
                        up_ticks: int = 0x28, max_hi: int = None, targets: tuple = None,
                        target: int = None) -> bytes:
    """Baut einen 65C02-selbstgeprueften SW7300-Zeigerwischen-Patch (Staging) in 0x32A-0x38D ein.

    mode='kompakt': Drehzahl + Tacho mit frei waehlbarem 16-Bit-Endpunkt `target` (Standard: 3988);
                    behaelt auf A2 D04/D06 BEIDE originalen Werks-Patches (Block 1 + Block 2)!
    mode='alle4'  : SW7300-Patch fuer alle 4 Zeiger mit targets=(rpm,tank,temp,tacho).
    """
    _check_len(data)
    cur_slot = data[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_SLOT_LEN]
    new_slot, _ = build_staging_slot(
        cur_slot, mode=mode, up_ticks=up_ticks, max_hi=max_hi,
        overwrite_factory=overwrite_factory, targets=targets, target=target,
    )
    out = bytearray(data)
    out[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_SLOT_LEN] = new_slot
    return bytes(out)


def restore_factory_patches(data: bytes) -> bytes:
    """Stellt die originalen Audi-A2-D04/D06-Werks-Patches in 0x32A-0x35F wieder her."""
    _check_len(data)
    out = bytearray(data)
    out[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_SLOT_LEN] = (
        FACTORY_PATCH_A2 + bytes(PATCH_SLOT_LEN - len(FACTORY_PATCH_A2))
    )
    return bytes(out)


def remove_staging_patch(data: bytes) -> bytes:
    """Entfernt den SW7300-Staging-Patch aus 0x32A-0x38D (setzt das Fenster wieder auf 0x00)."""
    _check_len(data)
    out = bytearray(data)
    out[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_SLOT_LEN] = bytes(PATCH_SLOT_LEN)
    return bytes(out)


def diff_summary(orig: bytes, mod: bytes) -> list:
    """Gibt eine kompakte Liste aller geaenderten Byte-Bereiche zwischen Original und Bearbeitung zurueck."""
    _check_len(orig)
    _check_len(mod)
    diffs = [i for i in range(VDO_SIZE) if orig[i] != mod[i]]
    if not diffs:
        return []
    ranges = []
    for d in diffs:
        if not ranges or d - ranges[-1][1] > 4:
            ranges.append([d, d])
        else:
            ranges[-1][1] = d
    lines = [f"Geaenderte Bytes gesamt: {len(diffs)}"]
    for lo, hi in ranges:
        lines.append(f"  0x{lo:03X}-0x{hi:03X}: {orig[lo:hi + 1].hex(' ')}  ->  {mod[lo:hi + 1].hex(' ')}")
    return lines
