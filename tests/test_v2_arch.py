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
        self.assertEqual(set(ecu.PLUGINS), {"4mv", "med7", "edc15p", "edc15", "edc16", "me7"})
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
        self.assertEqual(med7.caps.eeprom_virgin_write_via, "kline-64k/bootmode")
        self.assertTrue(med7.caps.eeprom_kline_write)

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

    def test_dezentrales_wfs3_anlernen_und_tacho_basis(self):
        import contextlib
        import io
        import struct
        import tempfile
        import a2tool
        from a2ecu import werkstatt
        from a2ecu.ecu import anlernen

        # 1) Dezentrale AnlernConfig in den jeweiligen ECU-Ordnern pruefen
        mv4_cfg = ecu.get_plugin("4mv").anlern_config()
        med7_cfg = ecu.get_plugin("med7").anlern_config()
        me7_cfg = ecu.get_plugin("me7").anlern_config()
        self.assertTrue(mv4_cfg.unterstuetzt and med7_cfg.unterstuetzt and me7_cfg.unterstuetzt)
        self.assertEqual((mv4_cfg.kanal_wfs, mv4_cfg.mwb_ident, mv4_cfg.mwb_wfs_status), (50, 81, 0))
        self.assertEqual((med7_cfg.kanal_wfs, med7_cfg.mwb_ident, med7_cfg.mwb_wfs_status), (50, 81, 91))
        self.assertEqual(mv4_cfg.kwp1281_bauds[0], 9800)
        self.assertEqual(med7_cfg.kwp1281_bauds[0], 10400)

        # 2) Offline VDO-Tacho-EEPROM (93C86, 2048 B): unverschluesselt mit 3x PIN-Drilling + Crypto-Fallback
        vdo = bytearray(b"\xff" * 2048)
        vdo[0x060:0x06A] = b"8Z0920900H"
        vdo[0x0B8:0x0C9] = b"WAUZZZ8Z03N012345"
        vdo[0x09E:0x0AC] = b"AUZ7Z0B1234567"
        struct.pack_into("<HHH", vdo, 0x0CC, 4711, 4711, 4711)
        info = anlernen.basis_eeprom_lesen(bytes(vdo))
        self.assertEqual(info["teilenummer"], "8Z0920900H")
        self.assertEqual(info["fgn"], "WAUZZZ8Z03N012345")
        self.assertEqual(info["immo_id"], "AUZ7Z0B1234567")
        self.assertEqual(info["pin"], 4711)
        self.assertEqual(info["pin_text"], "04711")

        # Verschluesselter / leerer 2-KB-Dump -> niemals PIN raten!
        info_enc = anlernen.basis_eeprom_lesen(b"\x55" * 2048)
        self.assertIsNone(info_enc["pin"])
        self.assertFalse(info_enc["klartext"])

        # 3) Trockenlauf 4MV (Virgin + Gebraucht) & MED7 (Gebraucht inkl. MWB 091)
        logs = []
        r_v = anlernen.wfs3_anlernen(
            ecu.get_plugin("4mv").profile, None, "04711", modus="virgin",
            basis=info, trocken=True, status=logs.append,
        )
        self.assertTrue(r_v["ok"])
        self.assertEqual(r_v["nachher"]["fgn"], "WAUZZZ8Z03N012345")
        self.assertEqual(r_v["nachher"]["immo_id"], "AUZ7Z0B1234567")

        r_g = anlernen.wfs3_anlernen(
            ecu.get_plugin("med7").profile, None, "04711", modus="gebraucht",
            spender_pin="02994", basis=info, trocken=True, status=lambda *a: None,
        )
        self.assertTrue(r_g["ok"])
        self.assertIn("angelernt", r_g["nachher"]["mwb091_text"])

        # Falsche Spender-PIN -> sofortiger NACK-Abbruch!
        sim_bad = anlernen.SimKwp1281Wfs(mv4_cfg, modus="gebraucht", spender_pin=2994, target_pin=4711)
        self.assertFalse(sim_bad.login(1111))

        # 4) CLI End-to-End: a2tool anlernen status & starten --trocken mit --basis-eeprom
        with tempfile.TemporaryDirectory() as root:
            a2tool.ROOT = root
            werkstatt.Geraet.anlegen(root, "a2_4mv", "4mv")
            vdo_path = os.path.join(root, "tacho_a2.bin")
            with open(vdo_path, "wb") as f:
                f.write(vdo)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc1 = a2tool.main(["anlernen", "status", "a2_4mv", "--trocken"])
                rc2 = a2tool.main(["anlernen", "starten", "a2_4mv", "--modus", "virgin",
                                   "--basis-eeprom", vdo_path, "--trocken", "--ja"])
            out = buf.getvalue()
            self.assertEqual((rc1, rc2), (0, 0))
            self.assertIn("WAUZZZ8Z03N012345", out)
            self.assertIn("WFS3-Anlernen abgeschlossen", out)


