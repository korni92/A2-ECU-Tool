"""Modularer 65C02-Patch-Konfigurator & Live-Emulator fuer Audi A2 VDO-Kombiinstrumente (8Z0 920 SW7300).

Nutzt das volle 578-Byte-Block-2-Fenster (EEPROM 0x344-0x585 -> RAM 0x107B-0x12BC) und behaelt auf
A2 D04/D06 BEIDE originalen Werks-ROM-Patches (Block 1 @ 0x32A-0x343 + Block 2 @ 0x8EC0-0x8EC2) zu 100 %!

Hardware-ROM-Patch-Zellen-Budget (Micronas CDC32xx: exakt max. 6 Zellen):
  - 3 Zellen: Werkspatch 2 (0x8EC0/8EC1/8EC2 -> JMP $107F, auf D04/D06 immer erhalten)
  - 1 Zelle : 0x7297 -> 0x11 (JSR $7733 -> JSR $1133): 4-Zeiger-Staging, Kanal 19, Oeltemp auf Temp-Nadel
  - 1 Zelle : 0xA6AF -> 0x11 (JSR $AA4B -> JSR $114B): Tages-km-Display, Licht/Fade/Warmfahr/Schaltblitz, GRA
  - 1 Zelle : 0x4004 -> 0x70/0xB1 (optional, nur wenn Allrad-Bit 0x29.7 == 0): CAN-Slot 11 (Ansaugluft / Ladedruck)
  Gesamt selbst bei Vollausbau: maximal 6 / 6 Hardware-Zellen!

Verifizierte FullCAN-Mailboxes & RAM-Adressen aus dem 192-KB-ROM (8Z0 920 931 G SW 73.00):
  - $0862 (EEPROM 0x01DE): VCDS Anpassungskanal 19 (Bit 6=$40 & Bit 3=$08 im A2-ROM unbenutzt -> 0/1/2/3xxxx)
  - $0CD4 / $1F50: Zeigerbeleuchtung PWM (Serien-Dimmer: $0F83)
  - $0CD6 / $1F51: Skalenbeleuchtung PWM (Serien-Dimmer: $0CD6)
  - $0CD8: Oeltemperatur (raw - 60 degC, 0x00/0xFF ungueltig)
  - $0AEE: Kuehlmitteltemperatur (raw * 0,75 - 48 degC, CAN 0x288 Byte 1)
  - $0AEF / $1BC8: CAN 0x288 Byte 2 (GRA-/Tempomat-Status, Bit 6 = $40 aktiv)
  - $1BC9: CAN 0x288 Byte 3 (FullCAN-Mailbox Slot 13: V_GRA_SOLL, 0x00/0xFE/0xFF = inaktiv)
  - $0AF1: Motorlast (raw * 100 / 256 %, CAN 0x280 Byte 1)
  - $0AF3: Drehzahl High-Byte (* 64 /min, CAN 0x280 Byte 3)
  - $1BDB: Gaspedalstellung (FullCAN-Mailbox Slot 14: CAN 0x280 Byte 5, raw * 100 / 250 %)
  - $0328/$0329: echtes Tempo (/ 16 km/h); $0338/$0339: angezeigtes Tempo
  - $0A9F (Bits 0-6): Tankinhalt in Litern (0x7F ungueltig)
  - $0C85 / $0F16: Aussentemperatur (raw / 2 - 50,0 degC -> FIS-Sub-MCU max. +77,5 degC)
  - $0AEB: CAN-Slot 11 (nach 0x4004-Remap: 0x380 Ansauglufttemp oder 0x588 Ladedruck)
  - $0AFF: CAN-Timeout-Flags (Bit 3=Slot 11, Bit 4=Kuehlwasser, Bit 5=Drehzahl/Last)
  - $0287 Bit 2: Tages-km-Rueckstellknopf; $9C/$9D/$9E/$9F/$022A: Tages-km-7-Segment-LCD
"""
from dataclasses import dataclass, field
import struct

from a2ecu.cluster import vdo_a2


# Hardware-ROM-Hook-Adressen (alle 1-Zellen-High-Byte-Hooks, verifiziert in 8Z0 920 931 G SW 73.00)
HOOK_STEPPER_HI = 0x7297   # JSR $7733 (20 33 77) -> JSR $1133 (1 Zelle!)
HOOK_DISPLAY_HI = 0xA6AF   # JSR $AA4B (20 4B AA) -> JSR $114B (1 Zelle!)
HOOK_CAN_SLOT11 = 0x4004   # CAN-RX-Slot 11: 0x58 (Allrad) -> 0x70 (0x380 IAT) oder 0xB1 (0x588 Boost)

RAM_STEPPER_ENTRY = 0x1133
RAM_DISPLAY_ENTRY = 0x114B
RAM_PATCH_TOP = 0x12BD     # Erste RAM-Adresse, die der Tacho wieder selbst verwendet ($12BD/$12BE Flags)

# Verifizierte Anzeigeseiten fuer das Tages-km-Display (rechts) UND die native FIS-Textanzeige (obj 0x5B -> $1290)
# Audi-FIS-Zeichensatz: 0x99 = Oe, 0x9A = Ue, 0xBB = Grad-Zeichen (exakt 8 Zeichen = 1:1 FIS-Zeilenbreite, X*8 per 3x ASL!)
DISPLAY_PAGES = {
    "oil":         {"titel": "Oeltemperatur (degC)",             "addr": 0x0CD8, "prefix": 0x00, "to_mask": 0x00, "typ": "O", "can11": None,
                    "fis_tpl": b"\x99L    \xbbC", "fis_pos": 5, "fis_dec": False,
                    "bc_tpl":  b" \x99L     \xbbC", "bc_pos": 7},
    "coolant":     {"titel": "Kuehlmitteltemp echt (degC)",      "addr": 0x0AEE, "prefix": 0xE0, "to_mask": 0x10, "typ": "T", "can11": None,
                    "fis_tpl": b"KW    \xbbC",    "fis_pos": 5, "fis_dec": False,
                    "bc_tpl":  b"K\x9aHL    \xbbC", "bc_pos": 7},
    "gra":         {"titel": "Tempomat / GRA Soll (km/h)",       "addr": "vGS",  "prefix": 0xF0, "to_mask": 0x00, "typ": "G", "can11": None,
                    "fis_tpl": b"SET     ",       "fis_pos": 6, "fis_dec": False,
                    "bc_tpl":  b"SET       ",     "bc_pos": 7},
    "speed":       {"titel": "Digitales Echt-Tempo (km/h)",      "addr": "vSP",  "prefix": 0xA0, "to_mask": 0x00, "typ": "S", "can11": None,
                    "fis_tpl": b"    KM/H",       "fis_pos": 2, "fis_dec": False,
                    "bc_tpl":  b"     KM/H ",     "bc_pos": 3},
    "tank":        {"titel": "Tankinhalt (Liter)",               "addr": 0x0A9F, "prefix": 0xD0, "to_mask": 0x00, "typ": "F", "can11": None,
                    "fis_tpl": b"TANK   L",       "fis_pos": 6, "fis_dec": False,
                    "bc_tpl":  b"TANK     L",     "bc_pos": 7},
    "load":        {"titel": "Motorlast (%)",                    "addr": 0x0AF1, "prefix": 0xF0, "to_mask": 0x20, "typ": "L", "can11": None,
                    "fis_tpl": b"LAST   %",       "fis_pos": 6, "fis_dec": False,
                    "bc_tpl":  b"LAST     %",     "bc_pos": 7},
    "pedal":       {"titel": "Gaspedalstellung (%, CAN 0x280)",  "addr": 0x1B3B, "prefix": 0xC0, "to_mask": 0x20, "typ": "L", "can11": None,
                    "fis_tpl": b"GAS    %",       "fis_pos": 6, "fis_dec": False,
                    "bc_tpl":  b"GAS      %",     "bc_pos": 7},
    "iat":         {"titel": "Ansauglufttemp (degC, CAN 0x380)", "addr": 0x0AEB, "prefix": 0xC0, "to_mask": 0x08, "typ": "T", "can11": 0x70,
                    "fis_tpl": b"IAT   \xbbC",    "fis_pos": 5, "fis_dec": False,
                    "bc_tpl":  b"IAT     \xbbC",  "bc_pos": 7},
    "boost":       {"titel": "Ladedruck (bar, CAN 0x588)",       "addr": 0x0AEB, "prefix": 0xF0, "to_mask": 0x08, "typ": "B", "can11": 0xB1,
                    "fis_tpl": b"     BAR",       "fis_pos": 3, "fis_dec": True,
                    "bc_tpl":  b"LD     BAR",     "bc_pos": 5},
    "outside":     {"titel": "Aussentemperatur (degC)",          "addr": 0x0C85, "prefix": 0xA0, "to_mask": 0x00, "typ": "X", "can11": None,
                    "fis_tpl": b"AT    \xbbC",    "fis_pos": 5, "fis_dec": False,
                    "bc_tpl":  b"AT      \xbbC",  "bc_pos": 7},
    "consumption": {"titel": "Verbrauch (l/h, $4D/$4E)",         "addr": "vVV",  "prefix": 0xD0, "to_mask": 0x00, "typ": "V", "can11": None,
                    "fis_tpl": b"     L/H",       "fis_pos": 3, "fis_dec": True,
                    "bc_tpl":  b"VB     L/H",     "bc_pos": 5},
    # --- NEU (FIS-ROM SW 72.00): 11-px-Grossschrift (~G1, B4:$C940) & Live-Balken (~G3, B4:$CF40) fuer fis_bc ---
    # Font 1 (~G1, 11px): 0x1A-0x23='0'-'9', 0x17='-', 0x18='.', 0x01=Grad, 0x10='C', 0x0B='km/h', 0x25=1px-Space
    "oil_big":     {"titel": "Oeltemp GROSS (11px ~G1)",          "addr": 0x0CD8, "prefix": 0x00, "to_mask": 0x00, "typ": "O", "can11": None,
                    "fis_tpl": b"\x99L    \xbbC", "fis_pos": 5, "fis_dec": False, "fis_style": "big",
                    "bc_tpl":  b"Z\x25\x25\x25\x25\x01\x10~G0", "bc_pos": 4},
    "coolant_big": {"titel": "Kuehlwasser GROSS (11px ~G1)",      "addr": 0x0AEE, "prefix": 0xE0, "to_mask": 0x10, "typ": "T", "can11": None,
                    "fis_tpl": b"KW    \xbbC",    "fis_pos": 5, "fis_dec": False, "fis_style": "big",
                    "bc_tpl":  b"Z\x25\x25\x25\x25\x01\x10~G0", "bc_pos": 4},
    "speed_big":   {"titel": "Echt-Tempo GROSS (11px ~G1)",       "addr": "vSP",  "prefix": 0xA0, "to_mask": 0x00, "typ": "S", "can11": None,
                    "fis_tpl": b"    KM/H",       "fis_pos": 2, "fis_dec": False, "fis_style": "big",
                    "bc_tpl":  b"Z\x25\x25\x25\x25\x25\x0b~G0", "bc_pos": 5},
    "gra_big":     {"titel": "Tempomat / GRA GROSS (11px ~G1)",   "addr": "vGS",  "prefix": 0xF0, "to_mask": 0x00, "typ": "G", "can11": None,
                    "fis_tpl": b"SET     ",       "fis_pos": 6, "fis_dec": False, "fis_style": "big",
                    "bc_tpl":  b"Z\x25\x25\x25\x25\x25\x0b~G0", "bc_pos": 5},
    "boost_big":   {"titel": "Ladedruck GROSS (11px ~G1)",        "addr": 0x0AEB, "prefix": 0xF0, "to_mask": 0x08, "typ": "B", "can11": 0xB1,
                    "fis_tpl": b"     BAR",       "fis_pos": 3, "fis_dec": True,  "fis_style": "big",
                    "bc_tpl":  b"Z\x25\x25\x25\x25\x25\x25~G0", "bc_pos": 6},
    # Font 3 (~G3, 6x7): 0x3A=100%-Vollblock (42/42 px), 0x09=1-px-Grundlinie -> 8 Segmente = 48 px, ~G0 im Template!
    "bar_boost":   {"titel": "Ladedruck-Balken (Live ~G3)",       "addr": 0x0AEB, "prefix": 0xF0, "to_mask": 0x08, "typ": "B", "can11": 0xB1,
                    "fis_tpl": b"     BAR",       "fis_pos": 3, "fis_dec": False, "fis_style": "bar",
                    "bc_tpl":  b"       ~G0",     "bc_pos": 1},
    "bar_load":    {"titel": "Motorlast-Balken (Live ~G3)",       "addr": 0x0AF1, "prefix": 0xF0, "to_mask": 0x20, "typ": "L", "can11": None,
                    "fis_tpl": b"LAST   %",       "fis_pos": 6, "fis_dec": False, "fis_style": "bar",
                    "bc_tpl":  b"       ~G0",     "bc_pos": 0},
    "bar_pedal":   {"titel": "Gaspedal-Balken (Live ~G3)",        "addr": 0x1B3B, "prefix": 0xC0, "to_mask": 0x20, "typ": "L", "can11": None,
                    "fis_tpl": b"GAS    %",       "fis_pos": 6, "fis_dec": False, "fis_style": "bar",
                    "bc_tpl":  b"       ~G0",     "bc_pos": 0},
    "bar_rpm":     {"titel": "Drehzahl-Balken (Live ~G3)",        "addr": 0x0AF3, "prefix": 0xF0, "to_mask": 0x20, "typ": "R", "can11": None,
                    "fis_tpl": b"RPM     ",       "fis_pos": 6, "fis_dec": False, "fis_style": "bar",
                    "bc_tpl":  b"       ~G0",     "bc_pos": 0},
    "bar_oil":     {"titel": "Oeltemp-Balken (50-140 C, ~G3)",    "addr": 0x0CD8, "prefix": 0x00, "to_mask": 0x00, "typ": "O", "can11": None,
                    "fis_tpl": b"\x99L    \xbbC", "fis_pos": 5, "fis_dec": False, "fis_style": "bar",
                    "bc_tpl":  b"       ~G0",     "bc_pos": 2},
}

# Standard-Seiten fuer Tages-km-Display und einzeiliges FIS (ohne fis_bc-spezifische ~G1/~G3-Seiten)
STD_DISPLAY_PAGE_KEYS = [k for k, v in DISPLAY_PAGES.items() if v.get("fis_style", "std") == "std"]

FIS_TARGETS = {
    "aus":          "Aus (Werte im kleinen Tages-km-Display rechts)",
    "fis_bc":       "FIS Bordcomputer-Seiten (2-zeilig, Wischerhebel = blaettern, 1-3 Seiten)",
    "fis_unten":    "FIS unten (Ganganzeige-Zeile, Voll-FIS 931 B / 930 N)",
    "fis_unten_3l": "FIS unten + 3L S/R/N/E-Startseite (Automatik / 1.2 TDI)",
    "fis_oben":     "FIS oben (Radiofeld, Voll-FIS 931 B / 930 N - Warnungen haben Vorrang)",
    "fis_klein":    "Kleines FIS (Temperaturfenster, 900 M D06)",
}

# Verifizierte Block-1-FIS-Coprozessor-Patches je Tacho-Variante (EEPROM 0x32A -> UART0 obj 0x51-0x5B -> FIS-RAM $11D8+):
# - 931b_d04: behaelt Werkspatch 1 (B0:$85DA -> JMP $11DC) + 2 Zellen (B2:$9056..$9057 -> $11E4)
# - 930n_d06: behaelt 930N-Werkspatch 1 (B0:$DAA8/$D97E) + 2 Zellen (B2:$9056..$9057 -> $11DC)
# - 900m_d06: B2:$9056..$9057 -> $11DC + B3:$5BDE=00 (+ optional B1:$83C7=$1263 fuer L/100 km Redraw!)
FIS_BLOCK1_PATCHES = {
    "fis_bc": bytes.fromhex(
        "65169a00adaa02291b4cdd8548ac3b02ad7512c905b0158c7512ed3b02c903f007c9fbd023a9052c"
        "a9058016c000f018c001d0091ac9069009a90080053ac904f0039c3b028d7512a9201c5b03f038ad"
        "a312cd7512d030ac5909b92008c90ed02668a012b99012992e0a8810f79c2d0ba93f8d2f0bada212"
        "8d2e0b690a8d300ba9308500a906606820b196ac2e0bc033d00aac7512c00590039c300a60000085"
        "da4c0085dbdc0085dc11029056e402905711003f"
    ),
    "fis_unten": bytes.fromhex(
        "89168a00adaa02291b4cdd8520b19648a9201c5b03f02da50048ad9012d016ad6412f01d9c64129c"
        "4c0464006401a91020d394800c64006401a9108d6412202192688500ad2e0af03cad2e0bc919b035"
        "ad6412f032ac5409c028b02bd92008d026ad300bc919d01fdaa200ad6512f002a202a0ffc8bd9012"
        "992e0af003e880f41a8d6512fa68609c651280f900000085da4c0085dbdc0085dc11029056e40290"
        "5711003f"
    ),
    "fis_oben": bytes.fromhex(
        "70169200adaa02291b4cdd8520b19648a9201c5b03f02ea50048ad9012d015ad6c12f01e9c6c12a9"
        "fe85006401a91c20d394800ea9fe85006401a91c8d6c12202192688500ad2e0af043ad2e0bc919b0"
        "3cad6c12f039ac5409c028b032d92008d02db94808c9fed026ad300bc918d01fdaa200ad6d12f002"
        "a202a0ffc8bd9012992e0af003e880f41a8d6d12fa68609c6d1280f900000085da4c0085dbdc0085"
        "dc11029056e402905711003f"
    ),
    "fis_klein": bytes.fromhex(
        "97169a00adaa02291b4cdd85ad7312d007a9201c5b03d01b9c731220b196ac7412f00fac2e0af00a"
        "ac2e0bc04b90039c2e0a60daa200ad9012d029ad7412f0219c74129c9212a97e8d9012ac5a09c028"
        "b008b9c008090899c008a9010cf207800ffa80b4ad7412f002a202a9018d74128d7312a0ffc8bd90"
        "12992e0af003e880f4fa9c2d0ba94c8d2e0ba93f8d2f0ba9578d300ba9308500a906600000000085"
        "da4c0085dbdc0085dc11029056e402905711003f"
    ),
}
FIS_BLOCK1_PATCHES["fis_unten_3l"] = FIS_BLOCK1_PATCHES["fis_unten"]

FIS_BLOCK1_930N = {
    "fis_bc": bytes.fromhex(
        "4e169a0048ac3b02ad6d12c905b0158c6d12ed3b02c903f007c9fbd023a9052ca9058016c000f018"
        "c001d0091ac9069009a90080053ac904f0039c3b028d6d12a9201c5b03f038ada312cd6d12d030ac"
        "5909b92008c90ed02668a012b99012992e0a8810f79c2d0ba93f8d2f0bada2128d2e0b690a8d300b"
        "a9308500a906606820b196ac2e0bc033d00aac6d12c00590039c300a60006b6d2f687e58336500da"
        "a86e00daa91200d97e04029056dc02905711003f"
    ),
    "fis_unten": bytes.fromhex(
        "67169a00ad6b12d007a9201c5b03d01b9c6b1220b196ac6c12f00fac2e0af00aac2e0bc04b90039c"
        "2e0a60daa200ad9012d029ad6c12f0219c6c129c9212a97e8d9012ac5a09c028b008b9c008090899"
        "c008a9010cf207800ffa80b4ad6c12f002a202a9018d6c128d6b12a0ffc8bd9012992e0af003e880"
        "f4fa9c2d0ba94c8d2e0ba93f8d2f0ba9578d300ba9308500a9066000006b6d2f687e5833650000da"
        "a86d00daa91200d97e04029056dc02905711003f"
    ),
    "fis_oben": bytes.fromhex(
        "4116920020b19648a9201c5b03f02ea50048ad9012d015ad6412f01e9c6412a9fe85006401a91c20"
        "d394800ea9fe85006401a91c8d6412202192688500ad2e0af043ad2e0bc919b03cad6412f039ac54"
        "09c028b032d92008d02db94808c9fed026ad300bc918d01fdaa200ad6512f002a202a0ffc8bd9012"
        "992e0af003e880f41a8d6512fa68609c651280f900006b6d2f687e58336500daa86600daa91200d9"
        "7e04029056dc02905711003f"
    ),
}
FIS_BLOCK1_930N["fis_unten_3l"] = FIS_BLOCK1_930N["fis_unten"]
FIS_BLOCK1_930N["fis_klein"] = FIS_BLOCK1_930N["fis_unten"]

FIS_BLOCK1_900M = {
    "fis_bc": bytes.fromhex(
        "8d0e920048ac3b02ad6d12c905b0158c6d12ed3b02c903f007c9fbd023a9052ca9058016c000f018"
        "c001d0091ac9069009a90080053ac904f0039c3b028d6d12a9201c5b03f038ada312cd6d12d030ac"
        "5909b92008c90ed02668a012b99012992e0a8810f79c2d0ba93f8d2f0bada2128d2e0b690a8d300b"
        "a9308500a906606820b196ac2e0bc033d00aac6d12c00590039c300a6000029056dc02905711035b"
        "de00000f"
    ),
    "fis_bc_l100": bytes.fromhex(
        "a916940048ac3b02ad6212c905b0158c6212ed3b02c903f007c9fbd018a9052ca905800bc000f00d"
        "1ac9069002a9009c3b028d6212a9201c5b03f038ada312cd6212d030ac5909b92008c90ed02668a0"
        "12b99012992e0a8810f79c2d0ba93f8d2f0bada2128d2e0b690a8d300ba9308500a906606820b196"
        "ac2e0bc033d00aac6212c00590039c300a60004ea1129005a90d2073884c1b80029056dc02905711"
        "035bde000183c7630183c812003f"
    ),
    "fis_unten": bytes.fromhex(
        "a10e820020b19648a9201c5b03f02da50048ad9012d016ad5c12f01d9c5c129c4c0464006401a910"
        "20d394800c64006401a9108d5c12202192688500ad2e0af03cad2e0bc919b035ad5c12f032ac5409"
        "c028b02bd92008d026ad300bc919d01fdaa200ad5d12f002a202a0ffc8bd9012992e0af003e880f4"
        "1a8d5d12fa68609c5d1280f90000029056dc02905711035bde00000f"
    ),
    "fis_oben": bytes.fromhex(
        "880e8a0020b19648a9201c5b03f02ea50048ad9012d015ad6412f01e9c6412a9fe85006401a91c20"
        "d394800ea9fe85006401a91c8d6412202192688500ad2e0af043ad2e0bc919b03cad6412f039ac54"
        "09c028b032d92008d02db94808c9fed026ad300bc918d01fdaa200ad6512f002a202a0ffc8bd9012"
        "992e0af003e880f41a8d6512fa68609c651280f90000029056dc02905711035bde00000f"
    ),
    "fis_klein": FIS_BLOCK1_PATCHES["fis_klein"],
}
FIS_BLOCK1_900M["fis_unten_3l"] = FIS_BLOCK1_900M["fis_unten"]


