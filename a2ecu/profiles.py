"""
Steuergeraete-Profile. Jede Angabe ist als belegt (aus Code/Dateien bestaetigt)
oder offen gekennzeichnet; offene Punkte fuehren im Flash-Ablauf zu Rueckfragen.
"""
from dataclasses import dataclass, field


@dataclass
class Profile:
    key: str
    title: str
    hw_hint: str
    image_base: int            # CPU-Adresse von Offset 0 im Image
    image_size: int
    endian: str                # Wortreihenfolge der Software (fuer Hinweise)
    eeprom: str
    sgo_format: int
    protected: tuple           # (start, ende) Bootbereich, wird nie geloescht/geschrieben
    obd_flash: str             # "belegt" | "teilweise belegt" | "offen"
    obd_read: str
    kline_addresses: tuple
    erase_fingerprint: bool    # 4MV: 6 Byte (nicht alle 0) hinter Start/Ende bei 31 C4
    transfer_chunk: int        # Nutzdaten je 0x36
    bootmode: str              # Werkzeug fuer Bootmode oder ""
    rom_checksum: str          # "4mv" | "me7" | ""
    obd_write: bool = True     # SGO-Flashen ueber OBD erlaubt
    obd_read_via: str = "vag"  # "vag" (a2ecu.flash) | "med7diag"
    obd_write_experimental: bool = False   # OBD-Schreiben nur mit --experimentell (Fallnetz Bootmode)
    sgo_layout: tuple = ()     # Blockaufteilung fuer selbst erzeugte SGOs: ((start, ende), ...)
    busy_nrcs: tuple = (0x21,)  # NRCs, bei denen 33 C4/C5 wiederholt wird
    abschluss_c5: int = 0      # Abschluss-Schritt: nach je n erfolgreichen 33 C5 einer Sitzung (0 = keiner)
    fast_chunk: int = 0        # Modus "schnell": Nutzdaten je 0x36 (0 = wie sicher)
    fast_belegt: bool = False  # Modus "schnell" schon am Geraet erfolgreich?
    ident_bereich: tuple = ()  # vom Bootloader gesicherter Ident-Bereich (start, ende) - bleibt beim Flashen
    ident_sicherung: tuple = ()  # wo der Bootloader ihn sichert (im Bootbereich)
    boot_eeprom_cs: tuple = ()   # Bootmode: Chip-Select des EEPROM fuer ME7BootTool -SSC (Port, Pin)
    kline_bauds: tuple = (10400,)  # Baudraten fuer die K-Line, nacheinander versucht
    login_sperre_bit: int = 0      # Bootloader: Bit im 6. Byte der Antwort auf 1A 9C = Login-Sperrzeit laeuft
    bootloader_kennung: bytes = b""  # erwartete Kennung in 1A 9B des Bootloaders (SA2 nur dafuer geprueft)
    login_verbot_bit: int = 0      # Bit im 6. Byte von 1A 9C: Login wuerde sofort die Sperre ausloesen
    sektoren_obd: tuple = ()   # loeschbare Einheiten ueber OBD fuer "nur Aenderungen"
    notes: list = field(default_factory=list)