class TestVdoA2Cluster(unittest.TestCase):
    """Tests fuer a2ecu/cluster/vdo_a2.py (Audi A2 VDO 93C86) + CLI a2tool tacho."""

    @staticmethod
    def _make_dummy_a2(with_factory_patch=True):
        import struct
        from a2ecu.cluster import vdo_a2
        buf = bytearray(vdo_a2.VDO_SIZE)
        # Teilenummer + SW + WFS3-ID + FIN + PIN + km-Stand
        buf[0x718:0x725] = b"8Z0931G W1D04"
        immo = b"AUZ7Z0B2123456"
        buf[0x726:0x734] = immo
        buf[0x734:0x742] = immo
        buf[0x742:0x750] = immo
        buf[0x7B6:0x7C7] = b"WAUZZZ8Z03N012345"
        buf[0x7AB:0x7AE] = b"\x06\x06\x06"
        struct.pack_into("<HHH", buf, 0x7E2, 2317, 2317, 2317)
        # 8-Wort km-Stand @ 0x042-0x051 (3 Worte +1 -> 180000 + 6 = 180006 km)
        base_km = 180000 // 16
        for i in range(8):
            w = base_km + (1 if i < 3 else 0)
            struct.pack_into("<H", buf, 0x042 + i * 2, (~w) & 0xFFFF)
        # Basis: 1.6 FSI 8000 + 42 L neu + 240 km/h
        data = vdo_a2.apply_drehzahl_preset(bytes(buf), "benzin_16fsi_8000")
        data = vdo_a2.apply_tank_preset(data, "42l_neu_inv")
        data = vdo_a2.apply_tacho_preset(data, "eu_240")
        if with_factory_patch:
            b2 = bytearray(data)
            b2[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + len(vdo_a2.FACTORY_PATCH_A2)] = vdo_a2.FACTORY_PATCH_A2
            data = bytes(b2)
        return data

    def test_analyze_and_presets(self):
        from a2ecu.cluster import vdo_a2
        raw = self._make_dummy_a2(with_factory_patch=True)
        info = vdo_a2.analyze(raw)
        self.assertTrue(info["ist_a2"])
        self.assertEqual(info["pin_text"], "02317")
        self.assertEqual(info["fgn"], "WAUZZZ8Z03N012345")
        self.assertTrue(info["immo_kopien_ok"])
        self.assertEqual(info["immo_modus"], 6)
        self.assertEqual(info["immo_modus_text"], "Mode 6 (Angelernt)")
        self.assertEqual(info["km_stand"], 180006)
        self.assertEqual(info["drehzahl_preset"], "benzin_16fsi_8000")
        self.assertEqual(info["tank_preset"], "42l_neu_inv")
        self.assertEqual(info["tacho_preset"], "eu_240")
        self.assertEqual(info["patch_slot"]["status"], "werks_patches")
        self.assertEqual(info["patch_slot"]["frei_bytes"], 46)

        # Umbau: FSI -> TDI + 42 L -> 34 L alt + 240 -> 200 km/h
        mod = vdo_a2.apply_drehzahl_preset(raw, "tdi_5000")
        mod = vdo_a2.apply_tank_preset(mod, "34l_alt")
        mod = vdo_a2.apply_tacho_preset(mod, "tdi12_200")
        im = vdo_a2.analyze(mod)
        self.assertEqual(im["drehzahl_preset"], "tdi_5000")
        self.assertEqual(im["tank_preset"], "34l_alt")
        self.assertEqual(im["tacho_preset"], "tdi12_200")
        # WFS3 & km-Stand bleiben 100 % unberuehrt
        self.assertEqual(im["pin_text"], "02317")
        self.assertEqual(im["fgn"], "WAUZZZ8Z03N012345")
        self.assertEqual(im["km_stand"], info["km_stand"])
        self.assertTrue(vdo_a2.diff_summary(raw, mod))

    def test_manual_scale_editors(self):
        from a2ecu.cluster import vdo_a2
        raw = self._make_dummy_a2(with_factory_patch=False)
        mod = vdo_a2.set_tacho_scale(raw, (60, 1000, 1500, 2000, 2500, 3000, 3800),
                                     (140, 1100, 1700, 2300, 2900, 3500, 4100))
        mod = vdo_a2.set_drehzahl_scale(mod, 0x03, 0x1E, (3000, 5000), (0, 650, 2400))
        mod = vdo_a2.set_tank_scale(mod, (260, 280, 340, 430, 520, 550, 570, 590),
                                    (320, 320, 240, 160, 80, 40, 16, 0),
                                    (0, 16, 40, 80, 160, 240, 320, 320))
        info = vdo_a2.analyze(mod)
        self.assertEqual(info["tacho"]["kmh_x16"][-1], 3800)
        self.assertEqual(info["drehzahl"]["rpm_pts"], (3000, 5000))
        self.assertEqual(info["tank"]["inhalt_16e"][0], 320)

    def test_staging_patch_guard(self):
        from a2ecu.cluster import vdo_a2
        # D04/D06 mit Werks-Patches: alle4 ohne overwrite_factory gesperrt!
        d04 = self._make_dummy_a2(with_factory_patch=True)
        with self.assertRaises(ValueError):
            vdo_a2.apply_staging_patch(d04, overwrite_factory=False)
        # NEU: Modus 'kompakt' mit frei waehlbarem 16-Bit-Endpunkt (3988 = 0x0F94, 6 ROM-Slots via bewiesenen Opcode-Hook $6F51 + $12E1, BEIDE Werks-Patches in 100 B!)
        d04_3988 = vdo_a2.apply_staging_patch(d04, mode="kompakt", up_ticks=0x28, target=3988)
        self.assertEqual(vdo_a2.analyze(d04_3988)["patch_slot"]["status"], "staging_mit_werkspatch")
        slot_sp = d04_3988[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_SLOT_LEN]
        self.assertTrue(slot_sp.startswith(vdo_a2.FACTORY_PATCH_1_A2))
        sc_sp = vdo_a2.verify_staging_65c02(slot_sp)
        self.assertTrue(sc_sp["ok"] and sc_sp["hat_werkspatch_1"] and sc_sp["hat_werkspatch_2"])
        self.assertEqual(sc_sp["block2_slots"], 6)
        self.assertEqual((sc_sp["peak_rpm"], sc_sp["peak_speed"], sc_sp["peak_temp"], sc_sp["peak_fuel"]), (3988, 3988, 0, 0))
        frames_sp = vdo_a2.simulate_staging_frames(d04_3988)
        self.assertEqual((int(max(f[0] for f in frames_sp)), int(max(f[3] for f in frames_sp))), (3988, 3988))
        # Beliebiger anderer 16-Bit-Endpunkt (z.B. 4096) behaelt Werks-Patches weiterhin bei
        d04_komp = vdo_a2.apply_staging_patch(d04_3988, mode="kompakt", up_ticks=0x20, target=4096)
        self.assertEqual(vdo_a2.analyze(d04_komp)["patch_slot"]["status"], "staging_mit_werkspatch")
        sc = vdo_a2.verify_staging_65c02(d04_komp[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_SLOT_LEN])
        self.assertTrue(sc["ok"] and sc["hat_werkspatch_1"] and sc["hat_werkspatch_2"])
        self.assertEqual((sc["peak_rpm"], sc["peak_speed"]), (4096, 4096))
        # Legacy max_hi-Parameter funktioniert weiterhin
        d04_komp2 = vdo_a2.apply_staging_patch(d04_komp, mode="kompakt", up_ticks=0x20, max_hi=0x0E)
        self.assertEqual(vdo_a2.analyze(d04_komp2)["patch_slot"]["status"], "staging_mit_werkspatch")
        # alle4 mit A2-kalibrierten Zielschritten (Reihenfolge: RPM $12D6, Tank $12D8, Temp $12DA, Tacho $12DC @ 0x0E0)
        t4 = vdo_a2.calc_a2_staging_targets(d04, pct=100)
        d04_cal = vdo_a2.apply_staging_patch(d04, overwrite_factory=True, mode="alle4", targets=t4)
        sc_cal = vdo_a2.verify_staging_65c02(d04_cal[vdo_a2.PATCH_SLOT_START:vdo_a2.PATCH_SLOT_START + vdo_a2.PATCH_SLOT_LEN])
        self.assertEqual((sc_cal["peak_rpm"], sc_cal["peak_fuel"], sc_cal["peak_temp"], sc_cal["peak_speed"]), t4)
        # alle4 klassisch mit overwrite_factory=True weiterhin moeglich
        d04_st = vdo_a2.apply_staging_patch(d04, overwrite_factory=True)
        self.assertEqual(vdo_a2.analyze(d04_st)["patch_slot"]["status"], "staging_sw7300")
        # 65C02-Staging-Simulation + Kuehlmitteltemp-Plateau-Linearisierung testen
        frames_k = vdo_a2.simulate_staging_frames(d04_komp)
        self.assertGreater(len(frames_k), 60)
        self.assertGreater(max(f[0] for f in frames_k), 3500)  # RPM wischt
        self.assertGreater(max(f[3] for f in frames_k), 3500)  # Tacho wischt
        self.assertEqual(max(f[1] for f in frames_k), 0.0)     # Temp bleibt ruhig im Kompakt-Modus
        d04_lin = vdo_a2.apply_temp_preset(d04, "linear_echt")
        self.assertEqual(vdo_a2.analyze(d04_lin)["temp_preset"], "linear_echt")
        st_80 = vdo_a2.gauge_steps_for_values(d04_lin, temp_c=80.0)["temp"]
        st_90 = vdo_a2.gauge_steps_for_values(d04_lin, temp_c=90.0)["temp"]
        st_115 = vdo_a2.gauge_steps_for_values(d04_lin, temp_c=115.0)["temp"]
        self.assertLess(st_80, st_90)
        self.assertLess(st_90, st_115)

        # Dauer-Parser (Vorauswahl, Sekunden mit . / ,, Ticks dezimal, Hex, Grenzwertpruefung)
        self.assertEqual(vdo_a2.parse_staging_duration("Standard: 0,80 s (0x28)"), 0x28)
        self.assertEqual(vdo_a2.parse_staging_duration("0x34"), 0x34)
        self.assertEqual(vdo_a2.parse_staging_duration("45"), 45)
        self.assertEqual(vdo_a2.parse_staging_duration("0.7"), 35)
        self.assertEqual(vdo_a2.parse_staging_duration("1,2 s"), 60)
        with self.assertRaises(ValueError):
            vdo_a2.parse_staging_duration("0.1 s")
        with self.assertRaises(ValueError):
            vdo_a2.parse_staging_duration("5.0 s")
        # Maximale Dauer (0x58 = 1,75 s) vs. Schnell (0x20) in alle4 inkl. 65C02-Selbsttest & Simulator-Ruecklauf
        d04_fast = vdo_a2.apply_staging_patch(d04, overwrite_factory=True, mode="alle4", up_ticks=0x20, targets=t4)
        d04_slow = vdo_a2.apply_staging_patch(d04, overwrite_factory=True, mode="alle4", up_ticks=0x58, targets=t4)
        fr_fast = vdo_a2.simulate_staging_frames(d04_fast)
        fr_slow = vdo_a2.simulate_staging_frames(d04_slow)
        self.assertGreater(len(fr_slow), len(fr_fast) + 40)
        self.assertLessEqual(max(fr_slow[-1]), 0.5)

        # D05 mit leerem Slot 0x32A: direkt ohne Override erlaubt
        d05 = self._make_dummy_a2(with_factory_patch=False)
        self.assertEqual(vdo_a2.analyze(d05)["patch_slot"]["status"], "leer")
        d05_st = vdo_a2.apply_staging_patch(d05)
        self.assertEqual(vdo_a2.analyze(d05_st)["patch_slot"]["status"], "staging_sw7300")
        d05_clr = vdo_a2.remove_staging_patch(d05_st)
        self.assertEqual(vdo_a2.analyze(d05_clr)["patch_slot"]["status"], "leer")

    def test_cli_tacho_info_and_umbauen(self):
        import io
        import tempfile
        from contextlib import redirect_stdout
        import a2tool
        from a2ecu.cluster import vdo_a2
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "orig.bin")
            dst = os.path.join(td, "tdi_mod.bin")
            with open(src, "wb") as f:
                f.write(self._make_dummy_a2(with_factory_patch=False))
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc1 = a2tool.main(["tacho", "info", src])
                rc2 = a2tool.main(["tacho", "umbauen", src, dst,
                                   "--drehzahl", "tdi_5000", "--tank", "34l_alt", "--staging", "--ja"])
            self.assertEqual((rc1, rc2), (0, 0))
            out = buf.getvalue()
            self.assertIn("02317", out)
            with open(dst, "rb") as f:
                res = vdo_a2.analyze(f.read())
            self.assertEqual(res["drehzahl_preset"], "tdi_5000")
            self.assertEqual(res["tank_preset"], "34l_alt")
            self.assertEqual(res["patch_slot"]["status"], "staging_sw7300")


