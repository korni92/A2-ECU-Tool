"""GUI-Test, nur mit Anzeige (z.B. xvfb-run python3 -m unittest tests/test_gui.py)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import tkinter  # noqa: F401
    HAVE_TK = bool(os.environ.get("DISPLAY"))
except ImportError:
    HAVE_TK = False


@unittest.skipUnless(HAVE_TK, "kein tkinter oder keine Anzeige")
class TestGui(unittest.TestCase):
    def test_eingabepruefung(self):
        import a2gui
        from a2ecu import profiles
        p = profiles.get("4mv")
        self.assertIsNotNone(a2gui.check_range(p, 0x100, 1)[1])          # Bootbereich
        self.assertIsNone(a2gui.check_range(p, 0x57EB5, 1)[1])
        self.assertIsNotNone(a2gui.check_range(p, 0x7FFFF, 2)[1])        # ueber das Ende
        self.assertEqual(a2gui.parse_bytes("0B, 0x0c 1f"), [0x0B, 0x0C, 0x1F])
        with self.assertRaises(ValueError):
            a2gui.parse_bytes("1FF")
        with self.assertRaises(ValueError):
            a2gui.parse_int("57EB5")                                     # ohne 0x mehrdeutig

    def test_fenster(self):
        with tempfile.TemporaryDirectory() as root:
            os.environ["A2ECU_WERKSTATT"] = root
            import importlib
            import a2gui
            importlib.reload(a2gui)
            app = a2gui.App()
            app.update()
            self.assertTrue(app.b_flash.instate(["disabled"]))
            app.destroy()


if __name__ == "__main__":
    unittest.main()
