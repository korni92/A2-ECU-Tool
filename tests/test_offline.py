"""Offline-Tests ohne Hardware.  python3 -m unittest discover -s tests

Mit echten Dateien (optional):  A2ECU_TESTDATEN=/pfad/zu/sgos python3 -m unittest discover -s tests
"""
import os
import random
import sys
import tempfile
import unittest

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
