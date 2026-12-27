#!/usr/bin/env python3
"""
Audi A2 (8Z0920931B / VDO D04) K-Line EEPROM Tool
Protokoll: KW1281 (5-Baud Wakeup @ 0x17) -> VDO Binary Mode (0xD1 Frames)
"""

import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import serial
import serial.tools.list_ports
import struct
import datetime
import re

# =============================================================================
# 1. VDO Seed/Key Algorithmus (isoliert + Offline-Testvektoren aus Trace)
# =============================================================================

TEST_VECTORS = [
    # (10-Byte Seed aus RX 53 96 01, erwarteter 7-Byte Key für TX 53 96 02)
    (
        bytes.fromhex("5c4187839b3c6ae30600"),
        bytes.fromhex("07ef7acb640674"),
    ),
    (
        bytes.fromhex("8a689ed4dbb9c5df0600"),
        bytes.fromhex("0774a9fe2419f5"),
    ),
]

_VDO_KEY_TABLE = struct.unpack(
    "<24H",
    bytes.fromhex(
        "ebe276f1bbf85e7c2f3e189f8c4fc6a7"
        "d447aa23d593eb4ff6afbb4f9e8f8f9d"
        "32d5fa911a7e1b5e019e973107170330"
    ),
)
_VDO_T1 = _VDO_KEY_TABLE[0:8]
_VDO_T2 = _VDO_KEY_TABLE[8:16]
_VDO_T3 = _VDO_KEY_TABLE[16:24]


def _vdo_rot16(val: int, count: int) -> int:
    shift_r = (8 - count) & 0x1F
    shift_l = (16 - shift_r) & 0x1F
    return ((val << shift_l) | (val >> shift_r)) & 0xFFFF


def compute_vdo_key(seed: bytes) -> bytes:
    """Berechnet den 7-Byte VDO-Key (0x07 + 6 Bytes) aus dem 10-Byte Seed."""
    if len(seed) < 8:
        raise ValueError(f"Seed zu kurz ({len(seed)} Bytes, erwartet >= 8)")

    d7, d8, d9, da, db, dc, dd, de = seed[:8]

    # Runde 1
    w = ((d8 ^ da) << 8) | (dc ^ de)
    s1 = (_vdo_rot16(w, da & 7) + _VDO_T1[da & 7]) & 0xFFFF
    hi1, lo1 = (s1 >> 8) & 0xFF, s1 & 0xFF

    # Runde 2
    w = ((lo1 ^ da) << 8) | (hi1 ^ de)
    s2 = (_vdo_rot16(w, lo1 & 7) + _VDO_T2[da & 7]) & 0xFFFF
    hi2, lo2 = (s2 >> 8) & 0xFF, s2 & 0xFF

    # Runde 3
    w = ((lo2 ^ db) << 8) | (hi2 ^ d7)
    idx3 = ((d9 ^ db) + dd) & 7
    s3 = (_vdo_rot16(w, (lo1 ^ d7) & 7) + _VDO_T3[idx3]) & 0xFFFF
    hi3, lo3 = (s3 >> 8) & 0xFF, s3 & 0xFF

    return bytes([0x07, hi2, hi1, hi3, lo2, lo3, lo1])

