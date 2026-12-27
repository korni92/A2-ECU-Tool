"""Gemeinsame Basis fuer alle Steuergeraete-Plugins (a2ecu/ecu/*).

Jede ECU-Familie (mv4, med7511, me7, spaeter edc15/edc16) bringt ein eigenes Unterpaket mit:
  - <ecu>.py       : Profil, Capabilities, Plugin-Klasse
  - <ecu>chk.py    : Flash-Pruefsummen (pruefen & auf Wunsch korrigieren)
  - <ecu>eeprom.py : EEPROM-Auswertung, ggf. FGN/Status/Auslieferungszustand (Virgin)
  - <ecu>oneclick.py: 1-Klick-Ablaeufe fuer haeufige Aufgaben
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Capabilities:
    """Welche Funktionen das Steuergeraet unterstuetzt - steuert die UI automatisch."""
    obd_read: bool = False
    obd_write: bool = False
    obd_write_experimental: bool = False
    bootmode_flash: bool = False
    bootmode_eeprom: bool = False
    eeprom_obd_read: bool = False
    eeprom_kline_write: bool = False    # EEPROM ueber K-Line schreiben ohne Oeffnen (4MV 8-KB / MED7 64-KB Helfer)
    eeprom_virgin: bool = False
    eeprom_virgin_write_via: str = ""   # z.B. "bootmode" (MED7) oder "programmer" (4MV)
    eeprom_fgn: bool = False
    eeprom_status_edit: bool = False
    bench_direct: bool = False          # 4MV: Boot4MV-Direkteinstieg beim Einschalten (--direkt)
    kwp1281_diag: bool = True           # Ident, Fehlerspeicher, Messwerte, Login, Codierung, Anpassung
    wfs_anlernen: bool = False          # Automatisches WFS3-Anlernen ueber KWP1281 Kanal 50
    sgo_builtin: bool = False           # eingebaute SGO-Vorlage ohne Beispiel-SGO vorhanden
    chip_erase: bool = False
    abschluss_c5: bool = False


@dataclass(frozen=True)
class AnlernConfig:
    """Dezentrale Steuergeraete-Parameter fuer das WFS3-Anlernen (KWP1281 Kanal 50).

    Jedes ECU-Modul (mv4/mv4.py, med7511/med7511.py, me7/me7.py, ...) hinterlegt hier
    seine eigenen Adressen, Baudraten, Messwertbloecke und Login-Regeln.
    """
    unterstuetzt: bool = False
    adresse: int = 0x01                        # KWP1281-Zieladresse (0x01 = Motorsteuergeraet)
    kwp1281_bauds: tuple = (10400, 9800, 9600) # K-Line-Baudraten fuer KWP1281-Slow-Init
    kanal_wfs: int = 50                        # Anpassungskanal fuer WFS3-Schluessel/FIN-Uebernahme
    kanal_lesewert_erwartet: int = 32000       # Ueblicher Lesewert auf Kanal 50 vor Anpassung
    mwb_ident: int = 81                        # Messwertblock fuer FIN + WFS-Kennung (ASCII 0x3F)
    mwb_wfs_status: int = 0                    # Messwertblock fuer WFS-Status (91 bei Bosch, 0 = keiner)
    braucht_login_bei_gebraucht: bool = True   # Gebrauchtes STG: Login (0x2B) mit Spender-PIN noetig
    braucht_login_bei_virgin: bool = False     # Virgin-STG: direkt Kanal 50 ohne Login
    wsc_standard: int = 12345                  # Standard-Werkstattcode fuer 0x2B / 0x2A
    zuendung_pause_s: int = 60                 # Empfohlene Pause Zuendung AUS nach Kanal 50
    hinweis: str = ""


@dataclass(frozen=True)
class Profile:
    key: str
    title: str
    hw_hint: str
    image_base: int
    image_size: int
    endian: str
    eeprom: str
    sgo_format: int            # 0x01 = 4MV, 0x11 = Bosch
    protected: tuple           # (start, end) inklusiv - Bootbereich, ueber OBD nie geschrieben
    obd_flash: str             # 'belegt' oder Hinweis
    obd_read: str
    kline_addresses: tuple     # Adressen fuer den 5-Baud-Init
    erase_fingerprint: bool
    transfer_chunk: int        # sichere Paketgroesse fuer 0x36
    bootmode: str              # z.B. 'ME7BootTool' oder ''
    rom_checksum: str          # '4mv', 'me7', ''
    obd_write: bool = False
    obd_write_experimental: bool = True
    obd_read_via: str = "a2ecu"
    sgo_layout: tuple = ()
    busy_nrcs: tuple = (0x21,)
    abschluss_c5: int = 0
    fast_chunk: int = 0
    fast_belegt: bool = False
    ident_bereich: tuple = ()
    ident_sicherung: tuple = ()
    boot_eeprom_cs: tuple = ()
    kline_bauds: tuple = (10400,)
    login_sperre_bit: int = 0
    bootloader_kennung: bytes = b""
    login_verbot_bit: int = 0
    sektoren_obd: tuple = ()
    experimental: bool = False         # True = noch nicht am echten Steuergeraet getestet (GUI-Badge!)
    experimental_note: str = ""        # kurzer Hinweis fuer das GUI-Badge
    caps: Capabilities = field(default_factory=Capabilities)
    anlernen: AnlernConfig = field(default_factory=AnlernConfig)
    notes: list = field(default_factory=list)


class EcuPlugin:
    """Basisklasse fuer ein Steuergeraete-Modul unter a2ecu/ecu/<name>/."""
    profile: Profile = None

    @property
    def key(self) -> str:
        return self.profile.key

    @property
    def caps(self) -> Capabilities:
        return self.profile.caps

    def check_checksum(self, img: bytes) -> dict:
        return {"verfahren": "", "ok": None, "text": "kein Verfahren fuer dieses Profil", "fehler": [], "bloecke": []}

    def fix_checksum(self, img: bytes, boot: bool = False):
        raise ValueError(f"{self.key}: kein Pruefsummen-Korrekturverfahren vorhanden")

    def parse_eeprom(self, img: bytes) -> dict:
        raise ValueError(f"{self.key}: keine EEPROM-Auswertung vorhanden")

    def report_eeprom(self, img: bytes) -> list:
        raise ValueError(f"{self.key}: kein EEPROM-Bericht vorhanden")

    def virgin_eeprom(self, img: bytes, **kwargs):
        raise ValueError(f"{self.key}: kein Auslieferungszustand (Virgin) implementiert")

    def anlern_config(self) -> AnlernConfig:
        return self.profile.anlernen