PROFILES = {
    "4mv": Profile(
        key="4mv", title="Magneti Marelli IAW 4MV (A2 1.4 BBY)",
        hw_hint="036906034xx, 68k CPU32, Flash 29F400BB 512 KB, EEPROM 95080",
        image_base=0x000000, image_size=0x80000, endian="big",
        eeprom="95080 (1 KB)", sgo_format=0x01,
        protected=(0x000000, 0x003FFF),
        obd_flash="belegt (Bootloader Boot4MV r06 disassembliert)",
        obd_read="belegt (RequestUpload 0x35 im Bootloader, Adressen bis 0x7FFFF)",
        kline_addresses=(0x01, 0x11),
        # Anwendung (app.asm 0x435E8): 5-Baud-Adresse ueber Port-Pin, Antwort mit SCBR 0x51 = KWP1281
        # (Keys 01 8A, ~9800 Baud); kommt die naechste Init 1-4 s nach Ende einer KWP1281-Sitzung
        # (0x8B3, 0x5B658/A), SCBR 0x4C = KWP2000 (Keys 6B 8F: Kopf mit Adressen, ~10400 Baud).
        # Baudsuche im Auto (30.11.2026): KWP1281 sauber 9400-10200, KWP2000 sauber 10000-10800.
        kline_bauds=((9800, 10400), 10400, 9800, 10000),
        # Boot4MV: falscher Key -> EEPROM 0x5A = 0x55 und Sperrzeit (0x1C Takte); beim Start des Bootloaders
        # mit gesetzter Marke laeuft sie wieder an. Jedes 27 01 waehrend der Sperre -> 7F 27 37 und Neustart
        # der Sperrzeit! Abgelaufen -> Marke geloescht. 1A 9C im Bootloader: 5A 9C fl C D st, st|0x04 = Sperre.
        login_sperre_bit=0x04,
        # Status-Byte (6. Byte von 1A 9C, App 0x044CC6 und Bootloader RAM 0xE8068): Bit 1 gesetzt, wenn
        # WFS3 angelernt (EEPROM 0x093 == 3) und nicht authentifiziert (a5[0x135C] == 2, a5[0x13A6] == 0)
        # oder gesperrt (0x093 == 4) -> Bootloader gibt auf 27 01 KEINEN Seed, sondern setzt Sperre + Marke
        # (Code 0x908-0x93A). Belegt: Polo 036906034GM am Tisch 00 FF FF 02; A2 im Auto: ..01.
        login_verbot_bit=0x02,
        bootloader_kennung=b"MARELLI Boot4MV r06",
        erase_fingerprint=True, transfer_chunk=128,
        sgo_layout=((0x004000, 0x07FFFF),),
        bootmode="", rom_checksum="4mv",
        notes=[
            "Bootloader-Dienste: 10 1A 20 27 31 33 34 35 36 37 3E 81 82 83 (Tabelle 0x3F7E).",
            "Login: 27 01 -> 4-Byte-Seed, Key per SA2 (Routine 0x1612), 27 02 Key -> 67 02 34.",
            "Loeschen: 31 C4 Start(3) Ende(3) Kennung(6, nicht alle 0); Bereich 0x4000..0x7FFFF; Ergebnis 33 C4.",
            "Download: 34 Adr(3) 01 Groesse(3) -> 74 C8; Daten = 8 Byte Schluessel + verschluesselt.",
            "Pruefung: 31 C5 Start(3) Ende(3) Summe(2); Ergebnis 33 C5 -> 73 C5 00.",
            "Lesen nach Login: 35 Adr(3) 00 Groesse(3) -> 75 3F; 36 liefert je 58 Byte.",
            "EEPROM 95080 ueber OBD: RAM-Spiegel 0x0E446C..0x0E4801 (= EEPROM 0x000..0x395 inkl. WFS3-Block "
            "0x096..0x0DD) per KWP2000 0x2C 80 03 + 0x21 80 ohne Login lesbar (App 0x044D04/0x044EA8).",
            "Tisch-Bootloader (--direkt): Boot4MV r06 0x003AAA wartet bei Reset kurz auf 0x80 -> 0x55 -> 'JV', "
            "bleibt ohne App/WFS im Bootloader (RAM 0xE8068 = 0x00, Bit 1 = 0), dann Fast-Init 0x81.",
            "Kein ECUReset (0x11) im Bootloader: Ende ueber 82 und Zuendung aus/an.",
        ]),
    "med7": Profile(
        key="med7", title="Bosch MED7.5.11 (A2 1.6 FSI BAD)",
        hw_hint="036906013x, C167, Flash AM29F800BB 1 MB, EEPROM 95040",
        image_base=0x800000, image_size=0x100000, endian="little",
        eeprom="95040 (512 Byte)", sgo_format=0x11,
        protected=(0x800000, 0x80FFFF),
        obd_flash="belegt (Teststeuergeraet 036906013F 4628, 29.11.2026: SGO mit 2 Bloecken geflasht, "
                  "Rueckleseprobe ueber OBD identisch, Steuergeraet startet)",
        obd_read="belegt (med7diag: Programmier-Session, Login, RequestUpload 0x35; Wegfahrsperre muss "
                 "authentifiziert sein; setzt Flash-Flag und Zaehler im EEPROM 0x1E8/0x1E9)",
        kline_addresses=(0x11, 0x01),
        erase_fingerprint=True, transfer_chunk=128,
        bootmode="ME7BootTool", rom_checksum="me7", obd_write=True, obd_read_via="med7diag",
        sgo_layout=((0x810000, 0x81FFFF), (0x820000, 0x8FFFFF)),
        busy_nrcs=(0x21, 0x23), abschluss_c5=3, fast_chunk=250, fast_belegt=True,
        ident_bereich=(0x818000, 0x81818F), ident_sicherung=(0x80FC00, 0x80FD8F),
        boot_eeprom_cs=("Port4", "Pin7"),
        sektoren_obd=((0x810000, 0x81FFFF),) + tuple((a, a + 0xFFFF) for a in range(0x820000, 0x900000, 0x10000)),
        notes=[
            "Bootmode lesen und schreiben am Teststeuergeraet erprobt (med7toolbox).",
            "OBD-Lesen per RequestUpload erprobt, byte-gleich zum Bootmode-Dump.",
            "Pruefsummen: Multipoint-Block per me7checksum.py (an 2 Images bestaetigt).",
            "Bootmode: ME7BootTool -readextflash / -writeextflash me7 (AM29F800BB, Bottom Boot).",
            "Seed/Key: SA2 wie ME7 (0x5FBD5DBD, 5 Runden) - Konstante im Bootbereich 0x443C/0x95F6.",
            "Bootloader (aus dem Code, Programmier-Routinen laufen aus RAM 0x38xxxx, Kopie im Flash ab 0x5DE6):",
            "  31 C4: genau 14 Byte = Start(3) Ende(3) + 6 Byte Kennung (nicht alle 0, wird ins EEPROM "
            "0x1E0/0x1F0 geschrieben); Antwort 71 C4 sofort, Ergebnis 33 C4 (7F 33 23 = laeuft noch).",
            "  Loeschbereich: Start = Sektoranfang, Ende+1 = Sektoranfang (Tabelle 0x806242, 29F800BB). "
            "0x810000-0x81FFFF eigener Weg (sichert 0x818000-0x81818E nach 0x80FC00); "
            "ab 0x820000 nur, wenn der Kopf bei 0x808000 gueltig ist. 0x810000-0x8FFFFF in EINEM Auftrag "
            "wird abgelehnt.",
            "  34: Adresse 0x800000-0x8FFFFF, Format mit Kompression UND Verschluesselung (0x11), "
            "Antwort 74 FB.",
            "  36: Strom wie in der SGO: Text bis 0x1A, Versionsbyte 01, BCB-Token XOR 'GEHEIM'; "
            "7F 36 78 waehrend der Verarbeitung.",
            "  36-Parser (Zustandsautomat ab 0x98A0, Zustand in [9B36]): 1 = Text ueberspringen, jedes Byte "
            "nur mit 0x1A verglichen (Inhalt von [SOURCE]/[CHECKSUM]/[START_ADDRESS] wird NICHT gelesen); "
            "2 = Versionsbyte muss 01 sein; 3/4 = BCB-Token (Typ in Bit 15-14, Laenge 14 Bit), entschluesselt "
            "mit GEHEIM (0x18B6); Endtoken C0: die 24-Bit-Summe wird nur entschluesselt, nicht geprueft; "
            "Daten wortweise geschrieben: Adresse muss im 34-Bereich liegen und das Flash-Wort muss "
            "programmierbar sein (nur 1->0, sonst Fehler E270 = 1). Geprueft wird erst mit 31 C5 (CRC32).",
            "  31 C5: genau 10 Byte = Start(3) Ende(3) Summe(2); Summe = untere 16 Bit CRC32.",
            "Am Geraet erprobt (29.11.2026, Protokoll 20261129_173341_obd_flashen.jsonl): Login, "
            "Loeschen 0x810000-0x81FFFF ~1 s und 0x820000-0x8FFFFF ~8 s (dazwischen 7F 33 23), "
            "34 -> 74 FB, 6702 x 36 mit 128 Byte je ~0,22 s, 37 -> 77, 31 C5 -> 73 C5 00 "
            "(Block 2 nach ~15 s). Download gesamt ~25 min; Rueckleseprobe 35 -> 75 FB, 250 Byte je Block, ~24 min.",
            "EEPROM 0x1E0-0x1EF (Kopie 0x1F0, Seitensumme 0x1EE): 0x1E2 = 6-Byte-Kennung aus 31 C4; "
            "0x1E8 Flags (Bit 7 = Login im Bootloader, Bit 0/2 = Loeschen/Programmieren unvollstaendig, "
            "Bit 1 = Pruefsumme falsch); 0x1E9 = Zaehler der Logins im Bootloader (jedes Lesen UND "
            "Flashen, bleibt bei FF stehen); 0x1EA = Zaehler abgeschlossener Programmierungen. "
            "Bit 7 und 0x1EA aendert nur der Abschluss-Schritt (Code 0xA4B8): jede erfolgreiche 33-C5-Abfrage "
            "zaehlt [1BB5] hoch; steht er bei 2, prueft die naechste die ROMSYS-Summe (wie beim Start) und "
            "setzt bei Erfolg 0x1E8 = 0, 0x1EA +1, EEPROM speichern. Nicht nach einem Upload (0x35) in derselben "
            "Sitzung. a2ecu fragt deshalb nach dem letzten Block so oft nach, bis 3 Abfragen erreicht sind.",
            "Modus schnell am Geraet erprobt (29.11.2026, 20261129_185618_obd_flashen.jsonl): 250 Byte je 0x36, "
            "3432 Pakete je ~0,29 s (mit 10 ms Pause), gesamt 17 min, Abschluss-Abfrage 73 C5 00; Kontrolle per "
            "Bootmode-Lesen byte-gleich. Seither Pause wieder nach Norm (P3min 55 ms).",
            "BIN ueber OBD am Geraet erprobt (29.11.2026): 20261129_200128_obd_bin (alles, Ident und ROMSYS-"
            "Referenz im selben Login gelesen, danach Abschluss -> Flash-Status 00 02 02: Abschluss nach Upload+37 "
            "bestaetigt); 20261129_203138_obd_bin (nur Aenderungen, 15 Sektoren per 31 C5 gleich, 7 Zaehler-"
            "Resets per absichtlich falscher Pruefung, nichts geschrieben, 37 s; danach 80 03 02: kein Abschluss, "
            "kein Bit 1 zurueckgeblieben).",
            "  Nach dem Neustart prueft der Bootloader die ROMSYS-Seitensumme (Kopf 0x808000) und "
            "startet erst dann die Anwendung.",
            "Chip-Erase am Geraet erprobt (12.12.2026, 20261212_135413_obd_bin und 20261212_144002_obd_bin): "
            "4699 -> 5130 -> 4628 komplett ueber OBD, Ruecklesen per Bootmode byte-gleich, EEPROM uebernommen, "
            "3 Bloecke 0x800000/0x810000/0x820000, ~22 min, Abschluss mit der letzten Pruefung, Flash-Status "
            "00 01 01 00. Softwarewechsel braucht das: Sektor 0x808000-0x80FFFF ist mit dem Programm gelinkt "
            "(ROMSYS-Kopf-Zeiger, CALLS ins Programm), 4628 und 5130 weichen dort in 24 Byte ab.",
            "Gegenprobe 12.12.2026: 5130-SGO auf 4628-Steuergeraet -> Bootmode-Dump = 4628-Bootbereich + 5130-"
            "Programm, Multipoint 0x808000/0x80C000 und ROMSYS falsch, Anwendung startet nicht. a2tool prueft das "
            "jetzt vor dem Login (gate_softwarestand).",
        ]),
    "me7": Profile(
        key="me7", title="Bosch ME7.1.1 (Referenz A3 3.2 DQ)",
        hw_hint="022906032xx, C167, Flash 1 MB",
        image_base=0x800000, image_size=0x100000, endian="little",
        eeprom="95040", sgo_format=0x11,
        protected=(0x800000, 0x80FFFF),
        obd_flash="offen (nur Dateiformat belegt)",
        obd_read="offen",
        kline_addresses=(0x11, 0x01),
        erase_fingerprint=False, transfer_chunk=128,
        bootmode="ME7BootTool", rom_checksum="me7", obd_write=False, obd_read_via="med7diag",
        notes=["Nur als Referenz fuer SGO-Format und DSG-Software."]),
}


def get(key) -> Profile:
    try:
        return PROFILES[key]
    except KeyError:
        raise KeyError(f"Unbekanntes Profil {key!r}; bekannt: {', '.join(PROFILES)}")


def guess_from_sgo(sgo) -> str:
    if any(b.fmt == 0x01 for b in sgo.blocks):
        return "4mv"
    if sgo.name.startswith("036906013"):
        return "med7"
    return "me7"


def guess_from_image(img: bytes) -> str:
    if b"MARELLI Boot4MV" in img or b"AMERLL IoBtoM4" in img:
        return "4mv"
    if b"MED7" in img:
        return "med7"
    if b"ME7" in img:
        return "me7"
    return ""