def parse_vdo_eeprom(data: bytes) -> list[str]:
    """Liest FIN, Immo-ID, SKC (Login-PIN), Immo-Mode und KM-Stand aus einem Audi-A2-VDO-Dump."""
    lines = ["--- EEPROM Analyse ---"]

    # 1. FIN (17-stellig, z. B. WAUZZZ8Z...)
    vin_m = re.search(rb"WAU[A-Z0-9]{14}", data)
    lines.append(f"FIN (VIN):   {vin_m.group(0).decode('ascii') if vin_m else 'nicht gefunden'}")

    # 2. Immo-ID (14-stellig, z. B. AUZ7Z0...)
    immo_m = re.search(rb"AUZ[A-Z0-9]{11}", data)
    lines.append(f"Immo-ID:     {immo_m.group(0).decode('ascii') if immo_m else 'nicht gefunden'}")

    # 3. SKC / Login-PIN (Audi A2 VDO: 3x wiederholter 16-Bit LE-Wert, 27 Bytes hinter der FIN)
    skc_found = None
    if vin_m and vin_m.end() + 33 <= len(data):
        base = vin_m.end() + 27
        w1, w2, w3 = struct.unpack_from("<HHH", data, base)
        if w1 == w2 == w3 and 0 < w1 <= 9999:
            skc_found = f"0{w1:04d} (Offset 0x{base:04X})"
    lines.append(f"Login (SKC): {skc_found or 'nicht eindeutig erkannt'}")

    # 4. Immo-Modus (3x wiederholtes Status-Byte, 11 Bytes vor der FIN: 0x04=Neu, 0x06=Angelernt)
    if vin_m and vin_m.start() >= 11:
        m_off = vin_m.start() - 11
        m1, m2, m3 = data[m_off:m_off + 3]
        if m1 == m2 == m3:
            mode_txt = {4: "Mode 4 (Neuzustand)", 6: "Mode 6 (Angelernt)"}.get(m1, f"Mode {m1}")
            lines.append(f"Immo-Status: {mode_txt} (Offset 0x{m_off:04X})")

    # 5. Kilometerstand (Audi A2 VDO: 8x 16-Bit LE @ 0x0042..0x0051, invertiert * 16 km)
    odo_words = struct.unpack_from("<8H", data, 0x0042)
    vals = [(~w) & 0xFFFF for w in odo_words]
    if max(vals) - min(vals) <= 1 and max(vals) * 16 < 999999:
        km = min(vals) * 16 + vals.count(max(vals)) * 2
        lines.append(f"KM-Stand:    ~{km:,} km (Rohwert @ 0x0042)".replace(",", "."))

    return lines

# =============================================================================
# 2. Low-Level K-Line / KW1281 / VDO 0xD1 Protokoll
# =============================================================================