def _select_fis_block1(eeprom_data: bytes, fis_target: str, bc_page_count: int = 1) -> bytes:
    """Waehlt den passenden verifizierten Block-1-FIS-Patch fuer 931 B / 930 N / 900 M und passt BC-Seitenzahl an."""
    var = vdo_a2.detect_fis_variant(eeprom_data)
    if var == "930n_d06":
        raw = FIS_BLOCK1_930N[fis_target]
    elif var == "900m_d06":
        if fis_target == "fis_bc" and vdo_a2.get_kleines_fis_verbrauch(eeprom_data):
            raw = FIS_BLOCK1_900M["fis_bc_l100"]
        else:
            raw = FIS_BLOCK1_900M[fis_target]
    else:
        raw = FIS_BLOCK1_PATCHES[fis_target]
    if fis_target == "fis_bc" and bc_page_count > 1:
        n = max(1, min(3, int(bc_page_count)))
        b = bytearray(raw)
        # Seiten-Grenzen im Block-1-BC-Handler sicher per Opcode-Signatur patchen (931B, 930N, 900M & 900M+L100):
        #   Rueckwaerts-Eintritt: A9 05 2C A9 05 -> erstes 05 = 4+N (hoechste eigene Seite 5/6/7)
        #   Vorwaerts-Wrap:       1A C9 06       -> 06 = 5+N (Wrap zurueck auf Serien-Seite 0)
        p_lo = b.find(b"\xa9\x05\x2c\xa9\x05")
        p_hi = b.find(b"\x1a\xc9\x06")
        if p_lo >= 0 and p_hi >= 0:
            b[p_lo + 1] = 4 + n
            b[p_hi + 2] = 5 + n
            b[0] = vdo_a2.sw7300_record_checksum(bytes(b[1:]))
        return bytes(b)
    return raw


FIS_OBJ5B_BUF = 0x1119     # UART0-Pipe obj 0x5B ($1119-$112C = 20 B -> FIS $1290-$12A3)
FIS_OBJ5B_END = 0x1124     # Einzeilig (~C + 8 Zeichen + 0x00): ab $1124 frei nutzbar
FIS_OBJ5B_BC_END = 0x112D  # 2-zeilige BC-Seiten (~P0208 + 10 Zeichen + 0x00 + Y@$112B + Seite@$112C): volle 20 B!

STAGING_MODES = {
    "aus":     "Aus (kein Zeigerwischen)",
    "2z":      "2 Zeiger fest (Drehzahl + Tacho)",
    "4z":      "4 Zeiger fest (alle 4 Anzeigen)",
    "kanal19": "VCDS Kanal 19 live (0=Aus / 1=2Z / 2=4Z / 3=4Z+Licht)",
}

LIGHT_MODES = {
    "aus":     "Aus (Serien-Beleuchtung ueber Lichtschalter)",
    "kanal19": "Ueber VCDS Kanal 19 (aktiv bei 3xxxx)",
    "immer":   "Immer bei Zuendung EIN (Fade-In + Dauerlicht)",
}

GRA_DISPLAY_MODES = {
    "aus":           "Aus",
    "fis_mfa":       "Original-FIS MFA-Feld ($0C8C/$0C87 mit km/h-Symbol, 0 extra ROM-Zellen)",
    "trip_page":     "Als Seite in der Werte-Liste (Tages-km oder FIS)",
    "trip_auto":     "Auto-Einblendung bei GRA aktiv (im FIS wenn FIS aktiv, sonst Tages-km)",
    "outside_div10": "Experimentell: FIS-Aussentemp-Zeile (km/h / 10, z.B. 12.0 degC = 120)",
}

# 7-Segment-Nibble-Codes des Audi-A2-Tages-km-Displays ($9C/$9D/$9E)
LCD_CODE_MAP = {
    0x0: "0", 0x1: "1", 0x2: "2", 0x3: "3", 0x4: "4",
    0x5: "5", 0x6: "6", 0x7: "7", 0x8: "8", 0x9: "9",
    0xA: " ", 0xB: "-", 0xC: "A", 0xD: "E", 0xE: "F", 0xF: "P",
}


def encode_fis_text(text: str, width: int) -> bytes:
    """Kodiert UTF-8-Text (inkl. Oe/Ue/Grad) zentriert in exakt `width` Audi-FIS-Font-0-Bytes."""
    raw = []
    for ch in (text or "").upper():
        if ch == "Ö":
            raw.append(0x99)
        elif ch == "Ü":
            raw.append(0x9A)
        elif ch == "Ä":
            raw.append(0x8E)
        elif ch == "°":
            raw.append(0xBB)
        elif 0x20 <= ord(ch) < 0x7F:
            raw.append(ord(ch))
    raw = raw[:width]
    pad = width - len(raw)
    left = pad // 2
    right = pad - left
    return bytes([0x20] * left + raw + [0x20] * right)


def decode_fis_bytes(raw: bytes) -> str:
    """Dekodiert Audi-FIS-Zeichensatzbytes (Font 0, ~G1 11px-Grossschrift, ~G3 Live-Balken) zu lesbarem Text."""
    if not raw:
        return ""
    end = raw.find(0)
    b = raw[:end] if end >= 0 else raw
    # ~C~G1~Z ... ~G0 (11-px-Grossschrift aus FIS-ROM Bank 4 $C940)
    if b.startswith(b"~C~G1"):
        b = b[5:]
        if b.startswith(b"~Z"):
            b = b[2:]
        g0 = b.find(b"~G0")
        if g0 >= 0:
            b = b[:g0]
        out = []
        for c in b:
            if 0x1A <= c <= 0x23:
                out.append(chr(ord("0") + (c - 0x1A)))
            elif c == 0x17:
                out.append("-")
            elif c == 0x18:
                out.append(".")
            elif c == 0x01:
                out.append("°")
            elif c == 0x10:
                out.append("C")
            elif c == 0x0B:
                out.append(" km/h")
            elif c == 0x0C:
                out.append(" l/100")
            elif c == 0x25:
                continue
        return "".join(out)
    # ~C~G3 ... ~G0 (6x7-Balkenbloecke aus FIS-ROM Bank 4 $CF40)
    if b.startswith(b"~C~G3"):
        b = b[5:]
        g0 = b.find(b"~G0")
        if g0 >= 0:
            b = b[:g0]
        out = []
        for c in b:
            if c == 0x3A:
                out.append("█")
            elif c == 0x09:
                out.append("▁")
            elif c == 0x74:
                out.append(" ")
        return "".join(out)
    if b.startswith(b"~C"):
        b = b[2:]
    elif b.startswith(b"~P") and len(b) >= 6:
        b = b[6:]
    out = []
    for c in b:
        if c == 0x99:
            out.append("Ö")
        elif c == 0x9A:
            out.append("Ü")
        elif c == 0x8E:
            out.append("Ä")
        elif c == 0xBB:
            out.append("°")
        elif 0x20 <= c < 0x7F:
            out.append(chr(c))
    return "".join(out)


@dataclass
class PatchConfig:
    staging_mode: str = "kanal19"          # aus | 2z | 4z | kanal19
    kanal19_start: int = 3                 # 0..3 (wird bei kanal19 in EEPROM 0x01DE gesetzt)
    up_ticks: int = 0x28                   # 0x10..0x60 (~0,32..1,92 s)
    sweep_pause_ms: int = 0                # 0..2000 ms Pause am Skalenende vor Ruecklauf
    sweep_lamps: bool = False              # Kontrollleuchten beim Sweep (IPC ch=2 cmd=0x0F [0x95, 0xFF, 0xFF])
    targets: tuple = vdo_a2.STAGING_A2_TARGETS  # (rpm, tank, temp, tacho)

    light_mode: str = "kanal19"            # aus | kanal19 | immer
    goodbye_fade: bool = True              # Sanftes Abblenden bei Zuendung AUS
    warmup_dim: bool = False               # Zeiger gedimmt bis Oeltemp erreicht
    warmup_temp_c: int = 75                # 50..100 degC
    shift_light: bool = False              # Schaltblitz auf Zeigerbeleuchtung
    shift_rpm: int = 6000                  # 3000..7500 /min

    oil_on_temp_needle: bool = False       # Analoge Temp-Nadel zeigt Oeltemp (ab min_c, Wasser>105 -> Sicherheit!)
    oil_needle_min_c: int = 70             # 55..90 degC

    fis_target: str = "aus"                # aus | fis_bc | fis_unten | fis_unten_3l | fis_oben | fis_klein
    bc_pages: list = field(default_factory=list)  # Bis 3 Paare [(oben_key, unten_key), ...] fuer fis_bc (Wischerhebel!)
    fis_boot_text: str = ""                # Optionaler FIS-Begruessungstext bei Zuendung EIN (bei fis_bc: 'Zeile1|Zeile2')
    fis_boot_sec: int = 4                  # Anzeigedauer des Begruessungstextes in Sekunden (1..8 s)
    gra_display: str = "aus"               # aus | fis_mfa | trip_page | trip_auto | outside_div10
    gra_show_standby: bool = True          # SET+ON (zeigt gespeicherte GRA-Geschwindigkeit auch im Standby!)
    pages: list = field(default_factory=list)  # Reihenfolge der Anzeigeseiten (km-Display oder einzeiliges FIS)
    peak_hold: bool = False                # Langer Tastendruck = Maximalwert (nur Tages-km-Display)
    oil_warn: bool = False                 # Oeltemp-Warnung (nur Tages-km-Display)
    oil_warn_c: int = 130                  # 105..150 degC


# --------------------------------------------------------------------------- 65C02 Mini-Assembler (2-Pass)

_OPS = {
    "LDA#": (0xA9, 1), "LDX#": (0xA2, 1), "LDY#": (0xA0, 1),
    "LDAz": (0xA5, 1), "LDXz": (0xA6, 1), "LDYz": (0xA4, 1),
    "LDAa": (0xAD, 2), "LDXa": (0xAE, 2), "LDYa": (0xAC, 2),
    "LDAax": (0xBD, 2), "LDAay": (0xB9, 2), "LDAi": (0xB2, 1),
    "STAz": (0x85, 1), "STXz": (0x86, 1), "STYz": (0x84, 1),
    "STAzx": (0x95, 1), "STAa": (0x8D, 2), "STXa": (0x8E, 2), "STYa": (0x8C, 2),
    "STAax": (0x9D, 2), "STAay": (0x99, 2),
    "STZz": (0x64, 1), "STZzx": (0x74, 1), "STZa": (0x9C, 2), "STZax": (0x9E, 2),
    "AND#": (0x29, 1), "ANDz": (0x25, 1), "ANDa": (0x2D, 2),
    "ORA#": (0x09, 1), "ORAz": (0x05, 1), "ORAa": (0x0D, 2),
    "EOR#": (0x49, 1),
    "CMP#": (0xC9, 1), "CMPz": (0xC5, 1), "CMPa": (0xCD, 2), "CMPax": (0xDD, 2),
    "CPX#": (0xE0, 1), "CPXz": (0xE4, 1), "CPXa": (0xEC, 2), "CPY#": (0xC0, 1),
    "ADC#": (0x69, 1), "ADCz": (0x65, 1), "ADCa": (0x6D, 2),
    "SBC#": (0xE9, 1), "SBCz": (0xE5, 1), "SBCa": (0xED, 2),
    "BIT#": (0x89, 1), "BITz": (0x24, 1), "BITa": (0x2C, 2),
    "TSBz": (0x04, 1), "TRBz": (0x14, 1), "TSBa": (0x0C, 2), "TRBa": (0x1C, 2),
    "INCz": (0xE6, 1), "DECz": (0xC6, 1), "INCa": (0xEE, 2), "DECa": (0xCE, 2),
    "ASLz": (0x06, 1), "ROLz": (0x26, 1), "LSRz": (0x46, 1), "RORz": (0x66, 1),
    "ROLa": (0x2E, 2), "LSRa": (0x4E, 2),
    "ASL": (0x0A, 0), "ROL": (0x2A, 0), "LSR": (0x4A, 0), "ROR": (0x6A, 0),
    "INA": (0x1A, 0), "DEA": (0x3A, 0), "INX": (0xE8, 0), "DEX": (0xCA, 0),
    "INY": (0xC8, 0), "DEY": (0x88, 0),
    "TAX": (0xAA, 0), "TXA": (0x8A, 0), "TAY": (0xA8, 0), "TYA": (0x98, 0),
    "CLC": (0x18, 0), "SEC": (0x38, 0), "NOP": (0xEA, 0), "RTS": (0x60, 0),
    "PHA": (0x48, 0), "PLA": (0x68, 0), "PHX": (0xDA, 0), "PLX": (0xFA, 0),
    "PHY": (0x5A, 0), "PLY": (0x7A, 0), "PHP": (0x08, 0), "PLP": (0x28, 0),
    "JSR": (0x20, 2), "JMP": (0x4C, 2),
    "BEQ": (0xF0, "r"), "BNE": (0xD0, "r"), "BCC": (0x90, "r"), "BCS": (0xB0, "r"),
    "BMI": (0x30, "r"), "BPL": (0x10, "r"), "BRA": (0x80, "r"), "BVS": (0x70, "r"), "BVC": (0x50, "r"),
    "DB": (0x00, "db"), "DW": (0x00, "dw"),
}


def _parse_expr(tok: str, labels: dict, pc: int, final: bool) -> int:
    s = tok.strip()
    byte_sel = None
    if s.startswith("<"):
        byte_sel = "lo"; s = s[1:].strip()
    elif s.startswith(">"):
        byte_sel = "hi"; s = s[1:].strip()
    if s.startswith("$"):
        val = int(s[1:], 16)
    elif s[0].isdigit() or (s[0] == "-" and len(s) > 1 and s[1].isdigit()):
        val = int(s, 0)
    else:
        delta = 0
        if "+" in s:
            s, d = s.split("+", 1)
            delta = int(d, 0)
        elif "-" in s:
            s, d = s.split("-", 1)
            delta = -int(d, 0)
        if s in labels:
            val = labels[s] + delta
        elif final:
            raise ValueError(f"Unbekannte ASM-Marke '{s}'")
        else:
            val = pc + delta
    if byte_sel == "lo":
        return val & 0xFF
    if byte_sel == "hi":
        return (val >> 8) & 0xFF
    return val


def _assemble_chunk(lines: list, base_pc: int, labels: dict, final: bool) -> bytes:
    pc = base_pc
    out = bytearray()
    for raw in lines:
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        if line.endswith(":"):
            labels[line[:-1].strip()] = pc
            continue
        parts = line.split(None, 1)
        mn = parts[0]
        arg = parts[1].strip() if len(parts) > 1 else None
        if mn not in _OPS:
            raise ValueError(f"Unbekannter 65C02-Befehl '{mn}'")
        opc, mode = _OPS[mn]
        if mode == 0:
            out.append(opc)
            pc += 1
        elif mode == "db":
            v = _parse_expr(arg, labels, pc, final)
            out.append(v & 0xFF)
            pc += 1
        elif mode == "dw":
            v = _parse_expr(arg, labels, pc, final)
            out.extend((v & 0xFF, (v >> 8) & 0xFF))
            pc += 2
        elif mode == 1:
            v = _parse_expr(arg, labels, pc, final)
            out.extend((opc, v & 0xFF))
            pc += 2
        elif mode == 2:
            v = _parse_expr(arg, labels, pc, final)
            out.extend((opc, v & 0xFF, (v >> 8) & 0xFF))
            pc += 3
        elif mode == "r":
            v = _parse_expr(arg, labels, pc, final)
            rel = v - (pc + 2)
            if final and not (-128 <= rel <= 127):
                raise ValueError(f"Sprung '{arg}' ausserhalb 65C02-Reichweite ({rel} Bytes)")
            out.extend((opc, rel & 0xFF))
            pc += 2
    return bytes(out)


# --------------------------------------------------------------------------- Modularer Patch-Compiler

def _effective_bc_rows(cfg: PatchConfig) -> list:
    """Liefert die flache Zeilenliste [(top, bot), ...] fuer 1..3 zweizeilige FIS-Bordcomputer-Seiten."""
    out = []
    for pair in list(cfg.bc_pages or [])[:3]:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        t = pair[0] if pair[0] in DISPLAY_PAGES else ""
        b = pair[1] if pair[1] in DISPLAY_PAGES else ""
        if t or b:
            out.append((t, b))
    return out


def _effective_pages(cfg: PatchConfig) -> list:
    if cfg.fis_target == "fis_bc":
        # Flache Liste aller Zeilen (2 pro Seite; leere Zeile als "" fuer Leerzeile)
        rows = []
        for t, b in _effective_bc_rows(cfg):
            rows.extend((t, b))
        return rows
    pages = [p for p in cfg.pages if p in DISPLAY_PAGES]
    if cfg.gra_display in ("trip_page", "trip_auto") and "gra" not in pages:
        pages.append("gra")
    return pages


def estimate_budget(eeprom_data: bytes, cfg: PatchConfig) -> dict:
    """Prueft Konfiguration & berechnet exakt benoetigte ROM-Zellen und RAM-Bytes (auch bei Ueberschreitung)."""
    try:
        res = build_custom_patch(eeprom_data, cfg, verify=False, allow_overflow=True)
        ok = (res["frei"] >= 0) and (len(res["combined"]) <= vdo_a2.PATCH_AREA_LEN) and (res["slots"] <= 6)
        err = ""
        if res["slots"] > 6:
            err = f"Zu viele Hardware-ROM-Zellen ({res['slots']}/6)"
        elif res["frei"] < 0:
            err = f"RAM-Platz ueberschritten ({res['belegt']}/{res['gesamt']} B, {-res['frei']} B zu gross) - bitte 1-2 Optionen abwaehlen"
        elif len(res["combined"]) > vdo_a2.PATCH_AREA_LEN:
            err = f"Patch ({len(res['combined'])} B) ueberschreitet ROM-Loader-Fenster {vdo_a2.PATCH_AREA_LEN} B"
        return {
            "ok": ok, "fehler": err,
            "slots": res["slots"], "slots_max": 6,
            "belegt": res["belegt"], "gesamt": res["gesamt"], "frei": res["frei"],
            "hat_werkspatch": res["hat_werkspatch"],
        }
    except Exception as e:
        return {
            "ok": False, "fehler": str(e),
            "slots": 0, "slots_max": 6, "belegt": 0, "gesamt": 578, "frei": 0,
            "hat_werkspatch": False,
        }


