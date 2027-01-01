"""Audi A2 VDO Kombiinstrument (8Z0 920 xxx, D04-D06, EEPROM 93C86 = 2048 Byte).

Alle Offsets und Presets sind direkt gegen 7 echte Audi-A2-VDO-Dumps sowie das 192-KB-ROM (8Z0 920 931 G SW 73.00) verifiziert:
  - 8Z0 920 900 N (W1D05, 1.4 Benzin, ohne FIS, 34 L alt)
  - 8Z0 920 900 T (W1D04, 1.4 TDI 90 PS, ohne FIS, 42 L neu inv.)
  - 8Z0 920 930 P (W1D06, 1.4 AUA, FIS, 34 L alt)
  - 8Z0 920 931 B (W1D04, 1.4 TDI, FIS, 42 L neu inv.)
  - 8Z0 920 931 D (W1D04, 1.2 TDI, FIS, 200 km/h, 34 L inv.)
  - 8Z0 920 931 G (W1D04, 1.6 FSI BAD, FIS, 42 L neu inv.)
  - 8Z0 920 950 J (W1D05, 1.4 AUA UK mph, ohne FIS, 34 L alt)

Vollstaendige Speicher-Map (A2 VDO 93C86, 2048 Byte, 16-Bit Little-Endian):
  0x042-0x051 : km-Stand (8x invertiertes U16 LE, 2-km-Aufloesung - NUR LESEND!)
  0x092-0x093 : Motor-Zusatzwort (TDI 931 B: 00 00)
  0x0C4-0x0D3 : Tachoskala X (8x U16 LE in 1/16 km/h; Punkte 1-7 ab 0x0C6)
  0x0D4-0x0E3 : Tachoskala Y (8x U16 LE Schritte; 0x0E0 = gedrucktes Skalenende, 0x0E2 = EU-Voreilung ~4130)
  0x108       : Motor-Typ-Flag (0x01 = Benzin, 0x03 = Diesel)
  0x10C       : Drehzahl-Kennung (0x20 = Benzin, 0x1E = Diesel)
  0x10E-0x111 : Drehzahlmesser X (2x U16 LE Stuetzstellen: TDI 2975/4955, 1.4 3966/6935, FSI 3966/7925)
  0x112-0x119 : Drehzahlmesser Y (4x U16 LE Schritte; 0x118 = individuelles Werkskalibrier-Ende ~3988-4012)
  0x126-0x13D : Kuehlmittel-Geberkurve (6x ADC -> 6x degC*8) + FSI-Bytes 0x12A-0x12B/0x136/0x145
  0x13F-0x14A : Kuehlmittel-Anzeige X (6x U16 LE in degC*8: Plateau vs. echt linear 60-120 degC)
  0x14B-0x156 : Kuehlmittel-Anzeige Y (6x U16 LE Schritte; 0x155 = individuelles Werkskalibrier-Ende ~1447-1482)
  0x158-0x15B : Tank-Reserve-/Volumen-Konstanten (34 L: 20 14 00 1C; 42 L: 20 28 00 30)
  0x15E-0x16D : Tankgeber ADC-/Ohm-Stuetzstellen (8x U16 LE)
  0x16E-0x17D : Tankinhalt-Kennlinie Geber -> 1/8 Liter (8x U16 LE; alt steigend, neu/1.2TDI fallend)
  0x180-0x18F : Tankanzeige-Skala X 1/8 Liter (8x U16 LE; 34 L: 0..160, 42 L: 0..336)
  0x190-0x19F : Tankanzeige-Skala Y Schritte (8x U16 LE; 0x19C = individuelles Werkskalibrier-Ende ~1463-1501)
  0x1DE       : VCDS Anpassungskanal 19 (RAM $0862; Bit 6 [$40] & Bit 3 [$08] im A2-ROM frei -> 0/1/2/3xxxx)
  0x32A-0x585 : Dual-Block VDO SW7300 ROM-Patch-Fenster (604 B -> RAM $1061-$12BC, Limit 0x0254 @ B1:$B0EC):
                - Block 1 (ab 0x32A, 26 B auf D04/D06): FIS-Coprozessor-Patch (65C02, per UART0 obj 0x51-0x5B!)
                - Block 2 (ab 0x344 bzw. 0x32E, bis 578 B): Haupt-MCU-Patch (max. 6 Hardware-ROM-Patch-Zellen)
  0x586-0x70F : Feste VDO-Konstanten (0x586-0x681) + Service-/Laufzeitdaten (0x682-0x70F, unangetastet)
  0x718-0x724 : Teilenummer + SW-Stand (z.B. '8Z0931G W1D04', NUR LESEND)
  0x726-0x7AA : WFS3-Kennung (3x 14 B @ 0x726-0x74F) + Schluesseltabelle (NUR LESEND)
  0x7AB-0x7AD : WFS3-Status-Modus (3x identisch: 0x04 = Mode 4 Neu, 0x06 = Mode 6 Angelernt, NUR LESEND)
  0x7B6-0x7C6 : Fahrgestellnummer / FIN (17 Zeichen, NUR LESEND)
  0x7E2-0x7E7 : WFS3-PIN / Login (3x U16 LE identisch, NUR LESEND)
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

# 100-Byte VDO ROM-Patch-Fenster (0x32A..0x38D) & vollstaendiger ROM-Loader-Bereich (0x32A..0x585)
# ROM 0xB0EC begrenzt die Nutzlaenge ab 0x32A auf 0x0254 (596 B) -> Ende 0x585 (RAM 0x1061..0x12BC, direkt vor $12BD!).
PATCH_SLOT_START = 0x32A
PATCH_SLOT_LEN = 100
PATCH_AREA_LEN = 604              # 0x32A..0x585 (Block 1: 26 B @ 0x32A-0x343, Block 2: bis 578 B @ 0x344-0x585)
SW7300_MAX_PAYLOAD = 0x0254       # Exaktes ROM-Loader-Limit (0x0B0EC: CMP #$02 / CMP #$54)

# VCDS Anpassungskanal 19 (10.000er-Stelle ?xxxx -> EEPROM 0x01DE -> RAM $0862 Bit 6 [$40] & Bit 3 [$08]):
# Im gesamten 192-KB-A2-ROM (8Z0 920) sind Bit 6 & Bit 3 von $0862 unbenutzt (nur Lesen/Schreiben von Kanal 19)!
KANAL19_EEPROM_OFF = 0x01DE
KANAL19_RAM_ADDR = 0x0862
KANAL19_MODES = {
    0: "0xxxx - Staging AUS (Originalzustand)",
    1: "1xxxx - 2 Zeiger (Drehzahl + Tacho)",
    2: "2xxxx - 4 Zeiger (Drehzahl + Tank + Temp + Tacho)",
    3: "3xxxx - 4 Zeiger + Zeiger-/Skalenbeleuchtung bei Zuendung EIN",
}

# W-Wert & Zeiger-K-Wert (EEPROM 0x0B0 = Pruefsumme ~sum(0x0B1..0x104); 3 Audi-A2-Werkspaare @ 0x0B5..0x0C0)
CODING_EEPROM_OFF = 0x0020
CALIB_CS_OFF = 0x00B0
CALIB_CS_START = 0x00B1
CALIB_CS_LEN = 0x54               # 84 Byte: 0x0B1..0x104 (verifiziert auf 7/7 echten A2-Dumps!)
W_A2_FACTORY = ((3673, 3619), (3729, 3674), (3857, 3800))  # (0x0B5/B7, 0x0B9/BB, 0x0BD/BF)

# Funkuhr-Software-Freischaltung (EEPROM 0x01D4 Bit 5 = 0x20)
FUNKUHR_EEPROM_OFF = 0x01D4
FUNKUHR_BIT = 0x20
KLEINES_FIS_VERBRAUCH_OFF = 0x0027  # 0x34 = kl. FIS ohne Verbrauch, 0x35 = Bit 0 gesetzt -> L/100 km unter Temp (900 M D06) / Voll-FIS
KLEINES_FIS_VERBRAUCH_BIT = 0x01

# Verifizierte Audi A2 D04/D06 Werks-Patches in 0x32A-0x35F (54 Byte):
#   Block 1 (26 B, 0x32A-0x343): Sub-MCU-Patch (931 B/G/D/P: 0x00:85DA -> JMP $11DC; 930 N D06: 0x00:DAA8/D97E)
#   Block 2 (28 B, 0x344-0x35F): Haupt-MCU-Patch (0x00:8EC0 -> JMP $107F: STZ $0CA7; LDA #$03; TSB $0CA8; RTS, B0=0x0A)
FACTORY_PATCH_1_A2 = bytes.fromhex(
    "c90e0800adaa02291b4cdd850085da4c0085dbdc0085dc11000f"
)
FACTORY_PATCH_1_930N = bytes.fromhex(
    "4f0e08006b6d2f687e58336500daa8dc00daa91100d97e04000f"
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


def get_kanal19_mode(data: bytes) -> int:
    """Liest die 10.000er-Stelle (0..3) von VCDS-Anpassungskanal 19 aus EEPROM 0x01DE (RAM $0862 Bit 6 & Bit 3)."""
    _check_len(data)
    v = data[KANAL19_EEPROM_OFF]
    return (1 if (v & 0x40) else 0) + (2 if (v & 0x08) else 0)


def set_kanal19_mode(data: bytes, mode_digit: int) -> bytes:
    """Setzt die 10.000er-Stelle (0..3) von VCDS-Anpassungskanal 19 in EEPROM 0x01DE (laesst alle anderen Bits intakt)."""
    _check_len(data)
    d = int(mode_digit)
    if d not in (0, 1, 2, 3):
        raise ValueError(f"Kanal-19-Modus muss 0, 1, 2 oder 3 sein (erhalten: {mode_digit})")
    out = bytearray(data)
    v = out[KANAL19_EEPROM_OFF] & ~0x48
    if d & 1:
        v |= 0x40
    if d & 2:
        v |= 0x08
    out[KANAL19_EEPROM_OFF] = v
    return bytes(out)


def calc_calib_checksum_0b0(data: bytes) -> int:
    """Berechnet die verifizierte VDO-Kalibrier-Pruefsumme @ 0x0B0 = (~sum(0x0B1..0x104)) & 0xFF."""
    _check_len(data)
    return (~sum(data[CALIB_CS_START:CALIB_CS_START + CALIB_CS_LEN])) & 0xFF


def get_coding(data: bytes) -> int:
    """Liest die VCDS-Codierung (5-stellig dezimal, U16 LE @ 0x020)."""
    _check_len(data)
    return struct.unpack_from("<H", data, CODING_EEPROM_OFF)[0]


def _active_w_pair_index(coding: int) -> int:
    """Ordnet die VCDS-Codierung @ 0x020 dem aktiven Audi-A2-W-Wert-Paar (0..2 -> 0x0B5/B9/BD) zu."""
    t = int(coding) // 1000
    if t & 8:
        return 1  # 0x0B9 / 0x0BB (z.B. 08084 FSI, 10084 1.4)
    if t & 4:
        return 2  # 0x0BD / 0x0BF
    return 0      # 0x0B5 / 0x0B7 (z.B. 02070 1.2 TDI, 16060 1.4 TDI)


def get_w_wert(data: bytes) -> dict:
    """Liest aktiven W-Wert & Zeiger-K-Wert (Impulse/km) aus 0x0B5..0x0C0 inkl. Pruefsummenstatus 0x0B0."""
    _check_len(data)
    cod = get_coding(data)
    idx = _active_w_pair_index(cod)
    pairs = tuple(
        (struct.unpack_from("<H", data, 0x0B5 + i * 4)[0],
         struct.unpack_from("<H", data, 0x0B7 + i * 4)[0])
        for i in range(3)
    )
    w_val, z_val = pairs[idx]
    cs_ist = data[CALIB_CS_OFF]
    cs_soll = calc_calib_checksum_0b0(data)
    ist_werk = (pairs == W_A2_FACTORY)
    return {
        "coding": cod,
        "pair_index": idx,
        "w_off": 0x0B5 + idx * 4,
        "z_off": 0x0B7 + idx * 4,
        "w": w_val,
        "zeiger": z_val,
        "pairs": pairs,
        "ist_werk": ist_werk,
        "cs_0b0_ist": cs_ist,
        "cs_0b0_soll": cs_soll,
        "cs_0b0_ok": (cs_ist == cs_soll),
    }


def set_w_wert(data: bytes, w_wert: int = None, zeiger_wert: int = None) -> bytes:
    """Setzt W-Wert (2000..9999 Impulse/km) & optional eigenen Zeiger-K-Wert (+/- 5 %) inkl. 0x0B0-Pruefsumme.

    w_wert=None und zeiger_wert=None stellt die Audi-A2-Werkswerte (3673/3619, 3729/3674, 3857/3800) wieder her.
    """
    _check_len(data)
    out = bytearray(data)
    if w_wert is None and zeiger_wert is None:
        for i, (wf, zf) in enumerate(W_A2_FACTORY):
            struct.pack_into("<HH", out, 0x0B5 + i * 4, wf, zf)
    else:
        if w_wert is None:
            w_wert = get_w_wert(data)["w"]
        w_val = int(w_wert)
        if not (2000 <= w_val <= 9999):
            raise ValueError(f"W-Wert muss zwischen 2000 und 9999 Impulsen/km liegen (erhalten: {w_val})")
        idx = _active_w_pair_index(get_coding(data))
        w_ref, z_ref = W_A2_FACTORY[idx]
        if zeiger_wert is None:
            z_val = int(round(w_val * z_ref / w_ref))
        else:
            z_val = int(zeiger_wert)
            lo = int(round(w_val * 0.94))
            hi = int(round(w_val * 1.06))
            if not (lo <= z_val <= hi):
                raise ValueError(
                    f"Zeiger-Wert {z_val} weicht zu stark vom W-Wert {w_val} ab (erlaubt: {lo}..{hi}, ca. +/-5 %)"
                )
        for i, (wf, zf) in enumerate(W_A2_FACTORY):
            wi = int(round(w_val * wf / w_ref))
            zi = int(round(z_val * zf / z_ref)) if zeiger_wert is not None else int(round(wi * zf / wf))
            struct.pack_into("<HH", out, 0x0B5 + i * 4, max(1000, min(65000, wi)), max(1000, min(65000, zi)))
    out[CALIB_CS_OFF] = calc_calib_checksum_0b0(bytes(out))
    return bytes(out)


def get_funkuhr(data: bytes) -> bool:
    """Liest das Funkuhr-Freischaltbit (EEPROM 0x01D4 Bit 5 = 0x20)."""
    _check_len(data)
    return bool(data[FUNKUHR_EEPROM_OFF] & FUNKUHR_BIT)


def set_funkuhr(data: bytes, enabled: bool) -> bytes:
    """Aktiviert oder deaktiviert die Funkuhr-Software-Freischaltung (EEPROM 0x01D4 Bit 5 = 0x20)."""
    _check_len(data)
    out = bytearray(data)
    if enabled:
        out[FUNKUHR_EEPROM_OFF] |= FUNKUHR_BIT
    else:
        out[FUNKUHR_EEPROM_OFF] &= (~FUNKUHR_BIT) & 0xFF
    return bytes(out)


def get_kleines_fis_verbrauch(data: bytes) -> bool:
    """Liest das Bordcomputer-/L/100km-Flag im kleinen FIS (EEPROM 0x0027 Bit 0: 0x34=aus, 0x35=ein)."""
    _check_len(data)
    return bool(data[KLEINES_FIS_VERBRAUCH_OFF] & KLEINES_FIS_VERBRAUCH_BIT)


def set_kleines_fis_verbrauch(data: bytes, enabled: bool) -> bytes:
    """Schaltet L/100 km unter der Temperatur im kleinen FIS (8Z0 920 900 M D06) via EEPROM 0x0027 Bit 0."""
    _check_len(data)
    out = bytearray(data)
    if enabled:
        out[KLEINES_FIS_VERBRAUCH_OFF] |= KLEINES_FIS_VERBRAUCH_BIT
    else:
        out[KLEINES_FIS_VERBRAUCH_OFF] &= (~KLEINES_FIS_VERBRAUCH_BIT) & 0xFF
    return bytes(out)


def detect_fis_variant(data: bytes) -> str:
    """Erkennt die FIS-Coprozessor-Variante fuer Block-1-Patches: '931b_d04', '930n_d06', '900m_d06' oder 'd05_ohne'."""
    _check_len(data)
    hdr = data[0x710:0x730]
    area = data[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_AREA_LEN]
    parsed = parse_sw7300_slot(area)
    b1_patches = parsed["block1"]["patches"] if (parsed["ok"] and parsed["block1"]["status"] == "ok") else []
    if b"8Z0930N" in hdr or any(b == 0 and a == 0xDAA8 for b, a, _ in b1_patches):
        return "930n_d06"
    if b"8Z0900M" in hdr or any(b == 3 and a == 0x5BDE for b, a, _ in b1_patches):
        return "900m_d06"
    if b"8Z093" in hdr or any(b == 0 and a == 0x85DA for b, a, _ in b1_patches):
        return "931b_d04"
    return "d05_ohne"


def calc_w_wert_gps(w_alt: int, tacho_kmh: float, gps_kmh: float, z_alt: int = None) -> dict:
    """Berechnet aus Tacho-Tempo vs. GPS-Tempo den korrigierten W-Wert (Impulse/km) und optional 'Nur Zeiger' (+/-5 %)."""
    w0 = int(w_alt)
    if not (2000 <= w0 <= 9999):
        raise ValueError("Aktueller W-Wert muss zwischen 2000 und 9999 Impulsen/km liegen.")
    vt = float(tacho_kmh)
    vg = float(gps_kmh)
    if not (20.0 <= vt <= 250.0 and 20.0 <= vg <= 250.0):
        raise ValueError("Bitte beide Geschwindigkeiten zwischen 20 und 250 km/h angeben.")
    ratio = vt / vg
    if not (0.70 <= ratio <= 1.45):
        raise ValueError("Tacho- und GPS-Wert liegen zu weit auseinander (>30 % Abweichung).")
    w_neu = int(round(w0 * ratio))
    if not (2000 <= w_neu <= 9999):
        raise ValueError(f"Berechneter W-Wert {w_neu} liegt ausserhalb 2000..9999.")
    km_diff_pct = (w0 / float(w_neu) - 1.0) * 100.0
    z_ref = int(z_alt) if z_alt is not None else w0
    z_neu = int(round(z_ref * ratio))
    lo_z = int(round(w0 * 0.94))
    hi_z = int(round(w0 * 1.06))
    return {
        "w_alt": w0,
        "w_neu": w_neu,
        "km_diff_pct": km_diff_pct,
        "zeiger_nur_neu": z_neu,
        "nur_zeiger_moeglich": (lo_z <= z_neu <= hi_z),
        "lo_z": lo_z,
        "hi_z": hi_z,
    }


def parse_sw7300_slot(slot: bytes) -> dict:
    """Prueft und zerlegt das Patch-Fenster ab 0x32A (100 B oder 604 B) exakt wie ROM 0xAF60-0xB1BF."""
    if not (PATCH_SLOT_LEN <= len(slot) <= PATCH_AREA_LEN):
        raise ValueError(
            f"Patch-Slot muss zwischen {PATCH_SLOT_LEN} und {PATCH_AREA_LEN} Bytes lang sein (erhalten: {len(slot)})"
        )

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
            "payload_len": payload_len,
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
    tot_payload = r1.get("payload_len", 0) + r2.get("payload_len", 0)
    if tot_payload > SW7300_MAX_PAYLOAD:
        return {
            "ok": False, "block1": r1,
            "block2": {"status": "fehler", "grund": f"Nutzlaenge {tot_payload} > ROM-Limit {SW7300_MAX_PAYLOAD}"},
        }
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


def _asm_65c02(base_pc: int, ops: list) -> bytes:
    """Kleiner 2-Pass-65C02-Assembler fuer relokierbaren Staging-Code (automatische Sprung-Offsets)."""
    labels = {}
    for pass_no in (0, 1):
        pc = base_pc
        out = bytearray()
        for item in ops:
            if isinstance(item, str):
                labels[item] = pc
                continue
            kind = item[0]
            if kind == "raw":
                b = bytes(item[1])
                out.extend(b)
                pc += len(b)
            elif kind == "br":
                opc, lbl = item[1], item[2]
                if pass_no == 0:
                    out.extend((opc, 0))
                else:
                    rel = labels[lbl] - (pc + 2)
                    if not (-128 <= rel <= 127):
                        raise ValueError(f"65C02-Branch '{lbl}' ausserhalb Bereich ({rel})")
                    out.extend((opc, rel & 0xFF))
                pc += 2
            elif kind == "abs":
                opc, lbl, delta = item[1], item[2], (item[3] if len(item) > 3 else 0)
                addr = (labels[lbl] + delta) if pass_no == 1 else base_pc
                out.extend((opc, addr & 0xFF, (addr >> 8) & 0xFF))
                pc += 3
            else:
                raise ValueError(f"Unbekannter ASM-Eintrag: {item}")
    return bytes(out)


def _build_kanal19_staging_code(up_ticks: int = 0x28, targets: tuple = STAGING_A2_TARGETS,
                                code_ram: int = 0x1088) -> bytes:
    """Erzeugt 65C02-Staging-Code fuer Hook $6F51 (im 578-B-Fenster 0x344-0x585, BEIDE Werks-Patches bleiben!).

    Liest live VCDS-Anpassungskanal 19 aus RAM $0862 (EEPROM 0x01DE, Bit 6=$40 & Bit 3=$08, im A2-ROM unbenutzt):
      - 0xxxx ($00): Staging AUS (Originalzustand)
      - 1xxxx ($40): 2 Zeiger (Drehzahl + Tacho, mit individuellen 16-Bit-Endpunkten)
      - 2xxxx ($08): 4 Zeiger (Drehzahl + Tank + Temp + Tacho, alle 4 mit individuellen 16-Bit-Endpunkten)
      - 3xxxx ($48): 4 Zeiger + weiches Fade-In & Dauerlicht fuer Zeiger ($0CD4/$1F50) & Skalen ($1F51)
                     bei Zuendung EIN (nur wenn Kl.58d/Standlicht AUS: $0F83==0 bzw. $0CD6==0; bei Licht EIN
                     uebernimmt der Serien-Dimmer nahtlos; bei Zuendung AUS oder Moduswechsel sauber aus!)
    """
    if not (0x10 <= up_ticks <= 0x60):
        raise ValueError("up_ticks muss zwischen 0x10 und 0x60 liegen")
    if len(targets) != 4:
        raise ValueError("targets braucht exakt 4 Werte: (RPM, Tank, Temp, Tacho)")
    t_vals = [int(v) for v in targets]
    for v in t_vals:
        if not (0 <= v <= 0x1200):
            raise ValueError(f"Ziel-Schrittwert {v} ausserhalb 0..4608")
    up_steps = max(4, min(20, int(round(up_ticks / 4.0))))
    up_thresh = 30 - up_steps + 1  # $12E1 in [up_thresh..30] -> UP, [1..up_thresh-1] -> DOWN
    tbl_bytes = struct.pack("<4H", *t_vals)

    ops = [
        ("raw", (0xE0, 0x08)),                # CPX #$08          Normalbetrieb Kl.15 EIN?
        ("br",  0xF0, "is_kl15"),             # BEQ is_kl15
        ("abs", 0x4C, "off_clean"),           # JMP off_clean     Kl.15 AUS / Uebergang -> Licht sauber aus
        "is_kl15",
        ("raw", (0xAD, 0x62, 0x08)),          # LDA $0862         Kanal 19 (EEPROM 0x01DE)
        ("raw", (0x29, 0x48)),                # AND #$48          Bit 6 ($40) & Bit 3 ($08)
        ("br",  0xD0, "mode_on"),             # BNE mode_on
        ("abs", 0x4C, "off_clean"),           # JMP off_clean     0xxxx -> Staging AUS & Licht sauber aus
        "mode_on",
        ("raw", (0xC9, 0x48)),                # CMP #$48          3xxxx (4 Zeiger + Zeiger-/Skalenlicht)?
        ("br",  0xD0, "no_light"),            # BNE no_light      1xxxx / 2xxxx -> eigenes Licht sicher aus

        # --- Modus 3xxxx: Fade-In beim Hochlauf ($10..$F0), danach dauerhaft $FE (nur wenn Kl.58d AUS!) ---
        ("raw", (0xA0, 0xFE)),                # LDY #$FE          Standard: volle Helligkeit ($FE)
        ("raw", (0xAD, 0xE1, 0x12)),          # LDA $12E1         ROM Kl.15-EIN-Timer (30..1, 0=fertig)
        ("raw", (0xC9, up_thresh)),           # CMP #up_thresh    noch im Hochlauf ($12E1 >= up_thresh)?
        ("br",  0x90, "apply_l"),             # BCC apply_l       nein (Ruecklauf / fertig) -> Y=$FE (100 %)
        ("raw", (0x38, 0xA9, 0x1F)),          # SEC; LDA #$1F     31 - $12E1 = 1..up_steps
        ("raw", (0xED, 0xE1, 0x12)),          # SBC $12E1
        ("raw", (0xC9, 0x08)),                # CMP #$08          >= 8? (reicht exakt bis Skalen-Spitze ~0,54 s)
        ("br",  0xB0, "apply_l"),             # BCS apply_l       ja -> Y=$FE (100 %)
        ("raw", (0x0A, 0x0A, 0x0A, 0x0A, 0x0A)),  # 5x ASL A      A = 0x20, 0x40, ..., 0xE0 (weiches Aufblenden!)
        ("raw", (0xA8,)),                     # TAY
        "apply_l",
        ("raw", (0xAD, 0x83, 0x0F)),          # LDA $0F83         Serien-Zeiger-Dimmer (Kl.58d) aktiv?
        ("br",  0xD0, "chk_sc_on"),           # BNE chk_sc_on     ja -> Serien-Dimmer nicht ueberschreiben
        ("raw", (0x8C, 0xD4, 0x0C)),          # STY $0CD4         Zeiger-RAM-PWM
        ("raw", (0x8C, 0x50, 0x1F)),          # STY $1F50         Zeiger-Hardware-PWM 0
        "chk_sc_on",
        ("raw", (0xAD, 0xD6, 0x0C)),          # LDA $0CD6         Serien-Skalen-Dimmer (Kl.58d) aktiv?
        ("br",  0xD0, "do_stag"),             # BNE do_stag       ja -> Serien-Dimmer nicht ueberschreiben
        ("raw", (0x8C, 0x51, 0x1F)),          # STY $1F51         Skalen-Hardware-PWM 1 (laesst CAN-$0A9A in Ruhe!)
        ("br",  0x80, "do_stag"),             # BRA do_stag

        "no_light",
        # 1xxxx / 2xxxx: falls Live-Wechsel von 3xxxx weg & Kl.58d AUS -> eigenes Licht sofort sauber aus
        ("raw", (0xAD, 0x83, 0x0F)),          # LDA $0F83
        ("br",  0xD0, "nl_sc"),               # BNE nl_sc
        ("raw", (0x9C, 0xD4, 0x0C)),          # STZ $0CD4
        ("raw", (0x9C, 0x50, 0x1F)),          # STZ $1F50
        "nl_sc",
        ("raw", (0xAD, 0xD6, 0x0C)),          # LDA $0CD6
        ("br",  0xD0, "do_stag"),             # BNE do_stag
        ("raw", (0x9C, 0x51, 0x1F)),          # STZ $1F51

        "do_stag",
        ("raw", (0xAD, 0xE1, 0x12)),          # LDA $12E1         Staging-Timer (30..1, 0=fertig)
        ("br",  0xF0, "done_jmp"),            # BEQ done_jmp      0 -> Staging beendet -> Normalbetrieb
        ("raw", (0xC9, up_thresh)),           # CMP #up_thresh    C=1 (UP), C=0 (DOWN)
        ("raw", (0x08,)),                     # PHP               Carry auf Stack retten
        ("raw", (0xA9, 0x08)),                # LDA #$08          Bit 3 ($08): 0=1xxxx (2Z), 1=2xxxx/3xxxx (4Z)
        ("raw", (0x2C, 0x62, 0x08)),          # BIT $0862
        ("br",  0xF0, "two_z"),               # BEQ two_z         1xxxx -> nur Drehzahl + Tacho

        # --- 4 Zeiger ($12D6..$12DD = 8 Bytes: RPM, Tank, Temp, Tacho) ---
        ("raw", (0x28,)),                     # PLP               Carry wiederherstellen
        ("raw", (0xA0, 0x07)),                # LDY #$07
        "loop4",
        ("raw", (0xA9, 0x00)),                # LDA #$00          DOWN -> 0x00
        ("br",  0x90, "wr4"),                 # BCC wr4
        ("abs", 0xB9, "tbl", 0),              # LDA tbl,Y         UP -> kalibriertes Zielbyte
        "wr4",
        ("raw", (0x99, 0xD6, 0x12)),          # STA $12D6,Y
        ("raw", (0x88,)),                     # DEY
        ("br",  0x10, "loop4"),               # BPL loop4
        ("br",  0x80, "done_jmp"),            # BRA done_jmp

        "two_z",
        # --- 2 Zeiger (RPM $12D6/$12D7 + Tacho $12DC/$12DD) ---
        ("raw", (0x28,)),                     # PLP
        ("br",  0xB0, "two_up"),              # BCS two_up
        ("raw", (0x9C, 0xD6, 0x12)),          # STZ $12D6
        ("raw", (0x9C, 0xD7, 0x12)),          # STZ $12D7
        ("raw", (0x9C, 0xDC, 0x12)),          # STZ $12DC
        ("raw", (0x9C, 0xDD, 0x12)),          # STZ $12DD
        ("br",  0x80, "done_jmp"),            # BRA done_jmp
        "two_up",
        ("abs", 0xAD, "tbl", 0),              # LDA tbl+0 (RPM lo)
        ("raw", (0x8D, 0xD6, 0x12)),          # STA $12D6
        ("abs", 0xAD, "tbl", 1),              # LDA tbl+1 (RPM hi)
        ("raw", (0x8D, 0xD7, 0x12)),          # STA $12D7
        ("abs", 0xAD, "tbl", 6),              # LDA tbl+6 (Tacho lo)
        ("raw", (0x8D, 0xDC, 0x12)),          # STA $12DC
        ("abs", 0xAD, "tbl", 7),              # LDA tbl+7 (Tacho hi)
        ("raw", (0x8D, 0xDD, 0x12)),          # STA $12DD
        ("br",  0x80, "done_jmp"),            # BRA done_jmp

        "off_clean",
        # Kl.15 AUS oder Kanal 19 = 0xxxx: eigenes Licht sauber abschalten (nur wenn Kl.58d AUS!)
        ("raw", (0xAD, 0x83, 0x0F)),          # LDA $0F83
        ("br",  0xD0, "off_sc"),              # BNE off_sc
        ("raw", (0x9C, 0xD4, 0x0C)),          # STZ $0CD4
        ("raw", (0x9C, 0x50, 0x1F)),          # STZ $1F50
        "off_sc",
        ("raw", (0xAD, 0xD6, 0x0C)),          # LDA $0CD6
        ("br",  0xD0, "done_jmp"),            # BNE done_jmp
        ("raw", (0x9C, 0x51, 0x1F)),          # STZ $1F51

        "done_jmp",
        ("raw", (0x7C, 0xD8, 0x78)),          # JMP ($78D8,X)     Original-Dispatcher (X unveraendert!)

        "tbl",
        ("raw", tbl_bytes),                   # 8-Byte Ziel-Tabelle (RPM, Tank, Temp, Tacho; U16 LE)
    ]
    return _asm_65c02(code_ram, ops)


def verify_staging_65c02(slot: bytes) -> dict:
    """Fuehrt einen echten 65C02-Befehls-Selbsttest fuer ein SW7300-Patch-Fenster (100 B oder 604 B) aus.

    Prueft ROM-Loader-Regeln (0xAF60-0xB1BF), Block-2-Werkspatch (falls vorhanden) und den kompletten Staging-Ablauf;
    bei Kanal-19-Code zusaetzlich ALLE 4 VCDS-Modi (0xxxx Aus, 1xxxx 2Z, 2xxxx 4Z, 3xxxx 4Z+Fade-In-Licht + Kl.58d-Vorrang).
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

    def _run(pc_start: int, x_in: int = 8, max_steps: int = 240):
        pc, a, x, y = pc_start, 0, x_in, 0
        sp = []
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
                if sp:
                    raise RuntimeError("65C02-Selbsttest: Stack nicht ausgeglichen")
                return "stepper_ok", pc
            if pc == 0x7184:
                if sp:
                    raise RuntimeError("65C02-Selbsttest: Stack nicht ausgeglichen")
                return "off_ok", pc
            op = mem[pc]
            pc = (pc + 1) & 0xFFFF
            if op == 0x60:
                return "rts", pc
            elif op == 0x08:
                sp.append(fl.copy())
            elif op == 0x28:
                if not sp:
                    raise RuntimeError("65C02-Selbsttest: Stack-Underflow bei PLP")
                fl.update(sp.pop())
            elif op == 0x0A:
                fl["C"] = int((a & 0x80) != 0)
                a = _nz(a << 1)
            elif op == 0x4C:
                pc = mem[pc] | (mem[pc + 1] << 8)
            elif op == 0x7C:
                ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF
                pc = mem[ea] | (mem[ea + 1] << 8)
            elif op == 0x24:
                v = mem[mem[pc]]; pc += 1
                fl["Z"] = int((a & v) == 0); fl["V"] = int((v & 0x40) != 0); fl["N"] = int((v & 0x80) != 0)
            elif op == 0x2C:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                v = mem[ea]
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
            elif op == 0xED:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2
                res = a - mem[ea] - (1 - fl["C"])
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
        if mem[0x12DE] == 0:
            mem[0x12DE] = 3
            if mem[0x12E1] > 0:
                mem[0x12E1] -= 1
        else:
            mem[0x12DE] -= 1

    is_kanal19 = b"\x62\x08" in r2["code"]

    if is_kanal19:
        # 1) Modus 0xxxx ($0862 & $48 == $00): Staging AUS, Licht AUS
        mem[KANAL19_RAM_ADDR] = 0xB5  # Bit 5 (FIS) = 1, Bit 6 = 0, Bit 3 = 0
        mem[0x0F83] = 0; mem[0x0CD6] = 0; mem[0x0CD4] = 0xFE; mem[0x1F50] = 0xFE; mem[0x1F51] = 0xFE
        mem[0x63] = 0x40; mem[0x12E1] = 0x1E; mem[0x12DE] = 0x03
        mem[0x12D6:0x12DE] = bytes(8)
        for _ in range(40):
            _rom_tick_timers()
            st, _ = _run(SW7300_STEPPER_HOOK, x_in=8)
            if st != "stepper_ok" or any(mem[0x12D6:0x12DE]):
                raise ValueError("Kanal-19-Selbsttest (0xxxx AUS): Zeiger duerfen sich nicht bewegen")
        if mem[0x0CD4] != 0 or mem[0x1F50] != 0 or mem[0x1F51] != 0:
            raise ValueError("Kanal-19-Selbsttest (0xxxx AUS): Beleuchtung wurde nicht abgeschaltet")

        # 2) Modus 1xxxx ($0862 & $48 == $40): nur 2 Zeiger (RPM + Tacho)
        mem[KANAL19_RAM_ADDR] = 0xF5
        mem[0x12E1] = 0x1E; mem[0x12DE] = 0x03; mem[0x12D6:0x12DE] = bytes(8)
        p1 = [0, 0, 0, 0]
        for _ in range(160):
            _rom_tick_timers()
            st, _ = _run(SW7300_STEPPER_HOOK, x_in=8)
            if st != "stepper_ok":
                raise ValueError("Kanal-19-Selbsttest (1xxxx): Sprungziel verfehlt")
            vals = struct.unpack_from("<4H", mem, 0x12D6)
            for i in range(4):
                p1[i] = max(p1[i], vals[i])
        if p1[0] < 0x0800 or p1[3] < 0x0800 or p1[1] != 0 or p1[2] != 0:
            raise ValueError(f"Kanal-19-Selbsttest (1xxxx 2Z) fehlgeschlagen: {p1}")

        # 3) Modus 2xxxx ($0862 & $48 == $08): alle 4 Zeiger, Licht bleibt AUS
        mem[KANAL19_RAM_ADDR] = 0xBD
        mem[0x12E1] = 0x1E; mem[0x12DE] = 0x03; mem[0x12D6:0x12DE] = bytes(8)
        p2 = [0, 0, 0, 0]
        for _ in range(160):
            _rom_tick_timers()
            st, _ = _run(SW7300_STEPPER_HOOK, x_in=8)
            if st != "stepper_ok":
                raise ValueError("Kanal-19-Selbsttest (2xxxx): Sprungziel verfehlt")
            vals = struct.unpack_from("<4H", mem, 0x12D6)
            for i in range(4):
                p2[i] = max(p2[i], vals[i])
            if mem[0x1F50] != 0 or mem[0x1F51] != 0:
                raise ValueError("Kanal-19-Selbsttest (2xxxx): Beleuchtung darf nicht eingeschaltet sein")
        if p2[0] < 0x0800 or p2[3] < 0x0800 or p2[1] == 0 or p2[2] == 0:
            raise ValueError(f"Kanal-19-Selbsttest (2xxxx 4Z) fehlgeschlagen: {p2}")

        # 4) Modus 3xxxx ($0862 & $48 == $48): alle 4 Zeiger + Fade-In + Dauerlicht + Kl.58d-Vorrang + Kl.15-AUS-Reset
        mem[KANAL19_RAM_ADDR] = 0xFD
        mem[0x0F83] = 0; mem[0x0CD6] = 0; mem[0x0CD4] = 0; mem[0x1F50] = 0; mem[0x1F51] = 0
        mem[0x12E1] = 0x1E; mem[0x12DE] = 0x03; mem[0x12D6:0x12DE] = bytes(8)
        pwm_trace = []
        peak_rpm = peak_fuel = peak_temp = peak_speed = 0
        for _ in range(180):
            _rom_tick_timers()
            st, _ = _run(SW7300_STEPPER_HOOK, x_in=8)
            if st != "stepper_ok":
                raise ValueError("Kanal-19-Selbsttest (3xxxx): Sprungziel verfehlt")
            rp, fl_v, tp, sp_v = struct.unpack_from("<4H", mem, 0x12D6)
            peak_rpm = max(peak_rpm, rp); peak_fuel = max(peak_fuel, fl_v)
            peak_temp = max(peak_temp, tp); peak_speed = max(peak_speed, sp_v)
            pwm_trace.append((mem[0x1F50], mem[0x1F51]))
        if min(p[0] for p in pwm_trace[:8]) >= 0xFE or pwm_trace[-1] != (0xFE, 0xFE):
            raise ValueError(f"Kanal-19-Selbsttest (3xxxx Fade-In/Dauerlicht) fehlgeschlagen: {pwm_trace[:5]}..{pwm_trace[-1]}")
        # Kl.58d Stand-/Abblendlicht EIN -> Serien-Dimmer darf NICHT ueberschrieben werden!
        mem[0x0F83] = 0x66; mem[0x0CD4] = 0x66; mem[0x1F50] = 0x66
        mem[0x0CD6] = 0x55; mem[0x1F51] = 0x55
        _run(SW7300_STEPPER_HOOK, x_in=8)
        if mem[0x0CD4] != 0x66 or mem[0x1F50] != 0x66 or mem[0x1F51] != 0x55:
            raise ValueError("Kanal-19-Selbsttest (3xxxx): Serien-Dimmer (Kl.58d) wurde ueberschrieben")
        # Kl.15 AUS mit Standlicht EIN -> Standlicht bleibt unberuehrt
        _run(SW7300_STEPPER_HOOK, x_in=0x18)
        if mem[0x1F50] != 0x66 or mem[0x1F51] != 0x55:
            raise ValueError("Kanal-19-Selbsttest (3xxxx): Standlicht bei Kl.15 AUS wurde geloescht")
        # Kl.15 AUS mit Standlicht AUS -> Licht sofort sauber AUS
        mem[0x0F83] = 0; mem[0x0CD6] = 0
        _run(SW7300_STEPPER_HOOK, x_in=0x18)
        if mem[0x0CD4] != 0 or mem[0x1F50] != 0 or mem[0x1F51] != 0:
            raise ValueError("Kanal-19-Selbsttest (3xxxx): Licht bei Kl.15 AUS blieb haengen")
        # Schnell-Neustart mit laufendem Motor (Leerlauf 0x01E5) in Modus 3xxxx
        mem[0x63] = 0x40; mem[0x12E1] = 0x1E; mem[0x12DE] = 0x03
        saw_up = saw_down_zero = False
        for _ in range(260):
            _rom_tick_timers()
            struct.pack_into("<H", mem, 0x12D6, 0x01E5)
            _run(SW7300_STEPPER_HOOK, x_in=8)
            rp_now = struct.unpack_from("<H", mem, 0x12D6)[0]
            if rp_now >= 0x0800:
                if rp_now > peak_rpm:
                    raise ValueError(f"Kanal-19-Selbsttest: Leerlauf-Ueberschlag (0x{rp_now:04X} > 0x{peak_rpm:04X})")
                saw_up = True
            elif saw_up and rp_now == 0x0000:
                saw_down_zero = True
                break
        if not saw_up or not saw_down_zero:
            raise ValueError("Kanal-19-Selbsttest: Schnell-Neustart fehlgeschlagen")
        return {
            "ok": True,
            "ist_kanal19": True,
            "hat_werkspatch_1": parsed["block1"]["status"] == "ok",
            "hat_werkspatch_2": has_fp2,
            "block2_b0": r2["b0"],
            "block2_slots": len(r2["patches"]),
            "total_bytes": r2["pos"] + r2["size"],
            "peak_rpm": peak_rpm,
            "peak_temp": peak_temp,
            "peak_fuel": peak_fuel,
            "peak_speed": peak_speed,
        }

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
        "ist_kanal19": False,
        "hat_werkspatch_1": parsed["block1"]["status"] == "ok",
        "hat_werkspatch_2": has_fp2,
        "block2_b0": r2["b0"],
        "block2_slots": len(r2["patches"]),
        "total_bytes": r2["pos"] + r2["size"],
        "peak_rpm": peak_rpm,
        "peak_temp": peak_temp,
        "peak_fuel": peak_fuel,
        "peak_speed": peak_speed,
    }