class VdoD04Client:
    def __init__(self, port: str, baud: int = 10400, log_cb=None):
        self.port_name = port
        self.baud = baud
        self.log_cb = log_cb or (lambda msg: None)
        self.ser = None
        self.block_counter = 0

    def log(self, msg: str):
        self.log_cb(msg)

    def open(self):
        self.ser = serial.Serial(
            port=self.port_name,
            baudrate=self.baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=1.5,
        )
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()

    def close(self):
        if self.ser and self.ser.is_open:
            self.ser.close()

    def _read_exact(self, n: int, timeout: float = 1.5) -> bytes:
        deadline = time.monotonic() + timeout
        buf = bytearray()
        while len(buf) < n:
            if time.monotonic() > deadline:
                raise TimeoutError(f"Timeout beim Lesen ({len(buf)}/{n} Bytes)")
            chunk = self.ser.read(n - len(buf))
            if chunk:
                buf.extend(chunk)
        return bytes(buf)

    def _write_kline_byte(self, b: int):
        """Sendet 1 Byte auf der K-Line und konsumiert das Hardware-Echo."""
        self.ser.write(bytes([b]))
        self.ser.flush()
        echo = self._read_exact(1, timeout=0.5)
        if echo[0] != b:
            raise IOError(f"K-Line Echo-Fehler: gesendet 0x{b:02X}, empfangen 0x{echo[0]:02X}")

    # --- 5-Baud Wakeup & KW1281 ---

    def wakeup_5baud(self, ecu_addr: int = 0x17):
        """5-Baud-Init (7O1 / 8-Bit Odd Parity Bit-Banging via TX Break)."""
        self.log(f"5-Baud Wakeup an Adresse 0x{ecu_addr:02X}...")
        # Odd Parity berechnen (Bit 7)
        ones = bin(ecu_addr & 0x7F).count("1")
        byte_val = (ecu_addr & 0x7F) | (0x80 if ones % 2 == 0 else 0x00)

        # Startbit (0 = Break/Low), 8 Datenbits LSB first, Stopbit (1 = Idle/High)
        bits = [0] + [(byte_val >> i) & 1 for i in range(8)] + [1]
        for bit in bits:
            self.ser.break_condition = (bit == 0)
            time.sleep(0.2)
        self.ser.break_condition = False
        self.ser.reset_input_buffer()

        sync = self._read_exact(1, timeout=2.0)[0]
        if sync != 0x55:
            raise IOError(f"Ungültiges Sync-Byte: 0x{sync:02X} (erwartet 0x55)")
        kw1 = self._read_exact(1)[0]
        kw2 = self._read_exact(1)[0]
        self.log(f"KW1281 Sync OK (Keywords: 0x{kw1:02X} 0x{kw2:02X})")

        time.sleep(0.025)
        self._write_kline_byte((~kw2) & 0xFF)

    def kw1281_recv_block(self):
        length = self._read_exact(1)[0]
        self._write_kline_byte((~length) & 0xFF)

        counter = self._read_exact(1)[0]
        self._write_kline_byte((~counter) & 0xFF)
        self.block_counter = counter

        title = self._read_exact(1)[0]
        self._write_kline_byte((~title) & 0xFF)

        data = bytearray()
        for _ in range(length - 3):
            b = self._read_exact(1)[0]
            self._write_kline_byte((~b) & 0xFF)
            data.append(b)

        end = self._read_exact(1)[0]
        self.log(f"[KW RX] len={length:02X} cnt={counter:02X} title={title:02X} data={data.hex(' ')} end={end:02X}")
        if end != 0x03:
            raise IOError(f"KW1281 Block-Ende ungültig: 0x{end:02X}")
        return title, bytes(data)

    def kw1281_send_block(self, title: int, payload: bytes = b""):
        self.block_counter = (self.block_counter + 1) & 0xFF
        length = len(payload) + 3
        frame = bytes([length, self.block_counter, title]) + payload
        self.log(f"[KW TX] len={length:02X} cnt={self.block_counter:02X} title={title:02X} data={payload.hex(' ')}")

        for b in frame:
            self._write_kline_byte(b)
            comp = self._read_exact(1)[0]
            if comp != ((~b) & 0xFF):
                raise IOError(
                    f"KW1281 Komplement-Fehler: gesendet 0x{b:02X}, Antwort 0x{comp:02X}"
                )
        self._write_kline_byte(0x03)

    def enter_vdo_binary_mode(self):
        """Liest KW1281-Ident und wechselt in den VDO-0xD1-Modus."""
        ident_parts = []
        for _ in range(20):  # Schutz vor Endlosschleife
            title, data = self.kw1281_recv_block()
            if title == 0xF6:  # ASCII Ident
                clean = bytes(b & 0x7F for b in data if 0x20 <= (b & 0x7F) <= 0x7E)
                ident_parts.append(clean.decode("ascii", errors="replace").strip())
                self.kw1281_send_block(0x09)  # ACK
            elif title == 0x09:
                break
            else:
                self.kw1281_send_block(0x09)

        self.log("ECU Ident: " + " | ".join(ident_parts))

        # Direkt in VDO-Modus wechseln: 0x1B 0x80 + "loginas9" -> "n7KB2Qat"
        self.log("Wechsle in VDO-Binärmodus...")
        self.kw1281_send_block(0x1B, b"\x80loginas9")
        title, data = self.kw1281_recv_block()

        self.kw1281_send_block(0x1B, b"\x80n7KB2Qat")
        title, data = self.kw1281_recv_block()

        if title != 0x09:
            raise RuntimeError(f"VDO-Modus-Umschaltung fehlgeschlagen (Title 0x{title:02X})")

        self.log("Warte 1.6s und wechsle auf 19200 Baud (8E1)...")
        time.sleep(1.6)
        self.ser.baudrate = 19200
        self.ser.parity = serial.PARITY_EVEN
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()

    # --- VDO 0xD1 Binary Framing ---

    @staticmethod
    def _vdo_xor(data: bytes) -> int:
        x = 0
        for b in data:
            x ^= b
        return x

    def vdo_tx_rx(self, payload: bytes) -> bytes:
        """Sendet 0xD1 <len> <payload> <xor> am Stück und liest die Antwort-Payload."""
        total_len = len(payload) + 3
        frame_no_cs = bytes([0xD1, total_len]) + payload
        cs = self._vdo_xor(frame_no_cs)
        frame = frame_no_cs + bytes([cs])
        self.log(f"[VDO TX] {frame.hex(' ')}")

        self.ser.write(frame)
        self.ser.flush()
        echo = self._read_exact(len(frame), timeout=0.5)
        if echo != frame:
            raise IOError(f"VDO Echo-Fehler: TX={frame.hex(' ')} ECHO={echo.hex(' ')}")

        hdr = self._read_exact(2, timeout=2.0)
        if hdr[0] != 0xD1:
            raise IOError(f"Ungültiger VDO-Header: 0x{hdr[0]:02X} (zweites Byte: 0x{hdr[1]:02X})")
        rx_len = hdr[1]
        rest = self._read_exact(rx_len - 2, timeout=2.0)
        full = hdr + rest
        self.log(f"[VDO RX] {full.hex(' ')}")
        if self._vdo_xor(full[:-1]) != full[-1]:
            raise IOError(f"VDO Checksummen-Fehler: {full.hex(' ')}")
        return rest[:-1]

    def vdo_unlock(self):
        """Führt VDO Info, Passwort ('19xDR8xS') und Seed/Key aus."""
        info = self.vdo_tx_rx(b"\x49")
        self.log(f"VDO Info: {info.hex(' ')}")

        ack = self.vdo_tx_rx(b"\x53\x9d19xDR8xS")
        if ack != b"\x06":
            raise RuntimeError(f"VDO Passwort abgelehnt: {ack.hex(' ')}")

        status = self.vdo_tx_rx(b"\x53\x96\x04")
        self.log(f"VDO Access-Status: {status.hex(' ')}")

        seed_resp = self.vdo_tx_rx(b"\x53\x96\x01")
        if not seed_resp or seed_resp[0] != 0x53:
            raise RuntimeError(f"Unerwartete Seed-Antwort: {seed_resp.hex(' ')}")
        seed = seed_resp[1:]
        self.log(f"Seed empfangen: {seed.hex(' ')}")

        key = compute_vdo_key(seed)
        self.log(f"Sende Key:      {key.hex(' ')}")
        ack = self.vdo_tx_rx(b"\x53\x96\x02" + key)
        if ack != b"\x06":
            raise RuntimeError(f"Seed/Key abgelehnt: {ack.hex(' ')}")
        self.log("VDO Seed/Key akzeptiert – EEPROM entsperrt!")

    def read_block(self, addr: int, size: int = 16) -> bytes:
        resp = self.vdo_tx_rx(bytes([0x72, size, (addr >> 8) & 0xFF, addr & 0xFF]))
        if not resp or resp[0] != 0x72 or len(resp) != size + 1:
            raise IOError(f"Read-Fehler @ 0x{addr:04X}: {resp.hex(' ')}")
        return resp[1:]

    def write_block(self, addr: int, data: bytes):
        payload = bytes([0x77, len(data), (addr >> 8) & 0xFF, addr & 0xFF]) + data
        ack = self.vdo_tx_rx(payload)
        if ack != b"\x06":
            raise IOError(f"Write-Fehler @ 0x{addr:04X}: {ack.hex(' ')}")

    def cluster_reset(self):
        ack = self.vdo_tx_rx(b"\x53\x82")
        if ack != b"\x06":
            raise IOError(f"Reset abgelehnt: {ack.hex(' ')}")
        self._write_kline_byte(0x03)
        self.log("Cluster-Reset gesendet.")