def build_custom_patch(eeprom_data: bytes, cfg: PatchConfig, verify: bool = True,
                       allow_overflow: bool = False) -> dict:
    """Baut den modularen 65C02-Patch fuer ein 2048-Byte-Audi-A2-VDO-EEPROM inkl. optionalem 65C02-Selbsttest."""
    vdo_a2._check_len(eeprom_data)

    if cfg.staging_mode not in STAGING_MODES:
        raise ValueError(f"Unbekannter staging_mode '{cfg.staging_mode}'")
    if cfg.light_mode not in LIGHT_MODES:
        raise ValueError(f"Unbekannter light_mode '{cfg.light_mode}'")
    if cfg.gra_display not in GRA_DISPLAY_MODES:
        raise ValueError(f"Unbekannter gra_display '{cfg.gra_display}'")
    if cfg.fis_target not in FIS_TARGETS:
        raise ValueError(f"Unbekanntes fis_target '{cfg.fis_target}'")
    if not (0x10 <= int(cfg.up_ticks) <= 0x60):
        raise ValueError("up_ticks muss zwischen 0x10 und 0x60 liegen")
    if len(cfg.targets) != 4:
        raise ValueError("targets braucht exakt 4 Werte (RPM, Tank, Temp, Tacho)")
    t_vals = [int(v) for v in cfg.targets]
    for v in t_vals:
        if not (0 <= v <= 0x1200):
            raise ValueError(f"Ziel-Schrittwert {v} ausserhalb 0..4608")

    pages = _effective_pages(cfg)
    non_empty_pages = [p for p in pages if p]
    can11_vals = {DISPLAY_PAGES[p]["can11"] for p in non_empty_pages if DISPLAY_PAGES[p]["can11"] is not None}
    if len(can11_vals) > 1:
        raise ValueError("Ansaugluft (0x380) und Ladedruck (0x588) teilen sich CAN-Slot 11 - bitte nur eins waehlen")
    need_can11 = next(iter(can11_vals), None)
    if need_can11 is not None and (eeprom_data[0x29] & 0x80):
        raise ValueError("CAN-Slot 11 wird laut EEPROM 0x29 Bit 7 bereits genutzt (Allrad) - Ansaugluft/Ladedruck nicht moeglich")

    use_fis = (cfg.fis_target != "aus")
    use_fis_bc = (cfg.fis_target == "fis_bc")
    bc_pairs = _effective_bc_rows(cfg) if use_fis_bc else []
    use_fis_boot = bool(use_fis and (cfg.fis_boot_text or "").strip())
    use_sweep_lamps = bool(cfg.sweep_lamps and cfg.staging_mode != "aus")
    need_stepper = (cfg.staging_mode != "aus") or cfg.oil_on_temp_needle
    need_light = (cfg.light_mode != "aus") or cfg.shift_light or cfg.warmup_dim
    need_gra_mfa = (cfg.gra_display == "fis_mfa")
    need_gra = (cfg.gra_display not in ("aus", "fis_mfa")) or any(p in ("gra", "gra_big") for p in non_empty_pages)
    need_disp_pages = len(non_empty_pages) > 0
    if use_fis_bc and not bc_pairs:
        raise ValueError("Fuer FIS-Bordcomputer-Seiten (2-zeilig) bitte mindestens eine Seite mit Wert belegen")
    if use_fis and not use_fis_bc and not need_disp_pages:
        raise ValueError("Fuer die native FIS-Anzeige bitte mindestens eine Messseite oder Tempomat (GRA) waehlen")
    need_display_hook = need_disp_pages or need_light or need_gra or need_gra_mfa or use_sweep_lamps

    if not need_stepper and not need_display_hook:
        raise ValueError("Mindestens eine Funktion (Staging, Beleuchtung, Tempomat, Oel-Nadel oder Display-Seite) waehlen")

    # Vorhandene Werks-Patches in 0x32A-0x585 erkennen (Block 1 + Block 2 FP2 bleiben erhalten!)
    area = eeprom_data[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN]
    parsed = vdo_a2.parse_sw7300_slot(area)
    has_fp1 = parsed["ok"] and parsed["block1"]["status"] == "ok" and len(parsed["block1"]["raw"]) >= 26
    has_fp2 = (parsed["ok"] and parsed["block2"]["status"] == "ok"
               and any(addr == vdo_a2.FACTORY_PATCH_2_HOOK for _, addr, _ in parsed["block2"]["patches"]))
    keep_fp = has_fp1 and has_fp2

    fis_var = vdo_a2.detect_fis_variant(eeprom_data)
    if use_fis:
        b1_raw = _select_fis_block1(eeprom_data, cfg.fis_target, bc_page_count=max(1, len(bc_pairs)))
    else:
        default_fp1 = vdo_a2.FACTORY_PATCH_1_930N if fis_var == "930n_d06" else vdo_a2.FACTORY_PATCH_1_A2
        b1_raw = parsed["block1"]["raw"][:26] if (keep_fp and len(parsed["block1"]["raw"]) == 26) else (
            default_fp1 if keep_fp else b"\x00\x00\x00\x00"
        )
    obj5b_end = FIS_OBJ5B_BC_END if use_fis_bc else FIS_OBJ5B_END
    b2_ram_start = vdo_a2.SW7300_RAM_BASE + len(b1_raw)
    b2_code_ram = b2_ram_start + 4
    fp2_fits_before_5b = (b2_code_ram + len(vdo_a2.FACTORY_PATCH_2_CODE) <= FIS_OBJ5B_BUF)
    fp2_prefix = (vdo_a2.FACTORY_PATCH_2_CODE if (keep_fp and (not use_fis or fp2_fits_before_5b)) else b"")
    fp2_as_chunk = bool(keep_fp and use_fis and not fp2_fits_before_5b)
    l0 = b2_code_ram + len(fp2_prefix)

    # ROM-Patch-Zellen planen (max. 6 Hardware-Zellen! FP2-Zieladresse wird nach dem 3-Pass-Assembly gesetzt)
    patches = []
    if keep_fp:
        patches.extend([
            (0x00, vdo_a2.FACTORY_PATCH_2_HOOK, 0x4C),
            (0x00, vdo_a2.FACTORY_PATCH_2_HOOK + 1, b2_code_ram & 0xFF),
            (0x00, vdo_a2.FACTORY_PATCH_2_HOOK + 2, (b2_code_ram >> 8) & 0xFF),
        ])
    if need_stepper:
        patches.append((0x00, HOOK_STEPPER_HI, 0x11))
    if need_display_hook:
        patches.append((0x00, HOOK_DISPLAY_HI, 0x11))
    if need_can11 is not None:
        patches.append((0x00, HOOK_CAN_SLOT11, need_can11))
    if len(patches) > 6:
        raise ValueError(f"Zu viele Hardware-ROM-Zellen ({len(patches)} > 6)")

    # Laufzeit-Variablen von oben ab $12BD nach unten (werden bei Zuendung AUS auf 0 gesetzt)
    labels = {}
    v_ptr = RAM_PATCH_TOP
    def _var(name, count=1):
        nonlocal v_ptr
        v_ptr -= count
        labels[name] = v_ptr
        return v_ptr

    # Nur bei Kl.15 AUS zu loeschende Merker (vAN .. v_clear_end):
    use_peak = cfg.peak_hold and need_disp_pages and (not use_fis)
    use_oil_warn = cfg.oil_warn and ("oil" in non_empty_pages) and (not use_fis)
    use_tempo = any(p in ("speed", "speed_big") for p in non_empty_pages)
    use_cons = ("consumption" in non_empty_pages)
    use_rf = need_disp_pages or cfg.shift_light
    if need_disp_pages:
        if not use_fis_bc:
            _var("vPR")    # Tastendruck-Zaehler (bei fis_bc blaettert der Wischerhebel im FIS!)
        _var("vMD")        # Aktuelle Anzeigeseite (bzw. Zeilenindex 0..2*N-1 bei fis_bc)
    if use_fis_boot:
        _var("vBT")        # Boot-Begruessungstext-Zaehler (0 bei Kl.15 AUS -> laeuft bei jedem Start neu!)
    if use_rf:
        _var("vRF")    # Refresh-/Blink-Zaehler
    if use_oil_warn:
        _var("vWN")    # Oelwarn-Status (Bit 0=aktiv, Bit 7=Blinkphase)
    if use_tempo:
        _var("vSP")    # Digital-Tempo in km/h (0..255)
    if use_cons:
        _var("vVV")    # Verbrauch in 0,1 l/h (0..254 = 0.0..25.4 l/h)
        _var("vVC")    # 147-Tick-Zaehler (~1,15 s)
        _var("vVL")    # Vorheriger Kraftstoffzaehler $4D Lo
        _var("vVH")    # Vorheriger Kraftstoffzaehler $4E Hi
    if need_gra:
        _var("vGS")    # GRA-Sollgeschwindigkeit in km/h (0xFF=inaktiv -> direkt kompatibel mit p_inv!)
        _var("vGF")    # GRA-Status: 0=Aus, 1=SET aktiv, 2=ON Standby (gespeichert)
        if cfg.gra_display == "outside_div10":
            _var("vOT")  # Gesicherte echte Aussentemperatur ($0C85)
    if use_peak:
        _var("vMX", len(pages))
    clear_end = RAM_PATCH_TOP
    clear_cnt = clear_end - v_ptr
    labels["vAN"] = v_ptr
    # vLP (aktueller Licht-PWM-Wert fuer Goodbye-Fade-Out) liegt UNTER vAN, damit es bei Kl.15 AUS sanft ausdimmt!
    if need_light:
        _var("vLP")
    var_bottom = v_ptr

    # --- Bausteine (Chunks) erzeugen ---
    chunks = []  # Liste aus (name, lines_list)
    if fp2_as_chunk:
        chunks.append(("FP2", ["FP2:"] + [f"DB ${b:02X}" for b in vdo_a2.FACTORY_PATCH_2_CODE]))

    # 1) Haupt-Display-/Licht-/GRA-Einstieg (fest bei $114B wenn need_display_hook aktiv)
    if need_display_hook:
        m = ["D:"]
        if need_disp_pages and not use_fis:
            m += ["LDA# $01", "TSBa $0280"]
        if use_sweep_lamps:
            m += ["JSR la"]
        m += ["BITz $63", "BVS d_on"]
        # --- Zuendung AUS ---
        if clear_cnt == 1:
            m += ["STZa vAN"]
        elif clear_cnt == 2:
            m += ["STZa vAN", "STZa vAN+1"]
        elif clear_cnt > 2:
            m += [f"LDX# {clear_cnt - 1}", "d_cl:", "STZax vAN", "DEX", "BPL d_cl"]
        if need_gra and not (use_fis and cfg.gra_display == "trip_auto"):
            m += ["LDA# $FF", "STAa vGS"]
        if use_fis and not use_fis_bc:
            m += ["JSR f_ov"]  # vMD ist bereits 0 -> f_ov loescht $1119 und sendet 1x obj 0x5B AUS!
        if need_light:
            m += ["JSR l_off"]
        m += ["JMP $AA4B", "d_on:"]

        # --- Zuendung EIN ---
        if need_light:
            m += ["JSR l_run"]
        if use_tempo:
            m += ["JSR sp_u"]
            chunks.append(("sp_u", [
                "sp_u:", "LDAa $0329", "STAz $08", "LDAa $0328", "LDX# $04",
                "sp_l:", "ASL", "ROLz $08", "DEX", "BNE sp_l",
                "LDAz $08", "STAa vSP", "RTS",
            ]))
        if use_cons:
            m += ["JSR vv_u"]
            chunks.append(("vv_u", [
                "vv_u:", "INCa vVC", "BNE vv_r", "LDA# 109", "STAa vVC",
                "LDAz $4D", "TAX", "SEC", "SBCa vVL", "STAz $08",
                "LDAz $4E", "TAY", "SBCa vVH", "STXa vVL", "STYa vVH",
                "CMP# $1F", "BCC vv_k", "LDA# $FE", "BRA vv_s",
                "vv_k:", "LDX# $03", "vv_l:", "ASLz $08", "ROL", "DEX", "BNE vv_l",
                "vv_s:", "STAa vVV", "vv_r:", "RTS",
            ]))
        if need_gra_mfa:
            m += ["JSR tgr"]
            chunks.append(("tgr", [
                "tgr:",
                "LDAa $0AFF", "AND# $10", "BNE tg_a",
                "LDAa $1B4A", "BEQ tg_a", "CMP# $C8", "BCS tg_a",
                "STAz $08", "LSR", "LSR", "LSR", "ADCz $08", "ROR", "LSR", "ADCz $08",
                "STAa $0C8C", "STZa $0C8D",
                "LDA# $02", "TSBa $0C87", "LDA# $01", "TRBa $0C87", "RTS",
                "tg_a:", "LDAa $0C85", "STAz $02", "JMP $A406",
            ]))
        if need_gra:
            m += ["JSR gra_u"]
        if not need_disp_pages:
            m += ["JMP $AA4B"]
        elif use_fis_bc:
            # 2-zeilige FIS-Bordcomputer-Seiten: Wischerhebel blaettert im FIS ($023B), Haupt-MCU sendet reihum Zeilen!
            m += [
                "DECa vRF", "BPL bc_nr", "LDA# $07", "STAa vRF",
                "JSR f_ov",
                "bc_nr:", "JMP $AA4B",
            ]
        else:
            n_pg = len(pages)
            m += [
                "LDAa $0287", "AND# $04", "BEQ bt_r",
                "LDAa vPR", "BMI bt_g", "INCa vPR", "BPL bt_g",
            ]
            if not use_fis:
                m += ["LDAa vMD", f"BNE {'bt_u' if use_peak else 'bt_g'}"]
            m += [
                "JSR $A7A5", "BRA bt_u",
                "bt_r:",
                "LDAa vPR", "STZa vPR", "BEQ bt_g", "BMI bt_u",
                "DECa vMD", "BPL bt_u", f"LDA# {n_pg}", "STAa vMD",
                "bt_u:", "STZa vRF",
                "bt_g:",
                "DECa vRF", "BPL bt_nr", "LDA# $1F", "STAa vRF",
            ]
            if use_fis:
                m += ["JSR f_ov"]
            else:
                if use_oil_warn:
                    m += ["LDAa vWN", "EOR# $80", "STAa vWN"]
                m += ["LDA# $04", "TSBa $022A"]
            m += ["bt_nr:"]
            if use_peak:
                m += ["JSR mx_u"]
                chunks.append(("mx_u", [
                    "mx_u:", f"LDX# {n_pg - 1}", "mx_l:", "JSR get_v", "INA",
                    "CMPax vMX", "BCC mx_n", "STAax vMX",
                    "mx_n:", "DEX", "BPL mx_l", "RTS",
                ]))
            if use_oil_warn:
                oil_md = n_pg - pages.index("oil")
                w_hi = min(0xFC, max(0x80, int(cfg.oil_warn_c) + 60))
                w_lo = max(0x70, w_hi - 5)
                m += ["JSR ow_u"]
                chunks.append(("ow_u", [
                    "ow_u:", "LDAa $0CD8", "INA", f"CMP# {w_lo + 1}", "BCC ow_c",
                    f"CMP# {w_hi + 1}", "BCC ow_r",
                    "LDAa vWN", "LSR", "BCS ow_r", "INCa vWN",
                    f"LDA# {oil_md}", "STAa vMD", "RTS",
                    "ow_c:", "STZa vWN", "ow_r:", "RTS",
                ]))
            if use_fis:
                m += ["JMP $AA4B"]
            else:
                m += ["JSR $AA4B"]
                if cfg.gra_display == "trip_auto":
                    gra_md = n_pg - pages.index("gra")
                    m += ["LDAa vGF", "BEQ d_ng", f"LDX# {gra_md}", "JMP p_ov", "d_ng:"]
                m += ["LDXa vMD", "BEQ d_r0", "JMP p_ov", "d_r0:", "RTS"]
        chunks.append(("D", m))

        # --- Ultrakompakter FIS-Text-Formatierer (einzeilig 8 B @ $111B ODER 2-zeilige BC-Seiten 10 B @ $111F) ---
        if need_disp_pages and use_fis:
            if use_fis_bc:
                row_pages = list(pages)  # [p0_top, p0_bot, p1_top, p1_bot, ...] ("" = Leerzeile)
                n_rows = len(row_pages)
                txt_base = 0x111F
                tpl_len = 10
                has_fis_dec = any(p and DISPLAY_PAGES[p]["fis_dec"] for p in row_pages)
                has_fis_neg = any(p and DISPLAY_PAGES[p]["typ"] in ("O", "T", "X") and DISPLAY_PAGES[p].get("fis_style", "std") != "bar" for p in row_pages)
                has_fis_big = any(p and DISPLAY_PAGES[p].get("fis_style") == "big" for p in row_pages)
                has_fis_bar = any(p and DISPLAY_PAGES[p].get("fis_style") == "bar" for p in row_pages)
                has_fis_dyn_hdr = has_fis_big or has_fis_bar
                has_empty_row = any(not p for p in row_pages)

                def _fis_norm_typ(p):
                    if not p:
                        return "E"
                    t = DISPLAY_PAGES[p]["typ"]
                    return "S" if t in ("G", "V") else t

                present_types = []
                for p in row_pages:
                    if not p:
                        continue
                    t = _fis_norm_typ(p)
                    if t not in present_types:
                        present_types.append(t)

                fov = ["f_ov:"]
                if use_fis_boot:
                    bt_lim = max(4, min(60, int(cfg.fis_boot_sec) * 6))
                    bt_parts = (cfg.fis_boot_text or "").strip().split("|", 1)
                    bt_top = encode_fis_text(bt_parts[0], 10)
                    bt_bot = encode_fis_text(bt_parts[1] if len(bt_parts) > 1 else "", 10)
                    fov += [
                        "LDAa vBT", f"CMP# {bt_lim}", "BCS fb_live",
                        "INCa vBT", "LSR",
                        "LDY# $00", "LDA# $33", "BCC fb_bt0",
                        "LDY# $0A", "LDA# $3F",
                        "fb_bt0:", "STAa $112B", "LDA# $05", "STAa $112C",
                        "LDX# $00",
                        "fb_bcp:", "LDAay tBT", f"STAax ${txt_base:04X}", "INY", "INX", "CPX# $0A", "BNE fb_bcp",
                    ]
                    if has_fis_dyn_hdr:
                        fov += ["LDY# $04", "JSR f_hdr"]
                    fov += ["JMP fn_tx", "fb_live:"]
                    chunks.append(("tBT", ["tBT:"] + [f"DB ${b:02X}" for b in (bt_top + bt_bot)]))

                fov += [
                    "LDXa vMD",
                    "TXA", "INA", f"CMP# {n_rows}", "BCC fb_w", "LDA# $00",
                    "fb_w:", "STAa vMD",
                    "TXA", "LSR", "TAY", "LDA# $33", "BCC fb_ys", "LDA# $3F",
                    "fb_ys:", "STAa $112B",
                    "TYA", "CLC", "ADC# $05", "STAa $112C",
                    "LDAax tP", "STAz $0E",
                ]
                if has_fis_dyn_hdr:
                    # Kompakter 5-Byte-Header-Kopierer f_hdr ($1119='~' ist statisch -> spart 1 B pro Header!)
                    has_fis_std = any((not p) or DISPLAY_PAGES[p].get("fis_style", "std") == "std" for p in row_pages) or use_fis_boot
                    hdr_bytes = []
                    off_std = off_big = off_bar = 0
                    if has_fis_std:
                        off_std = len(hdr_bytes) + 4
                        hdr_bytes.extend(b"P0208")
                    if has_fis_big:
                        off_big = len(hdr_bytes) + 4
                        hdr_bytes.extend(b"C~G1~")
                    if has_fis_bar:
                        off_bar = len(hdr_bytes) + 4
                        hdr_bytes.extend(b"C~G3\x09")
                    chunks.append(("f_hdr", [
                        "f_hdr:", "PHX", "LDX# $04",
                        "fh_l:", "LDAay hHDR", "STAax $111A", "DEY", "DEX", "BPL fh_l",
                        "STZa $1129", "PLX", "RTS",
                        "hHDR:",
                    ] + [f"DB ${b:02X}" for b in hdr_bytes]))
                    if has_fis_std:
                        fov += [f"LDY# {off_std}"]
                        if has_fis_big:
                            fov += ["BITz $0E", "BVC fb_nbg", f"LDY# {off_big}", "fb_nbg:"]
                        if has_fis_bar:
                            fov += ["LDAz $0E", "AND# $20", "BEQ fb_hd", f"LDY# {off_bar}", "fb_hd:"]
                    elif has_fis_big and has_fis_bar:
                        fov += [f"LDY# {off_big}", "LDAz $0E", "AND# $20", "BEQ fb_hd", f"LDY# {off_bar}", "fb_hd:"]
                    elif has_fis_big:
                        fov += [f"LDY# {off_big}"]
                    else:
                        fov += [f"LDY# {off_bar}"]
                    fov += ["JSR f_hdr"]
                fov += [
                    "PHX",
                    # 10-Byte-Template tT[X*10] -> $111F..$1128
                    "TXA", "ASL", "STAz $08", "ASL", "ASL", "CLC", "ADCz $08", "TAY",
                    "LDX# $00",
                    "fo_cp:", "LDAay tT", f"STAax ${txt_base:04X}", "INY", "INX", f"CPX# {tpl_len}", "BNE fo_cp",
                    "PLX",
                    "fb_val:",
                ]
                if "gra" in row_pages and cfg.gra_show_standby:
                    for g_idx, gp in enumerate(row_pages):
                        if gp == "gra":
                            fov += [
                                f"CPX# {g_idx}", f"BNE fo_ng{g_idx}",
                                "LDAa vGF", "CMP# $02", f"BNE fo_ng{g_idx}",
                                "LDA# $4F", f"STAa ${txt_base:04X}", "LDA# $4E", f"STAa ${txt_base + 1:04X}",
                                "LDA# $20", f"STAa ${txt_base + 2:04X}",
                                f"fo_ng{g_idx}:",
                            ]
                if has_empty_row:
                    fov += ["LDAz $0E", "CMP# $0F", "BNE fb_ne", "JMP fn_tx", "fb_ne:"]
                if any(p and DISPLAY_PAGES[p]["to_mask"] for p in row_pages):
                    fov += ["LDAax tM", "BITa $0AFF", "BNE fi_tr"]
                fov += ["LDAax tA", "STAz $08", "LDAax tH", "STAz $09", "LDAi $08", "CMP# $FF", "BNE fb_vok", "fi_tr:", "JMP fo_inv", "fb_vok:"]

                for idx_x, p in enumerate(row_pages):
                    if not p:
                        continue
                    t = _fis_norm_typ(p)
                    if t != present_types[0]:
                        fov += [f"CPX# {idx_x}", f"BEQ ft_{t}"]
                for t in present_types:
                    fov += [f"ft_{t}:"]
                    if t == "T":
                        fov += ["TAY", "BEQ fi_tr", "STAz $08", "INA", "LSR", "LSR", "EOR# $FF", "SEC", "ADCz $08", "SBC# $30"]
                    elif t == "O":
                        fov += ["TAY", "BEQ fi_tr", "SEC", "SBC# $3C"]
                    elif t == "L":
                        fov += ["STAz $08", "LSR", "LSR", "LSR", "ADCz $08", "ROR", "ADCz $08", "ROR", "LSR", "SEC"]
                    elif t == "S" or t == "R":
                        fov += ["SEC"]
                    elif t == "F":
                        fov += ["AND# $7F", "CMP# $7F", "BEQ fi_tr", "SEC"]
                    elif t == "X":
                        fov += ["LSR", "BEQ fi_tr", "SEC", "SBC# $32"]
                    elif t == "B":
                        fov += ["SEC", "SBC# $64", "BCS fb_p", "LDA# $00", "fb_p:", "JSR f_div10", "TYA", "SEC"]
                    if t != present_types[-1]:
                        fov += ["BRA fo_num"]

                fov += ["fo_num:"]
                if has_fis_bar:
                    fov += ["PHA", "LDAz $0E", "AND# $20", "BEQ fn_nb", "PLA", "JMP f_bar", "fn_nb:", "PLA"]
                    bar_modes = sorted({DISPLAY_PAGES[p]["bc_pos"] for p in row_pages if p and DISPLAY_PAGES[p].get("fis_style") == "bar"})
                    fbar = ["f_bar:"]
                    if len(bar_modes) == 1:
                        bm = bar_modes[0]
                        if bm == 0:
                            fbar += ["JSR f_div10", "TYA"]
                        elif bm == 1:
                            fbar += ["LSR"]
                        else:
                            fbar += ["SEC", "SBC# 50", "BCS fb_o0", "LDA# $00", "fb_o0:", "JSR f_div10", "TYA"]
                    else:
                        fbar += ["TAY", "LDAz $0E", "AND# $0F"]
                        for bm in bar_modes[:-1]:
                            fbar += [f"CMP# {bm}", f"BEQ fb_s{bm}"]
                        for bm in reversed(bar_modes):
                            fbar += [f"fb_s{bm}:", "TYA"]
                            if bm == 0:
                                fbar += ["JSR f_div10", "TYA"]
                            elif bm == 1:
                                fbar += ["LSR"]
                            else:
                                fbar += ["SEC", "SBC# 50", "BCS fb_o0", "LDA# $00", "fb_o0:", "JSR f_div10", "TYA"]
                            if bm != bar_modes[0]:
                                fbar += ["BRA fb_cl"]
                    fbar += [
                        "fb_cl:", "CMP# $08", "BCC fb_c9", "LDA# $08",
                        "fb_c9:", "STAz $08",
                        "fb_bf:", "LDX# $00",
                        "fb_bl:", "CPXz $08", "BCS fb_be", "LDA# $3A", "BRA fb_bs",
                        "fb_be:", "LDA# $09",
                        "fb_bs:", "STAax $111E", "INX", "CPX# $08", "BNE fb_bl",
                        "JMP fn_tx",
                    ]
                    chunks.append(("f_bar", fbar))
                if has_fis_neg:
                    fov += ["PHP", "BCS fn_p", "EOR# $FF", "INA", "fn_p:"]
                fov += ["TAY", "LDAz $0E", "AND# $0F", "TAX", "TYA"]
                if has_fis_dec:
                    fov += ["BITz $0E", "BPL fn_lp", "JSR f_dig", "PHA", "LDA# $2E"]
                    if has_fis_big:
                        fov += ["BITz $0E", "BVC fn_d0", "LDA# $18", "fn_d0:"]
                    fov += [f"STAax ${txt_base:04X}", "DEX", "PLA"]
                fov += ["fn_lp:", "JSR f_dig", "BNE fn_lp"]
                if has_fis_neg:
                    fov += ["PLP", "BCS fn_tx", "LDA# $2D"]
                    if has_fis_big:
                        fov += ["BITz $0E", "BVC fn_m0", "LDA# $17", "fn_m0:"]
                    fov += [f"STAax ${txt_base:04X}"]
                fov += ["fn_tx:", "LDA# $5B", "JMP $37BD", "fo_inv:"]
                if has_fis_bar:
                    fov += ["LDAz $0E", "AND# $20", "BEQ fi_tx", "STZz $08", "JMP fb_bf", "fi_tx:"]
                fov += ["LDAz $0E", "AND# $0F", "TAX", "LDA# $2D"]
                if has_fis_big:
                    fov += ["BITz $0E", "BVC fi_m0", "LDA# $17", "fi_m0:"]
                fov += [f"STAax ${txt_base:04X}", "DEX", f"STAax ${txt_base:04X}", "BRA fn_tx"]
                chunks.append(("f_ov", fov))
                if has_fis_big:
                    chunks.append(("f_dig", [
                        "f_dig:", "JSR f_div10", "BITz $0E", "BVS fd_bg",
                        "ORA# $30", "BRA fd_st",
                        "fd_bg:", "CLC", "ADC# $1A",
                        "fd_st:", f"STAax ${txt_base:04X}", "DEX", "TYA", "RTS",
                    ]))
                else:
                    chunks.append(("f_dig", [
                        "f_dig:", "JSR f_div10", "ORA# $30", f"STAax ${txt_base:04X}", "DEX", "TYA", "RTS",
                    ]))
                chunks.append(("f_div10", [
                    "f_div10:", "LDY# $00",
                    "fd_l:", "CMP# $0A", "BCC fd_e", "SBC# $0A", "INY", "BRA fd_l",
                    "fd_e:", "RTS",
                ]))
                ta_l, th_l, tp_l, tm_l, tt_l = ["tA:"], ["tH:"], ["tP:"], ["tM:"], ["tT:"]
                for p in row_pages:
                    if not p:
                        ta_l.append("DB 0"); th_l.append("DB 0"); tp_l.append("DB 15"); tm_l.append("DB 0")
                        for ch_b in b"          ":
                            tt_l.append(f"DB ${ch_b:02X}")
                    else:
                        spec = DISPLAY_PAGES[p]
                        ad = labels[spec["addr"]] if isinstance(spec["addr"], str) else spec["addr"]
                        st = spec.get("fis_style", "std")
                        tp_val = (spec["bc_pos"] & 0x0F)
                        if spec["fis_dec"]:
                            tp_val |= 0x80
                        if st == "big":
                            tp_val |= 0x40
                        elif st == "bar":
                            tp_val |= 0x20
                        ta_l.append(f"DB {ad & 0xFF}")
                        th_l.append(f"DB {(ad >> 8) & 0xFF}")
                        tp_l.append(f"DB {tp_val}")
                        tm_l.append(f"DB {spec['to_mask']}")
                        for ch_b in spec["bc_tpl"]:
                            tt_l.append(f"DB ${ch_b:02X}")
                chunks.append(("tA", ta_l))
                chunks.append(("tH", th_l))
                chunks.append(("tP", tp_l))
                chunks.append(("tT", tt_l))
                if any(p and DISPLAY_PAGES[p]["to_mask"] for p in row_pages):
                    chunks.append(("tM", tm_l))
            else:
                n_pg = len(pages)
                rev_pages = list(reversed(pages))
                has_fis_dec = any(DISPLAY_PAGES[p]["fis_dec"] for p in rev_pages)
                has_fis_neg = any(DISPLAY_PAGES[p]["typ"] in ("O", "T", "X") for p in rev_pages)

                def _fis_norm_typ(p):
                    t = DISPLAY_PAGES[p]["typ"]
                    return "S" if t in ("G", "V") else t

                present_types = []
                for p in rev_pages:
                    t = _fis_norm_typ(p)
                    if t not in present_types:
                        present_types.append(t)

                fov = ["f_ov:"]
                if use_fis_boot:
                    bt_lim = max(2, min(20, round(int(cfg.fis_boot_sec) / 0.64)))
                    bt_s = encode_fis_text((cfg.fis_boot_text or "").strip().split("|", 1)[0], 8)
                    fov += [
                        "BITz $63", "BVC fo_live",
                        "LDAa vBT", f"CMP# {bt_lim}", "BCS fo_live",
                        "INCa vBT", "LDX# $07",
                        "fb_scp:", "LDAax tBT", "STAax $111B", "DEX", "BPL fb_scp",
                        "LDA# $7E", "STAa $1119", "JMP fn_tx",
                        "fo_live:",
                    ]
                    chunks.append(("tBT", ["tBT:"] + [f"DB ${b:02X}" for b in bt_s]))
                if cfg.gra_display == "trip_auto":
                    gra_x = rev_pages.index("gra")
                    fov += ["LDAa vGF", "BEQ fo_md", f"LDX# {gra_x}", "BRA fo_act", "fo_md:"]
                fov += [
                    "LDXa vMD", "BNE fo_dec",
                    "LDAa $1119", "BEQ fo_ret",
                    "STZa $1119", "JMP fn_tx",
                    "fo_ret:", "RTS",
                    "fo_dec:", "DEX",
                    "fo_act:", "PHX",
                    # 1 Kopierschleife (8 B Template tT[X*8] -> $111B..$1122); $111A='C' & $1123=0 sind statisch vorbelegt!
                    "TXA", "ASL", "ASL", "ASL", "TAY", "LDX# $00",
                    "fo_cp:", "LDAay tT", "STAax $111B", "INY", "INX", "CPX# $08", "BNE fo_cp",
                    "LDA# $7E", "STAa $1119",
                    "PLX",
                ]
                if "gra" in rev_pages and cfg.gra_show_standby:
                    gra_x = rev_pages.index("gra")
                    fov += [
                        f"CPX# {gra_x}", "BNE fo_ng",
                        "LDAa vGF", "CMP# $02", "BNE fo_ng",
                        "LDA# $4F", "STAa $111B", "LDA# $4E", "STAa $111C", "LDA# $20", "STAa $111D",
                        "fo_ng:",
                    ]
                fov += ["LDAax tP", "STAz $0E"]
                if any(DISPLAY_PAGES[p]["to_mask"] for p in rev_pages):
                    fov += ["LDAax tM", "BITa $0AFF", "BNE fo_inv"]
                fov += ["LDAax tA", "STAz $08", "LDAax tH", "STAz $09", "LDAi $08", "CMP# $FF", "BEQ fo_inv"]

                for idx_x, p in enumerate(rev_pages):
                    t = _fis_norm_typ(p)
                    if t != present_types[0]:
                        fov += [f"CPX# {idx_x}", f"BEQ ft_{t}"]
                for t in present_types:
                    fov += [f"ft_{t}:"]
                    if t == "T":
                        fov += ["TAY", "BEQ fo_inv", "STAz $08", "INA", "LSR", "LSR", "EOR# $FF", "SEC", "ADCz $08", "SBC# $30"]
                    elif t == "O":
                        fov += ["TAY", "BEQ fo_inv", "SEC", "SBC# $3C"]
                    elif t == "L":
                        fov += ["STAz $08", "LSR", "LSR", "LSR", "ADCz $08", "ROR", "ADCz $08", "ROR", "LSR", "SEC"]
                    elif t == "S":
                        fov += ["SEC"]
                    elif t == "F":
                        fov += ["AND# $7F", "CMP# $7F", "BEQ fo_inv", "SEC"]
                    elif t == "X":
                        fov += ["LSR", "BEQ fo_inv", "SEC", "SBC# $32"]
                    elif t == "B":
                        fov += ["SEC", "SBC# $64", "BCS fb_p", "LDA# $00", "fb_p:", "JSR f_div10", "TYA", "SEC"]
                    if t != present_types[-1]:
                        fov += ["BRA fo_num"]

                fov += ["fo_num:"]
                if has_fis_neg:
                    fov += ["PHP", "BCS fn_p", "EOR# $FF", "INA", "fn_p:"]
                fov += ["TAY", "LDAz $0E", "AND# $0F", "TAX", "TYA"]
                if has_fis_dec:
                    fov += [
                        "BITz $0E", "BPL fn_lp",
                        "JSR f_dig", "PHA", "LDA# $2E", "STAax $111B", "DEX", "PLA",
                    ]
                fov += ["fn_lp:", "JSR f_dig", "BNE fn_lp"]
                if has_fis_neg:
                    fov += ["PLP", "BCS fn_tx", "LDA# $2D", "STAax $111B"]
                fov += [
                    "fn_tx:", "LDA# $5B", "JMP $37BD",
                    "fo_inv:",
                    "LDAz $0E", "AND# $0F", "TAX",
                    "LDA# $2D", "STAax $111B", "DEX", "STAax $111B",
                    "BRA fn_tx",
                ]
                chunks.append(("f_ov", fov))
                chunks.append(("f_dig", [
                    "f_dig:", "JSR f_div10", "ORA# $30", "STAax $111B", "DEX", "TYA", "RTS",
                ]))
                chunks.append(("f_div10", [
                    "f_div10:", "LDY# $00",
                    "fd_l:", "CMP# $0A", "BCC fd_e", "SBC# $0A", "INY", "BRA fd_l",
                    "fd_e:", "RTS",
                ]))
                ta_l, th_l, tp_l, tm_l, tt_l = ["tA:"], ["tH:"], ["tP:"], ["tM:"], ["tT:"]
                for p in rev_pages:
                    spec = DISPLAY_PAGES[p]
                    ad = labels[spec["addr"]] if isinstance(spec["addr"], str) else spec["addr"]
                    ta_l.append(f"DB {ad & 0xFF}")
                    th_l.append(f"DB {(ad >> 8) & 0xFF}")
                    tp_l.append(f"DB {(spec['fis_pos'] & 0x0F) | (0x80 if spec['fis_dec'] else 0x00)}")
                    tm_l.append(f"DB {spec['to_mask']}")
                    for ch_b in spec["fis_tpl"]:
                        tt_l.append(f"DB ${ch_b:02X}")
                chunks.append(("tA", ta_l))
                chunks.append(("tH", th_l))
                chunks.append(("tP", tp_l))
                chunks.append(("tT", tt_l))
                if any(DISPLAY_PAGES[p]["to_mask"] for p in rev_pages):
                    chunks.append(("tM", tm_l))

        elif need_disp_pages:
            n_pg = len(pages)
            rev_pages = list(reversed(pages))
            ov = [
                "p_ov:", "DEX",
                "LDA# $AA", "STAz $9E",
                "LDAax tL", "STAz $0E",
            ]
            if use_oil_warn:
                oil_x = (n_pg - 1) - pages.index("oil")
                ov += ["LDAa vWN", "CMP# $81", "BNE ow_nb", f"CPX# {oil_x}", "BEQ p_bla", "ow_nb:"]
            if any(DISPLAY_PAGES[p]["to_mask"] for p in pages):
                ov += ["LDAax tM", "BITa $0AFF", "BNE p_inv"]
            ov += ["JSR get_v"]
            if use_peak:
                ov += ["BITa vPR", "BPL p_g2", "LDAax vMX", "DEA", "p_g2:"]
            ov += ["CMP# $FF", "BEQ p_inv"]

            # G (GRA) nutzt denselben Zahl-Pfad wie S (Speed), da 0xFF schon oben als p_inv abgefangen wird!
            def _norm_typ(p):
                t = DISPLAY_PAGES[p]["typ"]
                return "S" if t == "G" else t

            present_types = []
            for p in rev_pages:
                t = _norm_typ(p)
                if t not in present_types:
                    present_types.append(t)
            need_vz = any(t in ("T", "O", "L", "S", "F", "X", "V") for t in present_types)
            # Nicht-vz-Endtypen (X, B, V) zuerst, reine vz-Typen ans Ende -> letzter vz-Typ faellt direkt in p_go: JMP vz!
            ordered_types = [t for t in present_types if t in ("X", "B", "V")] + [t for t in present_types if t not in ("X", "B", "V")]
            vz_types = [t for t in ordered_types if t not in ("X", "B", "V")]
            for idx_x, p in enumerate(rev_pages):
                t = _norm_typ(p)
                if t != ordered_types[0]:
                    ov += [f"CPX# {idx_x}", f"BEQ ht_{t}"]
            for t in ordered_types:
                ov += [f"ht_{t}:"]
                if t == "T":
                    ov += ["TAY", "BEQ p_inv", "STAz $08", "INA", "LSR", "LSR", "EOR# $FF", "SEC", "ADCz $08", "SBC# $30"]
                elif t == "O":
                    ov += ["TAY", "BEQ p_inv", "SEC", "SBC# $3C"]
                elif t == "L":
                    ov += ["STAz $08", "LSR", "LSR", "LSR", "ADCz $08", "ROR", "ADCz $08", "ROR", "LSR", "SEC"]
                elif t == "S":
                    ov += ["SEC"]
                elif t == "F":
                    ov += ["AND# $7F", "CMP# $7F", "BEQ p_inv", "SEC"]
                elif t == "X":
                    ov += [
                        "LSR", "BEQ p_inv", "SEC", "SBC# $32", "JSR vz",
                        "LDX# $04", "rx_l:", "ASLz $9C", "ROLz $9D", "DEX", "BNE rx_l",
                        "LDA# $0C", "TSBz $9C", "RTS",
                    ]
                elif t == "B":
                    ov += [
                        "SEC", "SBC# $64", "BCS b_p", "LDA# $00",
                        "b_p:", "JSR conv", "TXA", "CMP# $0A", "BCC b_2", "ADC# $05",
                        "b_2:", "STAz $9C", "LDA# $FA", "STAz $9D", "LDA# $04", "TSBz $9F", "RTS",
                    ]
                elif t == "V":
                    ov += ["SEC", "JSR vz", "LDA# $04", "TSBz $9F", "RTS"]
                if t in vz_types and t != vz_types[-1]:
                    ov += ["BRA p_go"]
            if vz_types:
                ov += ["p_go:", "JMP vz"]
            if use_oil_warn:
                ov += ["p_bla:", "LDA# $AA", "BRA p_in2"]
            ov += ["p_inv:", "LDA# $BB", "p_in2:", "STAz $9C", "LDA# $0A", "ORAz $0E", "STAz $9D", "JMP dot"]
            chunks.append(("p_ov", ov))

            if need_vz:
                chunks.append(("vz", [
                    "vz:", "LDX# $0A", "BCS v_p", "EOR# $FF", "INA", "INX",
                    "v_p:", "STXz $0C",
                    "JSR conv", "STAz $9C", "TXA", "JSR conv",
                    "CPX# $00", "BNE sh3", "CMP# $00", "BNE sh2",
                    "LDAz $0C", "LDX# $0A", "BRA sh3",
                    "sh2:", "LDXz $0C",
                    "sh3:", "ASL", "ASL", "ASL", "ASL", "ORAz $9C", "STAz $9C",
                    "TXA", "ORAz $0E", "STAz $9D",
                    "dot:", "LDA# $04", "TRBz $9F", "RTS",
                ]))
            else:
                chunks.append(("dot", ["dot:", "LDA# $04", "TRBz $9F", "RTS"]))
            chunks.append(("conv", [
                "conv:", "LDX# $00", "c_l:", "CMP# $0A", "BCC c_e", "SBC# $0A", "INX", "BRA c_l", "c_e:", "RTS",
            ]))
            chunks.append(("get_v", [
                "get_v:", "LDAax tA", "STAz $08", "LDAax tH", "STAz $09", "LDAi $08", "RTS",
            ]))
            ta_l, th_l, tl_l, tm_l = ["tA:"], ["tH:"], ["tL:"], ["tM:"]
            for p in rev_pages:
                spec = DISPLAY_PAGES[p]
                ad = labels[spec["addr"]] if isinstance(spec["addr"], str) else spec["addr"]
                ta_l.append(f"DB {ad & 0xFF}")
                th_l.append(f"DB {(ad >> 8) & 0xFF}")
                tl_l.append(f"DB {spec['prefix']}")
                tm_l.append(f"DB {spec['to_mask']}")
            chunks.append(("tA", ta_l))
            chunks.append(("tH", th_l))
            chunks.append(("tL", tl_l))
            if any(DISPLAY_PAGES[p]["to_mask"] for p in rev_pages):
                chunks.append(("tM", tm_l))

        # --- Kompakte Beleuchtungs-Chunks (geteilter 14-B-PWM-Helfer l_wr -> spart ~60 B!) ---
        if need_light:
            up_steps = max(4, min(20, int(round(int(cfg.up_ticks) / 4.0))))
            up_thresh = 30 - up_steps + 1
            if cfg.goodbye_fade and cfg.light_mode != "aus":
                lwr = [
                    "l_wr:", "STYa vLP",
                    "LDAa $0F83", "BNE lw_s", "STYa $0CD4", "STYa $1F50",
                    "lw_s:", "LDAa $0CD6", "BNE lw_r", "STYa $1F51",
                    "lw_r:", "RTS",
                ]
                chunks.append(("l_wr", lwr))
                chunks.append(("l_off", [
                    "l_off:", "LDAa vLP", "BEQ lo_0", "SEC", "SBC# $04", "BCS lo_s",
                    "lo_0:", "LDA# $00", "lo_s:", "TAY", "JMP l_wr",
                ]))
            else:
                lwr = [
                    "l_off:", "LDY# $00",
                    "l_wr:", "STYa vLP",
                    "LDAa $0F83", "BNE lw_s", "STYa $0CD4", "STYa $1F50",
                    "lw_s:", "LDAa $0CD6", "BNE lw_r", "STYa $1F51",
                    "lw_r:", "RTS",
                ]
                chunks.append(("l_wr", lwr))

            lc = ["l_run:"]
            if cfg.light_mode == "kanal19":
                lc += ["LDAa $0862", "AND# $48", "CMP# $48", "BEQ l_en", "JMP l_off", "l_en:"]
            if cfg.light_mode != "aus":
                lc += [
                    "LDY# $FE",
                    "LDAa $12E1", f"CMP# {up_thresh}", "BCC l_wc",
                    "EOR# $FF", "CLC", "ADC# $20", "CMP# $08", "BCS l_wc",
                    "ASL", "ASL", "ASL", "ASL", "ASL", "TAY",
                ]
                if cfg.warmup_dim:
                    w_raw = min(0xFC, max(0x64, int(cfg.warmup_temp_c) + 60))
                    lc += [
                        "BRA l_ap", "l_wc:",
                        "LDAa $0CD8", "BEQ l_ap", "CMP# $FF", "BEQ l_ap",
                        f"CMP# {w_raw}", "BCS l_ap", "LDY# $48",
                        "l_ap:",
                    ]
                else:
                    lc += ["l_wc:"]
                if not cfg.shift_light:
                    lc += ["JMP l_wr"]
                else:
                    lc += ["JSR l_wr"]
            if cfg.shift_light:
                rpm_thr = max(30, min(125, int(round((int(cfg.shift_rpm) + 32) / 64.0))))
                if not need_disp_pages:
                    lc += ["INCa vRF"]
                lc += [
                    "LDAa $0AF3", "BMI l_so", f"CMP# {rpm_thr}", "BCC l_so",
                    "LDAa vRF", "AND# $08", "BEQ l_so",
                    "STZa $0CD4", "STZa $1F50", "RTS",
                    "l_so:",
                ]
                if cfg.light_mode == "aus":
                    lc += ["LDAa $0CD4", "BNE l_sr", "LDAa $0F83", "STAa $0CD4", "STAa $1F50", "l_sr:"]
                lc += ["RTS"]
            chunks.append(("l_run", lc))

        # --- Kontrollleuchten beim Sweep (IPC ch=2 cmd=0x0F [0x95, 0xFF, 0xFF] via $8C/$8D, JSR $6EB5/$6EAD) ---
        if use_sweep_lamps:
            chunks.append(("la", [
                "la:",
                "LDX# $00", "BITz $63", "BVC lm_1",
                "LDAa vLH", "CMP# $24", "BCS lm_1", "INCa vLH", "LDX# $01",
                "lm_1:",
                "CPXa vLA", "BNE lm_2",
                "TXA", "BNE lm_3",
                "LDAa lB", "CMP# $04", "BEQ lm_r", "BRA lm_3",
                "lm_2:",
                "LDAz $8C", "ORAz $8D", "BEQ lm_g",
                "lm_3:",
                "DECa vLW", "BNE lm_r",
                "LDAz $8D", "BEQ lm_g", "CMP# >lB", "BNE lm_r",
                "lm_g:",
                "STXa vLA", "LDY# $01", "TXA", "BEQ lm_4",
                "DEA", "DEA", "LDY# $03", "STAa lD+1", "STAa lD+2",
                "lm_4:",
                "STYa lB+4", "LDA# $0F", "STAa lB+2", "LDA# $01", "STAa lB",
                "LDA# $1B", "STAa vLW",
                "JSR $6EB5", "LDA# <lB", "STAz $8C", "LDA# >lB", "STAz $8D", "JSR $6EAD",
                "lm_r:", "RTS",
            ]))
            chunks.append(("lB", [
                "lB:", "DB 4", "DB 0", "DB 15", "DB 2", "DB 3", "DB 3", "DW lD", "DW lD",
                "lD:", "DB 149", "DB 0", "DB 0",
                "vLA:", "DB 0", "vLW:", "DB 27", "vLH:", "DB 36",
            ]))

        # --- Ultrakompakter GRA / Tempomat-Chunk: CAN 0x288 Byte 2 ($0AEF) & Byte 4 ($1B4A * 1,28, B1:$0196!) ---
        if need_gra:
            gc = [
                "gra_u:",
                "LDY# $00", "LDX# $FF",
                "LDAa $0AFF", "AND# $10", "BNE gr_st",
                "LDAa $1B4A", "BEQ gr_st", "CMP# $C8", "BCS gr_st",
                # Exakte CAN-0x288-Byte-4-Skalierung (11 B): raw * 1,28125 (50/100/120 km/h exakt!)
                "STAz $08", "LSR", "LSR", "LSR", "CLC", "ADCz $08", "ROR", "LSR", "ADCz $08",
                "TAX", "INY",
                "LDAa $0AEF", "AND# $C0", "BNE gr_st",
            ]
            if cfg.gra_show_standby:
                gc += ["INY"]                 # Y=2 (ON Standby)
            else:
                gc += ["DEY", "LDX# $FF"]     # Y=0 (AUS)
            gc += ["gr_st:", "STXa vGS"]
            if cfg.gra_display == "outside_div10":
                gc += [
                    "TYA", "BEQ gr_ot_off",
                    "LDAa vGF", "BNE gr_ot_wr", "LDAa $0C85", "STAa vOT",
                    "gr_ot_wr:", "STYa vGF",
                    "TXA", "LDX# $00",
                    "gd_l:", "CMP# $05", "BCC gd_d", "SBC# $05", "INX", "BRA gd_l",
                    "gd_d:", "TXA", "CLC", "ADC# $64", "STAa $0C85", "STAa $0F16", "RTS",
                    "gr_ot_off:", "LDAa vGF", "BEQ gr_end", "STZa vGF",
                    "LDAa vOT", "STAa $0C85", "STAa $0F16",
                    "gr_end:", "RTS",
                ]
            else:
                gc += ["TYA", "CMPa vGF", "BEQ gr_end", "STYa vGF"]
                if use_fis and cfg.gra_display == "trip_auto":
                    gc += ["STZa vRF"]
                gc += ["gr_end:", "RTS"]
            chunks.append(("gra", gc))

    # 2) 1-Zellen-Stepper-Chunk ($7297 -> $11 -> JSR $1133 -> JMP S2)
    #    Nach JSR $7733 gilt: Y = Motor-Index (0=RPM, 1=Tank, 2=Temp, 3=Tacho), X = $A1/$AC/$B7/$C2!
    if need_stepper:
        up_steps = max(4, min(20, int(round(int(cfg.up_ticks) / 4.0))))
        up_thresh = 30 - up_steps + 1
        pause_steps = max(0, min(up_thresh - 2, int(round(max(0, int(cfg.sweep_pause_ms)) / 80.0))))
        hold_thresh = up_thresh - pause_steps
        st_targets = [v + vdo_a2.SW7300_STEPPER_ZERO_OFFSET for v in t_vals]  # +0x15 fuer Hardware-Register $00,X!
        sc = ["S2:", "JSR $7733"]
        if cfg.staging_mode != "aus":
            sc = ["S2:", "JSR $7733", "LDAa $12E1", "BEQ s_post", "STAz $08"]
            if use_sweep_lamps:
                sc += ["CMP# $1E", "BNE s_nl", "STZa vLH", "s_nl:"]
            if cfg.staging_mode == "kanal19":
                sc += ["LDAa $0862", "AND# $48", "BEQ s_r0"]
                sc += ["AND# $08", "BNE s_all", "TYA", "BEQ s_all", "CMP# $03", "BNE s_r0", "s_all:"]
            elif cfg.staging_mode == "2z":
                sc += ["TYA", "BEQ s_all", "CMP# $03", "BNE s_r0", "s_all:"]
            sc += [
                "LDAz $08", f"CMP# {hold_thresh}", "BCC s_dn",
                "PHY", "TYA", "ASL", "TAY",
                "LDAay s_tbl", "STAzx $00",
                "LDAay s_tbl+1", "STAzx $01",
                "PLY", "s_r0:", "RTS",
                "s_dn:",
                "LDA# $15", "STAzx $00", "STZzx $01", "RTS",
            ]
        sc += ["s_post:"]
        if cfg.oil_on_temp_needle:
            # Motor 2 (Y == 2, X == $B7) = Kuehlmitteltemp-Zeiger (60..120 degC -> temp_min..temp_max)
            t_lo = struct.unpack_from("<H", eeprom_data, 0x14B)[0]
            t_hi = struct.unpack_from("<H", eeprom_data, 0x155)[0]
            if not (0 <= t_lo <= 200):
                t_lo = 83
            if not (1000 <= t_hi <= 1700):
                t_hi = 1460
            # Skalierung: (oil_c - 60) * 23 + t_lo + 0x15  (60 degC -> t_lo, 120 degC -> t_lo + 1380 ~ t_hi!)
            base_st = t_lo + vdo_a2.SW7300_STEPPER_ZERO_OFFSET
            oil_min_raw = min(0xB0, max(0x78, int(cfg.oil_needle_min_c) + 60))
            sc += [
                "CPY# $02", "BNE s_ret",
                "LDAa $0AEE", "CMP# $CD", "BCS s_ret",        # Sicherheit: Wasser >= 105,75 degC -> immer Wasser zeigen!
                "LDAa $0CD8", "BEQ s_ret", "CMP# $FF", "BEQ s_ret",
                f"CMP# {oil_min_raw}", "BCC s_ret",           # Oel noch kalt -> Wasser zeigen
                "SEC", "SBC# $78",                            # A = oil_c - 60 (0..90)
                "CMP# $3C", "BCC o_ok", "LDA# $3C",           # Clamp auf 60 (= 120 degC Skalenende)
                "o_ok:",
                # Kompakte 16-Bit-Schleife direkt in Motor-2-Register $B7/$B8: (A * 23) + base_st (spart 36 B!)
                "STAz $0A",
                f"LDA# {base_st & 0xFF}", "STAz $B7",
                f"LDA# {(base_st >> 8) & 0xFF}", "STAz $B8",
                "LDX# 23",
                "o_ml:", "LDAz $B7", "CLC", "ADCz $0A", "STAz $B7",
                "BCC o_nc", "INCz $B8",
                "o_nc:", "DEX", "BNE o_ml",
            ]
        sc += ["s_ret:", "RTS"]
        if cfg.staging_mode != "aus":
            sc += ["s_tbl:"] + [f"DW {v}" for v in st_targets]
        chunks.append(("S2", sc))

    # Fix: Chunk 'D' muss bei chunks[0] bleiben (sp_u/mx_u/ow_u wurden waehrenddessen angehaengt -> D an Pos 0 schieben!)
    d_idx = next((i for i, (nm, _) in enumerate(chunks) if nm == "D"), None)
    if d_idx is not None and d_idx != 0:
        chunks.insert(0, chunks.pop(d_idx))

    # --- Chunks messen & in die 3 RAM-Luecken (Gap A: l0..1132, Gap B: 1136..114A, Gap C: 114B+...) packen ---
    # Wenn need_display_hook aktiv ist, liegt chunks[0] ("D") fest bei $114B!
    # Wenn need_stepper aktiv ist, liegt der 3-Byte-Trampolin-JMP ("JMP S2") fest bei $1133!
    chunk_lens = []
    for name, lines in chunks:
        tmp_lbl = dict(labels)
        chunk_lens.append(len(_assemble_chunk(lines, RAM_DISPLAY_ENTRY, tmp_lbl, final=False)))

    if need_display_hook:
        fixed_d_len = chunk_lens[0]
        pack_indices = list(range(1, len(chunks)))
    else:
        fixed_d_len = 0
        pack_indices = list(range(len(chunks)))

    # Luecken-Grenzen bestimmen (bei aktivem FIS bleibt $1119-$112C = 20 B obj 0x5B garantiert frei;
    # kleiner Raum l0..$1118 davor wird als Gap 0 fuer kleine Tabellen tA/tH/tP/tM mitgenutzt!)
    gap_0_start = l0
    gap_0_end = FIS_OBJ5B_BUF if (use_fis and l0 < FIS_OBJ5B_BUF) else l0
    gap_a_start = max(l0, obj5b_end) if use_fis else l0
    if need_stepper:
        gap_a_end = RAM_STEPPER_ENTRY       # 0x1133
        gap_b_start = RAM_STEPPER_ENTRY + 3 # 0x1136
    else:
        gap_a_end = RAM_DISPLAY_ENTRY if need_display_hook else gap_a_start
        gap_b_start = gap_a_end
    gap_b_end = RAM_DISPLAY_ENTRY if need_display_hook else gap_b_start
    gap_c_start = (RAM_DISPLAY_ENTRY + fixed_d_len) if need_display_hook else (RAM_STEPPER_ENTRY + 3 if need_stepper else gap_a_start)

    # Exakte 3D-DP-Packung in Gap 0 (vor obj 0x5B), Gap A & Gap B fuer maximale Platzausnutzung!
    cap_0 = max(0, gap_0_end - gap_0_start)
    cap_a = max(0, gap_a_end - gap_a_start)
    cap_b = max(0, gap_b_end - gap_b_start)
    dp = {(0, 0, 0): []}
    for idx in pack_indices:
        ln = chunk_lens[idx]
        ndp = dict(dp)
        for (u0, ua, ub), chosen in dp.items():
            if u0 + ln <= cap_0 and (u0 + ln, ua, ub) not in ndp:
                ndp[(u0 + ln, ua, ub)] = chosen + [(idx, "0")]
            if ua + ln <= cap_a and (u0, ua + ln, ub) not in ndp:
                ndp[(u0, ua + ln, ub)] = chosen + [(idx, "A")]
            if ub + ln <= cap_b and (u0, ua, ub + ln) not in ndp:
                ndp[(u0, ua, ub + ln)] = chosen + [(idx, "B")]
        dp = ndp
    best_key = max(dp.keys(), key=lambda k: k[0] + k[1] + k[2])
    assign = {idx: "C" for idx in pack_indices}
    for idx, where in dp[best_key]:
        assign[idx] = where

    # 3-Pass-Assembly (Pass 0/1 Adressen bestimmen, Pass 2 endgueltigen Code schreiben)
    code_end = l0
    code_buf = bytearray(1200)
    for ps in range(3):
        p0, pa, pb, pc_c = gap_0_start, gap_a_start, gap_b_start, gap_c_start
        if need_display_hook:
            out0 = _assemble_chunk(chunks[0][1], RAM_DISPLAY_ENTRY, labels, final=(ps == 2))
            if ps == 2:
                code_buf[RAM_DISPLAY_ENTRY - l0:RAM_DISPLAY_ENTRY - l0 + len(out0)] = out0
            code_end = max(code_end, RAM_DISPLAY_ENTRY + len(out0))
        for idx in pack_indices:
            where = assign[idx]
            if where == "0":
                addr = p0; p0 += chunk_lens[idx]
            elif where == "A":
                addr = pa; pa += chunk_lens[idx]
            elif where == "B":
                addr = pb; pb += chunk_lens[idx]
            else:
                addr = pc_c; pc_c += chunk_lens[idx]
            out_i = _assemble_chunk(chunks[idx][1], addr, labels, final=(ps == 2))
            if len(out_i) != chunk_lens[idx]:
                raise RuntimeError(f"Assembler-Laengenabweichung in Chunk '{chunks[idx][0]}'")
            if ps == 2:
                code_buf[addr - l0:addr - l0 + len(out_i)] = out_i
            code_end = max(code_end, addr + len(out_i))
        if need_stepper:
            s2_addr = labels["S2"]
            if ps == 2:
                code_buf[RAM_STEPPER_ENTRY - l0:RAM_STEPPER_ENTRY - l0 + 3] = bytes([0x4C, s2_addr & 0xFF, (s2_addr >> 8) & 0xFF])
            code_end = max(code_end, RAM_STEPPER_ENTRY + 3)
        if use_fis and ps == 2:
            if use_fis_bc:
                # Statischer 2-Zeilen-Positions-Prefix '~P0208' @ $1119-$111E ($1129=0x00 bleibt 0!)
                code_buf[0x1119 - l0:0x111F - l0] = b"~P0208"
            else:
                # Statischer Center-Tag 'C' @ $111A (spart 5 B in f_ov; $1119 & $1123 bleiben 0x00!)
                code_buf[0x111A - l0] = 0x43

    if fp2_as_chunk:
        fp2_addr = labels["FP2"]
        patches[1] = (0x00, vdo_a2.FACTORY_PATCH_2_HOOK + 1, fp2_addr & 0xFF)
        patches[2] = (0x00, vdo_a2.FACTORY_PATCH_2_HOOK + 2, (fp2_addr >> 8) & 0xFF)

    code_len = len(fp2_prefix) + (code_end - l0)
    if code_len % 2 != 0:
        code_len += 1
    full_code = fp2_prefix + bytes(code_buf[:code_len - len(fp2_prefix)])
    b2_raw = vdo_a2.build_sw7300_record(full_code, patches)
    combined = b1_raw + b2_raw

    # Platzpruefung gegen Laufzeit-Variablen (var_bottom) UND ROM-Loader-Limit (0x0254)
    b2_end_ram = b2_ram_start + len(b2_raw)
    frei = var_bottom - b2_end_ram
    belegt = RAM_PATCH_TOP - b2_ram_start - frei
    gesamt = RAM_PATCH_TOP - b2_ram_start
    if not allow_overflow:
        if frei < 0:
            raise ValueError(f"RAM-Platz ueberschritten ({belegt}/{gesamt} B, {-frei} B zu gross) - bitte 1-2 Optionen abwaehlen")
        if len(combined) > vdo_a2.PATCH_AREA_LEN:
            raise ValueError(f"Patch ({len(combined)} B) ueberschreitet ROM-Loader-Fenster {vdo_a2.PATCH_AREA_LEN} B")

    # Neues 2048-Byte-EEPROM zusammenbauen (Bytes hinter unserem Block 2 bleiben unveraendert)
    if len(combined) <= vdo_a2.PATCH_AREA_LEN:
        out = bytearray(eeprom_data)
        out[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + len(combined)] = combined
        res_eeprom = bytes(out)
        if cfg.staging_mode == "kanal19" or cfg.light_mode == "kanal19":
            res_eeprom = vdo_a2.set_kanal19_mode(res_eeprom, cfg.kanal19_start)
    else:
        res_eeprom = eeprom_data

    result = {
        "eeprom": res_eeprom,
        "combined": combined,
        "slots": len(patches),
        "belegt": belegt,
        "gesamt": gesamt,
        "frei": frei,
        "b0": b2_raw[0],
        "hat_werkspatch": keep_fp,
        "fis_target": cfg.fis_target,
        "labels": dict(labels),
        "pages": pages,
        "need_stepper": need_stepper,
        "need_display": need_display_hook,
    }
    if verify:
        sc = verify_custom_patch_65c02(res_eeprom, cfg)
        result["selfcheck"] = sc
    return result


