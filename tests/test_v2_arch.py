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
        self.assertEqual(info["patch_slot"]["frei_bytes"], vdo_a2.PATCH_AREA_LEN - len(vdo_a2.FACTORY_PATCH_A2))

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

    def test_vdo_a2_kanal19_staging_and_illumination(self):
        import struct
        from a2ecu.cluster import vdo_a2
        # Synthetisches 2048-Byte Audi A2 D04/D06 FIS-EEPROM mit Werks-Patches + Kanal 19 (0x1DE = 0xF5 = 1xxxx)
        buf = bytearray(vdo_a2.VDO_SIZE)
        buf[0x718:0x725] = b"8Z0931G W1D04"
        buf[0x1DE] = 0xF5  # Bit 5 (FIS) = 1, Bit 6 = 1, Bit 3 = 0 -> Kanal 19 = 1xxxx
        buf[0x32A:0x32A + len(vdo_a2.FACTORY_PATCH_A2)] = vdo_a2.FACTORY_PATCH_A2
        struct.pack_into("<H", buf, 0x118, 4000)
        struct.pack_into("<H", buf, 0x19C, 1479)
        struct.pack_into("<H", buf, 0x155, 1460)
        struct.pack_into("<H", buf, 0x0E0, 4012)
        raw = bytes(buf)

        self.assertEqual(vdo_a2.get_kanal19_mode(raw), 1)
        t4 = vdo_a2.calc_a2_staging_targets(raw, pct=100)
        self.assertEqual(t4, (4000, 1479, 1460, 4012))

        mod = vdo_a2.apply_staging_patch(raw, mode="kanal19", up_ticks=0x28, targets=t4, kanal19_mode=3)
        # Beide A2-Werks-Patches erhalten & FIS-Bit 5 in 0x1DE unveraendert
        self.assertEqual(mod[0x32A:0x344], vdo_a2.FACTORY_PATCH_1_A2)
        self.assertEqual(mod[0x1DE], 0xFD)
        self.assertEqual(vdo_a2.get_kanal19_mode(mod), 3)
        info = vdo_a2.analyze(mod)
        self.assertEqual(info["patch_slot"]["status"], "staging_kanal19")
        self.assertTrue(info["patch_slot"]["ist_kanal19"])
        self.assertTrue(info["patch_slot"]["hat_werks_patch"])

        # Alle 4 VCDS-Kanal-19-Modi live im 65C02-Simulator pruefen
        fr0 = vdo_a2.simulate_staging_frames(mod, kanal19_mode=0, with_light=True)
        self.assertEqual(tuple(int(max(f[i] for f in fr0)) for i in range(4)), (0, 0, 0, 0))
        self.assertEqual((fr0[-1][4], fr0[-1][5]), (0, 0))

        fr1 = vdo_a2.simulate_staging_frames(mod, kanal19_mode=1, with_light=True)
        self.assertEqual(tuple(int(max(f[i] for f in fr1)) for i in range(4)), (4000, 0, 0, 4012))
        self.assertEqual((fr1[-1][4], fr1[-1][5]), (0, 0))

        fr2 = vdo_a2.simulate_staging_frames(mod, kanal19_mode=2, with_light=True)
        self.assertEqual(tuple(int(max(f[i] for f in fr2)) for i in range(4)), t4)
        self.assertEqual((fr2[-1][4], fr2[-1][5]), (0, 0))

        fr3 = vdo_a2.simulate_staging_frames(mod, kanal19_mode=3, with_light=True)
        self.assertEqual(tuple(int(max(f[i] for f in fr3)) for i in range(4)), t4)
        self.assertEqual((fr3[0][4], fr3[0][5]), (0x20, 0x20))
        self.assertEqual((fr3[-1][4], fr3[-1][5]), (0xFE, 0xFE))