class TestEdcProfilesAndExperimentalFlag(unittest.TestCase):
    """Tests fuer EDC15P+, EDC15, EDC16, ME7 Experimental-Kennzeichnung & Offline-Module."""

    def test_registry_and_experimental_flags(self):
        from a2ecu import profiles
        for k in ("4mv", "med7", "edc15p", "edc15", "edc16", "me7"):
            self.assertIn(k, profiles.PROFILES)
        # Belegte A2-Steuergeraete: NICHT experimentell
        self.assertFalse(profiles.get("4mv").experimental)
        self.assertFalse(profiles.get("med7").experimental)
        # Noch nicht am echten Geraet getestete ECUs: EXPERIMENTELL
        for k in ("edc15p", "edc15", "edc16", "me7"):
            p = profiles.get(k)
            self.assertTrue(p.experimental, f"{k} muss experimental=True sein")
            self.assertTrue(p.experimental_note)
            self.assertTrue(p.anlernen.unterstuetzt)

    def test_edc15_24c04_and_edc16_95320_eeprom(self):
        import struct
        from a2ecu import checksums, eeprom
        from a2ecu.ecu import anlernen

        # EDC15 / EDC15P+ 24C04 (512 B)
        ee15 = bytearray(512)
        struct.pack_into("<H", ee15, 0x12E, 4639)
        struct.pack_into("<H", ee15, 0x160, 4639)
        ee15[0x140:0x151] = b"WAUZZZ8Z43N012345"
        ee15[0x190:0x19E] = b"AUZ7Z0B1234567"
        ee15[0x1B0] = 0x33
        ee15[0x1DE] = 0x33
        self.assertTrue(eeprom.ist_edc15_24c04(bytes(ee15)))
        info15 = eeprom.edc15_auswerten(bytes(ee15))
        self.assertEqual(info15["pin_text"], "04639")
        self.assertEqual(info15["fgn"], "WAUZZZ8Z43N012345")
        self.assertEqual(info15["immo_id"], "AUZ7Z0B1234567")
        b15 = anlernen.basis_eeprom_lesen(bytes(ee15))
        self.assertEqual(b15["pin_text"], "04639")
        self.assertIn("EDC15", b15["quelle"])

        # EDC16 ST95320 (4096 B)
        ee16 = bytearray(4096)
        ee16[0x040:0x051] = b"WVWZZZ1KZ5W123456"
        ee16[0x060:0x06E] = b"VWZ7Z0D9876543"
        info16 = eeprom.edc16_auswerten(bytes(ee16))
        self.assertEqual(info16["fgn"], "WVWZZZ1KZ5W123456")
        self.assertEqual(info16["immo_id"], "VWZ7Z0D9876543")
        b16 = anlernen.basis_eeprom_lesen(bytes(ee16))
        self.assertIn("EDC16", b16["quelle"])

        # Flash-Strukturcheck & gesperrte Fix-Funktion (ok=None bis echter Dump vorliegt)
        fl15 = bytearray(b"\xC3" * 0x80000)
        fl15[0x100:0x110] = b"045906019BG 5172"
        cs15 = checksums.check("edc15p", bytes(fl15))
        self.assertIsNone(cs15["ok"])
        self.assertIn("EXPERIMENTELL", cs15["text"])
        with self.assertRaises(ValueError):
            checksums.fix("edc15p", bytes(fl15))

        fl16 = bytearray(0x200000)
        fl16[0x100:0x110] = b"03G906016CB     "
        cs16 = checksums.check("edc16", bytes(fl16))
        self.assertIsNone(cs16["ok"])
        self.assertIn("EDC16U31/U34", cs16["text"])
        with self.assertRaises(ValueError):
            checksums.fix("edc16", bytes(fl16))

    def test_edc_wfs3_anlernen_trocken(self):
        from a2ecu import profiles
        from a2ecu.ecu import anlernen
        for key in ("edc15p", "edc15", "edc16"):
            res = anlernen.wfs3_anlernen(
                profiles.get(key), port=None, fahrzeug_pin="02317",
                modus="virgin", trocken=True, status=lambda _s: None,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["fahrzeug_pin"], "02317")