# --------------------------------------------------------------------------- Echter 65C02 Live-Cluster-Emulator

class A2ClusterSim:
    """Fuehrt den echten generierten 65C02-Code (Block 2) aus einem Audi-A2-EEPROM live aus."""

    def __init__(self, eeprom_data: bytes):
        vdo_a2._check_len(eeprom_data)
        self.eeprom = eeprom_data
        self.info = vdo_a2.analyze(eeprom_data)
        area = eeprom_data[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN]
        self.parsed = vdo_a2.parse_sw7300_slot(area)
        self.mem = bytearray(0x10000)

        # ROM-Stubs fuer alle Hook-Ziele & Original-Routinen
        self.mem[vdo_a2.SW7300_STEPPER_HOOK:vdo_a2.SW7300_STEPPER_HOOK + 3] = bytes([0x7C, 0xD8, 0x78])
        for x in range(0, 32, 2):
            struct.pack_into("<H", self.mem, 0x78D8 + x, 0x7099)
        struct.pack_into("<H", self.mem, vdo_a2.SW7300_JT_RUN_HOOK, 0x7086)
        struct.pack_into("<H", self.mem, vdo_a2.SW7300_JT_OFF_HOOK, 0x7184)
        self.mem[vdo_a2.FACTORY_PATCH_2_HOOK:vdo_a2.FACTORY_PATCH_2_HOOK + 4] = bytes([0x9C, 0xA7, 0x0C, 0x60])
        self.mem[0x7295:0x7299] = bytes([0x20, 0x33, 0x77, 0x60])  # JSR $7733; RTS
        self.mem[0xA6AD:0xA6B1] = bytes([0x20, 0x4B, 0xAA, 0x60])  # JSR $AA4B; RTS
        self.mem[0x7910:0x7914] = bytes([0xA1, 0xAC, 0xB7, 0xC2])

        self.has_patch = False
        self.has_stepper_1c = False
        self.has_stepper_6f51 = False
        self.has_display_1c = False
        self.has_fp2 = False
        self.has_fis_text = False
        self.fis_zone = "aus"
        self.fis_entry = 0x11E4
        self.fis_bc_page_addr = 0x1275
        self.fis_mem = bytearray(0x10000)
        self.fis_text = ""
        self.fis_active = False
        self.fis_bc_page = 0       # 0..4 Serien-BC, 5..7 eigene 2-zeilige BC-Seiten
        self.fis_bc_top = ""
        self.fis_bc_bot = ""
        self.sweep_lamps_mask = 0  # IPC ch=2 cmd=0x0F [0x95, lo, hi] Lampenmaske (0xFFFF beim Sweep!)
        if self.parsed["ok"] and self.parsed["block1"] and self.parsed["block1"]["status"] == "ok":
            r1 = self.parsed["block1"]
            if any(b == 2 and a == 0x9056 for b, a, _ in r1["patches"]):
                # Block 1 wird per UART0 obj 0x51-0x5B ab $11D8 in den FIS-Coprozessor geladen!
                self.fis_mem[0x11D8:0x11D8 + r1["size"]] = r1["raw"]
                self.has_fis_text = True
                lo_e = next((v for b, a, v in r1["patches"] if b == 2 and a == 0x9056), 0xE4)
                hi_e = next((v for b, a, v in r1["patches"] if b == 2 and a == 0x9057), 0x11)
                self.fis_entry = (hi_e << 8) | lo_e
                if b"\xac\x3b\x02" in r1["code"]:
                    self.fis_zone = "fis_bc"
                    # Adresse der BC-Seiten-Variable ($1275 bei 931B, $126D bei 930N/900M, $1262 bei 900M+L100)
                    p_bc = r1["code"].find(b"\xac\x3b\x02\xad")
                    if p_bc >= 0 and p_bc + 6 <= len(r1["code"]):
                        self.fis_bc_page_addr = r1["code"][p_bc + 4] | (r1["code"][p_bc + 5] << 8)
                elif b"\x8d\x2e\x0b\xa9\x3f" in r1["code"] or b"\xa9\x4c\x8d\x2e\x0b" in r1["code"]:
                    self.fis_zone = "fis_klein"
                elif b"\xa9\x1c" in r1["code"]:
                    self.fis_zone = "fis_oben"
                else:
                    self.fis_zone = "fis_unten"
        if self.parsed["ok"] and self.parsed["block2"] and self.parsed["block2"]["status"] == "ok":
            r2 = self.parsed["block2"]
            self.mem[r2["ram"]:r2["ram"] + r2["size"]] = r2["raw"]
            for bank, addr, val in r2["patches"]:
                if bank == 0:
                    self.mem[addr] = val
            addrs = {a for b, a, _ in r2["patches"] if b == 0}
            self.has_patch = True
            self.has_stepper_1c = HOOK_STEPPER_HI in addrs
            self.has_stepper_6f51 = vdo_a2.SW7300_STEPPER_HOOK in addrs
            self.has_display_1c = HOOK_DISPLAY_HI in addrs
            self.has_fp2 = vdo_a2.FACTORY_PATCH_2_HOOK in addrs

        self.mem[vdo_a2.KANAL19_RAM_ADDR] = eeprom_data[vdo_a2.KANAL19_EEPROM_OFF]
        self.trip_reset_count = 0
        self.cur_steps = [0.0, 0.0, 0.0, 0.0]
        self.ignition_on = False
        self.trip_km_x10 = 1234  # Standard 123.4 km fuer Tages-km-Anzeige
        self._fuel_acc = 0.0     # Akkumulator fuer 16-Bit-Kraftstoffzaehler ($4D/$4E)
        self.rpc_handler = None  # Optional: Callback(chan, cmd, tx_bytes) -> ("ok", bytes) | ("err", nrc) | None
        self._rpc_toggle = 0

    def _tick_fis_cpu(self, bc_stalk_dir: int = 0):
        """Fuehrt den echten 65C02-Code von Block 1 auf dem FIS-Coprozessor aus und liest $0A2E."""
        if not self.has_fis_text:
            return
        fmem = self.fis_mem
        # FIS-ROM-Umgebung vorbereiten (Display-Slot aktiv fuer die jeweilige Zone)
        if self.fis_zone == "fis_bc":
            fmem[0x0959] = 0x00
            fmem[0x0820] = 0x0E  # Normaler Bordcomputer-Screen aktiv (Warnungen haetten != 0x0E!)
            if bc_stalk_dir != 0:
                cur_p = fmem[self.fis_bc_page_addr]
                if cur_p < 5:
                    fmem[0x023B] = (cur_p + (1 if bc_stalk_dir > 0 else -1)) % 5
                else:
                    # Auf eigener BC-Seite: 1 = Wischerhebel hoch, 4 = Wischerhebel runter
                    fmem[0x023B] = 1 if bc_stalk_dir > 0 else 4
                # Seitenwechsel leert alten Zeilenpuffer bis Haupt-MCU die neue Seite sendet
                self.fis_bc_top = ""
                self.fis_bc_bot = ""
            else:
                if fmem[self.fis_bc_page_addr] >= 5:
                    fmem[0x023B] = 0
            fmem[0x0B2E] = 0x00
        elif self.fis_zone == "fis_unten":
            fmem[0x0954] = 0x00; fmem[0x0820] = 0x10; fmem[0x0B2E] = 0x10; fmem[0x0B30] = 0x19
        elif self.fis_zone == "fis_oben":
            fmem[0x0954] = 0x00; fmem[0x0820] = 0x1C; fmem[0x0848] = 0xFE; fmem[0x0B2E] = 0x10; fmem[0x0B30] = 0x18
        else:
            fmem[0x095A] = 0x00
        # 65C02 auf fmem ab self.fis_entry ausfuehren (Stubs: $96B1=orig, $9221=open_win, $94D3=close_win)
        orig_mem = self.mem
        self.mem = fmem
        try:
            self._run_cpu(self.fis_entry, a_in=(0x10 if self.fis_zone == "fis_unten" else 0x1C), is_fis=True)
        finally:
            self.mem = orig_mem
        if self.fis_zone == "fis_bc":
            self.fis_bc_page = fmem[self.fis_bc_page_addr]
            self.fis_active = (self.fis_bc_page >= 5)
            if self.fis_active:
                y_pos = fmem[0x0B2E]
                raw_row = bytes(fmem[0x0A2E:0x0A41])
                is_big = raw_row.startswith(b"~C~G1")
                if y_pos == 0x33:
                    self.fis_bc_top = decode_fis_bytes(raw_row)
                    self.fis_bc_top_big = is_big
                elif y_pos == 0x3F:
                    self.fis_bc_bot = decode_fis_bytes(raw_row)
                    self.fis_bc_bot_big = is_big
                self.fis_text = f"{self.fis_bc_top.strip()} | {self.fis_bc_bot.strip()}".strip(" |")
            else:
                self.fis_bc_top = ""
                self.fis_bc_bot = ""
                self.fis_bc_top_big = False
                self.fis_bc_bot_big = False
                self.fis_text = ""
        else:
            if self.fis_zone == "fis_klein":
                self.fis_active = bool(fmem[0x1274])
            elif self.fis_zone == "fis_oben":
                self.fis_active = bool(fmem[0x126C])
            else:
                self.fis_active = bool(fmem[0x1264])
            if self.fis_active:
                raw_txt = bytes(fmem[0x0A2E:0x0A42])
                self.fis_text = decode_fis_bytes(raw_txt)
            else:
                self.fis_text = ""

    def _tick_ipc_rpc(self):
        """Emuliert exakt die ROM-IPC-Engine ($03E92 TX / $03D59 RX) fuer $8C/$8D (inkl. Lampen cmd 0x0F)."""
        mem = self.mem
        ptr = mem[0x8C] | (mem[0x8D] << 8)
        if ptr == 0:
            return
        st = mem[ptr]
        if st == 0x01:
            # $03E92: Request absenden -> cmd |= 0x40 (+ Toggle 0x80), state = 0x02
            self._rpc_toggle ^= 0x80
            mem[ptr + 2] = (mem[ptr + 2] & 0x0F) | 0x40 | self._rpc_toggle
            mem[ptr] = 0x02
        elif st == 0x02:
            cmd = mem[ptr + 2] & 0x0F
            chan = mem[ptr + 3] & 0x07
            tx_len = mem[ptr + 4]
            max_rx = mem[ptr + 5]
            tx_ptr = mem[ptr + 6] | (mem[ptr + 7] << 8)
            rx_ptr = mem[ptr + 8] | (mem[ptr + 9] << 8)
            tx_bytes = bytes(mem[tx_ptr:tx_ptr + tx_len])
            if self.rpc_handler is not None:
                res = self.rpc_handler(chan, cmd, tx_bytes)
            elif chan == 2 and cmd == 0x0F and tx_len >= 1 and tx_bytes[0] == 0x95:
                # Eingebauter FIS-Lampen-Treiber (cmd 0x0F, Sub 0x95): 3 B = Maske aktiv, 1 B = Normalbetrieb
                if tx_len >= 3:
                    self.sweep_lamps_mask = tx_bytes[1] | (tx_bytes[2] << 8)
                else:
                    self.sweep_lamps_mask = 0
                res = ("ok", b"\x95")  # FIS-Antwort bestaetigt Sub-Cmd 0x95 (rx_ptr == tx_ptr == lD!)
            else:
                return
            if res is None:
                return  # Keine Antwort -> bleibt auf 0x02 bis Patch-Timeout
            kind, val = res
            if kind == "err":
                mem[ptr + 1] = int(val) & 0xFF
                mem[ptr] = 0x05
            elif kind == "ok":
                payload = bytes(val)
                if len(payload) > max_rx:
                    mem[ptr + 1] = 0x12  # RX-Puffer zu klein (wie ROM $3D8C)
                    mem[ptr] = 0x05
                else:
                    mem[rx_ptr:rx_ptr + len(payload)] = payload
                    mem[ptr + 4] = len(payload)
                    mem[ptr] = 0x04
            mem[0x8C] = 0
            mem[0x8D] = 0

    def _run_cpu(self, pc_start: int, a_in: int = 0, x_in: int = 0, y_in: int = 0,
                 max_steps: int = 800, is_fis: bool = False):
        mem = self.mem
        pc, a, x, y = pc_start, a_in & 0xFF, x_in & 0xFF, y_in & 0xFF
        sp = []
        fl = {"C": 0, "Z": 0, "V": 0, "N": 0}
        def _nz(v):
            v &= 0xFF; fl["Z"] = int(v == 0); fl["N"] = int((v & 0x80) != 0); return v
        def _rel(o):
            return o - 256 if o >= 128 else o

        for _ in range(max_steps):
            # Virtuelle ROM-Unterprogramme (FIS-Coprozessor vs. Haupt-MCU)
            if is_fis:
                if pc == 0x96B1:
                    # FIS-ROM $96B1: liefert aktuellen Render-Slot A (und setzt $0A2E=0x20 falls Overlay aktiv)
                    if self.fis_zone == "fis_unten":
                        a = 0x10; mem[0x0A2E] = 0x20 if mem[0x1264] else 0x00
                    elif self.fis_zone == "fis_oben":
                        a = 0x1C; mem[0x0A2E] = 0x20 if mem[0x126C] else 0x00
                    else:
                        a = 0x06; mem[0x0B2E] = 0x00
                    if not sp:
                        return "rts", (a, x, y)
                    pc = sp.pop()
                    continue
                if pc in (0x9221, 0x94D3):
                    if pc == 0x94D3:
                        mem[0x0A2E:0x0A42] = bytes(20)
                    if not sp:
                        return "rts", (a, x, y)
                    pc = sp.pop()
                    continue
            elif pc in (0x6EB5, 0x6EAD):
                # Haupt-MCU ROM $6EB5/$6EAD: IRQ Sperren/Freigeben fuer atomares $8C/$8D-IPC-Schreiben
                if not sp:
                    return "rts", (a, x, y)
                pc = sp.pop()
                continue
            elif pc == 0xA406:
                # Haupt-MCU ROM $A406: normale Aussentemperatur/MFA-Anzeige (loescht GRA-km/h-Flag $0C87 Bit 1)
                mem[0x0C87] &= (~0x02) & 0xFF
                if not sp:
                    return "rts", (a, x, y)
                pc = sp.pop()
                continue
            elif pc == 0x37BD:
                # Haupt-MCU ROM $37BD: UART0-Objekt A an FIS-Coprozessor senden (obj 0x5B: $1119-$112C -> FIS $1290-$12A3!)
                if a == 0x5B:
                    self.fis_mem[0x1290:0x12A4] = mem[0x1119:0x112D]
                    self.fis_mem[0x035B] |= 0x20
                if not sp:
                    return "rts", (a, x, y)
                pc = sp.pop()
                continue
            elif pc == 0x7733:
                # ROM $7733: X = $7910[Y]; $00,X / $01,X = $12D6[Y] + 0x15; Y bleibt unveraendert!
                x = mem[0x7910 + (y & 3)]
                val = struct.unpack_from("<H", mem, 0x12D6 + (y & 3) * 2)[0] + 0x15
                mem[x] = val & 0xFF
                mem[(x + 1) & 0xFF] = (val >> 8) & 0xFF
                if not sp:
                    return "rts", (a, x, y)
                pc = sp.pop()
                continue
            if pc == 0xAA4B:
                # ROM $AA4B: Tages-km-Zaehler (z.B. 123.4) in $9C/$9D/$9E/$9F schreiben
                v = self.trip_km_x10 % 10000
                d0 = v % 10; d1 = (v // 10) % 10; d2 = (v // 100) % 10; d3 = (v // 1000) % 10
                mem[0x9C] = (d1 << 4) | d0
                mem[0x9D] = ((d3 if d3 else 0xA) << 4) | (d2 if (d3 or d2) else 0xA)
                mem[0x9E] = 0xAA
                mem[0x9F] |= 0x04  # Dezimalpunkt an (123.4)
                if not sp:
                    return "rts", (a, x, y)
                pc = sp.pop()
                continue
            if pc == 0xA7A5:
                self.trip_km_x10 = 0
                self.trip_reset_count += 1
                if not sp:
                    return "rts", (a, x, y)
                pc = sp.pop()
                continue
            if pc in (0x7099, 0x7086, 0x7184):
                return ("off_ok" if pc == 0x7184 else "stepper_ok"), (a, x, y)

            op = mem[pc]; pc = (pc + 1) & 0xFFFF
            if op == 0x60:
                if not sp:
                    return "rts", (a, x, y)
                pc = sp.pop()
            elif op == 0x20:
                tgt = mem[pc] | (mem[pc + 1] << 8); pc = (pc + 2) & 0xFFFF
                sp.append(pc); pc = tgt
            elif op == 0x4C:
                pc = mem[pc] | (mem[pc + 1] << 8)
            elif op == 0x7C:
                ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF
                pc = mem[ea] | (mem[ea + 1] << 8)
            elif op == 0xEA: pass
            elif op == 0x18: fl["C"] = 0
            elif op == 0x38: fl["C"] = 1
            elif op == 0x48: sp.append(a)
            elif op == 0x68: a = _nz(sp.pop())
            elif op == 0xDA: sp.append(x)
            elif op == 0xFA: x = _nz(sp.pop())
            elif op == 0x5A: sp.append(y)
            elif op == 0x7A: y = _nz(sp.pop())
            elif op == 0x08: sp.append(fl.copy())
            elif op == 0x28: fl.update(sp.pop())
            elif op == 0xA9: a = _nz(mem[pc]); pc += 1
            elif op == 0xA2: x = _nz(mem[pc]); pc += 1
            elif op == 0xA0: y = _nz(mem[pc]); pc += 1
            elif op == 0xA5: a = _nz(mem[mem[pc]]); pc += 1
            elif op == 0xA6: x = _nz(mem[mem[pc]]); pc += 1
            elif op == 0xA4: y = _nz(mem[mem[pc]]); pc += 1
            elif op == 0xAD: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; a = _nz(mem[ea])
            elif op == 0xAE: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; x = _nz(mem[ea])
            elif op == 0xAC: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; y = _nz(mem[ea])
            elif op == 0xBD: ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF; pc += 2; a = _nz(mem[ea])
            elif op == 0xB9: ea = ((mem[pc] | (mem[pc + 1] << 8)) + y) & 0xFFFF; pc += 2; a = _nz(mem[ea])
            elif op == 0xB2:
                zp = mem[pc]; pc += 1
                ea = mem[zp] | (mem[(zp + 1) & 0xFF] << 8); a = _nz(mem[ea])
            elif op == 0x85: mem[mem[pc]] = a; pc += 1
            elif op == 0x86: mem[mem[pc]] = x; pc += 1
            elif op == 0x84: mem[mem[pc]] = y; pc += 1
            elif op == 0x95: mem[(mem[pc] + x) & 0xFF] = a; pc += 1
            elif op == 0x8D: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = a
            elif op == 0x8E: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = x
            elif op == 0x8C: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = y
            elif op == 0x9D: ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF; pc += 2; mem[ea] = a
            elif op == 0x99: ea = ((mem[pc] | (mem[pc + 1] << 8)) + y) & 0xFFFF; pc += 2; mem[ea] = a
            elif op == 0x64: mem[mem[pc]] = 0; pc += 1
            elif op == 0x74: mem[(mem[pc] + x) & 0xFF] = 0; pc += 1
            elif op == 0x9C: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = 0
            elif op == 0x9E: ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF; pc += 2; mem[ea] = 0
            elif op == 0x29: a = _nz(a & mem[pc]); pc += 1
            elif op == 0x25: a = _nz(a & mem[mem[pc]]); pc += 1
            elif op == 0x2D: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; a = _nz(a & mem[ea])
            elif op == 0x09: a = _nz(a | mem[pc]); pc += 1
            elif op == 0x05: a = _nz(a | mem[mem[pc]]); pc += 1
            elif op == 0x0D: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; a = _nz(a | mem[ea])
            elif op == 0x49: a = _nz(a ^ mem[pc]); pc += 1
            elif op == 0x69:
                v = mem[pc]; pc += 1; res = a + v + fl["C"]; fl["C"] = int(res > 0xFF); a = _nz(res)
            elif op == 0x65:
                v = mem[mem[pc]]; pc += 1; res = a + v + fl["C"]; fl["C"] = int(res > 0xFF); a = _nz(res)
            elif op == 0x6D:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; res = a + mem[ea] + fl["C"]; fl["C"] = int(res > 0xFF); a = _nz(res)
            elif op == 0xE9:
                v = mem[pc]; pc += 1; res = a - v - (1 - fl["C"]); fl["C"] = int(res >= 0); a = _nz(res)
            elif op == 0xE5:
                v = mem[mem[pc]]; pc += 1; res = a - v - (1 - fl["C"]); fl["C"] = int(res >= 0); a = _nz(res)
            elif op == 0xED:
                ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; res = a - mem[ea] - (1 - fl["C"]); fl["C"] = int(res >= 0); a = _nz(res)
            elif op == 0xC9: v = mem[pc]; pc += 1; fl["C"] = int(a >= v); _nz(a - v)
            elif op == 0xC5: v = mem[mem[pc]]; pc += 1; fl["C"] = int(a >= v); _nz(a - v)
            elif op == 0xCD: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; v = mem[ea]; fl["C"] = int(a >= v); _nz(a - v)
            elif op == 0xDD: ea = ((mem[pc] | (mem[pc + 1] << 8)) + x) & 0xFFFF; pc += 2; v = mem[ea]; fl["C"] = int(a >= v); _nz(a - v)
            elif op == 0xD9: ea = ((mem[pc] | (mem[pc + 1] << 8)) + y) & 0xFFFF; pc += 2; v = mem[ea]; fl["C"] = int(a >= v); _nz(a - v)
            elif op == 0xE0: v = mem[pc]; pc += 1; fl["C"] = int(x >= v); _nz(x - v)
            elif op == 0xE4: v = mem[mem[pc]]; pc += 1; fl["C"] = int(x >= v); _nz(x - v)
            elif op == 0xEC: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; v = mem[ea]; fl["C"] = int(x >= v); _nz(x - v)
            elif op == 0xC0: v = mem[pc]; pc += 1; fl["C"] = int(y >= v); _nz(y - v)
            elif op == 0x89: v = mem[pc]; pc += 1; fl["Z"] = int((a & v) == 0)
            elif op == 0x24: v = mem[mem[pc]]; pc += 1; fl["Z"] = int((a & v) == 0); fl["V"] = int((v & 0x40) != 0); fl["N"] = int((v & 0x80) != 0)
            elif op == 0x2C: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; v = mem[ea]; fl["Z"] = int((a & v) == 0); fl["V"] = int((v & 0x40) != 0); fl["N"] = int((v & 0x80) != 0)
            elif op == 0x04: zp = mem[pc]; pc += 1; fl["Z"] = int((mem[zp] & a) == 0); mem[zp] |= a
            elif op == 0x14: zp = mem[pc]; pc += 1; fl["Z"] = int((mem[zp] & a) == 0); mem[zp] &= (~a) & 0xFF
            elif op == 0x0C: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; fl["Z"] = int((mem[ea] & a) == 0); mem[ea] |= a
            elif op == 0x1C: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; fl["Z"] = int((mem[ea] & a) == 0); mem[ea] &= (~a) & 0xFF
            elif op == 0xE6: zp = mem[pc]; pc += 1; mem[zp] = _nz(mem[zp] + 1)
            elif op == 0xC6: zp = mem[pc]; pc += 1; mem[zp] = _nz(mem[zp] - 1)
            elif op == 0xEE: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = _nz(mem[ea] + 1)
            elif op == 0xCE: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; mem[ea] = _nz(mem[ea] - 1)
            elif op == 0x06: zp = mem[pc]; pc += 1; fl["C"] = int((mem[zp] & 0x80) != 0); mem[zp] = _nz(mem[zp] << 1)
            elif op == 0x26: zp = mem[pc]; pc += 1; c = fl["C"]; fl["C"] = int((mem[zp] & 0x80) != 0); mem[zp] = _nz((mem[zp] << 1) | c)
            elif op == 0x2E: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; c = fl["C"]; fl["C"] = int((mem[ea] & 0x80) != 0); mem[ea] = _nz((mem[ea] << 1) | c)
            elif op == 0x46: zp = mem[pc]; pc += 1; fl["C"] = mem[zp] & 1; mem[zp] = _nz(mem[zp] >> 1)
            elif op == 0x4E: ea = mem[pc] | (mem[pc + 1] << 8); pc += 2; fl["C"] = mem[ea] & 1; mem[ea] = _nz(mem[ea] >> 1)
            elif op == 0x66: zp = mem[pc]; pc += 1; c = fl["C"]; fl["C"] = mem[zp] & 1; mem[zp] = _nz((mem[zp] >> 1) | (c << 7))
            elif op == 0x0A: fl["C"] = int((a & 0x80) != 0); a = _nz(a << 1)
            elif op == 0x2A: c = fl["C"]; fl["C"] = int((a & 0x80) != 0); a = _nz((a << 1) | c)
            elif op == 0x4A: fl["C"] = a & 1; a = _nz(a >> 1)
            elif op == 0x6A: c = fl["C"]; fl["C"] = a & 1; a = _nz((a >> 1) | (c << 7))
            elif op == 0x1A: a = _nz(a + 1)
            elif op == 0x3A: a = _nz(a - 1)
            elif op == 0xE8: x = _nz(x + 1)
            elif op == 0xCA: x = _nz(x - 1)
            elif op == 0xC8: y = _nz(y + 1)
            elif op == 0x88: y = _nz(y - 1)
            elif op == 0xAA: x = _nz(a)
            elif op == 0x8A: a = _nz(x)
            elif op == 0xA8: y = _nz(a)
            elif op == 0x98: a = _nz(y)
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
                raise RuntimeError(f"Unbekannter 65C02-Opcode 0x{op:02X} @ 0x{pc - 1:04X}")
        raise RuntimeError(f"65C02-Emulator: Schrittlimit ueberschritten bei 0x{pc:04X}")

    def decode_trip_lcd(self) -> str:
        """Dekodiert die 4 Ziffern + Dezimalpunkt aus dem echten 65C02-RAM ($9C/$9D/$9E/$9F)."""
        c9c, c9d = self.mem[0x9C], self.mem[0x9D]
        d3 = LCD_CODE_MAP.get((c9d >> 4) & 0xF, "?")
        d2 = LCD_CODE_MAP.get(c9d & 0xF, "?")
        d1 = LCD_CODE_MAP.get((c9c >> 4) & 0xF, "?")
        d0 = LCD_CODE_MAP.get(c9c & 0xF, "?")
        if self.mem[0x9F] & 0x04:
            return f"{d3}{d2}{d1}.{d0}"
        return f"{d3}{d2}{d1}{d0}"

    def decode_outside_temp(self) -> str:
        raw = self.mem[0x0C85]
        if raw == 0xFF:
            return "---.- degC"
        val = raw / 2.0 - 50.0
        sign = "+" if val > 0 else ""
        return f"{sign}{val:.1f} degC"

    def set_ignition(self, on: bool):
        was_on = self.ignition_on
        self.ignition_on = bool(on)
        if on:
            self.mem[0x63] = 0x40
            if not was_on:
                self.mem[0x12E1] = 0x1E  # 30 Ticks Kl.15-EIN-Timer
                self.mem[0x12DE] = 0x03
        else:
            self.mem[0x63] = 0x00
            self.mem[0x12E1] = 0x00

    def step(self, rpm: float = 0.0, coolant_c: float = 90.0, fuel_l: float = 21.0, kmh: float = 0.0,
             oil_c: float = 90.0, load_pct: float = 25.0, pedal_pct: float = 15.0,
             iat_c: float = 28.0, boost_mbar: float = 1400.0, outside_c: float = 18.5,
             gra_active: bool = False, gra_set_kmh: int = 120, gra_standby: bool = False,
             fuel_lh: float = 0.8,
             headlights_on: bool = False, button_pressed: bool = False, bc_stalk_dir: int = 0,
             kanal19_override: int = None, smooth_needles: bool = True) -> dict:
        """Fuehrt einen 20-ms-Tacho-Tick aus (inkl. Timer, CAN-RAM, Haupt-MCU- & FIS-65C02-Hooks)."""
        mem = self.mem
        if kanal19_override is not None:
            k = (self.eeprom[vdo_a2.KANAL19_EEPROM_OFF] & ~0x48)
            k |= (0x40 if (int(kanal19_override) & 1) else 0) | (0x08 if (int(kanal19_override) & 2) else 0)
            mem[vdo_a2.KANAL19_RAM_ADDR] = k

        # 1) Sensoren & CAN-RAM setzen (wie echte Hardware / FullCAN-Mailboxes nach B1:$0196!)
        mem[0x0CD8] = max(1, min(0xFE, int(round(oil_c + 60.0))))
        mem[0x0AEE] = max(1, min(0xFE, int(round((coolant_c + 48.0) / 0.75))))
        mem[0x0AF1] = max(0, min(0xFF, int(round(load_pct * 256.0 / 100.0))))
        mem[0x0AF3] = max(0, min(0x7F, int(round(rpm / 64.0))))
        mem[0x1B3B] = max(0, min(250, int(round(pedal_pct * 2.5))))  # CAN 0x280 Byte 5 (MB $1B30)
        mem[0x0A9F] = max(0, min(0x7E, int(round(fuel_l))))
        sp16 = max(0, min(0xFFFF, int(round(kmh * 16.0))))
        struct.pack_into("<H", mem, 0x0328, sp16)
        struct.pack_into("<H", mem, 0x0338, sp16)
        mem[0x0C85] = max(0, min(0xFE, int(round((outside_c + 50.0) * 2.0))))
        mem[0x0F16] = mem[0x0C85]
        # 16-Bit-Kraftstoff-Verbrauchszaehler ($4D/$4E): 147 Aufrufe (~73,5 Steps) * delta/32 = fuel_lh*10
        if self.ignition_on and fuel_lh > 0:
            self._fuel_acc = (self._fuel_acc + (fuel_lh * 10.0 * 32.0 / 73.5)) % 65536.0
            f16 = int(self._fuel_acc) & 0xFFFF
            mem[0x4D] = f16 & 0xFF
            mem[0x4E] = (f16 >> 8) & 0xFF
        # CAN-Slot 11 ($0AEB): pruefen ob 0x70 (IAT) oder 0xB1 (Boost) gepatcht ist
        can11_val = self.mem[HOOK_CAN_SLOT11] if self.has_patch else 0x58
        if can11_val == 0xB1:
            mem[0x0AEB] = max(0, min(0xFE, int(round(boost_mbar / 10.0))))
        else:
            mem[0x0AEB] = max(1, min(0xFE, int(round((iat_c + 48.0) / 0.75))))
        mem[0x0AFF] = 0x00  # Kein CAN-Timeout
        # GRA CAN 0x288 (MB $1B40 nach B1:$0196): Byte 2 ($0AEF/$1B48) + Byte 4 ($1B4A = MO2_GRA_Soll / 1,28)
        mem[0x0AEF] = 0x40 if gra_active else 0x00
        mem[0x1B48] = mem[0x0AEF]
        if (gra_active or gra_standby) and gra_set_kmh > 0:
            gra_raw = max(1, min(199, int(round(gra_set_kmh / 1.28125))))
        else:
            gra_raw = 0x00
        mem[0x1B4A] = gra_raw
        mem[0x0287] = 0x04 if button_pressed else 0x00
        # Serien-Licht (Kl.58d)
        if headlights_on:
            mem[0x0F83] = 0xA0; mem[0x0CD4] = 0xA0; mem[0x1F50] = 0xA0
            mem[0x0CD6] = 0xA0; mem[0x1F51] = 0xA0
        else:
            mem[0x0F83] = 0x00; mem[0x0CD6] = 0x00
            if not self.has_display_1c and not self.has_stepper_6f51:
                mem[0x0CD4] = 0x00; mem[0x1F50] = 0x00; mem[0x1F51] = 0x00

        # 2) ROM-Sollwerte fuer 4 Schrittmotoren aus den echten EEPROM-Kennlinien berechnen
        if self.ignition_on:
            st = vdo_a2.gauge_steps_for_values(self.eeprom, rpm=rpm, temp_c=coolant_c, fuel_l=fuel_l, kmh=kmh)
            struct.pack_into("<4H", mem, 0x12D6, int(st["rpm"]), int(st["tank"]), int(st["temp"]), int(st["tacho"]))
            if mem[0x12DE] == 0:
                mem[0x12DE] = 3
                if mem[0x12E1] > 0:
                    mem[0x12E1] -= 1
            else:
                mem[0x12DE] -= 1
        else:
            struct.pack_into("<4H", mem, 0x12D6, 0, 0, 0, 0)

        # 3) Display-/Licht-/GRA-Hook ($A6AD -> JSR $114B bzw. $AA4B) + FIS-Coprozessor-65C02
        #    Im echten KI laeuft $A6AD alle 7,8 ms -> ca. 2x je 20-ms-Tick
        for sub_i in range(2):
            self._tick_ipc_rpc()
            self._run_cpu(0xA6AD)
            if self.has_fis_text:
                self._tick_fis_cpu(bc_stalk_dir=(bc_stalk_dir if sub_i == 0 else 0))

        # 4) Stepper-Hook ausfuehren
        if self.has_stepper_6f51:
            self._run_cpu(vdo_a2.SW7300_STEPPER_HOOK, x_in=(0x08 if self.ignition_on else 0x18))
            raw_t = struct.unpack_from("<4H", mem, 0x12D6)
        elif self.has_stepper_1c and self.ignition_on:
            raw_list = []
            for m_idx in range(4):
                self._run_cpu(0x7295, y_in=m_idx)
                zp = mem[0x7910 + m_idx]
                hw_val = mem[zp] | (mem[(zp + 1) & 0xFF] << 8)
                raw_list.append(max(0, hw_val - vdo_a2.SW7300_STEPPER_ZERO_OFFSET))
            raw_t = tuple(raw_list)
        else:
            raw_t = struct.unpack_from("<4H", mem, 0x12D6)

        # 5) Realistische Schrittmotor-Rampe
        vel_max = (145.0, 62.0, 62.0, 145.0)
        for i in range(4):
            if smooth_needles:
                diff = float(raw_t[i]) - self.cur_steps[i]
                self.cur_steps[i] += max(-vel_max[i], min(vel_max[i], diff))
            else:
                self.cur_steps[i] = float(raw_t[i])

        return {
            "steps": tuple(self.cur_steps),
            "targets": raw_t,
            "ptr_pwm": mem[0x1F50],
            "scale_pwm": mem[0x1F51],
            "trip_lcd": self.decode_trip_lcd(),
            "outside_lcd": self.decode_outside_temp(),
            "fis_text": self.fis_text,
            "fis_active": self.fis_active,
            "fis_zone": self.fis_zone,
            "fis_bc_page": self.fis_bc_page,
            "fis_bc_top": self.fis_bc_top,
            "fis_bc_bot": self.fis_bc_bot,
            "fis_bc_top_big": getattr(self, "fis_bc_top_big", False),
            "fis_bc_bot_big": getattr(self, "fis_bc_bot_big", False),
            "mfa_gra_kmh": (mem[0x0C8C] if (mem[0x0C87] & 0x02) else None),
            "sweep_lamps_on": bool(self.sweep_lamps_mask != 0),
            "timer_12e1": mem[0x12E1],
        }


# --------------------------------------------------------------------------- Automatischer 65C02-Selbsttest

def verify_custom_patch_65c02(eeprom_mod: bytes, cfg: PatchConfig) -> dict:
    """Prueft ALLE aktivierten Bausteine des generierten Patches direkt im 65C02-Emulator."""
    sim = A2ClusterSim(eeprom_mod)
    if not sim.has_patch:
        raise ValueError("Custom-Patch-Selbsttest: Block 2 nicht gueltig erkannt")

    # 1) Werkspatch 2 pruefen (falls vorhanden)
    if sim.has_fp2:
        sim.mem[0x0CA7] = 0x55
        sim.mem[0x0CA8] = 0x10
        st, _ = sim._run_cpu(vdo_a2.FACTORY_PATCH_2_HOOK)
        if st != "rts" or sim.mem[0x0CA7] != 0x00 or sim.mem[0x0CA8] != 0x13:
            raise ValueError("Custom-Patch-Selbsttest: Werkspatch 2 fehlgeschlagen")

    # 2) Staging pruefen
    t4 = tuple(int(v) for v in cfg.targets)
    if cfg.staging_mode == "kanal19":
        # 0xxxx -> AUS (mit RPM=0, Temp=30, Tank=0, km/h=0 -> kein Zeigerausschlag ueber Nullpunkt!)
        sim.set_ignition(False); sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, kanal19_override=0, smooth_needles=False)
        sim.set_ignition(True)
        for _ in range(40):
            r = sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, kanal19_override=0, smooth_needles=False)
            if r["targets"][0] > 50 or r["targets"][3] > 50:
                raise ValueError(f"Selbsttest Kanal 19 (0xxxx AUS): unerwarteter Ausschlag {r['targets']}")
        # 1xxxx -> 2 Zeiger
        sim.set_ignition(False); sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, kanal19_override=1, smooth_needles=False)
        sim.set_ignition(True)
        p1 = [0, 0, 0, 0]
        for _ in range(140):
            r = sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, kanal19_override=1, smooth_needles=False)
            for i in range(4):
                p1[i] = max(p1[i], r["targets"][i])
        if p1[0] != t4[0] or p1[3] != t4[3]:
            raise ValueError(f"Selbsttest Kanal 19 (1xxxx 2Z): {p1} != {t4}")
        # 3xxxx -> 4 Zeiger (+ Licht falls light_mode == 'kanal19')
        sim.set_ignition(False); sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, kanal19_override=3, smooth_needles=False)
        sim.set_ignition(True)
        p3 = [0, 0, 0, 0]
        pwms = []
        for _ in range(140):
            r = sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, kanal19_override=3, oil_c=95.0, smooth_needles=False)
            for i in range(4):
                p3[i] = max(p3[i], r["targets"][i])
            pwms.append((r["ptr_pwm"], r["scale_pwm"]))
        if tuple(p3) != t4:
            raise ValueError(f"Selbsttest Kanal 19 (3xxxx 4Z): {p3} != {t4}")
        if cfg.light_mode == "kanal19" and pwms[-1] != (0xFE, 0xFE):
            raise ValueError(f"Selbsttest Kanal 19 (3xxxx Licht): erwartet (0xFE,0xFE), erhalten {pwms[-1]}")
    elif cfg.staging_mode in ("2z", "4z"):
        sim.set_ignition(False); sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, smooth_needles=False)
        sim.set_ignition(True)
        pk = [0, 0, 0, 0]
        for _ in range(140):
            r = sim.step(rpm=0, coolant_c=30.0, fuel_l=0.0, kmh=0.0, smooth_needles=False)
            for i in range(4):
                pk[i] = max(pk[i], r["targets"][i])
        if cfg.staging_mode == "2z" and (pk[0] != t4[0] or pk[3] != t4[3]):
            raise ValueError(f"Selbsttest 2Z-Staging fehlgeschlagen: {pk}")
        if cfg.staging_mode == "4z" and tuple(pk) != t4:
            raise ValueError(f"Selbsttest 4Z-Staging fehlgeschlagen: {pk} != {t4}")

    # 3) Beleuchtung: Kl.58d-Vorrang & Goodbye-Fade-Out pruefen
    if cfg.light_mode != "aus":
        k_ov = 3 if cfg.light_mode == "kanal19" else None
        sim.set_ignition(True)
        sim.mem[0x12E1] = 0
        # Warmfahr-Dimmer testen
        if cfg.warmup_dim:
            r_cold = sim.step(oil_c=max(50, cfg.warmup_temp_c - 15), kanal19_override=k_ov, smooth_needles=False)
            r_warm = sim.step(oil_c=cfg.warmup_temp_c + 15, kanal19_override=k_ov, smooth_needles=False)
            if not (0 < r_cold["ptr_pwm"] < r_warm["ptr_pwm"]):
                raise ValueError(f"Selbsttest Warmfahr-Dimmer fehlgeschlagen: kalt={r_cold['ptr_pwm']}, warm={r_warm['ptr_pwm']}")
        # Serien-Licht Kl.58d hat immer Vorrang
        r_hl = sim.step(headlights_on=True, kanal19_override=k_ov, smooth_needles=False)
        if r_hl["ptr_pwm"] != 0xA0 or r_hl["scale_pwm"] != 0xA0:
            raise ValueError("Selbsttest: Kl.58d-Serien-Dimmer wurde ueberschrieben")
        # Kl.15 AUS -> Licht geht aus (mit/ohne Goodbye-Fade)
        sim.step(oil_c=95.0, headlights_on=False, kanal19_override=k_ov, smooth_needles=False)
        sim.set_ignition(False)
        for _ in range(40):
            r_off = sim.step(headlights_on=False, kanal19_override=k_ov, smooth_needles=False)
        if r_off["ptr_pwm"] != 0 or r_off["scale_pwm"] != 0:
            raise ValueError(f"Selbsttest Kl.15 AUS: Licht nicht auf 0 ({r_off['ptr_pwm']}, {r_off['scale_pwm']})")

    # 4) Oeltemp auf analoger Temp-Nadel (inkl. 105-degC-Wasser-Sicherheitsnetz!)
    if cfg.oil_on_temp_needle:
        sim.set_ignition(True); sim.mem[0x12E1] = 0
        r_oil = sim.step(coolant_c=90.0, oil_c=110.0, smooth_needles=False)
        r_hot_w = sim.step(coolant_c=122.0, oil_c=80.0, smooth_needles=False)
        if r_oil["targets"][2] <= 800:
            raise ValueError(f"Selbsttest Oeltemp-Nadel zu niedrig: {r_oil['targets'][2]}")
        if r_hot_w["targets"][2] <= 900:
            raise ValueError(f"Selbsttest Wasser-Sicherheitsnetz fehlgeschlagen: {r_hot_w['targets'][2]}")

    # 5) GRA / Tempomat testen (CAN 0x288 Byte 4 $1B4A * 1,28 + SET / ON / Original-FIS MFA)
    use_fis = (cfg.fis_target != "aus")
    use_fis_bc = (cfg.fis_target == "fis_bc")
    if cfg.gra_display == "fis_mfa":
        sim.set_ignition(True); sim.mem[0x12E1] = 0
        r_g = sim.step(outside_c=18.5, gra_active=True, gra_set_kmh=120, smooth_needles=False)
        if r_g["mfa_gra_kmh"] is None or abs(r_g["mfa_gra_kmh"] - 120) > 1:
            raise ValueError(f"Selbsttest GRA-FIS-MFA ($0C8C/$0C87) fehlgeschlagen: {r_g['mfa_gra_kmh']}")
        r_goff = sim.step(outside_c=18.5, gra_active=False, gra_standby=False, gra_set_kmh=0, smooth_needles=False)
        if r_goff["mfa_gra_kmh"] is not None:
            raise ValueError(f"Selbsttest GRA-FIS-MFA-Rueckkehr fehlgeschlagen: {r_goff['mfa_gra_kmh']}")
    elif cfg.gra_display == "outside_div10":
        sim.set_ignition(True); sim.mem[0x12E1] = 0
        r_g = sim.step(outside_c=18.5, gra_active=True, gra_set_kmh=120, smooth_needles=False)
        if "+12.0" not in r_g["outside_lcd"]:
            raise ValueError(f"Selbsttest GRA-Aussentemp fehlgeschlagen: {r_g['outside_lcd']}")
        r_goff = sim.step(outside_c=18.5, gra_active=False, smooth_needles=False)
        if "+18.5" not in r_goff["outside_lcd"]:
            raise ValueError(f"Selbsttest GRA-Aussentemp-Rueckkehr fehlgeschlagen: {r_goff['outside_lcd']}")
    elif cfg.gra_display == "trip_auto":
        sim.set_ignition(True); sim.mem[0x12E1] = 0
        for _ in range(3):
            r_g = sim.step(gra_active=True, gra_set_kmh=120, smooth_needles=False)
        if use_fis and not use_fis_bc:
            if not r_g["fis_active"] or "SET" not in r_g["fis_text"] or "120" not in r_g["fis_text"]:
                raise ValueError(f"Selbsttest GRA-Auto im FIS fehlgeschlagen: '{r_g['fis_text']}'")
            if cfg.gra_show_standby:
                for _ in range(20):
                    r_on = sim.step(gra_active=False, gra_standby=True, gra_set_kmh=120, smooth_needles=False)
                if "ON" not in r_on["fis_text"] or "120" not in r_on["fis_text"]:
                    raise ValueError(f"Selbsttest GRA-Standby (ON) im FIS fehlgeschlagen: '{r_on['fis_text']}'")
            for _ in range(3):
                r_goff = sim.step(gra_active=False, gra_standby=False, smooth_needles=False)
            if r_goff["fis_active"]:
                raise ValueError(f"Selbsttest GRA-AUS-Rueckkehr im FIS fehlgeschlagen: '{r_goff['fis_text']}'")
        elif not use_fis:
            if "120" not in r_g["trip_lcd"]:
                raise ValueError(f"Selbsttest GRA-Auto-Popup im Tages-km-Display fehlgeschlagen: '{r_g['trip_lcd']}'")

    # 5b) Kontrollleuchten beim Sweep (IPC ch=2 cmd=0x0F [0x95, 0xFF, 0xFF]) pruefen
    if cfg.sweep_lamps and cfg.staging_mode != "aus":
        sim.set_ignition(False)
        for _ in range(4):
            sim.step(smooth_needles=False)
        sim.set_ignition(True)
        saw_on = False
        saw_off_after = False
        for _ in range(80):
            r_l = sim.step(smooth_needles=False)
            if r_l["sweep_lamps_on"]:
                saw_on = True
            elif saw_on:
                saw_off_after = True
        if not (saw_on and saw_off_after):
            raise ValueError(f"Selbsttest Kontrollleuchten-Sweep (IPC 0x0F) fehlgeschlagen: on={saw_on}, off={saw_off_after}")

    # 6) Anzeigeseiten per Tastendruck bzw. Wischerhebel pruefen (Tages-km ODER Dual-65C02-FIS!)
    pages = _effective_pages(cfg)
    if use_fis and (cfg.fis_boot_text or "").strip():
        # Begruessungstext direkt nach Zuendung EIN im Dual-65C02-Emulator verifizieren!
        sim.set_ignition(False)
        for _ in range(4):
            sim.step(smooth_needles=False)
        sim.set_ignition(True); sim.mem[0x12E1] = 0
        if use_fis_bc:
            for _ in range(5):
                sim.step(bc_stalk_dir=1, smooth_needles=False)
        saw_boot = False
        bt_first = (cfg.fis_boot_text or "").strip().split("|", 1)[0].strip().upper()[:6]
        for _ in range(120):
            r_b = sim.step(smooth_needles=False)
            if r_b["fis_active"] and bt_first and bt_first in r_b["fis_text"].upper():
                saw_boot = True
                break
        if not saw_boot:
            raise ValueError(f"Selbsttest FIS-Begruessungstext ('{bt_first}') fehlgeschlagen: '{r_b['fis_text']}'")
        # Restzeit des Boot-Timers ablaufen lassen, bevor die normalen Live-Seiten geprueft werden
        for _ in range(600):
            sim.step(smooth_needles=False)
    if use_fis_bc and pages:
        sim.set_ignition(True); sim.mem[0x12E1] = 0
        if "consumption" in pages:
            for _ in range(210):
                sim.step(fuel_lh=1.2, smooth_needles=False)
        # Per Wischerhebel ueber Serien-BC 0..4 auf eigene 2-zeilige BC-Seiten 5..7 blaettern!
        while sim.fis_bc_page != 4:
            sim.step(bc_stalk_dir=1, smooth_needles=False)
        n_bc = len(pages) // 2
        seen = []
        for _ in range(n_bc):
            sim.step(bc_stalk_dir=1, smooth_needles=False)
            for _ in range(40):
                r = sim.step(oil_c=94.0, coolant_c=88.0, kmh=105.0, fuel_l=31.0, rpm=3200.0,
                             load_pct=42.0, pedal_pct=36.0, iat_c=27.0, boost_mbar=1600.0, outside_c=19.0,
                             gra_active=True, gra_set_kmh=120, fuel_lh=1.2, smooth_needles=False)
            seen.append((r["fis_bc_top"], r["fis_bc_bot"]))
        if not all((t.strip() or b.strip()) for t, b in seen):
            raise ValueError(f"Selbsttest 2-zeilige FIS-BC-Seiten enthaelt leere Seite: {seen}")
        return {"ok": True, "lcd_samples": [f"{t.strip()} / {b.strip()}" for t, b in seen],
                "fis_samples": seen, "fis_mode": True}
    if pages:
        sim.set_ignition(True); sim.mem[0x12E1] = 0
        # Falls Verbrauch (l/h) aktiv: 210 Ticks (420 Aufrufe > 256+147) laufen lassen -> exaktes 147-Tick-Fenster
        if "consumption" in pages:
            for _ in range(210):
                sim.step(fuel_lh=1.2, smooth_needles=False)
        seen = []
        for _ in range(len(pages)):
            sim.step(button_pressed=True, oil_c=94.0, coolant_c=88.0, kmh=105.0, fuel_l=31.0,
                     load_pct=42.0, pedal_pct=36.0, iat_c=27.0, boost_mbar=1600.0, outside_c=19.0,
                     gra_active=False, gra_standby=False, fuel_lh=1.2, smooth_needles=False)
            r = sim.step(button_pressed=False, oil_c=94.0, coolant_c=88.0, kmh=105.0, fuel_l=31.0,
                         load_pct=42.0, pedal_pct=36.0, iat_c=27.0, boost_mbar=1600.0, outside_c=19.0,
                         gra_active=False, gra_standby=False, fuel_lh=1.2, smooth_needles=False)
            seen.append(r["fis_text"] if use_fis else r["trip_lcd"])
        if use_fis and not all(s.strip() for s in seen):
            raise ValueError(f"Selbsttest FIS-Seiten enthaelt leeren Text: {seen}")
        return {"ok": True, "lcd_samples": seen, "fis_samples": seen if use_fis else [], "fis_mode": use_fis}
    return {"ok": True, "lcd_samples": [], "fis_samples": [], "fis_mode": use_fis}


