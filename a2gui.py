#!/usr/bin/env python3
"""a2gui - schlanker Einstiegspunkt fuer die modulare GUI unter a2ecu/gui/."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from a2ecu.gui import App, check_range, main, parse_bytes, parse_int  # noqa: E402,F401
from a2ecu.gui.common import zeilen_zerlegen  # noqa: E402,F401

if __name__ == "__main__":
    main()
