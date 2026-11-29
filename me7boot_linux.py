#!/usr/bin/env python3
"""
me7boot_linux - startet ME7BootTool.py (C167BootTool, GPL-3.0) unter Linux.

ME7BootTool.py sucht den Adapter ueber den Windows-Geraetenamen
"USB Serial Port" und findet unter Linux deshalb nichts. Dieser Wrapper
gibt ihm den angegebenen Port vor und laesst das Originalskript sonst
unveraendert laufen.

Vorbereitung:
  git clone https://github.com/EcuProg7/C167BootTool.git
  pip install pyserial

Aufruf (alle Argumente nach --port gehen unveraendert an ME7BootTool.py):
  python3 me7boot_linux.py --port /dev/ttyUSB0 [--tool PFAD/ME7BootTool.py] <Argumente>

Beispiele (Steuergeraet im Bootmode):
  # externen Flash lesen, 29F800 = 1 MB
  python3 me7boot_linux.py --port /dev/ttyUSB0 57600 -readextflash 0x100000 teststg_flash_boot1.bin

  # 95040 lesen, SSC, Chip-Select P4.7, 512 Byte
  python3 me7boot_linux.py --port /dev/ttyUSB0 57600 -readeeprom -SSC 1 Port4 Pin7 0x200 teststg_eeprom_boot1.bin
"""

import argparse
import os
import runpy
import sys

try:
    import serial.tools.list_ports as list_ports
except ImportError:
    sys.exit("pyserial fehlt: pip install pyserial")


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--port", required=True)
    ap.add_argument("--tool", default=None,
                    help="Pfad zu ME7BootTool.py (Standard: ./C167BootTool/ME7BootTool.py)")
    args, rest = ap.parse_known_args()

    tool = args.tool
    if tool is None:
        for cand in ("C167BootTool/ME7BootTool.py", "ME7BootTool.py",
                     os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "C167BootTool", "ME7BootTool.py")):
            if os.path.exists(cand):
                tool = cand
                break
    if tool is None or not os.path.exists(tool):
        sys.exit("ME7BootTool.py nicht gefunden. Repo klonen oder --tool angeben:\n"
                 "  git clone https://github.com/EcuProg7/C167BootTool.git")
    if not os.path.exists(args.port):
        sys.exit(f"Port {args.port} existiert nicht.")

    class Port:
        device = args.port

        def __str__(self):
            return f"{self.device} (vorgegeben von me7boot_linux)"

    # Die Adaptersuche des Originals liefert jetzt genau diesen Port.
    list_ports.grep = lambda pattern: iter([Port()])

    tool = os.path.abspath(tool)
    sys.argv = [tool] + rest
    runpy.run_path(tool, run_name="__main__")


if __name__ == "__main__":
    main()
