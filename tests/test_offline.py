"""Offline-Tests ohne Hardware.  python3 -m unittest discover -s tests

Mit echten Dateien (optional):  A2ECU_TESTDATEN=/pfad/zu/sgos python3 -m unittest discover -s tests
"""
import os
import random
import sys
import tempfile
import unittest

os.environ["A2ECU_SPRACHE"] = "de"   # Tests pruefen deutsche Ausgabe, unabhaengig von ~/.a2ecu.json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from a2ecu import checksums, flash, profiles, sa2, sgo, sim, werkstatt  # noqa: E402


class TestKern(unittest.TestCase):
    def test_sa2(self):
        r = random.Random(3)
        for _ in range(3000):
            s = r.getrandbits(32)
            self.assertEqual(sa2.run(sa2.SA2_4MV, s), sa2.ref_4mv(s))
            self.assertEqual(sa2.run(sa2.SA2_ME7, s), sa2.ref_me7(s))

    def test_sa2_unbekannter_befehl(self):
        with self.assertRaises(sa2.Sa2Error):
            sa2.run(bytes([0x99, 0x4C]), 1)

    def test_bcb(self):
        r = random.Random(4)
        p = bytes(r.getrandbits(8) for _ in range(20000)) + b"\x00" * 40000 + b"\x01\x01\x01\x01\x02" * 100
        x = sgo.bosch_xor(sgo.bcb_encode(p))
        self.assertEqual(sgo.bcb_decode(sgo.bosch_xor(x))[0], p)

    def test_4mv_crypt(self):
        key = bytes.fromhex("da677839f65b1594")
        p = bytes(range(256)) * 32
        self.assertEqual(sgo.mv4_decode(sgo.mv4_encode(p, key), len(p)), p)

    def test_4mv_romsumme(self):
        img = bytearray(random.Random(5).getrandbits(8) for _ in range(0x80000))
        checksums.mv4_fix(img)
        self.assertTrue(checksums.mv4_check(img))
        img[0x50000] ^= 1
        self.assertFalse(checksums.mv4_check(img))

    def test_bootbereich_gesperrt(self):
        p = profiles.get("4mv")
        f = flash.VagFlasher(sim.Sim4MV(bytearray(0x80000)), p, status=lambda s: None)
        with self.assertRaises(flash.FlashAbort):
            f.check_range(0x3000, 0x7FFFF)


def _lies(path):
    with open(path, "rb") as f:
        return f.read()


def _bin(tmp, name, data):
    path = os.path.join(tmp, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


class TestPruefsummenPolitik(unittest.TestCase):
    """Pruefen immer, korrigieren nie automatisch; Bootbereich nur mit Freigabe."""

    def test_4mv_keine_autokorrektur(self):
        img = bytearray(random.Random(9).getrandbits(8) for _ in range(0x80000))
        checksums.mv4_fix(img)
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "4mv")
            (o,) = g.importieren(_bin(root, "f.bin", bytes(img)), "flash")
            self.assertTrue(o["pruefsumme"]["ok"])
            s = g.stand_neu("p", o["id"], ["0x60000=0x12,0x34"])
            self.assertFalse(s["pruefsumme"]["ok"])
            si = g.stand_image(s)
            self.assertEqual(si[0x7FFE8:0x7FFEC], bytes(img[0x7FFE8:0x7FFEC]))   # nichts angefasst
            self.assertEqual(si[0x60000:0x60002], b"\x12\x34")
            k = g.stand_korrigieren(s["id"])
            self.assertTrue(k["pruefsumme"]["ok"])
            self.assertEqual(g.stand_image(g.stand(s["id"])), si)                   # alter Stand bleibt

    def test_4mv_bootbereich_nie(self):
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "4mv")
            (o,) = g.importieren(_bin(root, "f.bin", bytes(0x80000)), "flash")
            with self.assertRaises(werkstatt.WerkstattError):
                g.stand_neu("b", o["id"], ["0x100=0x01"])
            with self.assertRaises(werkstatt.WerkstattError):
                g.stand_neu("b", o["id"], ["0x100=0x01"], bootbereich=True)

    def test_med7_bootbereich_mit_freigabe(self):
        img = bytes(random.Random(3).getrandbits(8) for _ in range(0x100000))
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            (o,) = g.importieren(_bin(root, "f.bin", img), "flash")
            with self.assertRaises(werkstatt.WerkstattError):
                g.stand_neu("b", o["id"], ["0x800100=0x01"])
            s = g.stand_neu("b", o["id"], ["0x800100=0x01"], bootbereich=True)
            self.assertEqual(s["bootbereich_abweichend"], 1)
            # komplette Datei: Bootbereich anders -> nur mit Freigabe
            other = bytearray(img)
            other[0x10] ^= 0xFF
            other[0x90000] ^= 0xFF
            path = _bin(root, "komplett.bin", bytes(other))
            with self.assertRaises(werkstatt.WerkstattError):
                g.stand_neu("k1", o["id"], datei=path)
            k = g.stand_neu("k2", o["id"], datei=path, bootbereich=True)
            self.assertEqual(g.stand_image(k), bytes(other))
            self.assertEqual(k["aenderungen"][0]["geaenderte_bytes"], 2)


class TestMed7Bootloader(unittest.TestCase):
    """Regeln des MED7-Bootloaders (aus dem Code) im Simulator."""

    def setUp(self):
        img = bytearray(random.Random(4).getrandbits(8) for _ in range(0x100000))
        self.ecu = sim.SimBosch(img)
        self.f = flash.VagFlasher(self.ecu, profiles.get("med7"), status=lambda s: None)
        self.f.programming_session()
        self.f.login(sa2.SA2_ME7)

    def test_loeschen_braucht_kennung(self):
        with self.assertRaises(flash.Nrc) as c:
            self.ecu.request(bytes([0x31, 0xC4, 0x82, 0, 0, 0x8F, 0xFF, 0xFF]))
        self.assertEqual(c.exception.nrc, 0x10)
        with self.assertRaises(flash.Nrc) as c:
            self.ecu.request(bytes([0x31, 0xC4, 0x82, 0, 0, 0x8F, 0xFF, 0xFF]) + bytes(6))
        self.assertEqual(c.exception.nrc, 0x33)

    def test_loeschbereiche(self):
        self.f.erase(0x810000, 0x81FFFF, b"A2ECU\x01")
        self.f.erase(0x820000, 0x8FFFFF, b"A2ECU\x01")
        self.assertEqual(bytes(self.ecu.mem[0x20000:]), b"\xff" * 0xE0000)
        for a, e in ((0x810000, 0x8FFFFF), (0x810000, 0x8DFFFF), (0x821000, 0x8FFFFF)):
            with self.assertRaises(flash.Nrc, msg=f"{a:X}-{e:X}") as c:
                self.f.erase(a, e, b"A2ECU\x01")
            self.assertEqual(c.exception.nrc, 0x10)

    def test_datensektor_behaelt_sicherung(self):
        keep = bytes(self.ecu.mem[0x18000:0x1818F])
        self.f.erase(0x810000, 0x81FFFF, b"A2ECU\x01")
        self.assertEqual(bytes(self.ecu.mem[0x18000:0x1818F]), keep)
        self.assertEqual(self.ecu.mem[0x10000:0x18000], b"\xff" * 0x8000)

    def _zwei_pruefungen(self):
        import zlib
        for a, e in ((0x810000, 0x81FFFF), (0x820000, 0x8FFFFF)):
            cs = zlib.crc32(bytes(self.ecu.mem[a - 0x800000:e - 0x800000 + 1])) & 0xFFFF
            self.f.check(a, e, cs)

    def test_abschluss_wie_offiziell(self):
        self.assertEqual(self.ecu.eeprom[0x1E8], 0x80)            # Login setzt Bit 7
        self._zwei_pruefungen()
        self.assertEqual(self.ecu.eeprom[0x1E8], 0x80)            # 2 Abfragen reichen nicht
        self.assertEqual(self.f.finish(), 1)
        self.assertEqual(self.ecu.eeprom, {0x1E8: 0x00, 0x1E9: 0x07, 0x1EA: 0x02})

    def test_abschluss_romsys_falsch(self):
        self.ecu.romsys_ok = False
        self._zwei_pruefungen()
        self.f.finish()
        self.assertEqual(self.ecu.eeprom[0x1E8], 0x80)
        self.assertEqual(self.ecu.eeprom[0x1EA], 0x01)

    def test_abschluss_abschaltbar(self):
        self.f.abschluss = False
        self._zwei_pruefungen()
        self.assertEqual(self.f.finish(), 0)
        self.assertEqual(self.ecu.eeprom[0x1E8], 0x80)

    def test_download_format(self):
        with self.assertRaises(flash.Nrc) as c:
            self.ecu.request(bytes([0x34, 0x82, 0, 0, 0x00, 0x0E, 0, 0]))
        self.assertEqual(c.exception.nrc, 0x40)
        self.assertEqual(self.ecu.request(bytes([0x34, 0x82, 0, 0, 0x11, 0x0E, 0, 0])), b"\x74\xfb")