# =============================================================================
# 3. Kompakte Tkinter-UI
# =============================================================================

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Audi A2 VDO D04 EEPROM Tool (0xD1)")
        self.geometry("680x480")
        self.resizable(True, True)
        self._build_ui()
        self.refresh_ports()

    def _build_ui(self):
        top = ttk.Frame(self, padding=10)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Port:").pack(side=tk.LEFT)
        self.port_var = tk.StringVar(value="/dev/ttyUSB0")
        self.port_cb = ttk.Combobox(top, textvariable=self.port_var, width=20)
        self.port_cb.pack(side=tk.LEFT, padx=6)
        ttk.Button(top, text="Aktualisieren", command=self.refresh_ports).pack(side=tk.LEFT)
        ttk.Button(top, text="Seed/Key Selbsttest", command=self.run_selftest).pack(side=tk.RIGHT)
        ttk.Button(top, text="Dump analysieren", command=self.on_analyze_file).pack(side=tk.RIGHT, padx=6)

        btns = ttk.Frame(self, padding=(10, 4))
        btns.pack(fill=tk.X)

        self.btn_read = ttk.Button(btns, text="EEPROM Lesen (2 KB)", command=self.on_read)
        self.btn_read.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)

        self.btn_patch = ttk.Button(btns, text="Smart Diff-Patch", command=self.on_diff_patch)
        self.btn_patch.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)

        self.btn_write = ttk.Button(btns, text="Vollständig Schreiben", command=self.on_write_full)
        self.btn_write.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)

        self.progress = ttk.Progressbar(self, mode="determinate", maximum=2048)
        self.progress.pack(fill=tk.X, padx=10, pady=6)

        self.log_box = scrolledtext.ScrolledText(self, height=18, font=("Monospace", 9))
        self.log_box.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

    def log(self, msg: str):
        self.after(0, self._append_log, msg)

    def _append_log(self, msg: str):
        self.log_box.insert(tk.END, msg.replace("\x00", "") + "\n")
        self.log_box.see(tk.END)

    def set_progress(self, val: int, maximum: int = 2048):
        self.after(0, lambda: (self.progress.config(maximum=maximum), self.progress.config(value=val)))

    def set_busy(self, busy: bool):
        state = tk.DISABLED if busy else tk.NORMAL
        self.after(0, lambda: [b.config(state=state) for b in (self.btn_read, self.btn_patch, self.btn_write)])

    def refresh_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        if "/dev/ttyUSB0" not in ports and os.path.exists("/dev/ttyUSB0"):
            ports.insert(0, "/dev/ttyUSB0")
        self.port_cb["values"] = ports
        if ports:
            self.port_var.set(ports[0])

    def run_selftest(self):
        self.log("--- Seed/Key Selbsttest ---")
        ok = True
        for idx, (seed, expected) in enumerate(TEST_VECTORS, 1):
            try:
                got = compute_vdo_key(seed)
                match = got == expected
                self.log(f"Vektor {idx}: {'OK' if match else 'FEHLER'} | erwartet={expected.hex()} erhalten={got.hex()}")
                ok = ok and match
            except Exception as e:
                self.log(f"Vektor {idx}: FEHLER ({e})")
                ok = False
        if ok:
            messagebox.showinfo("Selbsttest", "Alle Seed/Key-Testvektoren bestanden!")

    def _run_worker(self, fn):
        self.set_busy(True)
        def wrapper():
            try:
                fn()
            except Exception as e:
                self.log(f"FEHLER: {e}")
                self.after(0, lambda: messagebox.showerror("Fehler", str(e)))
            finally:
                self.set_busy(False)
        threading.Thread(target=wrapper, daemon=True).start()

    def on_read(self):
        out_path = filedialog.asksaveasfilename(
            title="EEPROM Dump speichern", defaultextension=".bin", filetypes=[("Binary", "*.bin")]
        )
        if not out_path:
            return

        def task():
            client = VdoD04Client(self.port_var.get(), log_cb=self.log)
            try:
                client.open()
                client.wakeup_5baud(0x17)
                client.enter_vdo_binary_mode()
                client.vdo_unlock()

                dump = bytearray()
                self.set_progress(0, 2048)
                for addr in range(0, 2048, 16):
                    dump.extend(client.read_block(addr, 16))
                    self.set_progress(addr + 16, 2048)
                client._write_kline_byte(0x03)

                with open(out_path, "wb") as f:
                    f.write(dump)
                for line in parse_vdo_eeprom(bytes(dump)):
                    self.log(line)
                self.log(f"Fertig! 2048 Bytes gespeichert in {out_path}")
            finally:
                client.close()

        self._run_worker(task)

    def on_diff_patch(self):
        orig_path = filedialog.askopenfilename(title="Original-Dump wählen", filetypes=[("Binary", "*.bin")])
        if not orig_path:
            return
        new_path = filedialog.askopenfilename(title="Gepatchten Dump wählen", filetypes=[("Binary", "*.bin")])
        if not new_path:
            return

        orig = open(orig_path, "rb").read()
        new = open(new_path, "rb").read()
        if len(orig) != 2048 or len(new) != 2048:
            messagebox.showerror("Fehler", "Beide Dateien müssen exakt 2048 Bytes groß sein.")
            return

        changed_blocks = [a for a in range(0, 2048, 16) if orig[a:a+16] != new[a:a+16]]
        if not changed_blocks:
            messagebox.showinfo("Info", "Keine Unterschiede gefunden.")
            return

        if not messagebox.askyesno(
            "Smart Diff-Patch",
            f"Es werden nur {len(changed_blocks)} geänderte 16-Byte-Blöcke geschrieben "
            f"(0x{changed_blocks[0]:04X}–0x{changed_blocks[-1]+15:04X}) + Verify + Reset.\nFortfahren?"
        ):
            return

        def task():
            client = VdoD04Client(self.port_var.get(), log_cb=self.log)
            try:
                client.open()
                client.wakeup_5baud(0x17)
                client.enter_vdo_binary_mode()
                client.vdo_unlock()
                self._auto_backup(client)

                self.set_progress(0, len(changed_blocks))
                for i, addr in enumerate(changed_blocks, 1):
                    block = new[addr:addr+16]
                    client.write_block(addr, block)
                    verify = client.read_block(addr, 16)
                    if verify != block:
                        raise IOError(f"Verify-Fehler @ 0x{addr:04X}!")
                    self.log(f"Block 0x{addr:04X} geschrieben & verifiziert.")
                    self.set_progress(i, len(changed_blocks))

                client.cluster_reset()
                self.log("Smart Diff-Patch erfolgreich abgeschlossen!")
            finally:
                client.close()

        self._run_worker(task)

    def on_write_full(self):
        new_path = filedialog.askopenfilename(title="2-KB-EEPROM zum Schreiben wählen", filetypes=[("Binary", "*.bin")])
        if not new_path:
            return
        data = open(new_path, "rb").read()
        if len(data) != 2048:
            messagebox.showerror("Fehler", "Datei muss exakt 2048 Bytes groß sein.")
            return
        if not messagebox.askyesno("Warnung", "Komplette 2048 Bytes ins Kombiinstrument schreiben?"):
            return

        def task():
            client = VdoD04Client(self.port_var.get(), log_cb=self.log)
            try:
                client.open()
                client.wakeup_5baud(0x17)
                client.enter_vdo_binary_mode()
                client.vdo_unlock()
                self._auto_backup(client)

                self.set_progress(0, 2048)
                for addr in range(0, 2048, 16):
                    block = data[addr:addr+16]
                    client.write_block(addr, block)
                    verify = client.read_block(addr, 16)
                    if verify != block:
                        raise IOError(f"Verify-Fehler @ 0x{addr:04X}!")
                    self.set_progress(addr + 16, 2048)

                client.cluster_reset()
                self.log("Vollständiges Schreiben + Reset abgeschlossen!")
            finally:
                client.close()

        self._run_worker(task)

    def _auto_backup(self, client: VdoD04Client) -> str:
        """Liest vor dem Schreiben den aktuellen Stand und sichert ihn mit Zeitstempel."""
        os.makedirs("backups", exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = os.path.join("backups", f"a2_vdo_backup_{ts}.bin")
        self.log(f"Erstelle Sicherheits-Backup -> {path} ...")
        dump = bytearray()
        for addr in range(0, 2048, 16):
            dump.extend(client.read_block(addr, 16))
        with open(path, "wb") as f:
            f.write(dump)
        self.log("Sicherheits-Backup OK.")
        return path

    def on_analyze_file(self):
        path = filedialog.askopenfilename(title="2-KB-EEPROM Dump wählen", filetypes=[("Binary", "*.bin")])
        if not path:
            return
        data = open(path, "rb").read()
        if len(data) != 2048:
            messagebox.showerror("Fehler", "Datei muss exakt 2048 Bytes groß sein.")
            return
        for line in parse_vdo_eeprom(data):
            self.log(line)

if __name__ == "__main__":
    App().mainloop()