# --------------------------------------------------------------------------- FIS-Coprozessor: UART0-Objekte & RPC-Probe

# Verifizierte 92-Objekt-FIS-Sync-Tabelle ($D441 in Bank 2, 8Z0 920 931 G SW 73.00):
# Alle aktiven Haupt-MCU -> FIS-Coprozessor Objekte ueber Hardware-UART0 ($1F64-$1F68).
FIS_UART0_OBJECTS = {
    0x20: {"gruppe": "zyklisch", "len": 4,  "flag": 0x0EFE, "ram": 0x0EFF, "inhalt": "Master-Status / Systemflags"},
    0x24: {"gruppe": "zyklisch", "len": 3,  "flag": 0x0F31, "ram": 0x0F32, "inhalt": "Ereignisse / Gong / Warnungen ($0D59-$0D5B)"},
    0x30: {"gruppe": "zyklisch", "len": 8,  "flag": 0x0F54, "ram": 0x0F55, "inhalt": "Strecke / Status ($0351-$0355, $0231-$0232, $0C9B-$0C9C)"},
    0x31: {"gruppe": "zyklisch", "len": 8,  "flag": 0x0F5D, "ram": 0x0F5E, "inhalt": "Tempo ($0338/$0339), Wegstrecke ($02E8/$02E9), MFA ($0C87/$0C8C/$0C8D)"},
    0x32: {"gruppe": "zyklisch", "len": 8,  "flag": 0x0F66, "ram": 0x0F67, "inhalt": "Verbrauch / Drehzahl ($02EA/$02EB, $0ED1-$0ED5, $0E82)"},
    0x33: {"gruppe": "zyklisch", "len": 8,  "flag": 0x0F6F, "ram": 0x0F70, "inhalt": "Uhrzeit / Datum / Service ($05A1-$05A3, $066E, $02D7-$02D8, $0C9D-$0C9E)"},
    0x34: {"gruppe": "zyklisch", "len": 5,  "flag": 0x0F78, "ram": 0x0F79, "inhalt": "Gang / Automatik / 3L-Anzeige ($0C54-$0C56, $0C48-$0C49)"},
    0x38: {"gruppe": "zyklisch", "len": 8,  "flag": 0x0F1C, "ram": 0x0F1D, "inhalt": "MFA-Schalter & Kontrollstatus ($021B-$0220)"},
    0x3B: {"gruppe": "zyklisch", "len": 8,  "flag": 0x0F42, "ram": 0x0F43, "inhalt": "Check-Control / Lampenkontrolle ($0E85-$0E8C)"},
    0x3C: {"gruppe": "zyklisch", "len": 8,  "flag": 0x0F07, "ram": 0x0F08, "inhalt": "Tank / Reichweite ($03BF-$03C0, $004D-$004E, $0238-$0239)"},
    0x4C: {"gruppe": "zyklisch", "len": 10, "flag": 0x0FAF, "ram": 0x0FB0, "inhalt": "Komfort-CAN Tueren/Klappen ($0EA3-$0EAC aus CAN 0x541/0x543/0x545)"},
    0x4F: {"gruppe": "zyklisch", "len": 11, "flag": 0x0F10, "ram": 0x0F11, "inhalt": "Aussentemperatur ($0F16 <- $0C85, raw/2 - 50 degC) + MFA-Daten"},
    0x40: {"gruppe": "boot",     "len": 20, "flag": 0x0F8D, "ram": 0x06EC, "inhalt": "Boot-Kalibrierung / Codierung (0x40-0x50 gesendet bei B2:$C5EE-$C634)"},
    0x51: {"gruppe": "fis_patch", "len": 4, "flag": 0x0FBA, "ram": 0x1061, "inhalt": "FIS-Coprozessor-Patch-Header (EEPROM 0x32A Block 1 -> B1:$B028)"},
    0x52: {"gruppe": "fis_patch", "len": 20, "flag": 0x0FBB, "ram": 0x1065, "inhalt": "FIS-Coprozessor-Patch-Bloecke 0x52-0x5B (bis 10x20 B = 200 B ab $1065)"},
}