class TestVdoA2PatchConfigurator(unittest.TestCase):
    """Tests fuer den modularen 65C02-Patch-Konfigurator (Baukasten) & Live-Cluster-Emulator."""

    def _make_dump(self, with_factory_patch: bool = True, allrad: bool = False) -> bytes:
        import struct
        from a2ecu.cluster import vdo_a2
        buf = bytearray(vdo_a2.VDO_SIZE)
        buf[0x718:0x725] = b"8Z0931G W1D04" if with_factory_patch else b"8Z0900N W1D05"
        buf[0x1DE] = 0xF5 if with_factory_patch else 0xD5
        buf[0x029] = 0x80 if allrad else 0x00
        if with_factory_patch:
            buf[0x32A:0x32A + len(vdo_a2.FACTORY_PATCH_A2)] = vdo_a2.FACTORY_PATCH_A2
        # Realistische A2-Kennlinien fuer Temp/Tank/RPM/Tacho
        struct.pack_into("<6H", buf, 0x13F, 240, 480, 640, 800, 976, 1040)
        struct.pack_into("<6H", buf, 0x14B, 83, 180, 770, 770, 1280, 1460)
        struct.pack_into("<8H", buf, 0x180, 0, 40, 80, 120, 160, 220, 280, 336)
        struct.pack_into("<8H", buf, 0x190, 80, 250, 480, 720, 960, 1180, 1340, 1478)
        struct.pack_into("<2H", buf, 0x10E, 3966, 7925)
        struct.pack_into("<4H", buf, 0x112, 0, 500, 2000, 3988)
        struct.pack_into("<8H", buf, 0x0C4, 0, 160, 640, 1280, 1920, 2880, 3840, 4160)
        struct.pack_into("<8H", buf, 0x0D4, 0, 220, 1020, 1980, 2680, 3380, 3988, 4120)
        return bytes(buf)

    def test_alltag_full_features_and_detection(self):
        from a2ecu.cluster import vdo_a2, vdo_a2_patcher as vp
        raw = self._make_dump(with_factory_patch=True)
        cfg = vp.PatchConfig(
            staging_mode="kanal19", kanal19_start=3, light_mode="kanal19",
            goodbye_fade=True, warmup_dim=True, warmup_temp_c=75,
            shift_light=True, shift_rpm=6000,
            oil_on_temp_needle=True, oil_needle_min_c=70,
            gra_display="outside_div10",
        )
        bud = vp.estimate_budget(raw, cfg)
        self.assertTrue(bud["ok"])
        self.assertTrue(bud["hat_werkspatch"])
        self.assertLessEqual(bud["slots"], 6)

        res = vp.build_custom_patch(raw, cfg, verify=True)
        self.assertTrue(res["selfcheck"]["ok"])
        mod = res["eeprom"]
        self.assertEqual(mod[0x32A:0x344], vdo_a2.FACTORY_PATCH_1_A2)

        info = vdo_a2.analyze(mod)
        self.assertEqual(info["patch_slot"]["status"], "staging_baukasten")
        self.assertTrue(info["patch_slot"]["ist_kanal19"])
        self.assertTrue(info["patch_slot"]["hat_werks_patch"])

        # Rueckwaertskompatible simulate_staging_frames() funktioniert auch fuer Baukasten-Patches
        frames = vdo_a2.simulate_staging_frames(mod, kanal19_mode=3, with_light=True)
        self.assertGreater(len(frames), 30)
        self.assertGreater(max(f[0] for f in frames), 3500)

        # Schaltblitz & Goodbye-Fade-Out explizit im Live-65C02-Emulator pruefen
        sim = vp.A2ClusterSim(mod)
        sim.set_ignition(True)
        for _ in range(130):
            st_cold = sim.step(oil_c=55.0, rpm=2000, smooth_needles=False)
        st_warm = sim.step(oil_c=95.0, rpm=2000, smooth_needles=False)
        self.assertLess(st_cold["ptr_pwm"], st_warm["ptr_pwm"])
        shift_pwms = {sim.step(oil_c=95.0, rpm=6500, smooth_needles=False)["ptr_pwm"] for _ in range(20)}
        self.assertIn(0, shift_pwms)
        self.assertIn(0xFE, shift_pwms)
        sim.set_ignition(False)
        fade = [sim.step(oil_c=95.0, rpm=0, smooth_needles=False)["ptr_pwm"] for _ in range(40)]
        self.assertGreater(fade[0], 0)
        self.assertEqual(fade[-1], 0)

    def test_trip_lcd_pages_peak_warn_boost_and_guards(self):
        from a2ecu.cluster import vdo_a2_patcher as vp
        raw = self._make_dump(with_factory_patch=True)

        # 1) Tages-km-LCD mit Oel, Wasser, Tempo + Peak-Hold + Oeltemp-Warnung
        cfg = vp.PatchConfig(
            staging_mode="kanal19", kanal19_start=3, light_mode="kanal19",
            goodbye_fade=True, pages=["oil", "coolant", "speed"],
            peak_hold=True, oil_warn=True, oil_warn_c=130,
        )
        res = vp.build_custom_patch(raw, cfg, verify=True)
        self.assertEqual(res["selfcheck"]["lcd_samples"], ["0 94", "F 88", " 105"])
        sim = vp.A2ClusterSim(res["eeprom"])
        sim.set_ignition(True)
        for _ in range(130):
            sim.step(oil_c=112.0, smooth_needles=False)
        sim.step(oil_c=112.0, button_pressed=True, smooth_needles=False)
        self.assertEqual(sim.step(oil_c=85.0, button_pressed=False, smooth_needles=False)["trip_lcd"], "0 85")
        for _ in range(66):
            st_pk = sim.step(oil_c=85.0, button_pressed=True, smooth_needles=False)
        self.assertEqual(st_pk["trip_lcd"], "0112")
        blinks = {sim.step(oil_c=135.0, button_pressed=False, smooth_needles=False)["trip_lcd"] for _ in range(30)}
        self.assertEqual(blinks, {"0   ", "0135"})

        # 2) TDI Boost + GRA Auto-Popup (6/6 ROM-Slots inkl. CAN-Slot 11)
        cfg_tdi = vp.PatchConfig(
            staging_mode="kanal19", kanal19_start=3, light_mode="kanal19",
            goodbye_fade=True, gra_display="trip_auto", pages=["oil", "gra", "boost"],
        )
        r_tdi = vp.build_custom_patch(raw, cfg_tdi, verify=True)
        self.assertEqual(r_tdi["slots"], 6)
        self.assertIn("P 0.6", r_tdi["selfcheck"]["lcd_samples"])

        # 3) Schutzpruefungen: IAT + Boost zusammen unzulaessig; Allrad 0x29.7 blockiert CAN-Slot 11
        with self.assertRaises(ValueError):
            vp.build_custom_patch(raw, vp.PatchConfig(pages=["iat", "boost"]))
        raw_awd = self._make_dump(with_factory_patch=True, allrad=True)
        with self.assertRaises(ValueError):
            vp.build_custom_patch(raw_awd, vp.PatchConfig(pages=["boost"]))

        # 4) D05 ohne Werks-Patch nutzt das volle 600-B-RAM-Fenster
        raw_d05 = self._make_dump(with_factory_patch=False)
        r_d05 = vp.build_custom_patch(raw_d05, vp.PatchConfig(
            staging_mode="kanal19", light_mode="kanal19", goodbye_fade=True,
            gra_display="trip_auto", pages=["oil", "coolant", "gra", "speed", "pedal"], peak_hold=True,
        ), verify=True)
        self.assertFalse(r_d05["hat_werkspatch"])
        self.assertEqual(r_d05["gesamt"], 600)
        self.assertTrue(r_d05["selfcheck"]["ok"])

    def test_tacho_3d_profile_payload_and_assets(self):
        import os
        from a2ecu.cluster import vdo_a2
        from a2ecu.gui import tacho_3d

        # Alle 4 Web-Assets (ohne 75-MB-GLB-Exporte) muessen vorhanden & komplett sein
        for fname in ("index.html", "a2cluster.js", "font.js", "three.min.js"):
            self.assertTrue(os.path.isfile(os.path.join(tacho_3d.WEB_ROOT, fname)), fname)

        raw = self._make_dump(with_factory_patch=True)
        info = vdo_a2.analyze(raw)
        prof = tacho_3d.eeprom_to_3d_profile(info, look="sline")
        self.assertEqual(prof["variant"], "benzin")
        self.assertEqual(prof["dial"], "kmh240")
        self.assertEqual(prof["look"], "sline")

        # 1.2 TDI 3L (200 km/h) -> tdi3l + kmh200 + SRNE-Ganganzeige
        tdi3l = vdo_a2.apply_tacho_preset(vdo_a2.apply_drehzahl_preset(raw, "tdi_5000"), "tdi12_200")
        prof3l = tacho_3d.eeprom_to_3d_profile(vdo_a2.analyze(tdi3l))
        self.assertEqual(prof3l["variant"], "tdi3l")
        self.assertEqual(prof3l["dial"], "kmh200")
        self.assertEqual(prof3l["fis"]["gear"]["list"], "SRNE")

        # Live-65C02-Payload (inkl. 7-Segment tripText, ratios, rawLight & GRA-FIS-Overlay)
        pay = tacho_3d.build_live_3d_payload(
            info=info, steps=[2000.0, 740.0, 770.0, 1994.0],
            dial_max=(3988.0, 1478.0, 1460.0, 3988.0),
            ptr_pwm=127, scale_pwm=254,
            trip_lcd="P 0.6", outside_lcd="+12.0 degC",
            ignition_on=True, headlights_on=True,
            gra_active=True, gra_kmh=120, kmh=120.0, look="sline",
        )
        self.assertTrue(pay["rawLight"])
        self.assertEqual(pay["tripText"], "P 0.6")
        self.assertEqual(pay["fis"]["topColor"], "gelb")
        self.assertAlmostEqual(pay["fis"]["mid"]["temp"], 12.0)
        self.assertAlmostEqual(pay["ratios"]["speed"], 0.5, places=2)
        self.assertTrue(pay["lamps"]["sidelight"])

    def test_modern_theme_and_lucide_icons(self):
        from a2ecu.gui import icons, theme
        # Alle definierten Lucide-Icons rendern fehlerfrei als PNG-Bytes (Pillow)
        self.assertGreaterEqual(len(icons.LUCIDE_ICONS), 20)
        for name in ("activity", "download", "zap", "wrench", "key-round", "gauge",
                     "sun", "moon", "box", "sparkles", "terminal", "shield-check"):
            self.assertIn(name, icons.LUCIDE_ICONS)
            if icons._HAS_PIL:
                png = icons._render_pil_png(name, 20, "#e63946")
                self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        # Dark- & Light-Paletten sind vollstaendig & konsistent
        self.assertEqual(set(theme.PALETTES["dark"].keys()), set(theme.PALETTES["light"].keys()))
        self.assertIn(100, theme.ZOOM_LEVELS)

    def test_fis_rpc_probe_patch_and_decoder(self):
        from a2ecu.cluster import vdo_a2, vdo_a2_patcher as vp

        # Verifizierte UART0-FIS-Objektkarte (u.a. 0x4F Aussentemp & 0x51/0x52 FIS-Patch-Loader)
        for obj_id in (0x20, 0x31, 0x32, 0x33, 0x4C, 0x4F, 0x51, 0x52):
            self.assertIn(obj_id, vp.FIS_UART0_OBJECTS)

        for with_fp in (True, False):
            raw = self._make_dump(with_factory_patch=with_fp)
            res = vp.build_fis_rpc_probe_patch(raw, keep_factory=True, verify=True)
            self.assertTrue(res["selfcheck"]["ok"])
            self.assertEqual(res["hat_werkspatch"], with_fp)
            self.assertLess(res["code_end_ram"], 0x1250)
            self.assertEqual(res["slots"], 4 if with_fp else 1)
            info = vdo_a2.analyze(res["eeprom"])
            self.assertEqual(info["patch_slot"]["status"], "fis_rpc_probe")

        # Decoder fuer Hex-Text UND Roh-Bytes (inkl. eingebettetem Offset) testen
        buf = bytearray(vp.FIS_RPC_PROBE_RAM_LEN)
        buf[0:4] = b"FIS\x04"
        buf[4:4 + 10] = bytes([0x04, 0x00, 0x06, 0x20]) + b"A2FIS1"
        buf[20:24] = bytes([0x05, 0x22, 0x00, 0x24])
        buf[36:40] = bytes([0x05, 0x11, 0x00, 0x24])
        buf[52:56] = bytes([0xFF, 0x02, 0x00, 0x28])
        dec_bin = vp.decode_fis_rpc_probe_ram(bytes(buf))
        self.assertTrue(dec_bin["magic_ok"])
        self.assertEqual(dec_bin["completed"], 4)
        self.assertEqual(dec_bin["probes"][0]["ascii"], "A2FIS1")
        self.assertEqual(dec_bin["probes"][1]["err"], 0x22)
        self.assertEqual(dec_bin["probes"][3]["state"], 0xFF)
        hex_str = " ".join(f"{b:02X}" for b in buf)
        dec_hex = vp.decode_fis_rpc_probe_ram(hex_str)
        self.assertEqual(dec_hex["probes"][0]["payload"], b"A2FIS1")
        self.assertIn("Ident", dec_hex["fazit"])

    def test_w_wert_0b0_checksum_and_funkuhr(self):
        import struct
        from a2ecu.cluster import vdo_a2
        raw = bytearray(self._make_dump(with_factory_patch=True))
        struct.pack_into("<H", raw, 0x020, 8084)  # 08084 -> Paar #2 (0x0B9/0x0BB)
        raw = bytearray(vdo_a2.set_w_wert(bytes(raw), w_wert=None, zeiger_wert=None))
        info = vdo_a2.analyze(bytes(raw))
        ww = info["w_wert"]
        self.assertEqual(ww["coding"], 8084)
        self.assertEqual(ww["pair_index"], 1)
        self.assertEqual((ww["w"], ww["zeiger"]), (3729, 3674))
        self.assertTrue(ww["ist_werk"])
        self.assertTrue(ww["cs_0b0_ok"])

        # Custom W-Wert + Zeiger-K setzen -> CS 0x0B0 bleibt gueltig
        mod = vdo_a2.set_w_wert(bytes(raw), w_wert=3800, zeiger_wert=3740)
        ww2 = vdo_a2.get_w_wert(mod)
        self.assertEqual((ww2["w"], ww2["zeiger"]), (3800, 3740))
        self.assertFalse(ww2["ist_werk"])
        self.assertTrue(ww2["cs_0b0_ok"])

        # Tacho-Preset haelt 0x0B0 ebenfalls konsistent
        mod_200 = vdo_a2.apply_tacho_preset(mod, "tdi12_200")
        self.assertTrue(vdo_a2.get_w_wert(mod_200)["cs_0b0_ok"])

        # Schutzpruefungen fuer W-Wert & +/-5 %-Zeigerabweichung
        with self.assertRaises(ValueError):
            vdo_a2.set_w_wert(bytes(raw), w_wert=1500)
        with self.assertRaises(ValueError):
            vdo_a2.set_w_wert(bytes(raw), w_wert=3800, zeiger_wert=3200)

        # Funkuhr-Softwarebit (0x01D4 Bit 5 = 0x20)
        self.assertFalse(vdo_a2.get_funkuhr(bytes(raw)))
        fk_on = vdo_a2.set_funkuhr(bytes(raw), True)
        self.assertTrue(vdo_a2.get_funkuhr(fk_on))
        self.assertEqual(fk_on[0x01D4] & 0x20, 0x20)
        fk_off = vdo_a2.set_funkuhr(fk_on, False)
        self.assertFalse(vdo_a2.get_funkuhr(fk_off))

    def test_dual_65c02_fis_text_gra_standby_and_consumption(self):
        from a2ecu.cluster import vdo_a2, vdo_a2_patcher as vp
        from a2ecu.gui import tacho_3d
        raw = self._make_dump(with_factory_patch=True)

        # 1) FIS unten (Ganganzeige) mit Oel, Kuehlwasser, GRA Auto+Standby (SET/ON @ $1BCA x 1,28)
        cfg_u = vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_unten", gra_display="trip_auto", gra_show_standby=True,
            pages=["oil", "coolant", "gra"],
        )
        res_u = vp.build_custom_patch(raw, cfg_u, verify=True)
        self.assertTrue(res_u["selfcheck"]["ok"])
        self.assertEqual(res_u["fis_target"], "fis_unten")
        self.assertIn("ÖL  94°C", res_u["selfcheck"]["fis_samples"])
        self.assertIn("KW  88°C", res_u["selfcheck"]["fis_samples"])
        info_u = vdo_a2.analyze(res_u["eeprom"])
        self.assertTrue(info_u["patch_slot"]["hat_fis_text"])
        self.assertEqual(info_u["patch_slot"]["status"], "staging_baukasten")

        # Live Dual-65C02: SET 120 -> ON  120 -> AUS (zurueck auf Normalzustand)
        sim = vp.A2ClusterSim(res_u["eeprom"])
        sim.set_ignition(True)
        for _ in range(10):
            st_set = sim.step(gra_active=True, gra_set_kmh=120, smooth_needles=False)
        self.assertTrue(st_set["fis_active"])
        self.assertEqual(st_set["fis_zone"], "fis_unten")
        self.assertEqual(st_set["fis_text"].strip(), "SET 120")
        for _ in range(10):
            st_on = sim.step(gra_active=False, gra_standby=True, gra_set_kmh=120, smooth_needles=False)
        self.assertEqual(st_on["fis_text"].strip(), "ON  120")
        for _ in range(10):
            st_off = sim.step(gra_active=False, gra_standby=False, gra_set_kmh=0, smooth_needles=False)
        self.assertFalse(st_off["fis_active"])

        # 2) FIS oben (Radiofeld) mit Oel + GRA
        res_o = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_oben", gra_display="trip_auto", gra_show_standby=True,
            pages=["oil", "gra"],
        ), verify=True)
        self.assertTrue(res_o["selfcheck"]["ok"])
        self.assertIn("ÖL  94°C", res_o["selfcheck"]["fis_samples"])

        # 3) Kleines FIS (900 M D06 Temperaturfenster) mit Oel + Verbrauch l/h ($4D/$4E -> exakt 1.2 L/H!)
        res_k = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_klein", pages=["oil", "consumption"],
        ), verify=True)
        self.assertTrue(res_k["selfcheck"]["ok"])
        self.assertIn("ÖL  94°C", res_k["selfcheck"]["fis_samples"])
        self.assertIn(" 1.2 L/H", res_k["selfcheck"]["fis_samples"])

        # 4) Verbrauch l/h im kleinen Tages-km-Display rechts (exakt E 1.2!)
        res_lh = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="kanal19", light_mode="kanal19", goodbye_fade=True,
            pages=["oil", "consumption"],
        ), verify=True)
        self.assertTrue(res_lh["selfcheck"]["ok"])
        self.assertIn("E 1.2", res_lh["selfcheck"]["lcd_samples"])

        # 5) 3D-WebGL-Payload fuer fis_unten, fis_oben und fis_klein
        for zone, key_check in (
            ("fis_unten", lambda p: p["fis"]["gear"]["text"] == "ÖL  94°C"),
            ("fis_oben", lambda p: p["fis"]["top"][0] == "ÖL  94°C"),
            ("fis_klein", lambda p: p["fis"]["mid"]["tempText"] == "ÖL  94°C"),
        ):
            pay = tacho_3d.build_live_3d_payload(
                info=info_u, steps=[1000.0, 740.0, 770.0, 1000.0],
                dial_max=(3988.0, 1478.0, 1460.0, 3988.0),
                ptr_pwm=200, scale_pwm=200, trip_lcd="123.4", outside_lcd="+18.5 degC",
                ignition_on=True, headlights_on=False, gra_active=False, gra_kmh=120, kmh=60.0,
                fis_text="ÖL  94°C", fis_active=True, fis_zone=zone,
            )
            self.assertTrue(key_check(pay), f"3D-Payload fehlgeschlagen fuer {zone}: {pay['fis']}")

    def test_v36_features_bc_2line_lamp_sweep_gra_mfa_930n_and_gps_calc(self):
        from a2ecu.cluster import vdo_a2, vdo_a2_patcher as vp
        from a2ecu.gui import tacho_3d

        # 1) GPS-W-Wert-Rechner & L/100 km im kleinen FIS (0x0027 Bit 0)
        gps = vdo_a2.calc_w_wert_gps(3729, tacho_kmh=105.0, gps_kmh=100.0, z_alt=3674)
        self.assertEqual(gps["w_neu"], 3915)
        self.assertLess(gps["km_diff_pct"], -4.0)
        self.assertTrue(gps["nur_zeiger_moeglich"])
        gps_far = vdo_a2.calc_w_wert_gps(3729, tacho_kmh=120.0, gps_kmh=100.0, z_alt=3674)
        self.assertFalse(gps_far["nur_zeiger_moeglich"])

        raw = bytearray(self._make_dump(with_factory_patch=True))
        raw[0x027] = 0x34
        self.assertFalse(vdo_a2.get_kleines_fis_verbrauch(bytes(raw)))
        raw_on = vdo_a2.set_kleines_fis_verbrauch(bytes(raw), True)
        self.assertTrue(vdo_a2.get_kleines_fis_verbrauch(raw_on))
        self.assertEqual(raw_on[0x027], 0x35)

        # 2) 2-zeilige Bordcomputer-Seiten (Wischerhebel $023B) auf 931 B D04, 930 N D06 & 900 M D06 (+ L/100 km)
        raw_931b = self._make_dump(with_factory_patch=True)
        r_bc = vp.build_custom_patch(raw_931b, vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_bc", bc_pages=[("oil", "coolant"), ("boost", "load")],
        ), verify=True)
        self.assertEqual(r_bc["selfcheck"]["fis_samples"], [(" ÖL   94°C", "KÜHL  88°C"), ("LD 0.6 BAR", "LAST  42 %")])

        raw_930n = bytearray(raw_931b)
        raw_930n[0x718:0x725] = b"8Z0930N W1D06"
        raw_930n[0x32A:0x32A + 26] = vdo_a2.FACTORY_PATCH_1_930N
        self.assertEqual(vdo_a2.detect_fis_variant(bytes(raw_930n)), "930n_d06")
        r_930n = vp.build_custom_patch(bytes(raw_930n), vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_bc", bc_pages=[("oil", "coolant"), ("tank", "outside"), ("oil", "load")],
        ), verify=True)
        self.assertEqual(len(r_930n["selfcheck"]["fis_samples"]), 3)

        raw_900m = bytearray(raw_931b)
        raw_900m[0x718:0x725] = b"8Z0900M W1D06"
        raw_900m[0x027] = 0x35
        self.assertEqual(vdo_a2.detect_fis_variant(bytes(raw_900m)), "900m_d06")
        r_900m = vp.build_custom_patch(bytes(raw_900m), vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_bc", bc_pages=[("oil", "coolant"), ("boost", "load")],
        ), verify=True)
        self.assertEqual(len(r_900m["selfcheck"]["fis_samples"]), 2)

        # 3) Kontrollleuchten beim Sweep (IPC ch=2 cmd=0x0F [0x95, 0xFF, 0xFF]) + Pause + GRA Original-FIS MFA ($0C8C/$0C87)
        r_sw = vp.build_custom_patch(raw_931b, vp.PatchConfig(
            staging_mode="kanal19", kanal19_start=3, sweep_pause_ms=500, sweep_lamps=True,
            light_mode="kanal19", goodbye_fade=True, gra_display="fis_mfa",
        ), verify=True)
        self.assertTrue(r_sw["selfcheck"]["ok"])

        # 4) 3D-WebGL-Payload fuer 2-Zeilen-BC, GRA-MFA und Lampen-Sweep
        info = vdo_a2.analyze(raw_931b)
        pay = tacho_3d.build_live_3d_payload(
            info=info, steps=[2000.0, 740.0, 770.0, 2000.0],
            dial_max=(3988.0, 1478.0, 1460.0, 3988.0),
            ptr_pwm=254, scale_pwm=254, trip_lcd="123.4", outside_lcd="+18.5 degC",
            ignition_on=True, headlights_on=False, gra_active=True, gra_kmh=120, kmh=100.0,
            fis_active=True, fis_zone="fis_bc", fis_bc_top=" ÖL   94°C", fis_bc_bot="KÜHL  88°C",
            mfa_gra_kmh=120, sweep_lamps_on=True,
        )
        self.assertEqual(pay["fis"]["mid"]["bcLines"], ["ÖL   94°C", "KÜHL  88°C"])
        self.assertEqual(pay["fis"]["mid"]["value"], "120")
        self.assertTrue(pay["lamps"]["abs"] and pay["lamps"]["esp"] and pay["lamps"]["airbag"])

    def test_fis_big_font_bar_graph_and_boot_text(self):
        from a2ecu.cluster import vdo_a2_patcher as vp
        raw = self._make_dump(with_factory_patch=True)

        # 1) 11-px-Grossschrift (~G1, B4:$C940) + 8-Segment-Live-Balken (~G3, B4:$CF40)
        r_oil = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_bc", bc_pages=[("oil_big", "bar_oil")],
        ), verify=True)
        self.assertTrue(r_oil["selfcheck"]["ok"])
        self.assertEqual(r_oil["selfcheck"]["lcd_samples"], ["94°C / ████▁▁▁▁"])

        r_bst = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_bc", bc_pages=[("boost_big", "bar_boost")],
        ), verify=True)
        self.assertTrue(r_bst["selfcheck"]["ok"])
        self.assertEqual(r_bst["selfcheck"]["lcd_samples"], ["0.6 / ███▁▁▁▁▁"])

        r_spd = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_bc", bc_pages=[("speed_big", "bar_rpm")],
        ), verify=True)
        self.assertTrue(r_spd["selfcheck"]["ok"])
        self.assertEqual(r_spd["selfcheck"]["lcd_samples"], ["105 km/h / █████▁▁▁"])

        # 2) FIS-Begruessungstext (2-zeilig bei fis_bc + einzeilig bei fis_unten)
        r_bt2 = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="aus", light_mode="aus", goodbye_fade=False,
            fis_target="fis_bc", bc_pages=[("oil", "coolant")],
            fis_boot_text="AUDI A2|1.4 TDI", fis_boot_sec=2,
        ), verify=True)
        self.assertTrue(r_bt2["selfcheck"]["ok"])
        self.assertEqual(r_bt2["selfcheck"]["lcd_samples"], ["ÖL   94°C / KÜHL  88°C"])

        r_bt1 = vp.build_custom_patch(raw, vp.PatchConfig(
            staging_mode="2z", light_mode="aus", goodbye_fade=False,
            fis_target="fis_unten", pages=["oil", "coolant"],
            fis_boot_text="AUDI A2", fis_boot_sec=2,
        ), verify=True)
        self.assertTrue(r_bt1["selfcheck"]["ok"])
        self.assertIn("ÖL  94°C", r_bt1["selfcheck"]["fis_samples"])


if __name__ == "__main__":
    unittest.main()