class TestMed7KlineEepromHelper(unittest.TestCase):
    """Tests fuer den MED7.5.11 C167-95040-EEPROM-Helfer (ohne Oeffnen / ohne Bootmode)."""

    def test_c167_helper_selfcheck_and_idempotency(self):
        import struct
        from a2ecu.ecu.med7511 import med7511eehelper as m7h

        # Synthetisches 1-MB-Flash mit Einstieg 0x8D7AB0 -> testet den echten C167-Code + 95040-Emulator
        fw = bytearray(b"\xFF" * m7h.FLASH_SIZE)
        struct.pack_into("<I", fw, 0x8000, 0x8D7AB0)
        blob, _ = m7h.build_helper_blob(0x0400, 0x8D, bytes((i * 7 + 3) & 0xFF for i in range(512)))
        fw[0xD7AB0:0xD7AB4] = bytes([0xFA, 0x8D, 0x00, 0x04])
        fw[0xD0400:0xD0400 + len(blob)] = blob

        orig_ee = bytes(512)
        target_ee = bytes((i * 7 + 3) & 0xFF for i in range(512))
        sc = m7h.verify_helper_selfcheck(bytes(fw), orig_ee, target_ee)
        self.assertTrue(sc["ok"])
        self.assertEqual(sc["seiten_geschrieben"], 32)
        self.assertGreater(sc["wdt_bedient"], 100)

        # Nur 2 Seiten geaendert -> darf exakt 2 Seiten schreiben (keine unnoetige Abnutzung!)
        ee_part = bytearray(target_ee)
        ee_part[0x030] ^= 0xFF
        ee_part[0x1E8] ^= 0x80
        sc2 = m7h.verify_helper_selfcheck(bytes(fw), bytes(ee_part), target_ee)
        self.assertEqual(sc2["seiten_geschrieben"], 2)