FIS_RPC_PROBE_RAM_ADDR = 0x1270
FIS_RPC_PROBE_RAM_LEN = 68  # 4-Byte-Header ("FIS" + count) + 4 x 16-Byte-Ergebnisslots ($1270-$12B3)

# 4 reine Lese-Probes ueber die verifizierte ROM-IPC-Engine ($8C/$8D -> $03E92 TX / $03D59 RX)
# an Kanal 0x02 (FIS-Coprozessor, verifiziert ueber Werks-RPC B2:$A7AD):
# Format je Eintrag: (titel, cmd, chan, tx_bytes, slot_lo)
FIS_RPC_PROBES = (
    ("Ident (ch=2, cmd=0x00)",               0x00, 0x02, b"",                       0x74),
    ("ReadMem24 ROM $00:2000 (cmd=0x04)",    0x04, 0x02, bytes([0x0C, 0x00, 0x20, 0x00]), 0x84),
    ("ReadMem24 RAM $00:0000 (cmd=0x04)",    0x04, 0x02, bytes([0x0C, 0x00, 0x00, 0x00]), 0x94),
    ("ReadMem16 $0000 (cmd=0x08)",           0x08, 0x02, bytes([0x0C, 0x00, 0x00]),       0xA4),
)

_IPC_NRC_NAMES = {
    0x11: "Service nicht unterstuetzt (NRC 0x11)",
    0x12: "RX-Puffer zu klein / Subfunktion (NRC 0x12)",
    0x22: "Bedingungen / Sicherheitsfreigabe fehlt (NRC 0x22)",
    0x31: "Adresse/Bereich ungueltig (NRC 0x31)",
    0x33: "Sicherheitszugriff gesperrt (NRC 0x33)",
}


