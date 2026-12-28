"""Single-screen high-contrast OLED radio console with SSE push, RX-only actions, and PWA support."""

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
                        self._log(
                            "CSI", f"{freq}.000 MHz", f"DIST {res['score']:.3f}", f"EV#{res['events']:02d}"
                        )
                    self._last_motion = bool(res["motion"])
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
                ang = hash((kind, label)) % 360
                rng = 0.25 + ((hash((label, kind)) % 65) / 100.0)
                targets = [t for t in targets if t.get("label") != label]
                targets.append(
                    {
                        "kind": kind,
                        "label": label,
                        "bearing_deg": ang,
                        "range_norm": round(rng, 2),
                        "detail": f"{int(cnt)} frames",
                    }
                )
            self.airsea["targets"] = targets[-16:]
            self._log(
                "AIR" if mode == "adsb" else "SEA",
                "1090.000 MHz" if mode == "adsb" else "162.000 MHz",
                f"+{accepted} FRM",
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
            "threshold": round(self.detector.limit, 4) if self.detector.limit is not None else None,
            "latest": latest,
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


HTML_PAGE = """<!doctype html>
<html lang="en" data-theme="oled"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"/>
<meta name="theme-color" content="#000000"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="black"/>
<meta name="apple-mobile-web-app-title" content="Sideband"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="icon" type="image/svg+xml" href="/icon.svg"/>
<title>ESP-SIDEBAND</title><style>
:root,[data-theme="oled"]{--bg:#000000;--fg:#ffffff;--dim:#a2b0a8;--line:#2f3a35;--hi:#ff7a00;--ok:#3dff8b;--p1:#16201b;--p2:#324a3e;--p3:#6b9983;--p4:#e6f5ec;}
[data-theme="amber"]{--bg:#000000;--fg:#ffc436;--dim:#c98a18;--line:#3d2904;--hi:#ff5500;--ok:#ffd966;--p1:#1f1402;--p2:#4d3205;--p3:#a86e0c;--p4:#ffc436;}
[data-theme="flipper"]{--bg:#000000;--fg:#ff8c1a;--dim:#c86710;--line:#3d1f03;--hi:#ffe135;--ok:#ff8c1a;--p1:#1f0f02;--p2:#522804;--p3:#b85a09;--p4:#ff8c1a;}
[data-theme="dmg"]{--bg:#d4e4a8;--fg:#0b2b0b;--dim:#2b542b;--line:#7a9912;--hi:#0b2b0b;--ok:#1f471f;--p1:#a8c426;--p2:#7a9912;--p3:#2b542b;--p4:#0b2b0b;}
[data-theme="paper"]{--bg:#f5f2e9;--fg:#111110;--dim:#545047;--line:#c9c2b0;--hi:#e04416;--ok:#156b43;--p1:#e5dfd0;--p2:#bfb8a4;--p3:#635e52;--p4:#111110;}
*{box-sizing:border-box;border-radius:0}
html,body{height:100%;margin:0;background:var(--bg);color:var(--fg);font:12px/1.35 ui-monospace,"SF Mono","Menlo","Consolas",monospace;font-variant-numeric:tabular-nums;overflow:hidden}
.app{position:relative;display:grid;grid-template-rows:auto auto 1fr auto;height:100vh;width:100%;max-width:min(1180px,100vw);margin:0 auto;padding:12px 16px;gap:8px}
.top{display:flex;align-items:center;justify-content:space-between;gap:10px;border-bottom:1px solid var(--line);padding-bottom:8px;min-width:0}
.id{display:flex;align-items:center;gap:7px;font-weight:700;letter-spacing:1.4px;font-size:12px;white-space:nowrap}
.dot{width:7px;height:7px;background:var(--ok);display:inline-block;flex:none}
.dot.hot{background:var(--hi)}
.bands{display:flex;gap:3px;min-width:0}
.tab{background:none;border:1px solid transparent;color:var(--dim);font:700 11px/1 inherit;letter-spacing:.8px;padding:5px 9px;cursor:pointer;white-space:nowrap}
.tab:hover{color:var(--fg);border-color:var(--line)}
.tab.on{color:var(--bg);background:var(--fg);border-color:var(--fg)}
.pnav{display:none;align-items:center;gap:4px}
.ctl{display:flex;gap:5px;align-items:center;flex:none}
.btn{background:none;border:1px solid var(--line);color:var(--fg);font:700 10px/1 inherit;letter-spacing:.7px;padding:5px 8px;cursor:pointer;white-space:nowrap}
.btn:hover,.btn.on{border-color:var(--fg);background:var(--p1)}
.btn.hi{color:var(--bg);background:var(--hi);border-color:var(--hi)}
.tuner{display:flex;align-items:baseline;justify-content:space-between;gap:10px;min-width:0}
.freq{font-size:32px;font-weight:700;letter-spacing:.8px;line-height:1;white-space:nowrap}
.freq small{font-size:12px;font-weight:700;color:var(--dim);margin-left:6px;letter-spacing:1px}
.rinfo{text-align:right;font-size:11px;color:var(--dim);letter-spacing:.5px;line-height:1.45;white-space:nowrap}
.rinfo b{color:var(--fg)}.rinfo .hot{color:var(--hi)}
.stage{position:relative;min-height:0;border-top:1px solid var(--line);border-bottom:1px solid var(--line);display:flex}
canvas{width:100%;height:100%;display:block;image-rendering:pixelated;cursor:crosshair}
.feed{display:grid;grid-template-columns:1fr auto;gap:12px;align-items:end}
.rows{display:flex;flex-direction:column;gap:2px;min-height:48px;min-width:0}
.row{display:grid;grid-template-columns:64px 52px 104px 1fr auto;gap:10px;font-size:11px;color:var(--dim)}
.row:first-child{color:var(--fg)}
.row .b{color:var(--hi);font-weight:700}
.row .tag{color:var(--fg);font-weight:700;letter-spacing:.5px}
.keys{font-size:10px;color:var(--dim);letter-spacing:.6px;white-space:nowrap}
.overlay{position:absolute;inset:0;background:var(--bg);z-index:20;display:none;flex-direction:column;padding:12px 16px;gap:10px;border:1px solid var(--line)}
.overlay.open{display:flex}
.mhead{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--line);padding-bottom:6px;font-weight:700;letter-spacing:1.2px}
.mgrid{display:grid;grid-template-columns:1fr 1fr;gap:14px;overflow:auto;flex:1;min-height:0}
.mcol h3{margin:0 0 6px;font-size:10px;color:var(--dim);letter-spacing:1.2px;text-transform:uppercase}
.mitem{display:flex;justify-content:space-between;align-items:center;width:100%;text-align:left;background:none;border:1px solid var(--line);color:var(--fg);font:700 11px/1.2 inherit;padding:7px 9px;margin-bottom:5px;cursor:pointer}
.mitem:hover,.mitem.sel{background:var(--fg);color:var(--bg);border-color:var(--fg)}
.mitem span.sub{font-weight:400;opacity:.75}
.hwrow{display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--line);font-size:11px}
.hwrow b{color:var(--ok)}.hwrow b.idle{color:var(--dim)}
@media(max-width:600px){
  .app{padding:4px 6px;gap:3px}
  .top{padding-bottom:4px;gap:4px}
  .id .name,.bands,.rinfo,.keys,#abBtn,#sfxBtn,#thmBtn,#actBtn{display:none}
  .pnav{display:flex}
  .btn{padding:3px 6px;font-size:10px}
  .freq{font-size:17px;letter-spacing:.4px}
  .freq small{font-size:10px;margin-left:4px}
  .rows{min-height:15px;gap:0}
  .row{grid-template-columns:42px 76px 1fr;gap:5px;font-size:10px}
  .row:nth-child(n+2),.row .ts,.row .tag{display:none}
  .row.replay{grid-template-columns:auto auto minmax(0,1fr) auto}
  .row.replay .tag{display:block}
  .row.replay span:nth-child(4){overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .overlay{padding:6px 8px;gap:6px}
  .mgrid{grid-template-columns:1fr;gap:8px}
  .mitem{padding:4px 6px;font-size:10px;margin-bottom:3px}
}
@media(max-width:560px){#markBtn{display:none}.pnav{flex:1;justify-content:center}.pnav{gap:2px}#pBand{min-width:44px;font-size:10px}#menuBtn{padding:3px 6px}}
@media(max-height:200px){.app{padding:3px 5px;gap:2px}.tuner{padding:0}.freq{font-size:13px}.freq small{font-size:9px}.feed{display:none}}
</style></head><body><div class="app">
<header class="top">
  <div class="id"><span class="dot" id="dot"></span><span class="name">ESP-SIDEBAND</span></div>
  <nav class="bands">
    <button class="tab on" data-b="24g" onclick="setBand('24g')">1 2.4G</button>
    <button class="tab" data-b="subg" onclick="setBand('subg')">2 SUB-G</button>
    <button class="tab" data-b="csi" onclick="setBand('csi')">3 CSI</button>
    <button class="tab" data-b="lora" onclick="setBand('lora')">4 LORA</button>
    <button class="tab" data-b="airsea" onclick="setBand('airsea')">5 AIR·SEA</button>
  </nav>
  <div class="pnav">
    <button class="btn" onclick="stepBand(-1)">&lt;</button>
    <span id="pBand" style="font-weight:700;font-size:11px;letter-spacing:.8px;min-width:52px;text-align:center">2.4G</span>
    <button class="btn" onclick="stepBand(1)">&gt;</button>
  </div>
  <div class="ctl">
    <button class="btn" id="actBtn" onclick="runBandAction()" style="display:none">SCAN</button>
    <button class="btn on" id="abBtn" onclick="toggleAB()">A/B</button>
    <button class="btn" id="markBtn" onclick="markNow()">MARK</button>
    <button class="btn" id="sfxBtn" onclick="toggleSfx()">SFX</button>
    <button class="btn" id="thmBtn" onclick="nextTheme()">OLED</button>
    <button class="btn" id="menuBtn" onclick="toggleMenu()">MENU</button>
  </div>
</header>
<section class="tuner">
  <div class="freq"><span id="freqVal">2405–2480</span><small id="freqUnit">MHZ · 2.4G</small></div>
  <div class="rinfo" id="rinfo"><b>RX-ONLY</b> · PASSIVE<br/>CONNECTING</div>
</section>
<section class="stage"><canvas id="scope"></canvas></section>
<footer class="feed">
  <div class="rows" id="feedRows"></div>
  <div class="keys">[1-5] BAND · [&larr;/&rarr;] CURSOR · [R] SCAN · [M] MARK · [T] THEME · [0/ESC] MENU</div>
</footer>
<div class="overlay" id="menuOverlay">
  <div class="mhead"><span>ESP-SIDEBAND // MENU</span><button class="btn" onclick="toggleMenu(false)">ESC</button></div>
  <div class="mgrid">
    <div class="mcol">
      <h3>RADIO BANDS</h3>
      <button class="mitem" onclick="pickBand('24g')"><span>1 · 2.4 GHZ SPECTRUM</span><span class="sub">ZIGBEE 11-26</span></button>
      <button class="mitem" onclick="pickBand('subg')"><span>2 · SUB-G 433 MHZ</span><span class="sub">CC1101 OOK</span></button>
      <button class="mitem" onclick="pickBand('csi')"><span>3 · WI-FI CSI SCOPE</span><span class="sub">PASSIVE C6</span></button>
      <button class="mitem" onclick="pickBand('lora')"><span>4 · LORA 915 MHZ</span><span class="sub">SX1262 RX</span></button>
      <button class="mitem" onclick="pickBand('airsea')"><span>5 · AIR · SEA RADAR</span><span class="sub">1090 / 162M</span></button>
      <h3 style="margin-top:10px">LIVE TRIGGERS (RX-ONLY)</h3>
      <button class="mitem" onclick="trigger('scan-subg')"><span>SCAN 433 MHZ BAND</span><span class="sub" id="mSubgAct">CC1101</span></button>
      <button class="mitem" onclick="trigger('sweep-24g')"><span>SWEEP 2.4 GHZ MAP</span><span class="sub" id="m24gAct">C6 SDR</span></button>
    </div>
    <div class="mcol">
      <h3>DISPLAY &amp; CONTROLS</h3>
      <button class="mitem" onclick="nextTheme()"><span>THEME PALETTE</span><span class="sub" id="mThm">OLED</span></button>
      <button class="mitem" onclick="toggleGrid()"><span>SCOPE GRID</span><span class="sub" id="mGrid">ON</span></button>
      <button class="mitem" onclick="toggleSfx()"><span>8-BIT AUDIO SFX</span><span class="sub" id="mSfx">OFF</span></button>
      <button class="mitem" onclick="markNow()"><span>+ MARK EVENT</span><span class="sub" id="mMarks">00</span></button>
      <button class="mitem" onclick="exportSnap()"><span>EXPORT SESSION</span><span class="sub">JSON</span></button>
      <h3 style="margin-top:10px">FRONT-ENDS (RX-ONLY)</h3>
      <div id="hwList"></div>
    </div>
  </div>
</div>
</div><script>
var BANDS=["24g","subg","csi","lora","airsea"],BLABELS={"24g":"2.4G","subg":"SUB-G","csi":"CSI","lora":"LORA","airsea":"AIR·SEA"};
var THEMES=["oled","amber","flipper","dmg","paper"],TI=0,BAND="24g",SHOW_AB=true,SHOW_GRID=true,SFX=false,MENU=false,CUR=0,LAST_EV=0,ST=null,SWEEP_ANG=0;
function css(v){return getComputedStyle(document.documentElement).getPropertyValue(v).trim();}
function bleep(hz,ms){if(!SFX)return;try{var a=new(window.AudioContext||window.webkitAudioContext)(),o=a.createOscillator(),g=a.createGain();o.type="square";o.frequency.value=hz;g.gain.value=0.04;o.connect(g);g.connect(a.destination);o.start();setTimeout(function(){o.stop();a.close();},ms);}catch(e){}}
function setThemeByName(name){var idx=THEMES.indexOf(name);if(idx<0)return;TI=idx;document.documentElement.setAttribute("data-theme",name);document.getElementById("thmBtn").textContent=name.toUpperCase();document.getElementById("mThm").textContent=name.toUpperCase();if(ST)draw(ST);}
function nextTheme(){setThemeByName(THEMES[(TI+1)%THEMES.length]);bleep(740,30);}
function toggleSfx(){SFX=!SFX;document.getElementById("sfxBtn").className=SFX?"btn hi":"btn";document.getElementById("mSfx").textContent=SFX?"ON":"OFF";if(SFX)bleep(880,40);}
function toggleAB(){SHOW_AB=!SHOW_AB;document.getElementById("abBtn").className=SHOW_AB?"btn on":"btn";if(ST)draw(ST);}
function toggleGrid(){SHOW_GRID=!SHOW_GRID;document.getElementById("mGrid").textContent=SHOW_GRID?"ON":"OFF";if(ST)draw(ST);}
function toggleMenu(force){MENU=(force===undefined)?!MENU:force;document.getElementById("menuOverlay").className=MENU?"overlay open":"overlay";document.getElementById("menuBtn").className=MENU?"btn hi":"btn";bleep(MENU?620:440,25);}
function setBand(b){if(BANDS.indexOf(b)<0)return;BAND=b;document.querySelectorAll(".tab").forEach(function(el){el.className=el.getAttribute("data-b")===b?"tab on":"tab";});document.getElementById("pBand").textContent=BLABELS[b];CUR=0;bleep(520,25);if(ST)draw(ST);}
function pickBand(b){setBand(b);toggleMenu(false);}
function stepBand(d){var i=(BANDS.indexOf(BAND)+d+BANDS.length)%BANDS.length;setBand(BANDS[i]);}
function grid(ctx,w,h,nx,ny){if(!SHOW_GRID)return;ctx.strokeStyle=css("--line");ctx.lineWidth=1;for(var i=1;i<nx;i++){var x=Math.round(i*w/nx)+0.5;ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,h);ctx.stroke();}for(var j=1;j<ny;j++){var y=Math.round(j*h/ny)+0.5;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke();}}
function draw24g(ctx,w,h,st){
  var base=st.energy_base,act=SHOW_AB?st.energy_active:null,tiny=w<440;
  if(!base||!base.channels){document.getElementById("freqVal").textContent="2405–2480";document.getElementById("freqUnit").textContent="MHZ · 2.4G";document.getElementById("rinfo").innerHTML="<b>RX-ONLY</b> · C6<br/>NO SWEEP";ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("LOAD --energy-json OR TRIGGER SWEEP",12,24);return;}
  var chs=base.channels,sel=chs[Math.max(0,Math.min(chs.length-1,CUR))];
  var actMap={};if(act&&act.channels)act.channels.forEach(function(r){actMap[r.channel]=r;});
  var sa=actMap[sel.channel]||null,clips=chs.reduce(function(a,r){return a+(r.clipped||0);},0);
  document.getElementById("freqVal").textContent=sel.mhz+".000";
  document.getElementById("freqUnit").textContent="MHZ · CH"+sel.channel;
  document.getElementById("rinfo").innerHTML="<b>"+(sel.wifi||"2.4G").toUpperCase()+"</b> · BASE "+sel.elevated_pct.toFixed(1)+"%"+(sa?" · <span class=hot>ACT "+sa.elevated_pct.toFixed(1)+"%</span>":"")+"<br/>GAIN "+(base.gain_index!=null?base.gain_index:"?")+" · "+clips+" CLIP · P95 "+sel.p95_dbfs+" dBFS";
  var pL=tiny?8:28,pR=tiny?8:18,pT=tiny?16:30,pB=tiny?16:28,pw=w-pL-pR,ph=h-pT-pB,slot=pw/chs.length;
  grid(ctx,w,h,tiny?8:16,4);
  if(!tiny){[[0,4,"WIFI 1"],[5,9,"WIFI 6"],[10,14,"WIFI 11"]].forEach(function(b){
    var x0=Math.round(pL+b[0]*slot),x1=Math.round(pL+b[1]*slot)-4;
    ctx.strokeStyle=css("--dim");ctx.beginPath();ctx.moveTo(x0,22);ctx.lineTo(x0,16);ctx.lineTo(x1,16);ctx.lineTo(x1,22);ctx.stroke();
    ctx.fillStyle=css("--dim");ctx.font="11px monospace";ctx.fillText(b[2],x0+6,13);});}
  var maxP=35;chs.forEach(function(r){if(r.elevated_pct>maxP)maxP=r.elevated_pct*1.12;});
  if(act&&act.channels)act.channels.forEach(function(r){if(r.elevated_pct>maxP)maxP=r.elevated_pct*1.12;});
  var seg=tiny?3:6,gap=tiny?1:2;
  chs.forEach(function(r,i){
    var x=Math.round(pL+i*slot+(tiny?1:4)),bw=act?Math.max(3,Math.floor(slot*0.36)):Math.max(5,Math.floor(slot*0.66));
    if(i===CUR){ctx.fillStyle=css("--p1");ctx.fillRect(Math.round(pL+i*slot),pT,Math.ceil(slot)-1,ph);}
    var bh=Math.round((r.elevated_pct/maxP)*ph),nseg=Math.max(r.elevated_pct>0?1:0,Math.floor(bh/(seg+gap)));
    ctx.fillStyle=css("--fg");
    for(var s=0;s<nseg;s++)ctx.fillRect(x,pT+ph-(s+1)*(seg+gap),bw,seg);
    if(act&&actMap[r.channel]){
      var ap=actMap[r.channel].elevated_pct,ah=Math.round((ap/maxP)*ph),aseg=Math.max(ap>0?1:0,Math.floor(ah/(seg+gap)));
      ctx.fillStyle=css("--hi");
      for(var s=0;s<aseg;s++)ctx.fillRect(x+bw+(tiny?1:3),pT+ph-(s+1)*(seg+gap),bw,seg);
    }
    if(!tiny||i%2===0){ctx.fillStyle=(i===CUR)?css("--fg"):css("--dim");ctx.font=(tiny?"9px":"11px")+" monospace";ctx.fillText(String(r.channel),x,h-(tiny?4:9));}
  });
}
function drawSubg(ctx,w,h,st){
  var scan=st.subg_scan,tiny=w<440,hist=st.subg_history||[];
  if(!scan||!scan.channels){document.getElementById("freqVal").textContent="433.920";document.getElementById("freqUnit").textContent="MHZ · SUB-G";document.getElementById("rinfo").innerHTML="<b>RX-ONLY</b> · CC1101<br/>NO SCAN";ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("PRESS SCAN OR LOAD --subg-json",12,24);return;}
  var chs=scan.channels,top=(scan.top_peaks&&scan.top_peaks[0])||chs[0];
  var ci=Math.max(0,Math.min(chs.length-1,CUR||chs.findIndex(function(r){return r.mhz===top.mhz;})));
  var sel=chs[ci];
  var liveTag=st.subg_live?"<span style=color:var(--ok)>LIVE</span>":"SNAP";
  document.getElementById("freqVal").textContent=sel.mhz.toFixed(3);
  document.getElementById("freqUnit").textContent="MHZ · SUB-G";
  document.getElementById("rinfo").innerHTML="<b>CC1101 "+liveTag+"</b> · PK <span class=hot>"+sel.max.toFixed(1)+" dBm</span> · MED "+sel.median.toFixed(1)+"<br/>FLOOR "+scan.band_median_dbm+" dBm · "+hist.length+" SWEEPS";
  var hasWf=!tiny&&hist.length>1;
  var split=hasWf?Math.round(h*0.56):h;
  grid(ctx,w,split,tiny?6:10,4);
  var pL=tiny?24:42,pR=tiny?6:18,pT=tiny?8:18,pB=tiny?14:22,pw=w-pL-pR,ph=split-pT-pB,lo=-104,hi=-60;
  function xAt(i){return Math.round(pL+(i/Math.max(1,chs.length-1))*pw);}
  function yAt(v){return Math.round(pT+ph-((Math.max(lo,Math.min(hi,v))-lo)/(hi-lo))*ph);}
  var yf=yAt(scan.band_median_dbm)+0.5;
  ctx.strokeStyle=css("--dim");ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(pL,yf);ctx.lineTo(pL+pw,yf);ctx.stroke();ctx.setLineDash([]);
  var ism=chs.findIndex(function(r){return Math.abs(r.mhz-433.92)<=0.03;});
  if(ism>=0){var xi=xAt(ism)+0.5;ctx.strokeStyle=css("--line");ctx.beginPath();ctx.moveTo(xi,pT);ctx.lineTo(xi,pT+ph);ctx.stroke();if(!tiny){ctx.fillStyle=css("--dim");ctx.font="10px monospace";ctx.fillText("433.92 ISM",xi+4,pT+11);}}
  ctx.fillStyle=css("--p1");ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.max);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.lineTo(xAt(chs.length-1),yf);ctx.lineTo(xAt(0),yf);ctx.closePath();ctx.fill();
  ctx.strokeStyle=css("--dim");ctx.lineWidth=1.5;ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.median);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  ctx.strokeStyle=css("--fg");ctx.lineWidth=2;ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.max);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  var xc=xAt(ci)+0.5;ctx.strokeStyle=css("--hi");ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(xc,pT);ctx.lineTo(xc,pT+ph);ctx.stroke();
  ctx.fillStyle=css("--hi");ctx.fillRect(xAt(ci)-3,yAt(sel.max)-3,7,7);
  ctx.fillStyle=css("--dim");ctx.font=(tiny?"9px":"11px")+" monospace";
  ctx.fillText(chs[0].mhz.toFixed(1),pL,split-(tiny?3:6));
  ctx.fillText(chs[chs.length-1].mhz.toFixed(1),pL+pw-(tiny?30:38),split-(tiny?3:6));
  ctx.fillText("-60",2,pT+8);ctx.fillText("-104",2,pT+ph);
  if(hasWf){
    ctx.strokeStyle=css("--line");ctx.beginPath();ctx.moveTo(0,split+0.5);ctx.lineTo(w,split+0.5);ctx.stroke();
    var wfT=split+6,wfH=h-wfT-6,rows=hist.slice(-36),rh=Math.max(3,Math.floor(wfH/Math.max(rows.length,18)));
    var pal=[css("--bg"),css("--p1"),css("--p2"),css("--p3"),css("--p4"),css("--hi")];
    var flr=scan.band_median_dbm;
    for(var r=0;r<rows.length;r++){
      var vals=rows[rows.length-1-r],cw=pw/Math.max(1,vals.length);
      for(var k=0;k<vals.length;k++){
        var d=vals[k]-flr,q=d<3?0:d<6?1:d<10?2:d<15?3:d<20?4:5;if(q===0)continue;
        ctx.fillStyle=pal[q];ctx.fillRect(Math.round(pL+k*cw),wfT+r*rh,Math.ceil(cw),Math.max(2,rh-1));
      }
    }
    ctx.fillStyle=css("--dim");ctx.font="10px monospace";ctx.fillText("WF",4,wfT+10);
  }
}
function drawCsi(ctx,w,h,st){
  var tiny=w<440,ch=st.csi_channel||11,fmhz=ch===14?2484:2407+ch*5;
  document.getElementById("freqVal").textContent=fmhz+".000";
  document.getElementById("freqUnit").textContent="MHZ · CH"+ch+" CSI";
  var sTxt=!st.calibrated?"CAL":(st.latest&&st.latest.motion?"<span class=hot>MOTION</span>":"QUIET");
  var cad=st.cadence||{peak_hz:0,band:"idle"};
  document.getElementById("rinfo").innerHTML="<b>"+sTxt+"</b> · "+(st.rate_hz||0).toFixed(1)+" HZ · CAD "+cad.peak_hz.toFixed(2)+" HZ ("+cad.band.toUpperCase()+")<br/>THR "+(st.threshold!=null?st.threshold.toFixed(4):"--")+" · EV "+(st.latest?st.latest.events:0)+" · MARKS "+(st.marks||[]).length;
  var split=Math.round(h*0.54);
  var rows=st.heatmap||[],pal=[css("--bg"),css("--p1"),css("--p2"),css("--p3"),css("--p4"),css("--hi")];
  if(rows.length){
    var cols=rows.length,nSub=tiny?14:rows[0].length,cw=Math.max(2,Math.floor(w/Math.max(cols,tiny?48:76))),chh=Math.max(2,Math.floor((split-8)/nSub));
    var ox=w-cols*cw,step=Math.max(1,Math.floor(rows[0].length/nSub));
    for(var x=0;x<cols;x++){var row=rows[x];for(var y=0;y<nSub;y++){
      var v=row[Math.min(row.length-1,y*step)],q=v<0.006?0:v<0.015?1:v<0.028?2:v<0.045?3:v<0.068?4:5;if(q===0)continue;
      ctx.fillStyle=pal[q];ctx.fillRect(ox+x*cw,split-4-(y+1)*chh,Math.max(1,cw-1),Math.max(1,chh-1));
    }}
  }
  ctx.strokeStyle=css("--line");ctx.beginPath();ctx.moveTo(0,split+0.5);ctx.lineTo(w,split+0.5);ctx.stroke();
  var scores=st.scores||[],thr=st.threshold;
  if(!scores.length){ctx.fillStyle=css("--dim");ctx.font="11px monospace";ctx.fillText("WAITING FOR C6 CSI STREAM",12,split+22);return;}
  var pL=10,pR=10,pT=split+10,pB=10,pw=w-pL-pR,ph=h-pT-pB;
  var maxY=Math.max((thr||0.06)*2.1,0.08);scores.forEach(function(s){if(s.score>maxY)maxY=s.score*1.12;});
  function xAt(i){return Math.round(pL+(i/Math.max(1,scores.length-1))*pw);}
  function yAt(v){return Math.round(pT+ph-(v/maxY)*ph);}
  scores.forEach(function(s,i){if(s.motion){ctx.fillStyle=css("--p1");ctx.fillRect(xAt(i)-2,pT,4,ph);}});
  if(thr){var yt=yAt(thr)+0.5;ctx.strokeStyle=css("--hi");ctx.lineWidth=1.5;ctx.setLineDash([5,4]);ctx.beginPath();ctx.moveTo(pL,yt);ctx.lineTo(pL+pw,yt);ctx.stroke();ctx.setLineDash([]);}
  ctx.strokeStyle=css("--fg");ctx.lineWidth=2;ctx.beginPath();scores.forEach(function(s,i){var x=xAt(i),y=yAt(s.score);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
}
function drawLora(ctx,w,h,st){
  var l=st.lora||{},tiny=w<440;
  document.getElementById("freqVal").textContent=(l.freq_mhz||915).toFixed(3);
  document.getElementById("freqUnit").textContent="MHZ · LORA";
  document.getElementById("rinfo").innerHTML="<b>SX1262 RX</b> · SF"+(l.sf||7)+" BW"+(l.bw_khz||125)+" CR"+(l.cr||"4/5")+"<br/>SYNC "+(l.sync_word||"0x1424")+" · MARKER "+(l.marker||"SIDEBAND");
  grid(ctx,w,h,8,4);
  var pad=tiny?12:28,rows=[
    ["PROFILE", "XIAO NRF52840 + SX1262 (RX-ONLY)"],
    ["MODEM", "SF"+(l.sf||7)+" · BW "+(l.bw_khz||125)+" KHZ · CR "+(l.cr||"4/5")+" · CRC ON"],
    ["SYNC / PAYLOAD", (l.sync_word||"0x1424")+" · 8B MARKER "+JSON.stringify(l.marker||"SIDEBAND")],
    ["STATE", (l.state||"IDLE")+" · MATCH "+(l.matches||0)+" · MISS "+(l.misses||0)+" · TO "+(l.timeouts||0)]
  ];
  var y=tiny?18:42,lh=tiny?16:36;
  rows.forEach(function(r,idx){
    ctx.fillStyle=css("--dim");ctx.font=(tiny?"9px":"11px")+" monospace";ctx.fillText(r[0],pad,y+idx*lh);
    ctx.fillStyle=idx===3?css("--hi"):css("--fg");ctx.font=(tiny?"10px":"14px")+" monospace";ctx.fillText(r[1],pad+(tiny?86:145),y+idx*lh);
  });
}
function drawAirSea(ctx,w,h,st){
  var a=st.airsea||{aircraft:0,vessels:0,frames:0,targets:[]},tiny=w<560;
  document.getElementById("freqVal").textContent="1090 / 162";
  document.getElementById("freqUnit").textContent="MHZ · AIR·SEA";
  var live=(a.frames||0)>0;
  document.getElementById("rinfo").innerHTML="<b>"+(live?"FRAME COUNTS":"NO FRAMES")+"</b> · "+(a.aircraft||0)+" AIR · "+(a.vessels||0)+" SEA<br/>"+(a.frames||0)+" VALID DF17/AIVDM FRAMES";
  var rad=Math.max(24,Math.floor(Math.min(tiny?w*0.40:w*0.26,h*0.41)));
  var cx=Math.round(tiny?w*0.5:Math.max(rad+28,w*0.30)),cy=Math.round(h*0.5);
  // Subtle trailing phosphor sweep wedge
  for(var t=0;t<6;t++){
    var a0=SWEEP_ANG-t*0.08,a1=a0-0.09;
    ctx.fillStyle="rgba(61,255,139,"+(0.11-t*0.017).toFixed(3)+")";
    ctx.beginPath();ctx.moveTo(cx,cy);ctx.arc(cx,cy,rad,a1,a0);ctx.closePath();ctx.fill();
  }
  [1,0.66,0.33].forEach(function(k){ctx.strokeStyle=css("--line");ctx.lineWidth=1;ctx.beginPath();ctx.arc(cx,cy,Math.round(rad*k),0,Math.PI*2);ctx.stroke();});
  ctx.strokeStyle=css("--line");ctx.beginPath();ctx.moveTo(cx-rad,cy);ctx.lineTo(cx+rad,cy);ctx.moveTo(cx,cy-rad);ctx.lineTo(cx,cy+rad);ctx.stroke();
  ctx.strokeStyle=css("--ok");ctx.lineWidth=1.5;ctx.beginPath();ctx.moveTo(cx,cy);ctx.lineTo(cx+Math.cos(SWEEP_ANG)*rad,cy+Math.sin(SWEEP_ANG)*rad);ctx.stroke();
  if(!tiny){ctx.fillStyle=css("--dim");ctx.font="10px monospace";ctx.fillText("N",cx-3,cy-rad-5);ctx.fillText("S",cx-3,cy+rad+12);ctx.fillText("E",cx+rad+5,cy+3);ctx.fillText("W",cx-rad-12,cy+3);}
  (a.targets||[]).forEach(function(t){
    var ang=((t.bearing_deg||0)-90)*Math.PI/180,rr=Math.min(0.92,Math.max(0.12,t.range_norm||0.5))*rad;
    var px=Math.round(cx+Math.cos(ang)*rr),py=Math.round(cy+Math.sin(ang)*rr);
    ctx.fillStyle=(t.kind==="sea")?css("--ok"):css("--hi");ctx.fillRect(px-3,py-3,6,6);
    if(!tiny){ctx.fillStyle=css("--fg");ctx.font="10px monospace";ctx.fillText(t.label||"",px+6,py+3);}
  });
  if(!tiny){
    var rx=cx+rad+36;
    if(rx<w-140){
      ctx.fillStyle=css("--dim");ctx.font="11px monospace";ctx.fillText(live?"MESSAGE TYPES":"NO MESSAGE COUNTS",rx,36);
      if(!(a.targets&&a.targets.length)){
        ctx.fillStyle=css("--dim");ctx.fillText("CONNECT USB RTL-SDR & PIPE:",rx,64);
        ctx.fillStyle=css("--fg");ctx.fillText("dump1090 --raw |",rx,84);
        ctx.fillText("python3 -m esp_sideband airsea adsb --push URL",rx,102);
        ctx.fillStyle=css("--dim");ctx.fillText("rtl_ais -L |",rx,130);
        ctx.fillStyle=css("--fg");ctx.fillText("python3 -m esp_sideband airsea ais --push URL",rx,148);
      }else{
        a.targets.slice(0,8).forEach(function(t,i){ctx.fillStyle=(t.kind==="sea")?css("--ok"):css("--hi");ctx.fillText((t.kind==="sea"?"SEA ":"AIR ")+(t.label||"--")+" · "+(t.detail||""),rx,62+i*22);});
      }
    }
  }
}
function draw(st){
  ST=st;
  var hot=Boolean((st.latest&&st.latest.motion)||st.busy_action);
  document.getElementById("dot").className=hot?"dot hot":"dot";
  var ev=st.latest?st.latest.events:0;if(ev>LAST_EV){bleep(660,50);LAST_EV=ev;}
  document.getElementById("mMarks").textContent=String((st.marks||[]).length).padStart(2,"0");
  var avail=st.available_actions||[];
  var ab=document.getElementById("actBtn");
  if(BAND==="subg"&&avail.indexOf("scan-subg")>=0){ab.style.display="inline-block";ab.textContent=st.busy_action==="scan-subg"?"BUSY":"SCAN";ab.className=st.busy_action==="scan-subg"?"btn hi":"btn";}
  else if(BAND==="24g"&&avail.indexOf("sweep-24g")>=0){ab.style.display="inline-block";ab.textContent=st.busy_action==="sweep-24g"?"BUSY":"SWEEP";ab.className=st.busy_action==="sweep-24g"?"btn hi":"btn";}
  else{ab.style.display="none";}
  document.getElementById("mSubgAct").textContent=avail.indexOf("scan-subg")>=0?"LIVE":"OFFLINE";
  document.getElementById("m24gAct").textContent=avail.indexOf("sweep-24g")>=0?"LIVE":"OFFLINE";
  var hw=document.getElementById("hwList");
  if(hw&&st.hardware){hw.innerHTML=st.hardware.map(function(x){return "<div class=hwrow><span>"+x.name+" · "+x.band+"</span><b class="+(x.status==="IDLE"?"idle":"")+">"+x.status+"</b></div>";}).join("");}
  var c=document.getElementById("scope"),ctx=c.getContext("2d");
  var dpr=window.devicePixelRatio||1,cw=Math.max(160,c.clientWidth),ch=Math.max(60,c.clientHeight);
  if(c.width!==Math.round(cw*dpr)||c.height!==Math.round(ch*dpr)){c.width=Math.round(cw*dpr);c.height=Math.round(ch*dpr);}
  ctx.setTransform(dpr,0,0,dpr,0,0);ctx.fillStyle=css("--bg");ctx.fillRect(0,0,cw,ch);
  document.getElementById("abBtn").style.display=(BAND==="24g"&&st.energy_active)?"inline-block":"none";
  if(BAND==="24g")draw24g(ctx,cw,ch,st);
  else if(BAND==="subg")drawSubg(ctx,cw,ch,st);
  else if(BAND==="csi")drawCsi(ctx,cw,ch,st);
  else if(BAND==="lora")drawLora(ctx,cw,ch,st);
  else drawAirSea(ctx,cw,ch,st);
  var fr=document.getElementById("feedRows"),items=(st.feed||[]).slice(0,4);
  fr.replaceChildren();
  if(!items.length)items=[{t:"--:--:--",band:"IDLE",freq:"--",metric:"NO EVENTS",tag:"RX"}];
  items.forEach(function(x){
    var row=document.createElement("div");row.className=x.tag==="REPLAY"?"row replay":"row";
    [["ts",x.t],["b",x.band],["",x.freq],["",x.metric],["tag",x.tag]].forEach(function(cell){
      var span=document.createElement("span");span.className=cell[0];span.textContent=cell[1];row.appendChild(span);
    });
    fr.appendChild(row);
  });
}
async function fetchState(){try{var r=await fetch("/api/state");draw(await r.json());}catch(e){}}
async function trigger(action,params){bleep(820,30);await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(Object.assign({action:action},params||{}))});}
function runBandAction(){if(BAND==="subg")trigger("scan-subg");else if(BAND==="24g")trigger("sweep-24g");}
async function markNow(){await trigger("mark",{label:BAND+"-mark"});}
function exportSnap(){var a=document.createElement("a");a.href="/api/bundle";a.download="esp-sideband.bundle.json";a.click();}
function connectSse(){
  fetchState();
  if(window.EventSource){
    var es=new EventSource("/events");
    es.onmessage=function(ev){try{draw(JSON.parse(ev.data));}catch(e){}};
    es.onerror=function(){es.close();setTimeout(connectSse,2000);};
  }else{setInterval(fetchState,400);}
}
document.getElementById("scope").addEventListener("click",function(e){if(!ST)return;var rect=this.getBoundingClientRect(),fx=(e.clientX-rect.left)/Math.max(1,rect.width);if(BAND==="24g"&&ST.energy_base){CUR=Math.max(0,Math.min(ST.energy_base.channels.length-1,Math.floor(fx*ST.energy_base.channels.length)));draw(ST);}else if(BAND==="subg"&&ST.subg_scan){CUR=Math.max(0,Math.min(ST.subg_scan.channels.length-1,Math.floor(fx*ST.subg_scan.channels.length)));draw(ST);}});
window.addEventListener("keydown",function(e){if(e.target.tagName==="INPUT")return;var k=e.key.toLowerCase();if(k==="escape"||k==="0"){toggleMenu();return;}if(k==="1")pickBand("24g");else if(k==="2")pickBand("subg");else if(k==="3")pickBand("csi");else if(k==="4")pickBand("lora");else if(k==="5")pickBand("airsea");else if(k==="r")runBandAction();else if(k==="arrowleft"){if(BAND==="24g"||BAND==="subg"){CUR=Math.max(0,CUR-1);if(ST)draw(ST);}else stepBand(-1);}else if(k==="arrowright"){if(BAND==="24g"&&ST&&ST.energy_base){CUR=Math.min(ST.energy_base.channels.length-1,CUR+1);draw(ST);}else if(BAND==="subg"&&ST&&ST.subg_scan){CUR=Math.min(ST.subg_scan.channels.length-1,CUR+1);draw(ST);}else stepBand(1);}else if(k==="m")markNow();else if(k==="t")nextTheme();else if(k==="s")toggleSfx();});
var params=new URLSearchParams(location.search);if(params.get("band"))setBand(params.get("band"));if(params.get("theme"))setThemeByName(params.get("theme"));if(params.get("menu")==="1")toggleMenu(true);
window.addEventListener("resize",function(){if(ST)draw(ST);});setInterval(function(){if(ST&&BAND==="airsea"){SWEEP_ANG=(SWEEP_ANG+0.07)%(Math.PI*2);draw(ST);}},50);connectSse();
</script></body></html>"""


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
            if path in ("/", "/index.html"):
                self._send(200, "text/html; charset=utf-8", HTML_PAGE)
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
