"""Single-screen radio console drawn with Halfpane, with SSE push, RX-only actions, and PWA support."""

import argparse
import json
import math
import queue
import shlex
import subprocess
import threading
import time
from collections import deque
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

from . import airsea, lte, motion, nr, probe, session

ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" fill="#000000"/>'
    '<rect x="4" y="4" width="56" height="56" fill="none" stroke="#2f3a35" stroke-width="2"/>'
    '<rect x="10" y="10" width="6" height="6" fill="#3dff8b"/>'
    '<polyline points="10,44 18,44 22,22 28,48 34,18 40,42 46,34 54,34" fill="none" stroke="#ffffff" stroke-width="3" stroke-linecap="square" stroke-linejoin="miter"/>'
    '<rect x="32" y="16" width="5" height="5" fill="#ff7a00"/>'
    '</svg>'
)

MANIFEST_JSON = json.dumps(
    {
        "name": "ESP-Sideband",
        "short_name": "Sideband",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#000000",
        "theme_color": "#000000",
        "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    }
)


def cadence_spectrum(scores, sample_hz):
    """Compute 0.1..4.0 Hz cadence magnitude spectrum from recent CSI motion scores."""
    arr = np.asarray(scores, dtype=np.float64)
    if len(arr) < 16 or sample_hz <= 0:
        return {"bins_hz": [], "mags": [], "peak_hz": 0.0, "band": "idle"}
    arr = arr - np.mean(arr)
    win = np.hanning(len(arr))
    spec = np.abs(np.fft.rfft(arr * win)) / max(np.sum(win) / 2.0, 1e-9)
    freqs = np.fft.rfftfreq(len(arr), d=1.0 / sample_hz)
    mask = (freqs >= 0.1) & (freqs <= 4.0)
    f_sel = freqs[mask]
    m_sel = spec[mask]
    if len(f_sel) == 0:
        return {"bins_hz": [], "mags": [], "peak_hz": 0.0, "band": "idle"}
    peak_i = int(np.argmax(m_sel))
    peak_hz = float(f_sel[peak_i])
    peak_mag = float(m_sel[peak_i])
    if peak_mag < 0.004:
        band = "quiet"
    elif 0.15 <= peak_hz <= 0.45:
        band = "slow"
    elif 0.8 <= peak_hz <= 2.5:
        band = "walk"
    else:
        band = "motion"
    return {
        "bins_hz": [round(float(x), 2) for x in f_sel[:32]],
        "mags": [round(float(x), 5) for x in m_sel[:32]],
        "peak_hz": round(peak_hz, 2),
        "peak_mag": round(peak_mag, 5),
        "band": band,
    }


class ConsoleState:
    """Thread-safe radio state with SSE push and one unified event feed (no MACs or raw payloads)."""

    def __init__(
        self,
        energy_base=None,
        energy_active=None,
        subg_scan=None,
        airsea=None,
        lora=None,
        source_label="rx",
        actions=None,
        marks=None,
        nr_summary=None,
        lte_summary=None,
    ):
        session.build_bundle(energy_base, energy_active, subg_scan, airsea, marks)
        self.lock = threading.Lock()
        self.serial_lock = threading.Lock()
        self.action_lock = threading.Lock()
        self.source_label = source_label
        self.energy_base = energy_base
        self.energy_active = energy_active
        self.subg_scan = subg_scan
        self.subg_history = deque(maxlen=64)
        self.subg_live = False
        self.airsea = airsea or {"aircraft": 0, "vessels": 0, "frames": 0, "targets": []}
        self.lora = lora or {
            "freq_mhz": 915.0,
            "sf": 7,
            "bw_khz": 125,
            "cr": "4/5",
            "sync_word": "0x1424",
            "marker": "SIDEBAND",
            "state": "IDLE",
            "matches": 0,
            "misses": 0,
            "timeouts": 0,
        }
        self.csi_channel = None
        self.actions = dict(actions or {})
        self.probed_devices = []
        self.busy_action = None
        self.marks = list(marks or [])
        self.feed = deque(maxlen=40)
        self.t0 = time.monotonic()
        self._last_push = 0.0
        self.subscribers = set()
        self._reset_csi()
        self._seed_feed()
        if nr_summary is not None:
            for event in reversed(nr.feed_events(nr_summary)):
                self._log(*event)
        if lte_summary is not None:
            for event in reversed(lte.feed_events(lte_summary)):
                self._log(*event)

    def _reset_csi(self):
        # The link key includes the channel. A retune invalidates both the lock and its baseline.
        self.detector = motion.Detector()
        self.link_filter = motion.LinkFilter(lock_packets=25)
        self.heatmap = deque(maxlen=96)
        self.baseline_vec = None
        self.scores = deque(maxlen=160)
        self.raw_score_ring = deque(maxlen=64)
        self.total_packets = 0
        self.rate_hz = 0.0
        self.csi_start = time.monotonic()
        self._last_motion = False
        self._moved_ms = None

    def _log(self, band, freq, metric, tag):
        self.feed.appendleft(
            {
                "t": time.strftime("%H:%M:%S"),
                "band": band,
                "freq": freq,
                "metric": metric,
                "tag": tag,
            }
        )

    def _seed_feed(self):
        if self.subg_scan and self.subg_scan.get("channels"):
            self.subg_history.append([r["max"] for r in self.subg_scan["channels"]])
        if self.subg_scan and self.subg_scan.get("top_peaks"):
            pk = self.subg_scan["top_peaks"][0]
            self._log("SUB-G", f"{pk['mhz']:.3f} MHz", f"{pk['max']:.1f} dBm", "PEAK")
        if self.energy_base and self.energy_base.get("channels"):
            top = max(self.energy_base["channels"], key=lambda r: r["elevated_pct"])
            self._log(
                "2.4G",
                f"{top['mhz']}.000 MHz",
                f"CH{top['channel']} {top['elevated_pct']:.1f}%",
                top.get("wifi", "BUSY").upper(),
            )
        if self.energy_active and self.energy_active.get("channels"):
            top_a = max(self.energy_active["channels"], key=lambda r: r["elevated_pct"])
            self._log(
                "2.4G",
                f"{top_a['mhz']}.000 MHz",
                f"CH{top_a['channel']} {top_a['elevated_pct']:.1f}%",
                "ACTIVE",
            )
        if self.airsea and self.airsea.get("frames", 0) > 0:
            self._log(
                "AIR",
                "1090.000 MHz",
                f"{self.airsea['aircraft']} AC / {self.airsea['vessels']} VES",
                "DF17/AIS",
            )

    def subscribe(self):
        q = queue.Queue(maxsize=8)
        with self.lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.subscribers.discard(q)

    def _notify_locked(self, force=False):
        now = time.monotonic()
        if not force and (now - self._last_push) < 0.08:
            return
        if not self.subscribers:
            return
        self._last_push = now
        payload = json.dumps(self._snapshot_locked(), allow_nan=False)
        for q in list(self.subscribers):
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except queue.Empty:
                    pass

    def update_subg(self, scan):
        session.validate_scan(scan, subg=True)
        with self.lock:
            self.subg_scan = scan
            if scan and scan.get("channels"):
                self.subg_history.append([r["max"] for r in scan["channels"]])
            if scan and scan.get("top_peaks"):
                pk = scan["top_peaks"][0]
                self._log("SUB-G", f"{pk['mhz']:.3f} MHz", f"{pk['max']:.1f} dBm", "SCAN")
            self._notify_locked(force=True)

    def update_energy(self, report, active=False):
        session.validate_scan(report)
        with self.lock:
            if active:
                self.energy_active = report
            else:
                self.energy_base = report
            if report and report.get("channels"):
                top = max(report["channels"], key=lambda r: r["elevated_pct"])
                self._log(
                    "2.4G", f"{top['mhz']}.000 MHz", f"CH{top['channel']} {top['elevated_pct']:.1f}%", "SWEEP"
                )
            self._notify_locked(force=True)

    def set_csi_channel(self, channel):
        if not (type(channel) is int and 1 <= channel <= 13):
            raise ValueError("channel must be 1..13")
        with self.serial_lock:
            fn = self.actions.get("channel")
            if fn is None:
                raise RuntimeError("tuning requires a connected --csi-port")
            try:
                fn(channel)
            except OSError as exc:
                raise RuntimeError("C6 serial command failed") from exc
            with self.lock:
                if self.csi_channel != channel:
                    self._reset_csi()
                self.csi_channel = channel
                freq = 2407 + channel * 5
                self._log("CSI", f"{freq}.000 MHz", f"CH {channel:02d}", "TUNE")
                self._notify_locked(force=True)
        return {"channel": channel, "freq_mhz": 2407 + channel * 5}

    def trigger_action(self, name, params=None):
        params = params or {}
        if name == "mark":
            return self.add_mark(params.get("label", "mark"))
        if name == "clear-marks":
            return self.clear_marks()
        if name == "probe":
            return self.refresh_probe()
        if name == "channel":
            return self.set_csi_channel(params.get("channel"))
        if name not in ("scan-subg", "sweep-24g"):
            raise ValueError(f"unknown action: {name}")
        fn = self.actions.get(name)
        if fn is None:
            raise RuntimeError(f"{name} probe not configured")
        if not self.action_lock.acquire(blocking=False):
            raise BlockingIOError(f"busy running {self.busy_action}")
        with self.lock:
            self.busy_action = name
            self._notify_locked(force=True)

        def worker():
            try:
                res = fn()
                if name == "scan-subg":
                    self.update_subg(res)
                else:
                    self.update_energy(res, active=bool(params.get("active")))
            except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError) as exc:
                with self.lock:
                    self._log("ERR", name.upper(), type(exc).__name__, "FAIL")
                    self._notify_locked(force=True)
            finally:
                with self.lock:
                    self.busy_action = None
                    self._notify_locked(force=True)
                self.action_lock.release()

        threading.Thread(target=worker, daemon=True).start()
        return {"started": name}

    def push_csi_line(self, line):
        pkt = motion.parse(line)
        if pkt is None:
            return None
        with self.lock:
            if "channel" in self.actions and self.csi_channel is not None and pkt[0][1] != self.csi_channel:
                return None
            self.total_packets += 1
            elapsed = max(0.1, time.monotonic() - self.csi_start)
            self.rate_hz = round(self.total_packets / elapsed, 1)
            items = self.link_filter.feed(*pkt)
            latest = None
            for link, ts, vec in items:
                self.csi_channel = link[1]
                if self.baseline_vec is None:
                    self.baseline_vec = np.array(vec, dtype=np.float64)
                else:
                    v = np.array(vec, dtype=np.float64)
                    if len(v) == len(self.baseline_vec):
                        self.baseline_vec = 0.985 * self.baseline_vec + 0.015 * v
                        delta = np.abs(v - self.baseline_vec)
                        if len(delta) > 32:
                            idx = np.linspace(0, len(delta) - 1, 32).astype(int)
                            row = delta[idx]
                        else:
                            row = delta
                        self.heatmap.append([round(float(x), 4) for x in row])
                res = self.detector.feed(link, ts, vec)
                if res is not None:
                    self.scores.append(res)
                    self.raw_score_ring.append(res["score"])
                    latest = res
                    if res["motion"] and not self._last_motion:
                        freq = 2484 if self.csi_channel == 14 else 2407 + self.csi_channel * 5
                        self._log("CSI", f"{freq}.000 MHz", "MOVEMENT", f"#{res['events']:02d}")
                    self._last_motion = bool(res["motion"])
                    if res["motion"]:
                        self._moved_ms = res["ms"]
            self._notify_locked(force=False)
            return latest

    def add_mark(self, label="mark"):
        session.validate_label(label)
        with self.lock:
            ms = self.scores[-1]["ms"] if self.scores else int((time.monotonic() - self.t0) * 1000)
            entry = {"ms": ms, "label": label, "wall_s": round(time.monotonic() - self.t0, 1)}
            self.marks.append(entry)
            self._log("MARK", f"{entry['wall_s']:.1f}s", entry["label"].upper(), f"#{len(self.marks):02d}")
            self._notify_locked(force=True)
            return entry

    def refresh_probe(self):
        inv = probe.discover()
        with self.lock:
            self.probed_devices = inv["devices"]
            self._log("PROBE", f"{len(self.probed_devices)} DEV", "USB/SPI", "RX-ONLY")
            self._notify_locked(force=True)
        return inv

    def ingest_airsea(self, summary):
        mode = summary.get("mode")
        accepted = summary.get("accepted")
        types = summary.get("types")
        allowed = range(32) if mode == "adsb" else (*airsea.AIS_BITS, 24)
        # Validate the complete batch before touching any counters or derived labels.
        if (
            mode not in ("adsb", "ais")
            or type(accepted) is not int
            or accepted < 0
            or not isinstance(types, dict)
            or types.keys() - {str(n) for n in allowed}
            or any(type(n) is not int or n <= 0 for n in types.values())
            or sum(types.values()) != accepted
        ):
            raise ValueError("invalid airsea summary")
        with self.lock:
            if mode == "adsb":
                self.airsea["aircraft"] = self.airsea.get("aircraft", 0) + accepted
            else:
                self.airsea["vessels"] = self.airsea.get("vessels", 0) + accepted
            self.airsea["frames"] = self.airsea.get("aircraft", 0) + self.airsea.get("vessels", 0)
            targets = list(self.airsea.get("targets") or [])
            for k, cnt in sorted(types.items()):
                label = f"TC{k}" if mode == "adsb" else f"AIS-{k}"
                kind = "air" if mode == "adsb" else "sea"
                earlier = sum(int(t["detail"].split()[0]) for t in targets if t["label"] == label)
                targets = [t for t in targets if t["label"] != label]
                targets.append(
                    {
                        "kind": kind,
                        "label": label,
                        "detail": f"{earlier + cnt} frames",
                    }
                )
            self.airsea["targets"] = targets[-16:]
            self._log(
                "AIR" if mode == "adsb" else "SEA",
                "1090.000 MHz" if mode == "adsb" else "162.000 MHz",
                f"+{accepted} MESSAGES",
                mode.upper(),
            )
            self._notify_locked(force=True)
            return {"ok": True, "frames": self.airsea["frames"]}

    def clear_marks(self):
        with self.lock:
            self.marks.clear()
            self._notify_locked(force=True)
            return {"cleared": True}

    def _snapshot_locked(self):
        eff_hz = 10.0
        if len(self.scores) >= 10:
            dt_s = (self.scores[-1]["ms"] - self.scores[0]["ms"]) / 1000.0
            if dt_s > 0.2:
                eff_hz = (len(self.scores) - 1) / dt_s
        cad = cadence_spectrum(list(self.raw_score_ring), eff_hz)
        latest = self.scores[-1] if self.scores else None
        return {
            "source": self.source_label,
            "rx_only": True,
            "sse": True,
            "busy_action": self.busy_action,
            "available_actions": sorted(self.actions.keys()),
            "csi_channel": self.csi_channel,
            "total_packets": self.total_packets,
            "rate_hz": self.rate_hz,
            "calibrated": self.detector.limit is not None,
            "calibration_pct": self.detector.calibration_pct(),
            "threshold": round(self.detector.limit, 4) if self.detector.limit is not None else None,
            "latest": latest,
            "quiet_ms": latest["ms"] - self._moved_ms if latest and self._moved_ms is not None else None,
            "scores": list(self.scores),
            "heatmap": list(self.heatmap),
            "cadence": cad,
            "marks": list(self.marks),
            "feed": list(self.feed)[:6],
            "energy_base": self.energy_base,
            "energy_active": self.energy_active,
            "subg_scan": self.subg_scan,
            "subg_history": list(self.subg_history),
            "subg_live": self.subg_live,
            "airsea": self.airsea.copy(),
            "lora": self.lora,
            "hardware": (
                [{"name": d["name"], "band": d["band"], "status": d["status"]} for d in self.probed_devices]
                if self.probed_devices
                else [
                    {
                        "name": "XIAO ESP32-C6",
                        "band": "2.4G / CSI",
                        "status": "READY" if (self.energy_base or self.total_packets) else "IDLE",
                    },
                    {
                        "name": "CARDPUTER CC1101",
                        "band": "300-928M",
                        "status": "LIVE"
                        if "scan-subg" in self.actions
                        else ("READY" if self.subg_scan else "IDLE"),
                    },
                    {
                        "name": "XIAO NRF52840",
                        "band": "915M SX1262",
                        "status": self.lora.get("state", "IDLE"),
                    },
                    {
                        "name": "EXTERNAL RTL-SDR",
                        "band": "162/1090M",
                        "status": "FEED" if self.airsea.get("frames") else "IDLE",
                    },
                ]
            ),
        }

    def snapshot(self):
        with self.lock:
            return self._snapshot_locked()

    def bundle(self):
        with self.lock:
            return session.build_bundle(
                self.energy_base, self.energy_active, self.subg_scan, self.airsea.copy(), self.marks
            )