class TestDiagUndFortschritt(unittest.TestCase):
    def test_flash_status_text(self):
        import a2tool
        t = a2tool.flash_status_text(bytes([0x80, 0x07, 0x01, 0x00]))
        self.assertIn("Logins im Bootloader 7", t[0])
        self.assertTrue(any("Bit 7" in x for x in t))
        self.assertIn("kein Flag", a2tool.flash_status_text(bytes([0, 8, 2, 0]))[1])

    def test_diag_ablauf(self):
        import io
        import contextlib
        import a2tool
        from a2ecu import kline

        class FakeKwp:
            cleared = False

            def read_ident(self, opt):
                return bytes([0x80, 7, 1, 0]) if opt == 0x9C else b"036906013F  4628"

            def read_dtcs(self):
                return [] if self.cleared else [(0x0600, 0x64)]

            def clear_dtcs(self):
                self.cleared = True

        class FakeConn:
            def __init__(self, *a, **k):
                self.kwp, self.how = FakeKwp(), "Test"

            def __enter__(self):
                return self

            def __exit__(self, *e):
                pass

        old = kline.Connection
        kline.Connection = FakeConn
        try:
            with tempfile.TemporaryDirectory() as root:
                a2tool.ROOT = root
                werkstatt.Geraet.anlegen(root, "t", "med7")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    a2tool.main(["diag", "ident", "t", "--port", "x"])
                    a2tool.main(["diag", "loeschen", "t", "--port", "x", "--ja"])
                out = buf.getvalue()
        finally:
            kline.Connection = old
        self.assertIn("036906013F", out)
        self.assertIn("Flash-Status: Flags 0x80", out)
        self.assertIn("Fehlerspeicher geloescht", out)
        self.assertIn("Keine Fehler gespeichert", out)

    def test_plan_gewichte(self):
        from a2ecu import fortschritt
        zeilen = []
        p = fortschritt.Plan([("a", 1), ("b", 3)], out=lambda s, end="\n": zeilen.append(s))
        p.show()
        p.start(0)
        p.start(1)
        p.part(0.5)
        self.assertAlmostEqual(p.overall(), (1 + 1.5) / 4)
        p.finish(True, "x")
        self.assertIn("  [Plan 2/2] b", zeilen)
        self.assertTrue(any(z.startswith("  [Fertig]") for z in zeilen))


DATEN = os.environ.get("A2ECU_TESTDATEN")