def build_staging_slot(existing_slot: bytes, mode: str = "kompakt", up_ticks: int = 0x28,
                       max_hi: int = None, overwrite_factory: bool = False,
                       targets: tuple = None, target: int = None) -> tuple:
    """Generiert ein SW7300-Patch-Fenster (0x32A-0x38D oder 0x32A-0x585) inkl. 65C02-Selbsttest.

    mode:
      - 'kanal19' : VCDS-Anpassungskanal-19-Staging (0xxxx Aus / 1xxxx 2Z / 2xxxx 4Z / 3xxxx 4Z+Licht) im
                    578-B-Block-2-Bereich (0x344-0x585) -> BEIDE A2-Werks-Patches bleiben 100 % erhalten!
      - 'kompakt' : Drehzahl + Tacho mit frei waehlbarem 16-Bit-Endpunkt `target` (Standard: 3988) in 100/100 B;
                    behaelt auf A2 D04/D06 BEIDE originalen Werks-Patches (Block 1 + Block 2)!
      - 'alle4'   : Klassischer 100-B-SW7300-Patch fuer alle 4 Zeiger mit targets=(rpm,tank,temp,tacho).
    Gibt (slot_bytes, selfcheck_info) zurueck.
    """
    if not (PATCH_SLOT_LEN <= len(existing_slot) <= PATCH_AREA_LEN):
        raise ValueError(f"Patch-Slot muss {PATCH_SLOT_LEN}..{PATCH_AREA_LEN} Bytes lang sein")
    if mode not in ("kanal19", "kompakt", "alle4"):
        raise ValueError(f"Unbekannter Staging-Modus '{mode}' (erlaubt: kanal19, kompakt, alle4)")

    parsed = parse_sw7300_slot(existing_slot)
    has_fp1 = parsed["ok"] and parsed["block1"]["status"] == "ok"
    has_fp2 = (parsed["ok"] and parsed["block2"]["status"] == "ok"
               and any(addr == FACTORY_PATCH_2_HOOK for _, addr, _ in parsed["block2"]["patches"]))

    if mode == "kanal19":
        t4 = targets if targets is not None else STAGING_A2_TARGETS
        if has_fp1 and has_fp2:
            b1_raw = parsed["block1"]["raw"]
            if len(b1_raw) != 26:
                raise ValueError(f"Unbekannter Block-1-Werkspatch ({len(b1_raw)} B) - nur 26-B-A2-Werkspatch kombinierbar")
            b2_ram_code = SW7300_RAM_BASE + len(b1_raw) + 4
            fp2_entry = b2_ram_code
            stag_entry = b2_ram_code + len(FACTORY_PATCH_2_CODE)
            stag_code = _build_kanal19_staging_code(up_ticks=up_ticks, targets=t4, code_ram=stag_entry)
            code = FACTORY_PATCH_2_CODE + stag_code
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
            stag_code = _build_kanal19_staging_code(up_ticks=up_ticks, targets=t4, code_ram=stag_entry)
            patches = [
                (0x00, SW7300_STEPPER_HOOK, 0x4C),
                (0x00, SW7300_STEPPER_HOOK + 1, stag_entry & 0xFF),
                (0x00, SW7300_STEPPER_HOOK + 2, (stag_entry >> 8) & 0xFF),
            ]
            b2_raw = build_sw7300_record(stag_code, patches)
            combined = b1_raw + b2_raw
        if len(combined) > PATCH_AREA_LEN:
            raise ValueError(f"Generierter Kanal-19-Patch ({len(combined)} B) ueberschreitet ROM-Limit {PATCH_AREA_LEN} B")
        tail = existing_slot[len(combined):] if len(existing_slot) >= len(combined) else b""
        slot = combined + tail
        if len(slot) < PATCH_AREA_LEN:
            slot = slot + bytes(PATCH_AREA_LEN - len(slot))
        sc = verify_staging_65c02(slot)
        return slot, sc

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
                "Fuer alle 4 Zeiger mit Werks-Patches bitte Modus 'kanal19' nutzen (oder overwrite_factory=True)."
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
                    raise ValueError("targets braucht exakt 4 Werte: (RPM, Tank, Temp, Tacho)")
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
    area = data[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_AREA_LEN]
    k19 = get_kanal19_mode(data)
    if all(b == 0 for b in slot):
        return {
            "status": "leer",
            "text": f"Patch-Bereich 0x32A-0x585 leer (604 B frei, z.B. D05 ohne FIS; Kanal 19 = {k19}xxxx)",
            "frei_bytes": PATCH_AREA_LEN,
            "hat_werks_patch": False,
            "ist_kanal19": False,
        }
    if slot == STAGING_PATCH_SW7300:
        return {
            "status": "staging_sw7300",
            "text": "SW7300 Staging-Patch (alle 4 Zeiger, klassisch) aktiv bei 0x32A",
            "frei_bytes": 0,
            "hat_werks_patch": False,
            "ist_kanal19": False,
        }
    if (slot.startswith(FACTORY_PATCH_A2) or slot.startswith(FACTORY_PATCH_1_930N + FACTORY_PATCH_2_A2)) and all(
        b == 0 for b in slot[len(FACTORY_PATCH_A2):]
    ):
        rest_frei = PATCH_AREA_LEN - len(FACTORY_PATCH_A2)
        var_txt = "930 N D06" if slot.startswith(FACTORY_PATCH_1_930N) else "A2 D04/D06"
        return {
            "status": "werks_patches",
            "text": f"2 originale {var_txt}-Werks-ROM-Patches aktiv (0x32A-0x35F, {len(FACTORY_PATCH_A2)} B; "
                    f"550 B bis 0x585 frei - Kanal 19 aktuell {k19}xxxx)",
            "frei_bytes": rest_frei,
            "hat_werks_patch": True,
            "ist_kanal19": False,
        }
    parsed = parse_sw7300_slot(area)
    if parsed["ok"] and parsed["block2"]["status"] == "ok":
        r2 = parsed["block2"]
        addrs = {addr for bank, addr, _ in r2["patches"] if bank == 0}
        has_stag = (SW7300_STEPPER_HOOK in addrs) or (SW7300_JT_RUN_HOOK in addrs)
        has_mod_step = 0x7297 in addrs
        has_mod_disp = 0xA6AF in addrs
        has_can11 = 0x4004 in addrs
        has_fp1 = parsed["block1"]["status"] == "ok"
        has_fis_text = has_fp1 and any(b == 2 and a == 0x9056 for b, a, _ in parsed["block1"]["patches"])
        has_fp2 = FACTORY_PATCH_2_HOOK in addrs
        is_k19 = b"\x62\x08" in r2["code"]
        is_fis_probe = b"FISP" in r2["code"]
        used = r2["pos"] + r2["size"]
        if is_fis_probe and has_mod_disp:
            wp_txt = "+ BEIDE Werks-Patches" if (has_fp1 and has_fp2) else "(ohne Werks-Patches)"
            return {
                "status": "fis_rpc_probe",
                "text": (f"SW7300 FIS-Coprozessor-RPC-Probe (rein lesend) {wp_txt} aktiv "
                         f"({used}/{PATCH_AREA_LEN} B, {len(r2['patches'])}/6 ROM-Slots | "
                         f"RAM $1270-$12B3 via kw1281test DumpMem 0x1270 68)"),
                "frei_bytes": max(0, PATCH_AREA_LEN - used),
                "hat_werks_patch": has_fp1 or has_fp2,
                "ist_kanal19": False,
            }
        if has_mod_step or has_mod_disp:
            wp_txt = "+ BEIDE Werks-Patches" if (has_fp1 and has_fp2) else "(ohne Werks-Patches)"
            mods = []
            if has_mod_step:
                mods.append("Zeiger")
            if has_fis_text:
                mods.append("FIS-Text (Block 1 + obj 0x5B)")
            elif has_mod_disp:
                mods.append("Display/Licht/GRA")
            if has_can11:
                mods.append("CAN-Slot11")
            k19_txt = f" | Kanal 19 = {KANAL19_MODES[k19]}" if is_k19 else ""
            return {
                "status": "staging_baukasten",
                "text": (f"SW7300 Baukasten-Patch ({', '.join(mods)}) {wp_txt} aktiv "
                         f"({used}/{PATCH_AREA_LEN} B, {len(r2['patches'])}/6 ROM-Slots{k19_txt})"),
                "frei_bytes": max(0, PATCH_AREA_LEN - used),
                "hat_werks_patch": has_fp1 or has_fp2,
                "ist_kanal19": is_k19,
                "hat_fis_text": has_fis_text,
            }
        if has_stag and is_k19:
            wp_txt = "+ BEIDE A2-Werks-Patches" if (has_fp1 and has_fp2) else "(ohne Werks-Patches)"
            return {
                "status": "staging_kanal19",
                "text": f"SW7300 Kanal-19-Staging {wp_txt} aktiv ({used}/{PATCH_AREA_LEN} B, "
                        f"B0=0x{r2['b0']:02X}, {len(r2['patches'])} Slots | Kanal 19 = {KANAL19_MODES[k19]})",
                "frei_bytes": max(0, PATCH_AREA_LEN - used),
                "hat_werks_patch": has_fp1 or has_fp2,
                "ist_kanal19": True,
            }
        if has_stag and has_fp1 and has_fp2:
            return {
                "status": "staging_mit_werkspatch",
                "text": f"SW7300 Staging (Tacho+Drehzahl) + BEIDE originale A2-Werks-Patches aktiv "
                        f"(B0=0x{r2['b0']:02X}, {len(r2['patches'])} ROM-Slots, {used} B)",
                "frei_bytes": max(0, PATCH_AREA_LEN - used),
                "hat_werks_patch": True,
                "ist_kanal19": False,
            }
        if has_stag:
            return {
                "status": "staging_sw7300",
                "text": f"SW7300 Staging-Patch aktiv bei 0x32A (B0=0x{r2['b0']:02X}, "
                        f"{len(r2['patches'])} ROM-Slots, {used} B)",
                "frei_bytes": max(0, PATCH_AREA_LEN - used),
                "hat_werks_patch": has_fp1 or has_fp2,
                "ist_kanal19": False,
            }
    nz = sum(1 for b in slot if b != 0)
    return {
        "status": "belegt",
        "text": f"Patch-Slot 0x32A-0x38D enthaelt unbekannte Daten ({nz} Bytes != 0x00)",
        "frei_bytes": 0,
        "hat_werks_patch": True,
        "ist_kanal19": False,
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


def simulate_staging_frames(data: bytes, ticks: int = 260, kanal19_mode: int = None,
                            with_light: bool = False) -> list:
    """Simuliert den realen 65C02-Staging-Code im Patch-Bereich 0x32A-0x585 Tick fuer Tick.

    Gibt eine Liste von (rpm, tank, temp, tacho)-Tupeln (oder bei with_light=True:
    (rpm, tank, temp, tacho, ptr_pwm, scale_pwm)) in der echten VDO-RAM-Reihenfolge ($12D6..$12DD) zurueck.
    """
    _check_len(data)
    area = data[PATCH_SLOT_START:PATCH_SLOT_START + PATCH_AREA_LEN]
    parsed = parse_sw7300_slot(area)
    if not parsed["ok"] or not parsed["block2"] or parsed["block2"]["status"] != "ok":
        return []
    r2 = parsed["block2"]
    r2_addrs = {a for b, a, _ in r2["patches"] if b == 0}
    if 0x7297 in r2_addrs or 0xA6AF in r2_addrs:
        from a2ecu.cluster import vdo_a2_patcher
        sim = vdo_a2_patcher.A2ClusterSim(data)
        sim.set_ignition(True)
        frames = []
        has_moved = False
        settle = 0
        for tick_i in range(ticks):
            r = sim.step(rpm=0.0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, oil_c=90.0,
                         kanal19_override=kanal19_mode, smooth_needles=True)
            cur = r["steps"]
            if any(c > 100.0 for c in cur):
                has_moved = True
            if with_light:
                frames.append((cur[0], cur[1], cur[2], cur[3], r["ptr_pwm"], r["scale_pwm"]))
            else:
                frames.append(tuple(cur))
            if has_moved and all(c <= 0.5 for c in cur) and all(v == 0 for v in r["targets"]):
                settle += 1
                if settle >= 5:
                    break
            elif not has_moved and tick_i >= 45 and r["timer_12e1"] < 20:
                break
        return frames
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

    # Kanal 19 (EEPROM 0x01DE -> RAM $0862) laden (optional per Parameter ueberschreibbar fuer Live-Vorschau)
    k19_byte = data[KANAL19_EEPROM_OFF]
    if kanal19_mode is not None:
        k19_byte = (k19_byte & ~0x48) | (0x40 if (int(kanal19_mode) & 1) else 0) | (0x08 if (int(kanal19_mode) & 2) else 0)
    mem[KANAL19_RAM_ADDR] = k19_byte

    def _step_tick():
        pc, a, x, y = SW7300_STEPPER_HOOK, 0, 8, 0
        sp = []
        fl = {"C": 0, "Z": 0, "V": 0, "N": 0}
        def _nz(v):
            v &= 0xFF; fl["Z"] = int(v == 0); fl["N"] = int((v & 0x80) != 0); return v
        def _rel(o):
            return o - 256 if o >= 128 else o
        for _ in range(240):
            if pc in (0x7099, 0x7086, 0x7184):
                return
            op = mem[pc]; pc = (pc + 1) & 0xFFFF
            if op == 0x08: sp.append(fl.copy())
            elif op == 0x28:
                if sp: fl.update(sp.pop())
            elif op == 0x0A:
                fl["C"] = int((a & 0x80) != 0); a = _nz(a << 1)
            elif op == 0x4C: pc = mem[pc] | (mem[pc + 1] << 8)
            elif op == 0x7C:
                ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF
                pc = mem[ea] | (mem[ea + 1] << 8)
            elif op == 0x24:
                v = mem[mem[pc]]; pc += 1
                fl["Z"] = int((a & v) == 0); fl["V"] = int((v & 0x40) != 0); fl["N"] = int((v & 0x80) != 0)
            elif op == 0x2C:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; v = mem[ea]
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
            elif op == 0xED:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; res = a - mem[ea] - (1 - fl["C"]); fl["C"] = int(res >= 0); a = _nz(res)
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
    for tick_i in range(ticks):
        if mem[0x12DE] == 0:
            mem[0x12DE] = 3
            if mem[0x12E1] > 0:
                mem[0x12E1] -= 1
        else:
            mem[0x12DE] -= 1
        _step_tick()
        raw_t = struct.unpack_from("<4H", mem, 0x12D6)
        eff_t = [float(v) for v in raw_t]
        for idx in range(4):
            diff = eff_t[idx] - cur[idx]
            step = max(-vel_max[idx], min(vel_max[idx], diff))
            cur[idx] += step
        if any(c > 100.0 for c in cur):
            has_moved = True
        if with_light:
            frames.append((cur[0], cur[1], cur[2], cur[3], mem[0x1F50], mem[0x1F51]))
        else:
            frames.append(tuple(cur))
        if has_moved and all(c <= 0.5 for c in cur) and all(v == 0 for v in raw_t):
            settle += 1
            if settle >= 5:
                break
        elif not has_moved and tick_i >= 45 and mem[0x12E1] < 20:
            break
    # Auslauf auf 0 sicherstellen
    for _ in range(35):
        if all(c <= 0.5 for c in cur):
            break
        for idx in range(4):
            cur[idx] = max(0.0, cur[idx] - vel_max[idx])
        if with_light:
            frames.append((cur[0], cur[1], cur[2], cur[3], mem[0x1F50], mem[0x1F51]))
        else:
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
        "kanal19_mode": get_kanal19_mode(data),
        "kanal19_text": KANAL19_MODES[get_kanal19_mode(data)],
        "coding": get_coding(data),
        "w_wert": get_w_wert(data),
        "funkuhr": get_funkuhr(data),
        "kleines_fis_verbrauch": get_kleines_fis_verbrauch(data),
        "fis_variant": detect_fis_variant(data),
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
    out[CALIB_CS_OFF] = calc_calib_checksum_0b0(bytes(out))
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
    out[CALIB_CS_OFF] = calc_calib_checksum_0b0(bytes(out))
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
                        target: int = None, kanal19_mode: int = None) -> bytes:
    """Baut einen 65C02-selbstgeprueften SW7300-Zeigerwischen-Patch (Staging) in 0x32A-0x585 ein.

    mode='kanal19': VCDS-Anpassungskanal-19-Staging (0xxxx Aus / 1xxxx 2Z / 2xxxx 4Z / 3xxxx 4Z+Licht)
                    mit Erhalt BEIDER A2-Werks-Patches und 4 individuellen 16-Bit-Endpunkten!
    mode='kompakt': Drehzahl + Tacho mit frei waehlbarem 16-Bit-Endpunkt `target` (100/100 B, beide Werks-Patches).
    mode='alle4'  : Klassischer 100-B-SW7300-Patch fuer alle 4 Zeiger mit targets=(rpm,tank,temp,tacho).
    """
    _check_len(data)
    span = PATCH_AREA_LEN if mode == "kanal19" else PATCH_SLOT_LEN
    cur_slot = data[PATCH_SLOT_START:PATCH_SLOT_START + span]
    new_slot, _ = build_staging_slot(
        cur_slot, mode=mode, up_ticks=up_ticks, max_hi=max_hi,
        overwrite_factory=overwrite_factory, targets=targets, target=target,
    )
    out = bytearray(data)
    out[PATCH_SLOT_START:PATCH_SLOT_START + len(new_slot)] = new_slot
    res = bytes(out)
    if kanal19_mode is not None:
        res = set_kanal19_mode(res, kanal19_mode)
    return res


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