class TestMe7St10EepromHelper(unittest.TestCase):
    """Tests fuer ME7.1.1 ST10F275 (95P08/95160, CS=P6.3, 16-Bit-SPI) EEPROM & Helfer."""

    def test_st10_helper_selfcheck_95160_and_95p08(self):
        from a2ecu.ecu.me7 import me7eehelper as mh, me7eeprom as mee
        from a2ecu.ecu.med7511 import med7511eeprom as m7

        # Synthetisches 2048-B ST95160 mit gueltigen Bosch-WFS3-Seiten 1..16
        ee = bytearray(b"\xFF" * 2048)
        for p, pl in m7._MED7_VIRGIN_PAGES.items():
            ee[p * 16:p * 16 + 14] = pl
            m7._recalc_page(ee, p)
        ee[0x012] = ee[0x022] = 0x01
        m7._recalc_page(ee, 1)
        m7._recalc_page(ee, 2)
        self.assertTrue(mee.ist_me7_eeprom(bytes(ee)))
        virgin, diff = mee.me7_virgin(bytes(ee))
        self.assertTrue(diff)
        self.assertEqual(mee.me7_auswerten(virgin)["wfs_status"], 0x04)

        # ST10-Helfer-Blob gegen simuliertes 2048-B ST95160 & 1024-B ST95P08 ausfuehren
        for size, target in ((2048, virgin), (1024, virgin[:1024])):
            fw = bytearray(b"\xFF" * mh.FLASH_SIZE)
            fw[:2] = b"\\\\"   # ST10 externer Flash (kein C167 FA 00)
            blob, _ = mh.build_helper_blob(mh.ST10_HELPER_OFF, 0x80, target)
            fw[0xE056:0xE05A] = bytes([0xFA, 0x80, mh.ST10_HELPER_OFF & 0xFF, mh.ST10_HELPER_OFF >> 8])
            fw[mh.ST10_HELPER_OFF:mh.ST10_HELPER_OFF + len(blob)] = blob
            init = bytes(ee[:size])
            sc = mh.verify_helper_selfcheck(bytes(fw), init, target)
            self.assertTrue(sc["ok"])
            self.assertEqual(sc["seiten_geschrieben"], 2)