def build_fis_rpc_probe_patch(eeprom_data: bytes, keep_factory: bool = True, verify: bool = True) -> dict:
    """Erzeugt einen harmlosen, rein lesenden FIS-Coprozessor-RPC-Probe-Patch (SW7300 Block 2).

    - Behaelt auf A2 D04/D06 BEIDE originalen Werks-ROM-Patches (Block 1 + Werkspatch 2).
    - Nutzt nur 1 zusaetzliche Hardware-Patch-Zelle: 0xA6AF -> 0x11 (JSR $AA4B -> JSR $114B).
    - Fuehrt ~1 s nach Kl.15 EIN vier rein lesende IPC-RPCs an Kanal 0x02 (FIS-Coprozessor) aus
      und legt das 68-Byte-Ergebnis unter RAM $1270-$12B3 ab (Auslese per kw1281test DumpMem 0x1270 68).
    """
    vdo_a2._check_len(eeprom_data)
    area = eeprom_data[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_AREA_LEN]
    parsed = vdo_a2.parse_sw7300_slot(area)
    has_fp1 = parsed["ok"] and parsed["block1"]["status"] == "ok" and len(parsed["block1"]["raw"]) == 26
    has_fp2 = (parsed["ok"] and parsed["block2"]["status"] == "ok"
               and any(a == vdo_a2.FACTORY_PATCH_2_HOOK for b, a, _ in parsed["block2"]["patches"] if b == 0))
    keep_fp = bool(keep_factory and has_fp1 and has_fp2)

    if keep_fp:
        b1_raw = parsed["block1"]["raw"]
        fp2_code = vdo_a2.FACTORY_PATCH_2_CODE
    else:
        b1_raw = b"\x00\x00\x00\x00"
        fp2_code = b""

    b2_ram_start = vdo_a2.SW7300_RAM_BASE + len(b1_raw)
    fp2_entry = b2_ram_start + 4
    l0 = fp2_entry + len(fp2_code)

    patches = []
    if keep_fp:
        patches.extend([
            (0x00, vdo_a2.FACTORY_PATCH_2_HOOK, 0x4C),
            (0x00, vdo_a2.FACTORY_PATCH_2_HOOK + 1, fp2_entry & 0xFF),
            (0x00, vdo_a2.FACTORY_PATCH_2_HOOK + 2, (fp2_entry >> 8) & 0xFF),
        ])
    patches.append((0x00, HOOK_DISPLAY_HI, 0x11))  # 1 Zelle: JSR $AA4B -> JSR $114B

    # Gap A (ab l0, 195 B auf D04/D06): Signatur "FISP" + 4x8-B-Tabelle + ST_POLL (st==3) + get_slot_x (~155 B!)
    gap_a_lines = ["SIG:", "DB $46", "DB $49", "DB $53", "DB $50", "PTBL:"]
    for _titel, cmd, chan, tx, slot_lo in FIS_RPC_PROBES:
        tx_pad = list(tx[:4]) + [0] * max(0, 4 - len(tx))
        for v in (cmd, chan, len(tx), tx_pad[0], tx_pad[1], tx_pad[2], tx_pad[3], slot_lo):
            gap_a_lines.append(f"DB ${v:02X}")

    gap_a_lines.extend([
        "ST_POLL:",
        "LDAa $1250",
        "CMP# $04", "BEQ got_done",
        "CMP# $05", "BEQ got_done",
        "DECa $125C",
        "BNE poll_ret",
        # Timeout: $8C/$8D sauber freigeben (wie Werks-ROM $A7F9)
        "LDA# $1B", "STAz $6B", "STAa $1F20", "NOP",
        "STZz $8C", "STZz $8D",
        "LDA# $1F", "STAz $6B", "STAa $1F20",
        "JSR get_slot_x",
        "LDA# $FF", "STAax $1200",
        "LDAa $1250", "STAax $1201",
        "STZax $1202",
        "BRA next_probe",

        "got_done:",
        "JSR get_slot_x",
        "LDAa $1250", "STAax $1200",
        "LDAa $1251", "STAax $1201",
        "LDAa $1250", "CMP# $04", "BNE no_rxlen",
        "LDAa $1254", "BRA save_rxlen",
        "no_rxlen:",
        "LDA# $00",
        "save_rxlen:",
        "STAax $1202",

        "next_probe:",
        "INCa $125B",
        "LDAa $125B", "STAa $1273",
        "CMP# $04", "BCC more_probes",
        "LDA# $04", "STAa $125A",
        "RTS",
        "more_probes:",
        "LDA# $10", "STAa $125C",
        "LDA# $01", "STAa $125A",
        "poll_ret:",
        "RTS",

        "ST_INIT:",
        "LDX# $02",
        "cp_sig:",
        "LDAax SIG",
        "STAax $1270",
        "DEX",
        "BPL cp_sig",
        "LDX# $40",
        "clr_all:",
        "STZax $1273",
        "DEX",
        "BPL clr_all",
        "STZa $125B",
        "LDA# $78", "STAa $125C",
        "LDA# $01", "STAa $125A",
        "RTS",
    ])

    # Entry @ $114B (ersetzt JSR $AA4B)
    entry_lines = [
        "ENTRY:",
        "JSR $AA4B",
        "LDAa $125A",
        "CMP# $04",
        "BEQ e_ret",
        "PHA", "PHX", "PHY",
        "JSR PROBE_STEP",
        "PLY", "PLX", "PLA",
        "e_ret:",
        "RTS",
    ]

    # Gap C direkt hinter ENTRY ($115E..~$1225, sicher unterhalb $1250!):
    # RAM:
    #   $1250..$1259 = 10-Byte-RPC-Deskriptor (state, err, cmd, chan, len, max_rx, tx_ptr, rx_ptr)
    #   $125A = st (0=Init, 1=Delay, 2=Start, 3=Poll/Timeout, 4=Fertig)
    #   $125B = idx (0..4)
    #   $125C = tmo (Tick-Zaehler)
    #   $125D..$1260 = TX-Nutzdaten-Puffer (4 B)
    #   $1270..$12B3 = 68-Byte-Ausgabeblock ("FIS" + count + 4x16 B Slots)
    step_lines = [
        "PROBE_STEP:",
        "LDAa $125A",
        "BNE st_nz",
        # st == 0: warten bis Kl.15 EIN ($63 & $40) und Boot-Timer $12E1 == 0
        "LDAz $63",
        "AND# $40",
        "BEQ ps_ret",
        "LDAa $12E1",
        "BNE ps_ret",
        "JMP ST_INIT",
        "ps_ret:",
        "RTS",

        "st_nz:",
        "CMP# $01",
        "BNE st_23",
        "DECa $125C",
        "BNE ps_ret",
        "LDA# $02", "STAa $125A",
        "RTS",

        "st_23:",
        "CMP# $02",
        "BEQ st_2_go",
        "JMP ST_POLL",

        "st_2_go:",
        # Nur senden, wenn Factory-RPC ($0CCD) und IPC-Queue ($8C/$8D) frei sind
        "LDAa $0CCD",
        "BNE ps_ret",
        "LDAz $8C",
        "ORAz $8D",
        "BNE ps_ret",
        # Y = idx * 8
        "LDAa $125B",
        "ASL", "ASL", "ASL",
        "TAY",
        "LDA# $01", "STAa $1250",
        "STZa $1251",
        "LDAay PTBL",   "STAa $1252",  # cmd
        "LDAay PTBL+1", "STAa $1253",  # chan
        "LDAay PTBL+2", "STAa $1254",  # tx_len
        "LDA# $0C",     "STAa $1255",  # max_rx = 12
        "LDA# $5D",     "STAa $1256",  # tx_ptr = $125D
        "LDA# $12",     "STAa $1257", "STAa $1259",
        "LDAay PTBL+3", "STAa $125D",
        "LDAay PTBL+4", "STAa $125E",
        "LDAay PTBL+5", "STAa $125F",
        "LDAay PTBL+6", "STAa $1260",
        "LDAay PTBL+7",                # slot_lo ($74/$84/$94/$A4)
        "TAX",
        "CLC", "ADC# $04", "STAa $1258",
        # Slot-Header vorbelegen: [01, 00, 00, (chan<<4)|cmd]
        "LDA# $01", "STAax $1200",
        "STZax $1201",
        "STZax $1202",
        "LDAa $1253", "ASL", "ASL", "ASL", "ASL",
        "ORAa $1252", "STAax $1203",
        # Atomar in $8C/$8D einhaengen (IRQ-Maske $1B -> $1F wie Werks-ROM $A816)
        "LDA# $1B", "STAz $6B", "STAa $1F20", "NOP",
        "LDAz $8C", "ORAz $8D", "BNE q_busy",
        "LDA# $50", "STAz $8C",
        "LDA# $12", "STAz $8D",
        "LDA# $1F", "STAz $6B", "STAa $1F20",
        "LDA# $C8", "STAa $125C",      # 200 Ticks (~1,5 s) Timeout
        "LDA# $03", "STAa $125A",
        "RTS",
        "q_busy:",
        "LDA# $1F", "STAz $6B", "STAa $1F20",
        "RTS",

        "get_slot_x:",
        "LDAa $125B",
        "ASL", "ASL", "ASL",
        "TAY",
        "LDAay PTBL+7",
        "TAX",
        "RTS",
    ]

    # 3-Pass-Assembly: Gap A (ab l0), Entry @ $114B, State-Machine direkt danach
    labels = {}
    code_buf = bytearray(800)
    code_end = l0
    for ps in range(3):
        out_a = _assemble_chunk(gap_a_lines, l0, labels, final=(ps == 2))
        if l0 + len(out_a) > RAM_DISPLAY_ENTRY:
            raise RuntimeError(f"FIS-Probe Gap A zu gross ({len(out_a)} B > {RAM_DISPLAY_ENTRY - l0} B)")
        out_ent = _assemble_chunk(entry_lines, RAM_DISPLAY_ENTRY, labels, final=(ps == 2))
        step_addr = RAM_DISPLAY_ENTRY + len(out_ent)
        out_stp = _assemble_chunk(step_lines, step_addr, labels, final=(ps == 2))
        code_end = step_addr + len(out_stp)
        if ps == 2:
            code_buf[0:len(out_a)] = out_a
            code_buf[RAM_DISPLAY_ENTRY - l0:RAM_DISPLAY_ENTRY - l0 + len(out_ent)] = out_ent
            code_buf[step_addr - l0:step_addr - l0 + len(out_stp)] = out_stp

    code_len = len(fp2_code) + (code_end - l0)
    if code_len % 2 != 0:
        code_len += 1
    full_code = fp2_code + bytes(code_buf[:code_len - len(fp2_code)])
    b2_raw = vdo_a2.build_sw7300_record(full_code, patches)
    combined = b1_raw + b2_raw
    b2_end_ram = b2_ram_start + len(b2_raw)
    if b2_end_ram >= 0x1250:
        raise ValueError(f"FIS-Probe-Code (Ende ${b2_end_ram:04X}) ueberlappt Arbeits-RAM $1250")
    if len(combined) > vdo_a2.PATCH_AREA_LEN:
        raise ValueError(f"FIS-Probe-Patch ({len(combined)} B) zu gross fuer {vdo_a2.PATCH_AREA_LEN} B")

    out = bytearray(eeprom_data)
    out[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + len(combined)] = combined
    res_eeprom = bytes(out)

    result = {
        "eeprom": res_eeprom,
        "combined": combined,
        "slots": len(patches),
        "belegt": len(b2_raw),
        "code_end_ram": b2_end_ram,
        "ram_addr": FIS_RPC_PROBE_RAM_ADDR,
        "ram_len": FIS_RPC_PROBE_RAM_LEN,
        "hat_werkspatch": keep_fp,
        "b0": b2_raw[0],
        "kw1281_cmd": f"kw1281test /dev/ttyUSB0 10400 17 DumpMem 0x{FIS_RPC_PROBE_RAM_ADDR:04X} {FIS_RPC_PROBE_RAM_LEN}",
    }
    if verify:
        result["selfcheck"] = verify_fis_rpc_probe_65c02(res_eeprom)
    return result