@unittest.skipUnless(DATEN and os.path.isdir(DATEN or ""), "A2ECU_TESTDATEN nicht gesetzt")
class TestEchteDateien(unittest.TestCase):
    def files(self):
        return [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN)) if f.lower().endswith(".sgo")]

    def test_roundtrip(self):
        for fn in self.files():
            x = sgo.Sgo.load(fn)
            p = profiles.get(profiles.guess_from_sgo(x))
            img = x.image(p.image_base, p.image_size)
            self.assertEqual(x.rebuild(img, p.image_base, sgo.default_block_checksum).raw, x.raw, fn)

    def test_4mv_werkstatt_trocken(self):
        for fn in self.files():
            x = sgo.Sgo.load(fn)
            if profiles.guess_from_sgo(x) != "4mv":
                continue
            with tempfile.TemporaryDirectory() as root:
                g = werkstatt.Geraet.anlegen(root, "t", "4mv")
                recs = g.importieren(fn)
                s = g.stand_neu("dq", recs[1]["id"], ["0x57EB5=0x0B"])
                _, new = g.stand_sgo(s)
                e = sim.Sim4MV(bytearray(g.read_original(recs[1]["id"])))
                flash.VagFlasher(e, g.profile, status=lambda s: None).flash_sgo(new)
                self.assertEqual(bytes(e.mem[0x4000:]), g.stand_image(g.stand(s["id"]))[0x4000:])

    def test_med7_sgo_aus_dump_trocken(self):
        dumps = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                 if f.lower().endswith(".bin") and os.path.getsize(os.path.join(DATEN, f)) == 0x100000
                 and b"MED7" in _lies(os.path.join(DATEN, f))]
        vorlage = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                   if f.lower().endswith(".sgo") and profiles.guess_from_sgo(sgo.Sgo.load(os.path.join(DATEN, f))) != "4mv"]
        if not dumps or not vorlage:
            self.skipTest("kein MED7-Dump oder keine Bosch-SGO als Vorlage")
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            (o,) = g.importieren(dumps[0], "flash")
            g.importieren(vorlage[0])
            s = g.stand_neu("orig", o["id"])
            _, new = g.stand_sgo(s, experimentell_ok=True)
            self.assertEqual([(b.start, b.end) for b in new.blocks], [(0x810000, 0x81FFFF), (0x820000, 0x8FFFFF)])
            img = g.stand_image(g.stand(s["id"]))
            e = sim.SimBosch(bytearray(img))
            flash.VagFlasher(e, g.profile, status=lambda s: None).flash_sgo(new)
            self.assertEqual(bytes(e.mem), img)
            self.assertEqual(e.fingerprints, [b"A2ECU\x01"] * 2)
            self.assertEqual(e.eeprom[0x1E8], 0x00)                  # Abschluss erreicht
            self.assertEqual(e.eeprom[0x1EA], 0x02)

    def test_med7_sgo_datei_direkt(self):
        dumps = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                 if f.lower().endswith(".bin") and os.path.getsize(os.path.join(DATEN, f)) == 0x100000
                 and b"MED7" in _lies(os.path.join(DATEN, f))]
        vorlage = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                   if f.lower().endswith(".sgo") and profiles.guess_from_sgo(sgo.Sgo.load(os.path.join(DATEN, f))) != "4mv"]
        if not dumps or not vorlage:
            self.skipTest("kein MED7-Dump oder keine Bosch-SGO als Vorlage")
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "a", "med7")
            (o,) = g.importieren(dumps[0], "flash")
            g.importieren(vorlage[0])
            path, _ = g.stand_sgo(g.stand_neu("orig", o["id"]), experimentell_ok=True)
            h = werkstatt.Geraet.anlegen(root, "b", "med7")
            h.importieren(dumps[0], "flash")
            st = h.stand_aus_sgo(path)
            self.assertEqual(st["sha256"], o["sha256"])            # Dump + SGO-Bloecke = Dump
            self.assertEqual(st["sgo"]["sha256"], werkstatt.sha256(_lies(path)))
            self.assertTrue(st["pruefsumme"]["ok"])
            self.assertEqual(h.stand_aus_sgo(path)["id"], st["id"])  # kein zweiter Stand

    def _med7_dump(self):
        dumps = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                 if f.lower().endswith(".bin") and os.path.getsize(os.path.join(DATEN, f)) == 0x100000
                 and b"MED7" in _lies(os.path.join(DATEN, f))]
        if not dumps:
            self.skipTest("kein MED7-Dump")
        return dumps[0], _lies(dumps[0])

    def test_romsys_dump(self):
        _, img = self._med7_dump()
        r = checksums.romsys(img)
        self.assertTrue(r["seiten_ok"] and r["kopf_ok"])
        self.assertEqual(r["ident"], (0x818000, 0x81818E))
        b = bytearray(img)
        b[0x22000] ^= 0x04                                   # Seitenanfang 0x822000
        self.assertFalse(checksums.romsys(b)["seiten_ok"])
        fixed, text = checksums.fix("med7", bytes(b))
        self.assertIn("ROMSYS", text)
        self.assertTrue(checksums.check("med7", fixed)["ok"])
        self.assertEqual(fixed[0x8000:0x10000], img[0x8000:0x10000])   # Bootbereich unberuehrt

    def test_bin_ueber_obd_trocken(self):
        import io
        import contextlib
        import a2tool
        path, img = self._med7_dump()
        vorlage = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                   if f.lower().endswith(".sgo") and profiles.guess_from_sgo(sgo.Sgo.load(os.path.join(DATEN, f))) != "4mv"]
        if not vorlage:
            self.skipTest("keine Bosch-SGO als Vorlage")
        with tempfile.TemporaryDirectory() as root:
            a2tool.ROOT = root
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            g.importieren(path, "flash")
            g.importieren(vorlage[0])
            mod = bytearray(img)
            mod[0x30010] ^= 0x10
            mod[0x18000:0x18010] = b"FREMDER-IDENT-01"          # fremder Ident: muss ersetzt werden
            mp = os.path.join(root, "mod.bin")
            with open(mp, "wb") as f:
                f.write(mod)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc1 = a2tool.main(["obd", "flashen", "t", "--bin", mp, "--trocken"])
                rc2 = a2tool.main(["obd", "flashen", "t", "--bin", mp, "--trocken", "--pruefsumme", "korrigieren"])
            out = buf.getvalue()
            self.assertEqual(rc1, 1)
            self.assertIn("VOR dem Login", out)
            self.assertIn("Vorabpruefung vor dem Login", out)
            self.assertEqual(rc2, 0)
            self.assertIn("Trockenlauf: Speicher = Stand: True", out)
            st = [x for x in g.staende() if x["name"].startswith("bin_")][-1]
            si = g.stand_image(st)
            self.assertEqual(si[0x18000:0x18190], img[0x18000:0x18190])   # Ident vom Geraet
            self.assertTrue(checksums.check("med7", si)["ok"])
            # seit v0.2 korrigiert das Tool auch Main-ROM (0xFFFE0) und MoF: der Sektor 0x8F0000 kommt dazu
            self.assertIn("3 Block/Bloecke geschrieben, 12 waren schon gleich", out)

    def test_abschluss_erzwingen(self):
        """Lesen mit Abschluss und BIN 'nur Aenderungen' ohne Abweichung: Bit 7 weg, 0x1EA +1;
        nur Datensektor geaendert (SW-Version): genau ein Block wird geschrieben."""
        import io
        import contextlib
        import re
        import a2tool
        path, img = self._med7_dump()
        vorlage = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                   if f.lower().endswith(".sgo") and profiles.guess_from_sgo(sgo.Sgo.load(os.path.join(DATEN, f))) != "4mv"]
        if not vorlage:
            self.skipTest("keine Bosch-SGO als Vorlage")
        with tempfile.TemporaryDirectory() as root:
            a2tool.ROOT = root
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            g.importieren(path, "flash")
            g.importieren(vorlage[0])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                a2tool.main(["obd", "lesen", "t", "--trocken"])
                a2tool.main(["obd", "lesen", "t", "--trocken", "--abschluss-erzwingen"])
                a2tool.main(["obd", "flashen", "t", "--bin", path, "--trocken", "--abschluss-erzwingen"])
            out = buf.getvalue()
            ee = re.findall(r"Simuliertes EEPROM danach: 0x1E8=(..), 0x1E9=(..), 0x1EA=(..)", out)
            self.assertEqual(ee, [("80", "07", "01"), ("00", "07", "02"), ("00", "07", "02")])
            self.assertIn("Trockenlauf Lesen: Daten = Simulation: True", out)
            self.assertIn("0 Block/Bloecke geschrieben, 15 waren schon gleich", out)
            o = 0x10B7C
            if img[o:o + 4] == b"4628":
                mod = bytearray(img)
                mod[o:o + 4] = b"4699"
                mod, _ = checksums.fix("med7", bytes(mod))
                diff = [i for i in range(len(img)) if img[i] != mod[i]]
                self.assertTrue(all(0x10000 <= i < 0x20000 for i in diff))
                mp = os.path.join(root, "sw.bin")
                with open(mp, "wb") as f:
                    f.write(mod)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    a2tool.main(["obd", "flashen", "t", "--bin", mp, "--trocken"])
                out = buf.getvalue()
                self.assertIn("1 Block/Bloecke geschrieben, 14 waren schon gleich", out)
                self.assertIn("0x810000", out)
                self.assertIn("Trockenlauf: Speicher = Stand: True", out)

    def test_bin_chiperase_und_zaehler(self):
        import io
        import contextlib
        import a2tool
        path, img = self._med7_dump()
        vorlage = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                   if f.lower().endswith(".sgo") and profiles.guess_from_sgo(sgo.Sgo.load(os.path.join(DATEN, f))) != "4mv"]
        if not vorlage:
            self.skipTest("keine Bosch-SGO als Vorlage")
        with tempfile.TemporaryDirectory() as root:
            a2tool.ROOT = root
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            g.importieren(path, "flash")
            g.importieren(vorlage[0])
            klon = bytearray(img)
            klon[0x18000:0x18010] = b"NEUER-IDENT-0001"
            kp = os.path.join(root, "klon.bin")
            with open(kp, "wb") as f:
                f.write(klon)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_n = a2tool.main(["obd", "flashen", "t", "--bin", kp, "--trocken", "--ident", "bin"])
                rc_c = a2tool.main(["obd", "flashen", "t", "--bin", kp, "--trocken", "--chiperase", "--ident", "bin"])
                st_bin = [x for x in g.staende() if x["name"].startswith("bin_klon")][-1]
                rc_k = a2tool.main(["obd", "flashen", "t", "--bin", kp, "--trocken", "--chiperase"])
                st_ger = [x for x in g.staende() if x["name"].startswith("bin_klon")][-1]
                rc_o = a2tool.main(["obd", "flashen", "t", "--bin", kp, "--trocken", "--chiperase",
                                    "--ident", "original"])
                st_org = [x for x in g.staende() if x["name"].startswith("bin_klon")][-1]
                rc_u = a2tool.main(["obd", "flashen", "t", "--bin", path, "--trocken"])
            out = buf.getvalue()
            self.assertEqual(rc_n, 1)                                     # ohne Chip-Erase nicht moeglich
            self.assertEqual((rc_c, rc_k, rc_o), (0, 0, 0))
            self.assertIn("3 Block/Bloecke geschrieben", out)
            self.assertIn("Ident-Sicherung 0x80FC00", out)               # Sicherung angeglichen
            si = g.stand_image(st_bin)                                    # --ident bin: Ident der BIN
            self.assertEqual(si[0x18000:0x18010], b"NEUER-IDENT-0001")
            self.assertEqual(si[0xFC00:0xFC10], b"NEUER-IDENT-0001")
            for st in (st_ger, st_org):                                   # Standard/original: Ident bleibt
                si = g.stand_image(st)
                self.assertEqual(si[0x18000:0x18190], img[0x18000:0x18190])
                self.assertEqual(si[0xFC00:0xFD90], img[0x18000:0x18190])
                self.assertEqual(si[0x20000:], img[0x20000:])
            self.assertIn("0 Block/Bloecke geschrieben, 15 waren schon gleich", out)
            self.assertIn("0x1E8=80, 0x1E9=07, 0x1EA=01", out)           # nichts geschrieben -> kein Abschluss

    def test_me7_multipoint(self):
        dumps = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN))
                 if f.lower().endswith(".bin") and os.path.getsize(os.path.join(DATEN, f)) == 0x100000]
        if not dumps or not checksums.me7_available():
            self.skipTest("kein 1-MB-Dump oder me7checksum.py fehlt")
        for fn in dumps:
            with open(fn, "rb") as f:
                img = f.read()
            c = checksums.check("med7", img)
            self.assertTrue(c["ok"], fn)
            bad = bytearray(img)
            bad[0x90010] ^= 0x01
            self.assertFalse(checksums.check("med7", bad)["ok"], fn)
            fixed, _ = checksums.fix("med7", bytes(bad))
            self.assertTrue(checksums.check("med7", fixed)["ok"], fn)


if __name__ == "__main__":
    unittest.main()


