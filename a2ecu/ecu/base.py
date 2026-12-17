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
    eeprom_virgin: bool = False
    eeprom_virgin_write_via: str = ""   # z.B. "bootmode" (MED7) oder "programmer" (4MV)
    eeprom_fgn: bool = False
    eeprom_status_edit: bool = False
    bench_direct: bool = False          # 4MV: Boot4MV-Direkteinstieg beim Einschalten (--direkt)
    kwp1281_diag: bool = True           # Ident, Fehlerspeicher, Messwerte, Login, Codierung, Anpassung
    sgo_builtin: bool = False           # eingebaute SGO-Vorlage ohne Beispiel-SGO vorhanden
    chip_erase: bool = False
    abschluss_c5: bool = False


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
    caps: Capabilities = field(default_factory=Capabilities)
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
