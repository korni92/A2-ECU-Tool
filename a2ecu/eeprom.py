"""Einheitliche EEPROM-Fassade -> delegiert an a2ecu/ecu/{mv4,med7511,me7,edc15p,edc16}/*ee*.py."""
from a2ecu.ecu.edc15p.edc15ee import (
    EDC15_EE_SIZE, edc15_auswerten, edc15_bericht, ist_edc15_24c04,
)
from a2ecu.ecu.edc16.edc16ee import (
    EDC16_EE_SIZE, edc16_auswerten, edc16_bericht,
)
from a2ecu.ecu.me7.me7eeprom import (
    ME7_EE_SIZES, ist_me7_eeprom, me7_auswerten, me7_bericht, me7_virgin,
)
from a2ecu.ecu.med7511.med7511eeprom import (
    FGN_MUSTER, FGN_TEILE, IMMO_TEILE, MED7_WFS_STATUS_TEXT,
    OFF_FLAGS, OFF_LOGINS, OFF_PROG, SIZE, STATUS_SEITEN,
    fgn_lesen, fgn_plausibel, kopien_gleich, med7_bericht, med7_immo_lesen,
    med7_virgin, pruefe, setze_fgn, setze_status, status,
)
from a2ecu.ecu.mv4.mv4eeprom import (
    MV4_IMMO_STATUS_TEXT, MV4_MIRROR_LEN, MV4_PIN_OFFSETS, MV4_RAM_BASE,
    MV4_SIZE, MV4_VIRGIN_WFS_BLOCK,
    mv4_auswerten, mv4_bericht, mv4_checksum, mv4_virgin,
)