class TestKwp1281Session(unittest.TestCase):
    """Tests fuer Kwp1281Session + VagKwp1281 (Init ohne link.open(), MWB, Anpassung, Sauberes Schliessen)."""

    def test_session_enter_mwb_adapt_and_exit(self):
        from unittest import mock
        from a2ecu.ecu import kwp

        class _FakeKwp1281Link:
            """Simuliert KWP1281-Byte-Quittierungen auf Drahtebene (ohne .open()-Methode wie echtes KLine)."""

            def __init__(self, responses):
                self.responses = list(responses)  # Queue aus (title, payload)-Bloecken vom ECU
                self.rx = bytearray()
                self.tx_buf = bytearray()
                self.in_ecu_block = False
                self.ecu_remaining = 0
                self.counter = 0
                self.baud = None
                self.hint = None
                self.closed = False
                self._queue_next_ecu_block()

            def _queue_next_ecu_block(self):
                if not self.responses:
                    return
                title, payload = self.responses.pop(0)
                self.counter = (self.counter + 1) & 0xFF
                blk = bytes([len(payload) + 3, self.counter, title]) + bytes(payload) + b"\x03"
                self.rx.extend(blk)
                self.in_ecu_block = True
                self.ecu_remaining = len(blk)

            def set_baud(self, b):
                self.baud = b

            def read_byte(self, timeout):
                if not self.rx:
                    return None
                b = self.rx.pop(0)
                if self.in_ecu_block:
                    self.ecu_remaining -= 1
                    if self.ecu_remaining == 0:
                        self.in_ecu_block = False
                return b

            def write(self, data):
                for b in data:
                    if self.in_ecu_block:
                        # Tester quittiert ECU-Byte mit ~b -> ignorieren
                        continue
                    self.tx_buf.append(b)
                    expected_len = self.tx_buf[0]
                    if len(self.tx_buf) < expected_len + 1:
                        # ECU quittiert jedes gesendete Byte ausser 0x03 mit ~b
                        self.rx.append((~b) & 0xFF)
                    else:
                        # Tester-Block komplett (0x03 empfangen) -> naechsten ECU-Block bereitstellen
                        self.counter = self.tx_buf[1]
                        self.tx_buf.clear()
                        self._queue_next_ecu_block()

            def close(self):
                self.closed = True

        fake = _FakeKwp1281Link([
            (0xF6, b"036906034CA "),          # Ident 1
            (0xF6, b"MARELLI 4MV 5949"),      # Ident 2
            (0x09, b""),                      # ACK -> Tester dran
            (0xE7, bytes([0x01, 20, 40, 0x05, 100, 100])),  # MWB 001 (2 Zellen)
            (0xE7, b"\x3FXXXXXXXXXXXXXXXXX XXXXXXXXXXXXXX"),  # MWB 081 (ASCII)
            (0xE6, bytes([50, 0x7D, 0x00])),  # Anpassung K50 (3-Byte-Format -> 32000)
            (0xE6, bytes([0x00, 0x7B])),      # Anpassung K01 (2-Byte-Format -> 123)
            (0x09, b""),                      # Login ACK
        ])

        with mock.patch.object(kwp, "make_link", return_value=fake), \
             mock.patch.object(kwp.diag, "try_init", return_value=((0x01, 0x8A), 0.035)):
            with kwp.Kwp1281Session("/dev/null", address=0x01, bauds=(9800, 10400), status=lambda _s: None) as s:
                self.assertEqual(s.baud, 9800)
                self.assertEqual(fake.baud, 9800)
                self.assertEqual(s.ident, ["036906034CA", "MARELLI 4MV 5949"])
                self.assertEqual(s.kwp.read_group(1), [(0x01, 20, 40), (0x05, 100, 100)])
                self.assertEqual(s.kwp.read_mwb_ascii(81), "XXXXXXXXXXXXXXXXX XXXXXXXXXXXXXX")
                self.assertEqual(s.kwp.read_adaptation(50), 32000)
                self.assertEqual(s.kwp.read_adaptation(1), 123)
                self.assertTrue(s.kwp.login(11463))
        self.assertTrue(fake.closed)


if __name__ == "__main__":
    unittest.main()