class TestEepromBoot(unittest.TestCase):
    def test_status_beide_kopien(self):
        from a2ecu import eeprom
        img = bytearray(512)
        img[0x1E8:0x1EB] = b"\x80\x07\x01"
        img[0x1F8:0x1FB] = b"\x80\x07\x01"
        neu, diff = eeprom.setze_status(bytes(img), flags=0, prog=4)
        self.assertEqual(eeprom.status(neu), (0, 7, 4))
        self.assertEqual(eeprom.status(neu, 31), (0, 7, 4))
        self.assertTrue(eeprom.kopien_gleich(neu))
        okp, bad = eeprom.pruefe(neu)
        self.assertIn(30, okp)
        self.assertIn(31, okp)
        self.assertTrue(all(i >= 0x1E0 for i, _, _ in diff))

    def test_boot_eeprom_schreiben_mit_sicherung(self):
        import io
        import contextlib
        import a2tool
        from a2ecu import boot, eeprom
        start, _ = eeprom.setze_status(bytes(512), flags=0x80, logins=7, prog=1)
        chip = {"d": start}
        calls = []

        def rd(port, tool, baud, cs, size, out):
            calls.append("lesen")
            with open(out, "wb") as f:
                f.write(chip["d"])
            return True, 0

        def wr(port, tool, baud, cs, path, log=print):
            calls.append("schreiben")
            with open(path, "rb") as f:
                chip["d"] = f.read()
            return True, ""
        alt = (boot.read_eeprom, boot.write_eeprom, boot.find_tool)
        boot.read_eeprom, boot.write_eeprom, boot.find_tool = rd, wr, (lambda t: "x")
        stdin = sys.stdin
        try:
            with tempfile.TemporaryDirectory() as root:
                a2tool.ROOT = root
                werkstatt.Geraet.anlegen(root, "t", "med7")
                sys.stdin = io.StringIO("EEPROM\n")
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = a2tool.main(["boot", "eeprom-schreiben", "t", "--port", "p", "--flags", "0",
                                      "--programmierungen", "4"])
        finally:
            boot.read_eeprom, boot.write_eeprom, boot.find_tool = alt
            sys.stdin = stdin
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["lesen", "schreiben", "lesen"])      # Sicherung, Schreiben, Rueckleseprobe
        self.assertEqual(eeprom.status(chip["d"]), (0, 7, 4))
        self.assertEqual(eeprom.status(chip["d"], 31), (0, 7, 4))


class TestSprache(unittest.TestCase):
    def test_englisch(self):
        from a2ecu import sprache
        alt = sprache._aktuell
        try:
            sprache._aktuell = "en"
            z = sprache.zeile
            self.assertEqual(z("  OK     Verbindung: KWP2000 ueber 0x11"), "  OK     Connection: KWP2000 via 0x11")
            self.assertEqual(z("  [Schritt 3/4] EEPROM schreiben (Bootmode)"), "  [Step 3/4] Write EEPROM (boot mode)")
            self.assertIn("this cycle (pending), stored",
                          z("  P0122 / VAG 16506  Status 0x62: in diesem Zyklus (pending), gespeichert"))
            self.assertEqual(z("  ganz unbekannter Text"), "  ganz unbekannter Text")
            self.assertEqual(sprache.T("Rueckweg: Vollstaendiges Original o1 (a.bin, SHA 12)"),
                             "Way back: Complete original o1 (a.bin, SHA 12)")
        finally:
            sprache._aktuell = alt

    def test_woerterbuch_eindeutig(self):
        from a2ecu.sprache_en import EINTRAEGE
        de = [d for d, _ in EINTRAEGE]
        doppelt = {d for d in de if de.count(d) > 1 and len({e for x, e in EINTRAEGE if x == d}) > 1}
        self.assertEqual(doppelt, set())
        for d, e in EINTRAEGE:
            self.assertEqual(d.count("{}"), e.count("{}"), d)


class TestAusgabeZeilen(unittest.TestCase):
    def test_windows_zeilenenden(self):
        import importlib.util
        if importlib.util.find_spec("tkinter") is None:
            self.skipTest("kein tkinter")
        from a2gui import zeilen_zerlegen
        r = zeilen_zerlegen(b"  OK     eins\r\nzwei\n\r  Gesamt 10 %\r  Gesamt 20 %\r\ndrei\r")
        self.assertEqual(r, [("line", b"  OK     eins"), ("line", b"zwei"), ("cr", b""), ("cr", b"  Gesamt 10 %"),
                             ("line", b"  Gesamt 20 %"), ("rest", b"drei\r")])     # \r am Ende: wartet
        r = zeilen_zerlegen(b"\r" + b"\nvier", ende=True)       # \r\n ueber zwei Lesevorgaenge
        self.assertEqual(r, [("line", b""), ("line", b"vier"), ("rest", b"")])
        self.assertEqual(zeilen_zerlegen(b"ende\r", ende=True), [("cr", b"ende"), ("rest", b"")])


@unittest.skipUnless(sys.platform.startswith("linux"), "nur Linux")
class TestKLineLinux(unittest.TestCase):
    def test_baudrate_ueber_tcsets2(self):
        """Lehnt pyserial 10400 Baud ab (termios EINVAL, neuere glibc), wird per TCSETS2 gesetzt."""
        import array
        import fcntl
        import pty
        import termios
        try:
            import serial.serialposix as sp
        except ImportError:
            self.skipTest("pyserial fehlt")
        import med7diag as d
        from a2ecu import kline
        m, s = pty.openpty()
        alt = d.KLine.__init__

        def kaputt(self, port, baud=10400, trace=None):
            raise termios.error(22, "Invalid argument")
        d.KLine.__init__ = kaputt
        try:
            link = kline.KLineLinux(os.ttyname(s))
        finally:
            d.KLine.__init__ = alt
        try:
            buf = array.array("i", [0] * 64)
            fcntl.ioctl(link.ser.fd, sp.TCGETS2, buf)
            self.assertTrue(buf[2] & sp.BOTHER)
            self.assertEqual((buf[9], buf[10]), (10400, 10400))
            os.write(m, b"\x55")
            self.assertEqual(link.read_byte(0.5), 0x55)
        finally:
            link.close()
            os.close(m)


@unittest.skipUnless(sys.platform.startswith("linux"), "nur Linux (pty)")
class TestBaudSuche(unittest.TestCase):
    def test_zweite_baudrate_und_merken(self):
        """10400 scheitert, 9600 klappt: Umstellung nach der 5-Baud-Adresse, gemerkt, beim Reconnect zuerst."""
        import pty
        try:
            import serial  # noqa: F401
        except ImportError:
            self.skipTest("pyserial fehlt")
        import med7diag as d
        from a2ecu import kline
        m, s = pty.openpty()
        gesehen, gemerkt = [], []

        def fake_connect(link, addresses, trace, status=print, w4_values=None):
            link.flush_input()                      # wie send_5baud: hier stellt Baudwahl um
            gesehen.append(link.baud_aktuell)
            if link.baud_aktuell != 9600:
                raise d.NoResponse("Kein Sync-Byte 0x55 auf Adresse 0x01")
            return object(), [], "KWP2000 ueber 0x01"
        alt = d.connect
        d.connect = fake_connect
        try:
            c = kline.Connection(os.ttyname(s), (0x01,), bauds=(10400, 9600, 4800), status=lambda t: None,
                                 merken=gemerkt.append)
            with c:
                self.assertEqual(c.baud, 9600)
                self.assertIn("9600 Baud", c.how)
                c.reconnect()
            self.assertEqual(gesehen, [10400, 9600, 9600])
            self.assertEqual(gemerkt, [9600, 9600])
        finally:
            d.connect = alt
            os.close(m)


