"""Bosch ME7.1.1 / ME7.5.10 - Profil & Plugin."""
from a2ecu.ecu.base import Capabilities, EcuPlugin, Profile
from a2ecu.ecu.me7 import me7chk

ME7_CAPS = Capabilities(
    obd_read=False,
    obd_write=False,
    obd_write_experimental=True,
    bootmode_flash=True,
    bootmode_eeprom=False,
    eeprom_obd_read=False,
    eeprom_virgin=False,
    bench_direct=False,
    kwp1281_diag=True,
    sgo_builtin=False,
)

ME7_PROFILE = Profile(
    key="me7",
    title="Bosch ME7.1.1 (Referenz A3 3.2 DQ)",
    hw_hint="022906032x, C167, Flash 1 MB",
    image_base=0x800000,
    image_size=0x100000,
    endian="little",
    eeprom="95040/95P08",
    sgo_format=0x11,
    protected=(0x800000, 0x80FFFF),
    obd_flash="SGO-Format belegt (022906032LP); Bootloader nicht geprueft",
    obd_read="nicht geprueft",
    kline_addresses=(0x11, 0x01),
    erase_fingerprint=False,
    transfer_chunk=128,
    bootmode="ME7BootTool",
    rom_checksum="me7",
    obd_write=False,
    obd_write_experimental=True,
    caps=ME7_CAPS,
    notes=[
        "SGO-Roundtrip (0x11, BCB+GEHEIM, 2 Bloecke) byte-genau bestaetigt.",
        "Multipoint-Pruefsummen (64 Deskriptoren) bestaetigt.",
    ],
)


class Me7Plugin(EcuPlugin):
    profile = ME7_PROFILE

    def check_checksum(self, img: bytes) -> dict:
        return me7chk.check(img)

    def fix_checksum(self, img: bytes, boot: bool = False):
        return me7chk.fix(img, boot=boot)


PLUGIN = Me7Plugin()