WEB = Path(__file__).with_name("web")
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/console.js": ("console.js", "text/javascript; charset=utf-8"),
    "/screen.js": ("screen.js", "text/javascript; charset=utf-8"),
    "/sideband.wasm": ("sideband.wasm", "application/wasm"),
}


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, content_type, body):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _handle_sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = state.subscribe()
            try:
                initial = json.dumps(state.snapshot(), allow_nan=False)
                self.wfile.write(f"data: {initial}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        payload = q.get(timeout=15.0)
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                self.close_connection = True
                state.unsubscribe(q)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in PAGES:
                name, content_type = PAGES[path]
                self._send(200, content_type, (WEB / name).read_bytes())
            elif path == "/manifest.json":
                self._send(200, "application/manifest+json", MANIFEST_JSON)
            elif path == "/icon.svg":
                self._send(200, "image/svg+xml", ICON_SVG)
            elif path == "/api/state":
                self._send(200, "application/json", json.dumps(state.snapshot(), allow_nan=False))
            elif path == "/api/bundle":
                self._send(200, "application/json", json.dumps(state.bundle(), allow_nan=False))
            elif path == "/events":
                self._handle_sse()
            else:
                self._send(404, "application/json", '{"error":"not found"}')

        def _read_json(self):
            length = self.headers.get("Content-Length", "0")
            if not length.isdecimal() or int(length) > 4096:
                raise ValueError("expected a JSON body of at most 4096 bytes")
            raw = self.rfile.read(int(length))
            try:
                body = json.loads(raw or b"{}")
            except (ValueError, RecursionError) as exc:
                raise ValueError("invalid JSON") from exc
            if not isinstance(body, dict):
                raise ValueError("expected a JSON object")
            return body

        def do_POST(self):
            try:
                body = self._read_json()
                if self.path == "/api/mark":
                    result = state.add_mark(body.get("label", "mark"))
                elif self.path == "/api/ingest/airsea":
                    result = state.ingest_airsea(body)
                elif self.path == "/api/marks/clear":
                    result = state.clear_marks()
                elif self.path == "/api/action":
                    result = state.trigger_action(body.get("action"), body)
                else:
                    self._send(404, "application/json", '{"error":"not found"}')
                    return
            except BlockingIOError as exc:
                self._send(409, "application/json", json.dumps({"error": str(exc)}))
            except (ValueError, RuntimeError) as exc:
                self.close_connection = True
                self._send(400, "application/json", json.dumps({"error": str(exc)}))
            else:
                self._send(200, "application/json", json.dumps(result))

    return Handler


def generate_demo_stream(state, stop_event, step_s=0.05):
    """Feed a synthetic CSI stream for local demoing."""
    rng = np.random.default_rng(1337)
    base_amp = np.linspace(14.0, 22.0, 62) + 3.0 * np.sin(np.linspace(0, 3.0 * np.pi, 62))
    idx = 0
    ts = 100_000
    while not stop_event.is_set():
        t_s = idx * 0.05
        walking = (t_s >= 11.5) and ((t_s - 11.5) % 8.0 < 2.6)
        phase = 2.0 * math.pi * 1.45 * t_s
        ripple = (4.5 * math.sin(phase) * np.sin(np.linspace(0.4, 5.2, 62))) if walking else 0.0
        amps = np.clip(base_amp + ripple + rng.normal(0, 0.35, 62), 2.0, 120.0)
        iq = [idx % 127, 3, 0, 0]
        for a in amps:
            iq.append(int(round(a)))
            iq.append(int(round(0.25 * a)))
        line = f'CSI_DATA,{idx},02:00:00:00:00:01,-52,1,-92,0,0,11,{ts},96,1,128,1,"{iq}"\n'
        state.push_csi_line(line)
        idx += 1
        ts = (ts + 50_000) % (2**32)
        if step_s > 0:
            stop_event.wait(step_s)


class _Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_server(state, host="127.0.0.1", port=8765):
    return _Server((host, port), make_handler(state))


def _cmd_json_probe(cmd_str, timeout=25):
    argv = shlex.split(cmd_str)
    out = subprocess.check_output(argv, timeout=timeout, stderr=subprocess.DEVNULL)
    return json.loads(out.decode("utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    source = ap.add_mutually_exclusive_group()
    source.add_argument("--demo", action="store_true", help="stream synthetic CSI demo data")
    source.add_argument("--replay-csi", type=Path, help="replay a local C6 CSI CSV file")
    source.add_argument("--csi-port", help="bound C6 USB-serial port running esp_sideband_c6_csi")
    ap.add_argument("--location", help="USB location for --csi-port")
    ap.add_argument("--serial-sha256", help="USB serial SHA-256 for --csi-port")
    ap.add_argument("--channel", type=int, choices=range(1, 14), help="Wi-Fi channel 1..13 for --csi-port")
    ap.add_argument("--energy-json", type=Path, help="load baseline 2.4 GHz sweep JSON")
    ap.add_argument("--energy-active-json", type=Path, help="optional active A/B 2.4 GHz sweep JSON")
    ap.add_argument("--lte-json", type=Path, help="show an lte-replay summary in the event feed")
    ap.add_argument("--nr-json", type=Path, help="show an nr-replay summary in the event feed")
    ap.add_argument("--subg-json", type=Path, help="load CC1101 433 MHz band survey JSON")
    ap.add_argument("--bundle", type=Path, help="load multi-band session bundle JSON")
    ap.add_argument(
        "--subg-local", action="store_true", help="enable live local SPI0.1 CC1101 --scan-band trigger"
    )
    ap.add_argument("--subg-cmd", help="command returning CC1101 scan_band JSON (e.g. remote SSH bridge)")
    ap.add_argument(
        "--subg-interval",
        type=float,
        default=0.0,
        help="continuously stream 433 MHz CC1101 sweeps every N seconds",
    )
    ap.add_argument("--sweep-cmd", help="command returning 2.4 GHz sweep JSON")
    source.add_argument(
        "--csi-cmd", help="streaming command emitting CSI_DATA CSV lines (e.g. remote SSH C6 bridge)"
    )
    args = ap.parse_args(argv)
    if args.csi_port and not (args.location and args.serial_sha256):
        ap.error("--csi-port requires --location and --serial-sha256")
    if not args.csi_port and (args.location or args.serial_sha256 or args.channel is not None):
        ap.error("--location, --serial-sha256 and --channel require --csi-port")
    if args.subg_local and args.subg_cmd:
        ap.error("choose either --subg-local or --subg-cmd")
    if not math.isfinite(args.subg_interval) or args.subg_interval < 0:
        ap.error("--subg-interval must be finite and nonnegative")
    if args.subg_interval and not (args.subg_local or args.subg_cmd):
        ap.error("--subg-interval requires --subg-local or --subg-cmd")
    try:
        with ExitStack() as stack:
            _serve(ap, args, stack)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        ap.error(str(exc))


def _serve(ap, args, stack):
    bnd = session.load_bundle(args.bundle) if args.bundle else {}
    energy_base = json.loads(args.energy_json.read_text()) if args.energy_json else bnd.get("energy_base")
    energy_act = (
        json.loads(args.energy_active_json.read_text())
        if args.energy_active_json
        else bnd.get("energy_active")
    )
    subg_scan = json.loads(args.subg_json.read_text()) if args.subg_json else bnd.get("subg_scan")
    actions = {}
    if args.subg_local:
        from . import weather

        actions["scan-subg"] = lambda: weather.scan_band(432.80, 434.80, 0.05, 30)
    elif args.subg_cmd:
        actions["scan-subg"] = lambda: _cmd_json_probe(args.subg_cmd, timeout=30)
    if args.sweep_cmd:
        actions["sweep-24g"] = lambda: _cmd_json_probe(args.sweep_cmd, timeout=90)
    label = (
        "c6-csi"
        if (args.csi_port or args.csi_cmd)
        else ("demo" if args.demo else ("replay" if args.replay_csi else "rx"))
    )
    state = ConsoleState(
        energy_base=energy_base,
        energy_active=energy_act,
        subg_scan=subg_scan,
        airsea=bnd.get("airsea"),
        lte_summary=json.loads(args.lte_json.read_text()) if args.lte_json else None,
        nr_summary=json.loads(args.nr_json.read_text()) if args.nr_json else None,
        marks=bnd.get("marks"),
        source_label=label,
        actions=actions,
    )
    stop = threading.Event()
    server = start_server(state, args.host, args.port)
    stack.callback(server.server_close)
    workers = []
    if args.csi_port:
        from . import csi_live, sweep

        stream = stack.enter_context(sweep.bound_serial(ap, args.csi_port, args.location, args.serial_sha256))
        _, state.csi_channel = csi_live.handshake(stream, args.channel)
        state.actions["channel"] = lambda ch: csi_live.tune(stream, ch)

        def live_serial():
            try:
                while not stop.is_set():
                    # Only one reader can consume the firmware's acknowledgement to a retune.
                    with state.serial_lock:
                        raw = stream.readline(16385)
                    if raw:
                        _feed_line(state, raw.decode("ascii", errors="replace"))
                    else:
                        stop.wait(0.01)
            except OSError:
                with state.serial_lock, state.lock:
                    state.actions.pop("channel", None)
                    state._log("ERR", "CSI", "USB DISCONNECTED", "FAIL")
                    state._notify_locked(force=True)

        workers.append(live_serial)
    elif args.csi_cmd:
        cmd = shlex.split(args.csi_cmd)
        if not cmd:
            ap.error("expected a command for --csi-cmd")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="ascii",
            errors="replace",
        )

        def csi_cmd_loop():
            for line in proc.stdout:
                if stop.is_set():
                    return
                _feed_line(state, line)
            if not stop.is_set():
                with state.lock:
                    state._log("CSI", "STREAM", "COMMAND ENDED", "STOP")
                    state._notify_locked(force=True)

        workers.append(csi_cmd_loop)
    elif args.demo:
        workers.append(lambda: generate_demo_stream(state, stop))
    elif args.replay_csi:
        replay_file = stack.enter_context(args.replay_csi.open(encoding="ascii", errors="replace"))

        def replay():
            for line in replay_file:
                _feed_line(state, line)
                if stop.wait(0.03):
                    return

        workers.append(replay)
    if args.subg_interval:
        state.subg_live = True

        def subg_loop():
            while not stop.is_set():
                try:
                    state.trigger_action("scan-subg")
                except BlockingIOError:
                    # The previous sweep or a manual scan still owns the receiver.
                    pass
                stop.wait(max(0.5, args.subg_interval))

        workers.append(subg_loop)
    for worker in workers:
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        stack.callback(thread.join, 2)
    if args.csi_cmd:
        stack.callback(_stop_command, proc)
    addr, bound_port = server.server_address
    print(f"ESP-Sideband listening on http://{addr}:{bound_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()


def _feed_line(state, line):
    try:
        state.push_csi_line(line)
    except ValueError:
        with state.lock:
            state._log("ERR", "CSI", "INVALID SAMPLE", "SKIP")
            state._notify_locked()


def _stop_command(proc):
    # A silent child can block the reader indefinitely. The server owns its lifetime.
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    proc.stdout.close()


if __name__ == "__main__":
    main()
