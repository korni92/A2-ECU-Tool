"""Eingebettete 3D-Tacho-Bruecke (HTTP + Server-Sent Events) fuer den Audi-A2-3D-Simulator.

Stellt die lokale Three.js-3D-Ansicht (tacho3d_web/) ohne Zusatzpakete im Browser bereit und
streamt jeden Live-65C02-Tick (Zeiger, PWM-Beleuchtung, rechtes 7-Segment-LCD $9C-$9F, FIS $0C85,
Tempomat/GRA, Kontrollleuchten) in Echtzeit in das 3D-Kombiinstrument.
"""
import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import queue
import threading
from urllib.parse import urlparse


WEB_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tacho3d_web")
_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/three.min.js": ("three.min.js", "text/javascript; charset=utf-8"),
    "/font.js": ("font.js", "text/javascript; charset=utf-8"),
    "/a2cluster.js": ("a2cluster.js", "text/javascript; charset=utf-8"),
}


def _merge(dst: dict, src: dict):
    for k, v in src.items():
        if (isinstance(v, dict) and isinstance(dst.get(k), dict)
                and not (k == "mid" and v.get("type", dst[k].get("type")) != dst[k].get("type"))):
            _merge(dst[k], v)
        else:
            dst[k] = json.loads(json.dumps(v))