class TestEntfernenUndEingebauteVorlage(unittest.TestCase):
    def test_entfernen_ids_nicht_wiederverwenden(self):
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            img = bytearray(b"\xff" * 0x100000)
            p1, p2 = os.path.join(root, "a.bin"), os.path.join(root, "e.bin")
            with open(p1, "wb") as f:
                f.write(img)
            with open(p2, "wb") as f:
                f.write(bytes(range(256)) * 2)
            o1 = g.importieren(p1)[0]["id"]
            o2 = g.importieren(p2)[0]["id"]
            s1 = g.stand_neu("x", o1)
            art, rec, hin, warn = g.entfernen_pruefen(o1)
            self.assertTrue(hin)                                  # Stand baut darauf auf
            self.assertRaises(werkstatt.WerkstattError, g.entfernen, o1)
            g.entfernen(s1["id"])
            self.assertFalse(os.path.exists(os.path.join(g.root, "staende", s1["ordner"])))
            art, rec, hin, warn = g.entfernen_pruefen(o1)
            self.assertFalse(hin)
            self.assertTrue(any("EINZIGE" in w for w in warn))
            g.entfernen(o2)
            self.assertEqual(g.backup_status()[1], None)
            img[0] = 0
            with open(p2, "wb") as f:
                f.write(bytes(range(256)) * 2)
            self.assertEqual(g.importieren(p2)[0]["id"], "o3")    # o2 wird nicht wiederverwendet
            self.assertEqual(g.stand_neu("y", o1)["id"], "s2")

    def test_eingebaute_vorlage_med7(self):
        if not DATEN:
            self.skipTest("A2ECU_TESTDATEN nicht gesetzt")
        dump = [os.path.join(DATEN, f) for f in sorted(os.listdir(DATEN)) if f.endswith("flash_boot.bin")]
        if not dump:
            self.skipTest("kein MED7-Dump")
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            o = g.importieren(dump[0])[0]["id"]
            self.assertIsNone(g.sgo_vorlage())
            s = g.stand_neu("x", o)
            path, new = g.stand_sgo(g.stand(s["id"]))
            self.assertIn("eingebaute Vorlage", g.stand(s["id"])["sgo"]["art"])
            self.assertEqual(new.sa2, bytes.fromhex("6805814a05875fbd5dbd494c"))
            img = g.stand_image(g.stand(s["id"]))
            back = new.image(g.profile.image_base, g.profile.image_size)
            for b in new.blocks:
                a = b.start - g.profile.image_base
                self.assertEqual(bytes(back[a:a + b.size]), img[a:a + b.size])


@unittest.skipUnless(sys.platform.startswith("linux"), "nur Linux (pty)")
class TestBaudFolge(unittest.TestCase):
    def test_kwp1281_dann_kwp2000_mit_zwei_raten(self):
        """4MV: erste Init (KWP1281) mit 9575, zweite (KWP2000) mit 10205 Baud; Reconnect nur 10205."""
        import pty
        try:
            import serial  # noqa: F401
        except ImportError:
            self.skipTest("pyserial fehlt")
        import med7diag as d
        from a2ecu import kline
        m, s = pty.openpty()
        gesehen = []

        def fake_connect(link, addresses, trace, status=print, w4_values=None):
            link.flush_input()                         # 1. Init
            erste = link.baud_aktuell
            gesehen.append(erste)
            if erste == 9575:                          # KWP1281 erkannt, Ident, dann 2. Init
                link.flush_input()
                gesehen.append(link.baud_aktuell)
                if link.baud_aktuell != 10205:
                    raise d.NoResponse("x")
                return object(), ["4MV"], "KWP2000 ueber 0x01 (nach KWP1281)"
            if erste == 10205:                         # Bootloader: direkt KWP2000
                return object(), [], "KWP2000 ueber 0x01"
            raise d.NoResponse("Kein Sync-Byte 0x55 auf Adresse 0x01")
        alt = d.connect
        d.connect = fake_connect
        try:
            gemerkt = []
            c = kline.Connection(os.ttyname(s), (0x01,), bauds=((9575, 10205), 10205, 10400),
                                 status=lambda t: None, merken=gemerkt.append)
            with c:
                self.assertEqual(c.baud, 10205)
                c.reconnect()
            self.assertEqual(gesehen, [9575, 10205, 10205])
            self.assertEqual(gemerkt, [(9575, 10205), 10205])
        finally:
            d.connect = alt
            os.close(m)


class TestSoftwarestandBootbereich(unittest.TestCase):
    """MED7: SGO-Stand mit fremdem Bootbereich (4628-Steuergeraet, 5130-Stand) muss vor dem Login abbrechen."""

    def setup(self, boot_gleich, cs_ok):
        import types
        import a2tool
        from a2ecu import profiles
        p = profiles.PROFILES["med7"]
        geraet_img = bytearray(b"\x11" * p.image_size)
        stand_img = bytearray(geraet_img)
        if not boot_gleich:
            stand_img[0x8000] = 0x22
        g = types.SimpleNamespace(profile=p, name="t",
                                  bootbereich_im_steuergeraet=lambda: (bytes(geraet_img), "Original o1"))
        geprueft = []

        def check(key, img):
            geprueft.append(img[0x8000])
            return {"ok": cs_ok, "fehler": [] if cs_ok else ["ROMSYS-Seitensumme falsch"]}
        alt = a2tool.checksums.check
        a2tool.checksums.check = check
        self.addCleanup(setattr, a2tool.checksums, "check", alt)
        return a2tool, g, bytes(stand_img), geprueft

    def test_gleicher_bootbereich_ohne_pruefung(self):
        a2tool, g, img, geprueft = self.setup(True, False)
        a2tool.gate_softwarestand(g, img, types_ns())
        self.assertEqual(geprueft, [])

    def test_fremder_bootbereich_falsch_bricht_ab(self):
        a2tool, g, img, geprueft = self.setup(False, False)
        with self.assertRaises(a2tool.WerkstattError):
            a2tool.gate_softwarestand(g, img, types_ns())
        self.assertEqual(geprueft, [0x11])            # geprueft mit dem Bootbereich des Steuergeraets

    def test_fremder_bootbereich_passend_ok(self):
        a2tool, g, img, geprueft = self.setup(False, True)
        a2tool.gate_softwarestand(g, img, types_ns())


class TestBootbereichImSteuergeraet(unittest.TestCase):
    """Welcher Bootbereich im Steuergeraet steht: SGO aendert ihn nicht, Chip-Erase/Bootmode/Lesen schon."""

    def test_verfolgung(self):
        import tempfile
        from a2ecu import werkstatt
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            a = bytearray(b"\xff" * 0x100000)
            a[0x8000] = 0x46
            pa = os.path.join(root, "a.bin")
            with open(pa, "wb") as f:
                f.write(a)
            o = g.importieren(pa, "flash")[0]
            img, her = g.bootbereich_im_steuergeraet()
            self.assertEqual(img[0x8000], 0x46)
            b = bytearray(a)
            b[0x8000] = 0x51
            s = g._stand_speichern("neu", o["id"], b, [], "")
            s = g.stand(s["id"]) if isinstance(s, dict) else g.stand(s)
            g.merke_geflasht(s, "obd", "ok", "x")                 # SGO: Bootbereich bleibt
            self.assertEqual(g.bootbereich_im_steuergeraet()[0][0x8000], 0x46)
            g.merke_geflasht(s, "obd_bin_chiperase", "ok", "x")   # Chip-Erase: jetzt der des Stands
            self.assertEqual(g.bootbereich_im_steuergeraet()[0][0x8000], 0x51)
            g.merke_bootbereich(original=o["id"])                # gelesen: so steht es wirklich drin
            self.assertEqual(g.bootbereich_im_steuergeraet()[0][0x8000], 0x46)


class TestIdentBehaltenBootmode(unittest.TestCase):
    def test_ident_aus_original(self):
        import io
        import contextlib
        import a2tool
        from a2ecu import werkstatt
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "t", "med7")
            a = bytearray(b"\xff" * 0x100000)
            a[0x18000:0x18010] = b"IDENT-STEUERGER1"
            pa = os.path.join(root, "a.bin")
            with open(pa, "wb") as f:
                f.write(a)
            o = g.importieren(pa, "flash")[0]
            b = bytearray(a)
            b[0x18000:0x18010] = b"IDENT-FREMD-5130"
            b[0x20000] = 0x12
            s = g._stand_speichern("upd", o["id"], bytes(b), [], "")
            with contextlib.redirect_stdout(io.StringIO()):
                n = a2tool._ident_behalten(g, s, "original")
                n2 = a2tool._ident_behalten(g, s, "datei")
            self.assertNotEqual(n["id"], s["id"])
            ni = g.stand_image(n)
            self.assertEqual(ni[0x18000:0x18010], b"IDENT-STEUERGER1")
            self.assertEqual(ni[0xFC00:0xFC10], b"IDENT-STEUERGER1")     # Sicherung im Bootbereich mit
            self.assertEqual(ni[0x20000], 0x12)                          # Rest vom Stand
            self.assertEqual(n2["id"], s["id"])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(a2tool._ident_behalten(g, n, "original")["id"], n["id"])   # schon gleich