def decode_fis_rpc_probe_ram(raw_or_hex) -> dict:
    """Dekodiert den 68-Byte-RAM-Dump ($1270-$12B3) des FIS-Coprozessor-RPC-Probe-Patches.

    Akzeptiert entweder bytes/bytearray (68+ Byte) oder einen Hex-Text (z.B. aus kw1281test).
    """
    if isinstance(raw_or_hex, str):
        toks = [t for t in raw_or_hex.replace(":", " ").replace(",", " ").split() if len(t) == 2]
        cleaned = []
        for t in toks:
            try:
                cleaned.append(int(t, 16))
            except ValueError:
                pass
        data = bytes(cleaned)
    else:
        data = bytes(raw_or_hex)
    if len(data) < FIS_RPC_PROBE_RAM_LEN:
        raise ValueError(f"FIS-Probe-Dump zu kurz: {len(data)} Byte (erwartet >= {FIS_RPC_PROBE_RAM_LEN} Byte ab $1270)")
    # Falls ein groesserer Dump uebergeben wurde, Magic 'FIS' suchen (sonst ab Offset 0)
    off = 0
    if data[:3] != b"FIS":
        pos = data.find(b"FIS")
        if pos >= 0 and pos + FIS_RPC_PROBE_RAM_LEN <= len(data):
            off = pos
    blk = data[off:off + FIS_RPC_PROBE_RAM_LEN]
    magic_ok = blk[:3] == b"FIS"
    completed = blk[3]

    probes = []
    for i, (titel, cmd, chan, tx, _slot_lo) in enumerate(FIS_RPC_PROBES):
        s = blk[4 + i * 16:4 + (i + 1) * 16]
        st, err, rx_len, cmd_ch = s[0], s[1], min(12, s[2]), s[3]
        payload = s[4:4 + rx_len] if st == 0x04 else b""
        if st == 0x04:
            status_txt = f"OK ({rx_len} B)"
            detail = " ".join(f"{b:02X}" for b in payload)
            ascii_txt = "".join(chr(b) if 32 <= b < 127 else "." for b in payload)
        elif st == 0x05:
            status_txt = f"Antwort-Fehler (NRC 0x{err:02X})"
            detail = _IPC_NRC_NAMES.get(err, f"Slave-Fehlercode 0x{err:02X}")
            ascii_txt = ""
        elif st == 0xFF:
            where = "TX blockiert" if err == 0x01 else ("keine Antwort vom Slave" if err == 0x02 else f"State 0x{err:02X}")
            status_txt = f"Timeout ({where})"
            detail = where
            ascii_txt = ""
        elif st == 0x01:
            status_txt = "Laeuft noch ..."
            detail = ""
            ascii_txt = ""
        else:
            status_txt = f"Unbekannt / leer (0x{st:02X})"
            detail = ""
            ascii_txt = ""
        probes.append({
            "index": i,
            "titel": titel,
            "cmd": cmd,
            "chan": chan,
            "cmd_ch": cmd_ch,
            "state": st,
            "err": err,
            "rx_len": rx_len,
            "payload": payload,
            "status_text": status_txt,
            "detail": detail,
            "ascii": ascii_txt,
        })

    # Kurzfazit fuer den Nutzer
    p0, p1, p2, p3 = probes
    if not magic_ok:
        fazit = "Keine 'FIS'-Signatur gefunden - wurde der Probe-Patch geflasht und Kl.15 >= 3 s eingeschaltet?"
    elif p1["state"] == 0x04 or p2["state"] == 0x04 or p3["state"] == 0x04:
        fazit = "TREFFER: Der FIS-Coprozessor antwortet auf ReadMem! Ein vollstaendiger FIS-ROM-Dumper ueber EEPROM-Patch ist moeglich."
    elif p0["state"] == 0x04:
        fazit = (f"FIS-Coprozessor meldet Ident ({p0['detail']}), blockiert aber ReadMem "
                 f"(P1: {p1['status_text']}, P2: {p2['status_text']}, P3: {p3['status_text']}).")
    else:
        fazit = f"Keine positive RPC-Antwort auf Kanal 2 (Ident: {p0['status_text']})."

    return {
        "magic_ok": magic_ok,
        "completed": completed,
        "probes": probes,
        "fazit": fazit,
    }


def verify_fis_rpc_probe_65c02(eeprom_mod: bytes) -> dict:
    """Verifiziert den FIS-RPC-Probe-Patch im echten 65C02-Emulator (inkl. OK, NRC 0x22 & Timeout-Recovery)."""
    sim = A2ClusterSim(eeprom_mod)
    if not sim.has_patch or not sim.has_display_1c:
        raise ValueError("FIS-Probe-Selbsttest: Block 2 oder Hook 0xA6AF fehlt")

    # 1) Werkspatch 2 pruefen (falls vorhanden)
    if sim.has_fp2:
        sim.mem[0x0CA7] = 0x55
        sim.mem[0x0CA8] = 0x10
        st, _ = sim._run_cpu(vdo_a2.FACTORY_PATCH_2_HOOK)
        if st != "rts" or sim.mem[0x0CA7] != 0x00 or sim.mem[0x0CA8] != 0x13:
            raise ValueError("FIS-Probe-Selbsttest: Werkspatch 2 fehlgeschlagen")

    # 2) Mock fuer die FIS-Coprozessor-Antworten (testet alle 3 Pfade: OK, ERR/NRC, Timeout!)
    seen_calls = []

    def _mock_fis(chan, cmd, tx):
        seen_calls.append((chan, cmd, tx))
        if chan == 2 and cmd == 0x00:
            return ("ok", b"FIS730")  # 6 B Ident
        if chan == 2 and cmd == 0x04 and tx == bytes([0x0C, 0x00, 0x20, 0x00]):
            return ("err", 0x22)      # z.B. ROM gesperrt (NRC 0x22)
        if chan == 2 and cmd == 0x04 and tx == bytes([0x0C, 0x00, 0x00, 0x00]):
            return ("ok", bytes(range(0xA0, 0xAC)))  # 12 B RAM
        return None                   # Probe 3 (cmd 0x08): Timeout simulieren!

    sim.rpc_handler = _mock_fis
    sim.set_ignition(True)
    # 350 Ticks (je 2x $A6AD = 700 Aufrufe -> reicht fuer 120 Init + 3x16 Pause + 200 Timeout!)
    for _ in range(360):
        r = sim.step(smooth_needles=False)

    # Pruefen: Tages-km-Display ($AA4B) laeuft weiter normal
    if "123.4" not in r["trip_lcd"]:
        raise ValueError(f"FIS-Probe-Selbsttest: Tages-km-Display gestoppt ('{r['trip_lcd']}')")
    # Pruefen: IPC-Queue $8C/$8D nach Timeout wieder sauber auf 0
    if sim.mem[0x8C] != 0 or sim.mem[0x8D] != 0:
        raise ValueError("FIS-Probe-Selbsttest: $8C/$8D nach Timeout nicht freigegeben")
    # Pruefen: IRQ-Maske $6B/$1F20 sauber auf $1F
    if sim.mem[0x6B] != 0x1F or sim.mem[0x1F20] != 0x1F:
        raise ValueError(f"FIS-Probe-Selbsttest: IRQ-Maske nicht restauriert ($6B=0x{sim.mem[0x6B]:02X})")
    # Pruefen: State == 4 (fertig) & Ergebnisblock $1270-$12B3 dekodieren
    if sim.mem[0x125A] != 0x04:
        raise ValueError(f"FIS-Probe-Selbsttest: Zustandsautomat nicht fertig (st={sim.mem[0x125A]})")
    dec = decode_fis_rpc_probe_ram(bytes(sim.mem[FIS_RPC_PROBE_RAM_ADDR:FIS_RPC_PROBE_RAM_ADDR + FIS_RPC_PROBE_RAM_LEN]))
    if not dec["magic_ok"] or dec["completed"] != 4:
        raise ValueError(f"FIS-Probe-Selbsttest: Header/Count ungueltig ({dec})")
    p0, p1, p2, p3 = dec["probes"]
    if p0["state"] != 0x04 or p0["payload"] != b"FIS730":
        raise ValueError(f"FIS-Probe-Selbsttest: Probe 0 fehlgeschlagen ({p0})")
    if p1["state"] != 0x05 or p1["err"] != 0x22:
        raise ValueError(f"FIS-Probe-Selbsttest: Probe 1 (NRC) fehlgeschlagen ({p1})")
    if p2["state"] != 0x04 or p2["payload"] != bytes(range(0xA0, 0xAC)):
        raise ValueError(f"FIS-Probe-Selbsttest: Probe 2 (12 B) fehlgeschlagen ({p2})")
    if p3["state"] != 0xFF or p3["err"] != 0x02:
        raise ValueError(f"FIS-Probe-Selbsttest: Probe 3 (Timeout) fehlgeschlagen ({p3})")
    return {"ok": True, "calls": len(seen_calls), "decoded": dec}
