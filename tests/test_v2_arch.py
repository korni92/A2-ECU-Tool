"""Tests fuer die dezentrale v2-Architektur: ECU-Plugins, Virgin-EEPROMs, KWP1281-Service, GUI."""
import importlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from a2ecu import ecu  # noqa: E402
from a2ecu.ecu import kwp, sgo_bin  # noqa: E402
from a2ecu.ecu.med7511 import med7511eeprom, med7511oneclick  # noqa: E402
from a2ecu.ecu.mv4 import mv4chk, mv4eeprom, mv4oneclick  # noqa: E402


class TestV2Architecture(unittest.TestCase):
    def test_plugin_registry_und_capabilities(self):
        self.assertEqual(set(ecu.PLUGINS), {"4mv", "med7", "me7"})
        mv4 = ecu.get_plugin("4mv")
        med7 = ecu.get_plugin("med7")
        self.assertTrue(mv4.caps.bench_direct)
        self.assertFalse(mv4.caps.bootmode_flash)
        self.assertTrue(mv4.caps.eeprom_virgin)
        self.assertEqual(mv4.caps.eeprom_virgin_write_via, "kline-8k")
        self.assertFalse(med7.caps.bench_direct)
        self.assertTrue(med7.caps.bootmode_flash)
        self.assertTrue(med7.caps.bootmode_eeprom)
        self.assertTrue(med7.caps.eeprom_virgin)
        self.assertEqual(med7.caps.eeprom_virgin_write_via, "bootmode")

    def test_mv4_virgin_eeprom(self):
        import struct
        ee = bytearray(b"\xff" * mv4eeprom.MV4_SIZE)
        ee[0x05A] = 0x55                                     # aktive Login-Sperrmarke
        ee[0x05E:0x060] = b"\x0a\xf5"
        ee[0x092:0x094] = b"\x00\x03"
        struct.pack_into(">H", ee, 0x094, mv4eeprom.mv4_checksum(bytes(ee[0x092:0x094])))
        ee[0x096:0x0DC] = b"\x11" * 70
        for o in mv4eeprom.MV4_PIN_OFFSETS:
            struct.pack_into(">H", ee, o, 2994)
        ee[0x0BA:0x0C8] = b"SEZ7Z0D2541393"
        ee[0x0C8:0x0D9] = b"VSSZZZ6LZ4R227278"
        struct.pack_into(">H", ee, 0x0DC, mv4eeprom.mv4_checksum(bytes(ee[0x096:0x0DC])))

        neu, diff, bericht = mv4oneclick.virgin_erzeugen(bytes(ee))
        self.assertGreater(len(diff), 30)
        info = mv4eeprom.mv4_auswerten(neu)
        self.assertEqual(info["wfs_status"], 0)
        self.assertTrue(info["wfs_status_cs_ok"])
        self.assertTrue(info["wfs_block_cs_ok"])
        self.assertIsNone(info["pin"])
        self.assertFalse(info["sperrmarke"])
        self.assertTrue(info["app_gueltig"])
        self.assertNotIn("VSSZZZ", "\n".join(bericht))
        self.assertNotIn("02994", "\n".join(bericht))

    def test_med7_virgin_eeprom(self):
        import med7diag as d
        # Minimales gueltiges 512-Byte-MED7-EEPROM mit Spenderdaten aufbauen
        ee = bytearray(512)
        ee[0x000:0x006] = b"   00\x5b"                       # Hardware-Seite 0 (muss erhalten bleiben!)
        ee[0x010:0x01E] = bytes.fromhex("050101007ded0000000069c100a5")
        ee[0x020:0x02E] = bytes.fromhex("050101007ded0000000069c100a5")
        ee[0x030:0x03E] = bytes.fromhex("0401a8045290f2f6b73f12000100")
        ee[0x040:0x04E] = bytes.fromhex("0401a8045290f2f6b73f12000100")
        ee[0x0B0:0x0BE] = bytes.fromhex("05070718115756575a5a01000000")
        ee[0x0C0:0x0CE] = bytes.fromhex("05070718115756575a5a01000000")
        ee[0x0D0:0x0DE] = b"Z1JZ2W607203V\x01"
        ee[0x0E0:0x0EE] = b"Z1JZ2W607203V\x01"
        ee[0x0F0:0x0FE] = b"WZ7Z0B4913402\x01"
        ee[0x100:0x10E] = b"WZ7Z0B4913402\x01"
        ee[0x1E0:0x1EE] = bytes.fromhex("0102000000000000800503000000")
        ee[0x1F0:0x1FE] = bytes.fromhex("0102000000000000800503000000")
        for pg in range(32):
            o = pg * 16
            c = d.page_checksum(ee[o:o + 16], pg, d.PAGE_DESCRIPTORS[pg])
            ee[o + 14], ee[o + 15] = c & 0xFF, (c >> 8) & 0xFF

        neu, diff, bericht = med7511oneclick.virgin_erzeugen(bytes(ee), reset_flash_status=True)
        self.assertGreater(len(diff), 40)
        ok_s, bad_s = med7511eeprom.pruefe(neu)
        self.assertEqual(bad_s, [])
        self.assertEqual(len(ok_s), 28)
        self.assertEqual(neu[:14], bytes(ee[:14]))           # Hardware-Seite 0 unveraendert
        immo = med7511eeprom.med7_immo_lesen(neu)
        self.assertEqual(immo["wfs_status"], 0x04)           # Neuteilzustand
        self.assertIsNone(immo["pin"])                       # PIN = FF FF
        self.assertEqual(neu[0x034:0x03B], bytes(7))         # 7-Byte-Key genullt
        self.assertEqual(med7511eeprom.status(neu), (0, 0, 0))
        self.assertNotIn("WVWZZZ", "\n".join(bericht))

    def test_kwp1281_login_messen_anpassen_codieren(self):
        class FakeKwp1281(kwp.VagKwp1281):
            def __init__(self):
                super().__init__(None, lambda *a: None)
                self.sent = []
                self.replies = []

            def send_block(self, title, data=b""):
                self.sent.append((title, bytes(data)))

            def recv_block(self):
                return self.replies.pop(0)

        k = FakeKwp1281()
        # Login 02994 -> ACK
        k.replies.append((k.TITLE_ACK, b""))
        self.assertTrue(k.login(2994))
        self.assertEqual(k.sent[-1], (k.TITLE_LOGIN, bytes([0x0B, 0xB2, 0, 0, 0])))
        # Messwertblock 1
        k.replies.append((k.TITLE_GROUP_RESP, bytes([0x01, 0x20, 0x30, 0x02, 0x10, 0x05])))
        self.assertEqual(k.read_group(1), [(1, 0x20, 0x30), (2, 0x10, 0x05)])
        # Anpassung Kanal 50 lesen / testen / speichern
        k.replies.append((k.TITLE_ADAPT_RESP, bytes([50, 0x7D, 0x00])))
        self.assertEqual(k.read_adaptation(50), 32000)
        k.replies.append((k.TITLE_ADAPT_RESP, bytes([50, 0x04, 0xA8])))
        self.assertEqual(k.test_adaptation(50, 1192), 1192)
        k.replies.append((k.TITLE_ADAPT_RESP, bytes([50, 0x04, 0xA8])))
        self.assertEqual(k.save_adaptation(50, 1192), 1192)
        # Codierung
        k.replies.extend([(k.TITLE_ASCII, b"036906034CA"), (k.TITLE_ACK, b"")])
        self.assertEqual(k.recode(71), ["036906034CA"])

    def test_gui_modular_import_und_reload_sicher(self):
        import a2gui
        from tkinter import ttk
        orig = ttk.Label._a2_orig_configure
        importlib.reload(a2gui)
        self.assertIs(ttk.Label._a2_orig_configure, orig)
        self.assertEqual(a2gui.parse_bytes("0B, 0x0C 1F"), [0x0B, 0x0C, 0x1F])
        self.assertEqual(a2gui.parse_int("0x4000"), 0x4000)

    def test_mv4_kline_eeprom_8kb_helfer(self):
        import random
        import struct
        from a2ecu.ecu.mv4 import mv4kline_ee
        # 68k-Helfer Struktur + Verzweigungsoffsets pruefen
        code = mv4kline_ee.HELPER_CODE
        self.assertEqual(code[:4], bytes.fromhex("48e7f0e0"))          # movem.l d0-d3/a0-a2,-(sp)
        self.assertEqual(code[-6:], bytes.fromhex("4cdf070f4e75"))     # movem.l (sp)+,... ; rts
        self.assertIn(bytes.fromhex("4eb9000027ee"), code)             # jsr 0x27EE
        self.assertIn(bytes.fromhex("4eb9000029e6"), code)             # jsr 0x29E6 (QSPI init)
        self.assertIn(bytes.fromhex("4eb900002a38"), code)             # jsr 0x2A38 (SCI init)

        # Synthetisches 512-KB-4MV-Backup mit Boot4MV r06 + Trockenlauf gegen Sim4MV
        rng = random.Random(123)
        fl = bytearray(rng.getrandbits(8) for _ in range(0x80000))
        fl[0x3F6A:0x3F6A + 19] = b"MARELLI Boot4MV r06"
        writes = [(0x093, 0x00), (0x094, 0x55), (0x095, 0xAA)]
        sec = mv4kline_ee.build_eeprom_writer_sector(writes, clear_app_mark=True)
        self.assertEqual(len(sec), mv4kline_ee.SECTOR_SIZE)
        # Tabelle ab 0x100: 3 Eintraege + (0x05E,0), (0x05F,0) + Terminator 0xFFFF
        recs = [struct.unpack_from(">HH", sec, 0x100 + i * 4) for i in range(5)]
        self.assertEqual(recs, [(0x093, 0x00), (0x094, 0x55), (0x095, 0xAA), (0x05E, 0x00), (0x05F, 0x00)])
        self.assertEqual(struct.unpack_from(">H", sec, 0x100 + 20)[0], 0xFFFF)
        sgo_h, sgo_r = mv4kline_ee.dry_run_helper_cycle(bytes(fl), writes, status=lambda *a: None)
        self.assertEqual((sgo_h.blocks[0].start, sgo_h.blocks[0].end), (0x004000, 0x005FFF))
        self.assertEqual((sgo_r.blocks[0].start, sgo_r.blocks[0].end), (0x004000, 0x005FFF))

    def test_mv4_boot_sector0_helfer(self):
        import random
        import struct
        from a2ecu.ecu.mv4 import mv4boot_s0
        # Leerer Bootbereich (SGO-BIN) MUSS abgelehnt werden!
        with self.assertRaises(ValueError):
            mv4boot_s0.validate_target_bootloader(b"\xff" * 0x4000)
        # Synthetisches Ausgangs-Backup (Boot4MV r06) + fremder Ziel-Bootloader (z.B. AUA r04, Reset-PC 0x0200)
        rng = random.Random(42)
        cur = bytearray(rng.getrandbits(8) for _ in range(0x80000))
        struct.pack_into(">II", cur, 0, 0x000E83E6, 0x00000100)
        cur[0x3F6A:0x3F6A + 19] = b"MARELLI Boot4MV r06"
        tgt = bytearray(rng.getrandbits(8) for _ in range(0x80000))
        struct.pack_into(">II", tgt, 0, 0x000E83E6, 0x00000200)
        tgt[0x3F6A:0x3F6A + 19] = b"MARELLI Boot4LV r04"
        sgo_s0, sgo_app, info = mv4boot_s0.dry_run_sector0_helper(bytes(cur), bytes(tgt), status=lambda *a: None)
        self.assertEqual(info["reset_pc"], 0x00000200)
        self.assertIn("MARELLI Boot4LV r04", info["ident"])
        self.assertEqual((sgo_s0.blocks[0].start, sgo_s0.blocks[0].end), (0x004000, 0x00FFFF))
        self.assertEqual((sgo_app.blocks[0].start, sgo_app.blocks[0].end), (0x004000, 0x07FFFF))


if __name__ == "__main__":
    unittest.main()