class TestEepromFgn(unittest.TestCase):
    """Fahrgestellnummer im MED7-EEPROM: nur Seiten 11-14, Pruefsummen nachgezogen, Immo unberuehrt."""

    def bild(self):
        import med7diag as d
        img = bytearray(512)
        txt = {11: b"\x05\x07\x00\x00\x10WAUZZ\x01\x00\x00\x00", 12: b"\x05\x07\x00\x00\x10WAUZZ\x01\x00\x00\x00",
               13: b"Z8ZX3N000418A\x01", 14: b"Z8ZX3N000418A\x01", 15: b"UZ7Z0B2057759\x01",
               16: b"UZ7Z0B2057759\x01", 3: bytes(range(1, 15)), 4: bytes(range(1, 15))}
        for pg in range(32):
            o = pg * 16
            img[o:o + 14] = txt.get(pg, bytes(14))
            c = d.page_checksum(img[o:o + 16], pg, d.PAGE_DESCRIPTORS[pg])
            img[o + 14], img[o + 15] = c & 0xFF, c >> 8
        return bytes(img)

    def test_lesen_und_setzen(self):
        from a2ecu import eeprom
        img = self.bild()
        self.assertEqual(eeprom.fgn_lesen(img), ("WAUZZZ8ZX3N000418", "AUZ7Z0B2057759", True))
        neu, diff = eeprom.setze_fgn(img, "wvwzzz6xzwz123456")
        self.assertEqual(eeprom.fgn_lesen(neu), ("WVWZZZ6XZWZ123456", "AUZ7Z0B2057759", True))
        self.assertEqual({i // 16 for i, _, _ in diff}, {11, 12, 13, 14})
        self.assertEqual(eeprom.pruefe(neu)[1], [] if not eeprom.pruefe(img)[1] else eeprom.pruefe(img)[1])
        self.assertEqual(neu[3 * 16:5 * 16], img[3 * 16:5 * 16])           # Immo-Seiten unveraendert
        self.assertEqual(neu[15 * 16:17 * 16], img[15 * 16:17 * 16])       # Wegfahrsperren-Kennung unveraendert

    def test_ungueltig(self):
        from a2ecu import eeprom
        img = self.bild()
        for v in ("WAUZZZ8ZX3N00041", "WAUZZZ8ZX3N00041O", "WAUZZZ8ZX3N0004I8"):
            with self.assertRaises(ValueError):
                eeprom.setze_fgn(img, v)
        with self.assertRaises(ValueError):                              # anderes Layout: nichts aendern
            eeprom.setze_fgn(bytes(512), "WAUZZZ8ZX3N000418")


class TestLoginSperre4mv(unittest.TestCase):
    """4MV-Bootloader: Sperrzeit nach falschem Key - warten mit 1A 9C/3E, kein 27 01 waehrend der Sperre."""

    def test_warten_dann_login(self):
        import types
        import med7diag as d
        from a2ecu import flash, profiles
        uhr = [0.0]
        alt = flash.time
        flash.time = types.SimpleNamespace(sleep=lambda s: uhr.__setitem__(0, uhr[0] + s), time=alt.time,
                                           monotonic=lambda: uhr[0])
        self.addCleanup(setattr, flash, "time", alt)
        gesendet = []
        kennung = [b"MARELLI Boot4MV r06"]
        status = [None]

        class K:
            simulated = False

            def request(self, data, timeout=1.0):
                data = bytes(data)
                gesendet.append(data[:2])
                if data[:2] == b"\x1a\x9c":
                    return bytes([0x5A, 0x9C, 0, 0xFF, 0xFF, status[0] if status[0] is not None else (0x04 if uhr[0] < 65 else 0x00)])
                if data[:2] == b"\x1a\x9b":
                    return b"\x5a\x9b" + b"x" * 12 + kennung[0]
                if data[:1] == b"\x3e":
                    return b"\x7e"
                if data[:2] == b"\x27\x01":
                    if uhr[0] < 65:
                        raise d.NegativeResponse(0x27, 0x37)
                    return bytes([0x67, 0x01, 0, 0, 0, 0])          # Seed 0: frei
                raise AssertionError(data)
        f = flash.VagFlasher(K(), profiles.PROFILES["4mv"], status=lambda *a: None)
        f.login(b"")
        seeds = [g for g in gesendet if g == b"\x27\x01"]
        self.assertEqual(len(seeds), 1)                       # erst nach Ablauf gefragt
        self.assertGreaterEqual(uhr[0], 65)
        self.assertIn(b"\x3e", gesendet)
        gesendet.clear()
        status[0] = 0x02                                      # Bit 1: Bootloader wuerde sperren
        with self.assertRaises(flash.FlashAbort):
            f.login(b"")
        self.assertNotIn(b"\x27\x01", gesendet)
        status[0] = None
        gesendet.clear()
        kennung[0] = b"MARELLI Boot4MV r07"                  # andere Version: vor 27 01 aufhoeren
        with self.assertRaises(flash.FlashAbort):
            f.login(b"")
        self.assertNotIn(b"\x27\x01", gesendet)

    def test_abbruch_bei_verbindungsverlust(self):
        import types
        import med7diag as d
        from a2ecu import flash, profiles
        uhr = [0.0]
        alt = flash.time
        flash.time = types.SimpleNamespace(sleep=lambda s: uhr.__setitem__(0, uhr[0] + s), time=alt.time,
                                           monotonic=lambda: uhr[0])
        self.addCleanup(setattr, flash, "time", alt)
        meldungen = []

        class K:
            simulated = False
            n = 0

            def request(self, data, timeout=1.0):
                data = bytes(data)
                if data[:2] == b"\x1a\x9c":
                    return bytes([0x5A, 0x9C, 0, 0xFF, 0xFF, 0x04])
                if data[:1] == b"\x3e":
                    self.n += 1
                    if self.n <= 2:
                        return b"\x7e"
                    raise d.NoResponse("Keine Antwort auf 0x3E")
                raise AssertionError(data)

        f = flash.VagFlasher(K(), profiles.PROFILES["4mv"], status=meldungen.append)
        with self.assertRaises(flash.FlashAbort) as ctx:
            f.sperre_abwarten()
        self.assertIn("Bootloader verlassen", str(ctx.exception))
        self.assertLess(uhr[0], 5.0)                         # bricht sofort ab, wartet nicht 40 min


def types_ns(**kw):
    import types
    return types.SimpleNamespace(**kw)


class TestKwp2000Langsam(unittest.TestCase):
    """4MV: Bytes mit Pausen -> lange Antworten duerfen nicht abgeschnitten werden; 0x18-Varianten."""

    class Link:
        def __init__(self, daten, je_byte):
            self.daten, self.je_byte, self.zeiten = bytearray(daten), je_byte, []
            self.gesendet = []

        def read_byte(self, timeout):
            b = self.read(1, timeout)
            return b[0] if b else None

        def read(self, n, timeout):
            self.zeiten.append((n, timeout))
            k = min(n, len(self.daten), int(timeout / self.je_byte) if self.je_byte else n)
            out = bytes(self.daten[:k]); del self.daten[:k]
            return out

        def write(self, data):
            self.gesendet.append(bytes(data))

    def antwort(self, nutz):
        msg = bytes([0x80 | len(nutz), 0xF1, 0x10]) + bytes(nutz)
        return msg + bytes([sum(msg) & 0xFF])

    def test_lange_antwort_mit_pausen(self):
        from a2ecu import kline
        nutz = bytes([0x5A, 0x9B]) + b"036906034CA 5949" + bytes(30)
        link = self.Link(self.antwort(nutz), 0.004)          # 4 ms je Byte wie im Auto
        k = kline.Kwp(link, lambda *a: None, addressed=True)
        self.assertEqual(k.receive(1.0), nutz)

    def test_fehlerspeicher_varianten(self):
        import med7diag as d
        from a2ecu import kline
        gefragt = []
        k = kline.Kwp(self.Link(b"", 0), lambda *a: None, addressed=True)

        def req(data, timeout=1.0):
            gefragt.append(bytes(data))
            if data[1] == 0x00 and data[2] == 0x00:
                raise d.NoResponse("Keine Antwort auf 0x18")
            return bytes([0x58, 0x01, 0x40, 0x71, 0x24])
        k.request = req
        self.assertEqual(k.read_dtcs(), [(0x4071, 0x24)])
        self.assertEqual(gefragt, [bytes([0x18, 0x02, 0xFF, 0x00])])      # 4MV: gleich die passende
        gefragt.clear()
        k.addressed = False
        self.assertEqual(k.read_dtcs(), [(0x4071, 0x24)])
        self.assertEqual(gefragt[1], bytes([0x18, 0x02, 0xFF, 0x00]))     # MED7 zuerst 18 00 00 00

    def test_loeschen_varianten(self):
        import med7diag as d
        from a2ecu import kline
        gefragt = []
        k = kline.Kwp(self.Link(b"", 0), lambda *a: None, addressed=True)

        def req(data, timeout=1.0):
            gefragt.append(bytes(data))
            if data[1] != 0xFF:
                raise d.NegativeResponse(0x14, 0x12)
            return bytes([0x54, 0xFF, 0x00])
        k.request = req
        k.clear_dtcs()
        self.assertEqual(gefragt, [bytes([0x14, 0xFF, 0x00])])           # 4MV
        gefragt.clear()
        k.addressed = False
        k.clear_dtcs()
        self.assertEqual(gefragt, [bytes([0x14, 0x00, 0x00]), bytes([0x14, 0xFF, 0x00])])  # MED7 zuerst wie bisher

    def test_7f_mit_falscher_sid_und_vag_nummer(self):
        import med7diag as d
        from a2ecu import kline
        link = self.Link(self.antwort(bytes([0x7F, 0x10, 0x12])), 0.001)  # 4MV auf 18 00 00 00
        k = kline.Kwp(link, lambda *a: None, addressed=True)
        with self.assertRaises(d.NegativeResponse) as e:
            k.request([0x18, 0x00, 0x00, 0x00])
        self.assertEqual((e.exception.sid, e.exception.nrc), (0x18, 0x12))
        self.assertEqual(d.dtc_name(0x467B), "VAG 18043 (P1635)")         # 4MV
        self.assertEqual(d.dtc_name(0x0300), "P0300 / VAG 16684")          # MED7 unveraendert
        self.assertEqual(d.dtc_name(0x1635), "P1635 / VAG 18043")          # MED7 = 4MV-Nummer
        self.assertEqual(d.dtc_name(0x1570), "P1570 / VAG 17978")
        self.assertEqual(d.dtc_name(0x2205), "P2205 / VAG 18637")


class TestKwp2000Adresskopf(unittest.TestCase):
    def test_keys_6b_8f_und_zieladresse(self):
        import med7diag as d
        from a2ecu import kline
        self.assertEqual(d.protocol_of(0x6B, 0x8F), "KWP2000")       # 4MV
        self.assertEqual(d.protocol_of(0xEF, 0x8F), "KWP2000")       # MED7
        self.assertEqual(d.protocol_of(0x01, 0x8A), "KWP1281")
        self.assertTrue(kline.braucht_adresskopf(0x6B))
        self.assertFalse(kline.braucht_adresskopf(0xEF))
        gefragt = []
        alt = kline.Kwp.request

        def req(self, data, timeout=1.0):
            gefragt.append(self.target)
            if self.target != 0x10:
                raise d.NoResponse("Keine Antwort auf 0x3E")
            raise d.NegativeResponse(0x3E, 0x11)                     # Antwort = Adresse stimmt
        kline.Kwp.request = req
        try:
            c = kline.Connection("x", (0x01,), status=lambda t: None)
            c.link = object()
            k = c._kwp_mit_kopf((0x6B, 0x8F))
            self.assertTrue(k.addressed)
            self.assertEqual((k.target, c.ziel, gefragt), (0x10, 0x10, [0x01, 0x10]))
            self.assertFalse(c._kwp_mit_kopf((0xEF, 0x8F)).addressed)  # MED7 unveraendert
        finally:
            kline.Kwp.request = alt


class Test4MVErweiterung(unittest.TestCase):
    """4MV-EEPROM (95080, 2C/21), eingebaute 4MV-SGO-Vorlage, SGO-BIN-Uebernahme und Tisch-Bootloader (JV)."""

    def _beispiel_eeprom(self, pin=1234, fgn=b"WAUZZZ8Z03N012345", immo_id=b"AUZ7Z0B1234567", status=3, sperre=0):
        import struct
        from a2ecu import eeprom
        ee = bytearray(b"\xff" * eeprom.MV4_SIZE)
        # Bootloader-Bereich 0x050..0x05F
        ee[0x050:0x056] = b"A2ECU\x01"
        struct.pack_into(">H", ee, 0x056, eeprom.mv4_checksum(ee[0x050:0x056]))
        ee[0x05A] = sperre
        ee[0x05B] = 0x00
        ee[0x05C] = 2
        ee[0x05D] = 1
        ee[0x05E:0x060] = b"\x0a\xf5"
        # WFS3-Status 0x092..0x095
        ee[0x092] = 0x00
        ee[0x093] = status
        struct.pack_into(">H", ee, 0x094, eeprom.mv4_checksum(ee[0x092:0x094]))
        # WFS3-Block 0x096..0x0DD (3 Kopien mit PIN + Immo-ID + FGN + Pruefsumme)
        ee[0x096:0x0DC] = b"\x00" * (0x0DC - 0x096)
        for o in eeprom.MV4_PIN_OFFSETS:
            struct.pack_into(">H", ee, o, pin)
        ee[0x0BA:0x0C8] = immo_id
        ee[0x0C8:0x0D9] = fgn
        struct.pack_into(">H", ee, 0x0DC, eeprom.mv4_checksum(ee[0x096:0x0DC]))
        return bytes(ee)

    def test_mv4_eeprom_pruefsumme_und_auswertung(self):
        from a2ecu import eeprom
        # Gegen den originalen Virgin-WFS3-Block aus dem 4MV-ROM (0x054E5E) geprueft: Summe 0x77D5
        virgin = (bytes.fromhex("00000000000000000000ffff00000000000000000000ffff00000000000000000000ffff")
                  + b"X" * 34)
        self.assertEqual(eeprom.mv4_checksum(virgin), 0x77D5)
        ee = self._beispiel_eeprom(pin=1234, sperre=0x55)
        info = eeprom.mv4_auswerten(ee)
        self.assertEqual(info["wfs_status"], 3)
        self.assertTrue(info["wfs_status_cs_ok"])
        self.assertTrue(info["wfs_block_cs_ok"])
        self.assertEqual(info["pin"], 1234)
        self.assertEqual(info["pin_text"], "01234")
        self.assertTrue(info["pin_kopien_gleich"])
        self.assertEqual(info["fgn"], "WAUZZZ8Z03N012345")
        self.assertEqual(info["immo_id"], "AUZ7Z0B1234567")
        self.assertTrue(info["sperrmarke"])
        self.assertTrue(info["app_gueltig"])
        bericht = "\n".join(eeprom.mv4_bericht(ee))
        self.assertIn("01234", bericht)
        self.assertIn("WAUZZZ8Z03N012345", bericht)
        self.assertIn("Sperrmarke 0x55", bericht)

    def test_mv4_eeprom_lesen_per_2c_21(self):
        from a2ecu import eeprom, kline
        ee = self._beispiel_eeprom(pin=4321)
        ecu = sim.Sim4MV(bytearray(0x80000), eeprom=ee)
        gelesen, n = kline.read_eeprom_4mv(ecu, status=None)
        self.assertEqual(n, eeprom.MV4_MIRROR_LEN)
        self.assertEqual(len(gelesen), eeprom.MV4_SIZE)
        self.assertEqual(gelesen[:eeprom.MV4_MIRROR_LEN], ee[:eeprom.MV4_MIRROR_LEN])
        self.assertEqual(gelesen[eeprom.MV4_MIRROR_LEN:], b"\xff" * (eeprom.MV4_SIZE - eeprom.MV4_MIRROR_LEN))
        self.assertEqual(eeprom.mv4_auswerten(gelesen)["pin_text"], "04321")

    def test_mv4_eingebaute_sgo_und_sgo_bin_uebernahme(self):
        rng = random.Random(42)
        spender = bytearray(rng.getrandbits(8) for _ in range(0x80000))
        spender[0x3F6A:0x3F6A + 19] = b"MARELLI Boot4MV r06"
        checksums.mv4_fix(spender)
        # Ziel-BIN aus SGO (Bootbereich 0x0000..0x3FFF = FF, Programm/Daten = A2)
        a2_sgo_bin = bytearray(b"\xff" * 0x4000) + bytearray(rng.getrandbits(8) for _ in range(0x7C000))
        a2_sgo_bin[0x55641:0x55641 + 35] = b"036906034CA  MARELLI 4MV       5949"
        checksums.mv4_fix(a2_sgo_bin)
        with tempfile.TemporaryDirectory() as root:
            g = werkstatt.Geraet.anlegen(root, "spender4mv", "4mv")
            (o,) = g.importieren(_bin(root, "spender.bin", bytes(spender)), "flash")
            s = g.stand_neu("a2_5949", o["id"], datei=_bin(root, "a2.bin", bytes(a2_sgo_bin)))
            self.assertTrue(s["pruefsumme"]["ok"])
            self.assertEqual(s["bootbereich_abweichend"], 0)
            self.assertTrue(s["aenderungen"][0].get("bootbereich_beibehalten"))
            # SGO ohne importierte Vorlage bauen (eingebaute 4MV-Vorlage)
            _, built = g.stand_sgo(s)
            self.assertEqual(built.name, "036906034CA_5949.sgm")
            self.assertEqual(built.version, "5949")
            self.assertEqual(len(built.blocks), 1)
            self.assertEqual((built.blocks[0].start, built.blocks[0].end), (0x004000, 0x07FFFF))
            # Trockenlauf gegen Sim4MV
            ecu = sim.Sim4MV(bytearray(spender))
            f = flash.VagFlasher(ecu, profiles.get("4mv"), status=lambda m: None)
            f.flash_sgo(built)
            self.assertEqual(bytes(ecu.mem[:0x4000]), bytes(spender[:0x4000]))
            self.assertEqual(bytes(ecu.mem[0x4000:]), bytes(a2_sgo_bin[0x4000:]))

    def test_mv4_boot4mv_direkt_handshake(self):
        from a2ecu import kline

        class FakeSer:
            def __init__(self):
                self.tx = bytearray()
                self.rx = bytearray()
                self.break_condition = False
                self._sync_sent = False

            def write(self, data):
                b = bytes(data)
                self.tx += b
                self.rx += b                         # K-Line-Echo
                if b == b"\x80" and not self._sync_sent:
                    self._sync_sent = True
                    self.rx += b"\x55"               # Boot4MV 0x3AAA Sync
                elif len(b) >= 5 and b[0] == 0x81 and b[3] == 0x81:
                    resp = bytes([0x83, 0xF1, 0x10, 0xC1, 0x6B, 0x8F])
                    self.rx += resp + bytes([sum(resp) & 0xFF])

            def flush(self):
                pass

        class FakeLink:
            baud_aktuell = 10400

            def __init__(self):
                self.ser = FakeSer()

            def set_baud(self, b):
                self.baud_aktuell = b

            def flush_input(self):
                self.ser.rx.clear()

            def write(self, data):
                self.ser.write(data)
                # med7diag.KLine.write liest das eigene Echo weg
                del self.ser.rx[:len(data)]

            def read(self, n, timeout):
                out = bytes(self.ser.rx[:n])
                del self.ser.rx[:len(out)]
                return out

            def read_byte(self, timeout):
                b = self.read(1, timeout)
                return b[0] if b else None

        link = FakeLink()
        try:
            kwp, how = kline.boot4mv_direkt(link, lambda *a: None, baud=10400, timeout=2.0, status=lambda s: None)
            self.assertIn(b"JV", bytes(link.ser.tx))
            self.assertTrue(kwp.addressed)
            self.assertEqual(kwp.target, 0x10)
            self.assertIn("6B 8F", how)
        finally:
            kline.LETZTE_KEYS.pop("kb", None)

    def test_mv4_alle_drei_pruefsummen(self):
        """4MV: App-ROM (0x7FFE8), Gesamt-ROM (0x7FFBE) und Ueberwachung (0x7FFEC) pruefen + korrigieren."""
        import struct
        rng = random.Random(77)
        img = bytearray(rng.getrandbits(8) for _ in range(0x80000))
        # Magic AA 55 CC 33 bei 0x7FFB0 -> aktiviert Gesamt-ROM-Pruefsumme 0x7FFBE/0x7FFC0
        img[0x7FFB0:0x7FFB4] = b"\xaa\x55\xcc\x33"
        # 68k-Muster der 4MV-Funktionsueberwachung (0x18584..0x1C500 -> 0x7FFEC)
        img[0x5078C:0x5078C + 26] = (
            b"\x22\x7c\x00\x01\x85\x84\x26\x3c\x00\x01\xc5\x00\x04\x83\x00\x01\x85\x84"
            b"\x42\x82\xb8\x79\x00\x07\xff\xec"
        )
        # Korrigieren muss alle 3 Summen in einem Durchlauf glattziehen
        fixed, txt = checksums.fix("4mv", bytes(img))
        self.assertIn("Gesamt", txt)
        self.assertIn("Ueberwachung", txt)
        r = checksums.check("4mv", fixed)
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(r["bloecke"]), 3)
        # Aenderung im MoF-Bereich muss alle 3 Pruefsummen als falsch erkennen
        mod = bytearray(fixed)
        mod[0x19000] ^= 0x55
        r2 = checksums.check("4mv", bytes(mod))
        self.assertFalse(r2["ok"])
        self.assertEqual(len(r2["fehler"]), 3)
        fixed2, _ = checksums.fix("4mv", bytes(mod))
        self.assertTrue(checksums.check("4mv", fixed2)["ok"])
        # Reines SGO-BIN (Bootbereich 0x0000..0x3FFF = FF): nutzt Boot4MV r06 (0xF923)
        sgo_bin = bytearray(b"\xff" * 0x4000) + bytearray(fixed2[0x4000:])
        sgo_fixed, _ = checksums.fix("4mv", bytes(sgo_bin))
        self.assertTrue(checksums.check("4mv", sgo_fixed)["ok"])
        # SGO-Bau ohne Vorlage (eingebaut) + Entpacken
        built, ist_eingebaut = sgo.build_for_profile(profiles.get("4mv"), sgo_fixed, template=None)
        self.assertTrue(ist_eingebaut)
        self.assertEqual(len(built.blocks), 1)
        self.assertEqual(bytes(built.image(0, 0x80000))[0x4000:], sgo_fixed[0x4000:])

    def test_med7511_vollstaendige_pruefsummen(self):
        """MED7.5.11: MoF (0x142A6), Main-ROM (0xFFFE0), Boot-Header (0x001E0) und 64+2 Multipoint."""
        import struct
        rng = random.Random(99)
        img = bytearray(rng.getrandbits(8) for _ in range(0x100000))
        # Boot-Header-Tabelle 0x001E0..0x001FF
        struct.pack_into("<IIII", img, 0x001E0, 0x00000000, 0x00003FFF, 0, 0)
        struct.pack_into("<IIII", img, 0x001F0, 0x00004000, 0x00007FFF, 0, 0)
        # MoF-Zusatztabelle 0x142A6..0x142C5
        struct.pack_into("<IIII", img, 0x142A6, 0x00830000, 0x00833C5F, 0, 0)
        struct.pack_into("<IIII", img, 0x142B6, 0x00814000, 0x008142C5, 0, 0)
        # Boot-Spiegel 0x1FBDE..0x1FBFD
        struct.pack_into("<IIII", img, 0x1FBDE, 0x00000000, 0x00003FFF, 0, 0)
        struct.pack_into("<IIII", img, 0x1FBEE, 0x00004000, 0x00007FFF, 0, 0)
        # 64 Multipoint-Eintraege ab 0x1FBFE
        for i in range(64):
            s = 0x800000 + i * 0x4000
            e = s + 0x3FFF
            if i == 3:
                e = 0x80FBFF
            struct.pack_into("<IIII", img, 0x1FBFE + i * 16, s, e, 0, 0)
        # Main ROM @ 0xFFFE0 nicht FF
        struct.pack_into("<II", img, 0xFFFE0, 0, 0)
        # Mit boot=True alle 71 Bloecke korrigieren
        fixed, txt = checksums.fix("med7", bytes(img), boot=True)
        self.assertIn("MED7.5.11", txt)
        r = checksums.check("med7", fixed)
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(r["bloecke"]), 71)
        # Aenderung in MoF-0-Bereich (0x31000) + MoF-1-Bereich (0x14100)
        mod = bytearray(fixed)
        mod[0x31000] ^= 0x33
        mod[0x14100] ^= 0x11
        r_bad = checksums.check("med7", bytes(mod))
        self.assertFalse(r_bad["ok"])
        self.assertGreaterEqual(len(r_bad["fehler"]), 5)     # MoF0, MoF1, MainROM, MP05, MP12
        fixed2, _ = checksums.fix("med7", bytes(mod), boot=False)
        self.assertEqual(fixed2[:0x10000], fixed[:0x10000])  # Bootbereich bleibt unberuehrt!
        self.assertTrue(checksums.check("med7", fixed2)["ok"])