class Tacho3DBridge:
    """Leichtgewichtiger lokaler HTTP/SSE-Server fuer das 3D-Audi-A2-Kombiinstrument."""

    def __init__(self, on_action=None, web_root: str = WEB_ROOT):
        self.web_root = web_root
        self.on_action = on_action
        self._lock = threading.Lock()
        self._state = {}
        self._clients = set()
        self._srv = None
        self._thread = None
        self.port = None

    @property
    def running(self) -> bool:
        return self._srv is not None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/#tacho" if self.port else ""

    @property
    def full_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/" if self.port else ""

    def start(self, host: str = "127.0.0.1", preferred_port: int = 8020) -> int:
        if self._srv is not None:
            return self.port
        bridge = self

        class _Handler(SimpleHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _reply(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = urlparse(self.path).path
                if path == "/state":
                    with bridge._lock:
                        return self._reply(200, json.dumps(bridge._state).encode("utf-8"))
                if path == "/events":
                    return self._events()
                if path in _FILES:
                    fname, ctype = _FILES[path]
                    fpath = os.path.join(bridge.web_root, fname)
                    if not os.path.isfile(fpath):
                        return self._reply(404, b'{"ok":false,"fehler":"Asset fehlt"}')
                    with open(fpath, "rb") as f:
                        return self._reply(200, f.read(), ctype)
                self._reply(404, b"{}")

            def _events(self):
                q = queue.Queue(maxsize=40)
                with bridge._lock:
                    if bridge._state:
                        q.put_nowait(json.dumps(bridge._state))
                    bridge._clients.add(q)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    self.wfile.write(b": ok\n\n")
                    self.wfile.flush()
                    while bridge.running:
                        try:
                            msg = q.get(timeout=5.0)
                            if msg is None:
                                break
                            self.wfile.write(b"data: " + msg.encode("utf-8") + b"\n\n")
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    with bridge._lock:
                        bridge._clients.discard(q)

            def do_POST(self):
                path = urlparse(self.path).path
                n = int(self.headers.get("Content-Length") or 0)
                origin = self.headers.get("Origin")
                if origin and urlparse(origin).netloc != self.headers.get("Host"):
                    return self._reply(403, b'{"ok":false}')
                if n > 65536 or path not in ("/set", "/action"):
                    self.close_connection = True
                    return self._reply(404, b'{"ok":false}')
                try:
                    payload = json.loads(self.rfile.read(n) or b"{}")
                except ValueError as e:
                    return self._reply(400, json.dumps({"ok": False, "fehler": str(e)}).encode("utf-8"))
                if path == "/set":
                    try:
                        bridge.push(payload)
                        return self._reply(200, b'{"ok":true}')
                    except ValueError as e:
                        return self._reply(400, json.dumps({"ok": False, "fehler": str(e)}).encode("utf-8"))
                # /action: Steuerbefehl aus der 3D-Ansicht an den 65C02-Emulator in a2gui
                act = str(payload.get("action") or "")
                if callable(bridge.on_action) and act:
                    try:
                        bridge.on_action(act)
                    except Exception:
                        pass
                return self._reply(200, b'{"ok":true}')

        try:
            srv = ThreadingHTTPServer((host, preferred_port), _Handler)
        except OSError:
            srv = ThreadingHTTPServer((host, 0), _Handler)
        srv.daemon_threads = True
        self._srv = srv
        self.port = srv.server_address[1]
        self._thread = threading.Thread(target=srv.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def push(self, patch: dict):
        if not isinstance(patch, dict):
            raise ValueError("JSON-Objekt erwartet")
        with self._lock:
            _merge(self._state, patch)
            if not self._clients:
                return
            raw_patch = json.dumps(patch)
            for q in list(self._clients):
                if q.full():
                    while not q.empty():
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            break
                    q.put_nowait(json.dumps(self._state))
                else:
                    q.put_nowait(raw_patch)

    def stop(self):
        srv = self._srv
        self._srv = None
        with self._lock:
            for q in list(self._clients):
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass


def eeprom_to_3d_profile(info: dict, look: str = "standard") -> dict:
    """Leitet die passende 3D-Ausfuehrung (Skala, Drehzahl, 3L-Gaenge, km-Stand) aus dem A2-EEPROM ab."""
    tp = info.get("tacho_preset", "")
    rp = info.get("drehzahl_preset", "")
    rpm_end = (info.get("drehzahl", {}).get("rpm_pts") or (0, 8000))[1]

    if tp == "tdi12_200":
        variant, dial = "tdi3l", "kmh200"
        gear = {"list": "SRNE", "active": 3, "num": "1"}
    else:
        if rp == "tdi_5000" or rpm_end < 5500:
            variant = "tdi"
        elif rp == "fsi_7000" or rpm_end < 7400:
            variant = "fsi"
        else:
            variant = "benzin"
        dial = "mph" if tp == "uk_150mph" else "kmh240"
        gear = {"list": "", "active": 0, "num": ""}

    now = datetime.datetime.now()
    return {
        "variant": variant,
        "dial": dial,
        "look": "sline" if look == "sline" else "standard",
        "odo": int(info["km_stand"]) if info.get("km_stand") is not None else 184520,
        "time": now.strftime("%H:%M"),
        "date": now.strftime("%d.%m.%Y"),
        "fis": {"gear": gear},
    }


def _parse_outside_temp(text: str):
    if not text or "---" in text:
        return None
    try:
        return float(text.split()[0])
    except Exception:
        return None


def build_live_3d_payload(info: dict, steps: list, dial_max: tuple, ptr_pwm: int, scale_pwm: int,
                          trip_lcd: str, outside_lcd: str, ignition_on: bool, headlights_on: bool,
                          gra_active: bool, gra_kmh: int, kmh: float, look: str = "standard",
                          fis_text: str = "", fis_active: bool = False, fis_zone: str = "aus",
                          fis_bc_top: str = "", fis_bc_bot: str = "", mfa_gra_kmh=None,
                          sweep_lamps_on: bool = False) -> dict:
    """Erzeugt das kompakte Live-JSON-Paket aus einem 65C02-Simulator-Tick fuer das 3D-Kombiinstrument."""
    rpm_max, tank_max, temp_max, tacho_max = dial_max
    s_rpm, s_tank, s_temp, s_tacho = steps
    t_lo = float(info["temp"]["disp_steps"][0])
    f_lo = float(info["tank"]["steps_190"][0])

    r_rpm = max(0.0, s_rpm / max(1.0, rpm_max))
    r_spd = max(0.0, s_tacho / max(1.0, tacho_max))
    r_tmp = 0.0 if s_temp <= t_lo else (s_temp - t_lo) / max(1.0, temp_max - t_lo)
    r_fue = 0.0 if s_tank <= f_lo else (s_tank - f_lo) / max(1.0, tank_max - f_lo)

    out_val = _parse_outside_temp(outside_lcd)
    top_lines = ["GRA AKTIV", f"{int(gra_kmh)} KM/H"] if gra_active else ["AUDI A2", "65C02 LIVE"]
    top_col = "gelb" if gra_active else "rot"
    gear_text = ""
    temp_text = ""
    bc_lines = None
    if fis_active:
        if fis_zone == "fis_bc" and (fis_bc_top or fis_bc_bot):
            bc_lines = [str(fis_bc_top).strip(), str(fis_bc_bot).strip()]
        elif fis_text:
            clean_fis = str(fis_text).strip()
            if fis_zone == "fis_oben":
                top_lines = [clean_fis, ""]
                top_col = "rot"
            elif fis_zone in ("fis_unten", "fis_unten_3l"):
                gear_text = clean_fis
            elif fis_zone == "fis_klein":
                temp_text = clean_fis

    bc_val = str(int(mfa_gra_kmh)) if mfa_gra_kmh is not None else str(int(round(kmh)))
    lamps = {
        "sidelight": bool(headlights_on or sweep_lamps_on),
        "abs": bool(sweep_lamps_on),
        "esp": bool(sweep_lamps_on),
        "airbag": bool(sweep_lamps_on),
        "brake": bool(sweep_lamps_on),
        "battery": bool(sweep_lamps_on),
        "immo": bool(sweep_lamps_on),
        "mil": bool(sweep_lamps_on),
        "epc": bool(sweep_lamps_on),
        "glow": bool(sweep_lamps_on),
    }

    return {
        "ignition": bool(ignition_on),
        "instant": True,
        "rawLight": True,
        "look": "sline" if look == "sline" else "standard",
        "ratios": {
            "rpm": round(r_rpm, 4),
            "speed": round(r_spd, 4),
            "coolant": round(r_tmp, 4),
            "fuel": round(r_fue, 4),
        },
        "tripText": str(trip_lcd),
        "light": {
            "master": 1.0,
            "needles": round(max(0.0, min(1.0, ptr_pwm / 254.0)), 3),
            "scale": round(max(0.0, min(1.0, scale_pwm / 254.0)), 3),
            "fis": 1.0 if ignition_on else 0.0,
            "lcd": 1.0 if ignition_on else 0.0,
        },
        "lamps": lamps,
        "fis": {
            "top": top_lines,
            "topColor": top_col,
            "midColor": "rot",
            "mid": {
                "type": "bc",
                "temp": out_val,
                "tempText": temp_text,
                "bcLines": bc_lines,
                "value": bc_val,
                "unit": "km/h",
                "avg": False,
            },
            "gear": {"text": gear_text},
        },
    }
