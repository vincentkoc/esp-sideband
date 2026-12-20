"""Unified live web console for ESP-Sideband (Through-Wall CSI Radar, 2.4 GHz map, 433 MHz band)."""
import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import queue
import threading
import time
import numpy as np

from . import motion


def cadence_spectrum(scores, sample_hz):
    """Compute 0.1..4.0 Hz cadence/Doppler magnitude spectrum from recent CSI motion scores."""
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
        band = "slow/breathing"
    elif 0.8 <= peak_hz <= 2.5:
        band = "walking/stride"
    else:
        band = "other-motion"
    return {
        "bins_hz": [round(float(x), 2) for x in f_sel[:32]],
        "mags": [round(float(x), 5) for x in m_sel[:32]],
        "peak_hz": round(peak_hz, 2),
        "peak_mag": round(peak_mag, 5),
        "band": band,
    }


class ConsoleState:
    """Thread-safe shared state for the live RF console (never stores MACs or raw payloads)."""
    def __init__(self, energy_base=None, energy_active=None, subg_scan=None, source_label="idle"):
        self.lock = threading.Lock()
        self.source_label = source_label
        self.energy_base = energy_base
        self.energy_active = energy_active
        self.subg_scan = subg_scan
        self.marks = []
        self.detector = motion.Detector()
        self.link_filter = motion.LinkFilter(lock_packets=25)
        self.heatmap = deque(maxlen=96)
        self.baseline_vec = None
        self.scores = deque(maxlen=160)
        self.raw_score_ring = deque(maxlen=64)
        self.total_packets = 0
        self.rate_hz = 0.0
        self.t0 = time.monotonic()
        self.subscribers = set()
        self.subg_events = deque(maxlen=20)

    def push_csi_line(self, line):
        pkt = motion.parse(line)
        if pkt is None:
            return None
        with self.lock:
            self.total_packets += 1
            elapsed = max(0.1, time.monotonic() - self.t0)
            self.rate_hz = round(self.total_packets / elapsed, 1)
            items = self.link_filter.feed(*pkt)
            latest = None
            for link, ts, vec in items:
                if self.baseline_vec is None:
                    self.baseline_vec = np.array(vec, dtype=np.float64)
                else:
                    v = np.array(vec, dtype=np.float64)
                    if len(v) == len(self.baseline_vec):
                        self.baseline_vec = 0.985 * self.baseline_vec + 0.015 * v
                        delta = np.abs(v - self.baseline_vec)
                        if len(delta) > 52:
                            idx = np.linspace(0, len(delta) - 1, 52).astype(int)
                            row = delta[idx]
                        else:
                            row = delta
                        self.heatmap.append([round(float(x), 4) for x in row])
                res = self.detector.feed(link, ts, vec)
                if res is not None:
                    self.scores.append(res)
                    self.raw_score_ring.append(res["score"])
                    latest = res
            return latest

    def add_mark(self, label="walk-through"):
        with self.lock:
            ms = self.scores[-1]["ms"] if self.scores else int((time.monotonic() - self.t0) * 1000)
            entry = {"ms": ms, "label": str(label)[:40], "wall_s": round(time.monotonic() - self.t0, 1)}
            self.marks.append(entry)
            return entry

    def snapshot(self):
        with self.lock:
            eff_hz = 10.0
            if len(self.scores) >= 10:
                dt_s = (self.scores[-1]["ms"] - self.scores[0]["ms"]) / 1000.0
                if dt_s > 0.2:
                    eff_hz = len(self.scores) / dt_s
            cad = cadence_spectrum(list(self.raw_score_ring), eff_hz)
            latest = self.scores[-1] if self.scores else None
            return {
                "source": self.source_label,
                "rx_only": True,
                "total_packets": self.total_packets,
                "rate_hz": self.rate_hz,
                "calibrated": self.detector.limit is not None,
                "threshold": round(self.detector.limit, 4) if self.detector.limit is not None else None,
                "latest": latest,
                "scores": list(self.scores),
                "heatmap": list(self.heatmap),
                "cadence": cad,
                "marks": list(self.marks),
                "energy_base": self.energy_base,
                "energy_active": self.energy_active,
                "subg_scan": self.subg_scan,
                "subg_events": list(self.subg_events),
            }


HTML_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>ESP-Sideband · Live RF Console</title><style>
:root{--bg:#0b1020;--panel:#121a2f;--border:#233154;--text:#e2e8f0;--muted:#94a3b8;--accent:#38bdf8;--warn:#f97316;--ok:#22c55e;--bad:#ef4444;}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,monospace}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;padding:12px 18px;border-bottom:1px solid var(--border);background:#0f172a}
.brand{font-weight:700;font-size:16px;letter-spacing:.4px}.brand span{color:var(--accent)}
.pills{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.pill{padding:3px 9px;border-radius:999px;font-size:12px;border:1px solid var(--border);background:#17223b;color:var(--text)}
.pill.ok{border-color:#166534;background:#052e16;color:#86efac}
.pill.motion{border-color:#9a3412;background:#431407;color:#fdba74;font-weight:700}
button{background:#1d4ed8;color:#fff;border:0;border-radius:6px;padding:6px 12px;font:600 12px inherit;cursor:pointer}
main{display:grid;grid-template-columns:1.25fr 1fr;gap:14px;padding:14px 18px;max-width:1400px;margin:0 auto}
@media(max-width:960px){main{grid-template-columns:1fr}}
.card{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.card h2{margin:0 0 8px;font-size:13px;text-transform:uppercase;letter-spacing:.7px;color:var(--muted);display:flex;justify-content:space-between}
canvas{width:100%;display:block;border-radius:6px;background:#070b16}
.grid2{display:grid;grid-template-columns:1.5fr 1fr;gap:10px;margin-top:10px}
.statrow{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-top:8px}
.statrow strong{color:var(--text)}
</style></head><body>
<header><div class="brand"><span>ESP-SIDEBAND</span> · Multi-Band Passive RF Console</div>
<div class="pills"><span class="pill ok">RX-ONLY</span><span class="pill" id="srcPill">source: --</span>
<span class="pill" id="ratePill">0.0 Hz</span><span class="pill" id="statePill">CALIBRATING</span>
<button id="markBtn" onclick="markWalk()">+ Mark Walk-Through</button></div></header>
<main>
<section class="card" style="grid-column:1 / -1">
<h2><span>Through-Wall Wi-Fi CSI Radar (52 Subcarriers)</span><span id="csiMeta">waiting for CSI...</span></h2>
<canvas id="heatCanvas" width="1100" height="190"></canvas>
<div class="grid2"><div><canvas id="traceCanvas" width="720" height="165"></canvas></div>
<div><canvas id="cadCanvas" width="420" height="165"></canvas></div></div>
<div class="statrow"><div>Events: <strong id="evCount">0</strong></div>
<div>Threshold: <strong id="thrVal">--</strong></div>
<div>Current score: <strong id="curScore">--</strong></div>
<div>Cadence peak: <strong id="cadPeak">--</strong></div>
<div>Ground-truth marks: <strong id="markCount">0</strong></div></div></section>
<section class="card"><h2><span>2.4 GHz Interference Map (Zigbee 11-26 · Wi-Fi 1/6/11)</span><span id="eMeta">--</span></h2>
<canvas id="energyCanvas" width="640" height="220"></canvas></section>
<section class="card"><h2><span>433 MHz Sub-GHz Band Survey (CC1101)</span><span id="sMeta">--</span></h2>
<canvas id="subgCanvas" width="540" height="220"></canvas></section>
</main><script>
function heatColor(v){
  var t=Math.max(0,Math.min(1,v/0.08));
  var r=Math.round(t<0.5?10+t*160:90+(t-0.5)*330);
  var g=Math.round(t<0.5?20+t*240:140+(t-0.5)*140);
  var b=Math.round(t<0.5?55+t*280:195-(t-0.5)*320);
  return "rgb("+Math.min(255,r)+","+Math.min(255,g)+","+Math.max(20,b)+")";
}
function drawHeatmap(rows){
  var c=document.getElementById("heatCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle="#070b16";ctx.fillRect(0,0,c.width,c.height);
  if(!rows||!rows.length){ctx.fillStyle="#64748b";ctx.fillText("No CSI subcarrier frames yet",16,30);return;}
  var cols=rows.length,nSub=rows[0].length||1,cw=c.width/Math.max(cols,60),ch=c.height/nSub;
  for(var x=0;x<cols;x++){var row=rows[x];for(var y=0;y<row.length;y++){
    ctx.fillStyle=heatColor(row[y]);ctx.fillRect(x*cw,c.height-(y+1)*ch,Math.ceil(cw)+1,Math.ceil(ch)+1);
  }}
}
function drawTrace(scores,thr){
  var c=document.getElementById("traceCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle="#070b16";ctx.fillRect(0,0,c.width,c.height);
  if(!scores||!scores.length){ctx.fillStyle="#64748b";ctx.fillText("Calibrating baseline (10s)...",12,24);return;}
  var maxY=Math.max((thr||0.06)*2.2,0.08);scores.forEach(function(s){if(s.score>maxY)maxY=s.score*1.1;});
  var pad=26,w=c.width-pad-10,h=c.height-28;
  function xAt(i){return pad+(i/Math.max(1,scores.length-1))*w;}
  function yAt(v){return 10+h-(v/maxY)*h;}
  scores.forEach(function(s,i){if(s.motion){ctx.fillStyle="rgba(249,115,22,0.22)";ctx.fillRect(xAt(i)-2,10,5,h);}});
  if(thr){var yt=yAt(thr);ctx.strokeStyle="#ef4444";ctx.setLineDash([5,4]);ctx.beginPath();ctx.moveTo(pad,yt);ctx.lineTo(pad+w,yt);ctx.stroke();ctx.setLineDash([]);}
  ctx.strokeStyle="#38bdf8";ctx.lineWidth=2;ctx.beginPath();
  scores.forEach(function(s,i){var x=xAt(i),y=yAt(s.score);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  ctx.fillStyle="#94a3b8";ctx.font="11px monospace";ctx.fillText("Motion Score vs Adaptive Threshold",pad+6,18);
}
function drawCadence(cad){
  var c=document.getElementById("cadCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle="#070b16";ctx.fillRect(0,0,c.width,c.height);
  if(!cad||!cad.bins_hz||!cad.bins_hz.length){ctx.fillStyle="#64748b";ctx.fillText("Waiting for cadence FFT...",12,24);return;}
  var maxM=0.015;cad.mags.forEach(function(v){if(v>maxM)maxM=v*1.1;});
  var pad=20,w=c.width-30,h=c.height-32,bw=w/cad.bins_hz.length;
  cad.bins_hz.forEach(function(hz,i){var bh=(cad.mags[i]/maxM)*h;
    ctx.fillStyle=(hz>=0.8&&hz<=2.5)?"#f97316":(hz>=0.15&&hz<=0.45)?"#22c55e":"#38bdf8";
    ctx.fillRect(pad+i*bw,12+h-bh,Math.max(2,bw-2),bh);});
  ctx.fillStyle="#94a3b8";ctx.font="11px monospace";
  ctx.fillText("Cadence FFT (0.1-4.0 Hz) peak "+cad.peak_hz+" Hz ("+cad.band+")",12,18);
}
function drawEnergy(base,act){
  var c=document.getElementById("energyCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle="#070b16";ctx.fillRect(0,0,c.width,c.height);
  if(!base||!base.channels){ctx.fillStyle="#64748b";ctx.fillText("Load 2.4 GHz sweep JSON (--energy-json)",16,30);return;}
  var chs=base.channels,pad=30,w=c.width-44,h=c.height-44,slot=w/chs.length;
  [[0,4,"rgba(59,130,246,.14)","Wi-Fi 1"],[5,9,"rgba(34,197,94,.14)","Wi-Fi 6"],[10,14,"rgba(239,68,68,.14)","Wi-Fi 11"]].forEach(function(b){
    ctx.fillStyle=b[2];ctx.fillRect(pad+b[0]*slot,14,(b[1]-b[0])*slot,h);ctx.fillStyle="#94a3b8";ctx.font="10px monospace";ctx.fillText(b[3],pad+b[0]*slot+6,26);});
  var actMap={};if(act&&act.channels)act.channels.forEach(function(r){actMap[r.channel]=r;});
  var maxPct=35;chs.forEach(function(r){if(r.elevated_pct>maxPct)maxPct=r.elevated_pct*1.1;});
  if(act&&act.channels)act.channels.forEach(function(r){if(r.elevated_pct>maxPct)maxPct=r.elevated_pct*1.1;});
  chs.forEach(function(r,i){var x=pad+i*slot+3,bh=(r.elevated_pct/maxPct)*(h-18);
    ctx.fillStyle="#3b82f6";ctx.fillRect(x,14+h-bh,act?slot*0.38:slot*0.72,bh);
    if(act&&actMap[r.channel]){var ah=(actMap[r.channel].elevated_pct/maxPct)*(h-18);ctx.fillStyle="#ef4444";ctx.fillRect(x+slot*0.4,14+h-ah,slot*0.38,ah);}
    ctx.fillStyle="#cbd5e1";ctx.font="10px monospace";ctx.fillText(String(r.channel),x+2,c.height-12);});
  var clips=chs.reduce(function(a,r){return a+(r.clipped||0);},0);
  document.getElementById("eMeta").textContent="gain="+(base.gain_index!=null?base.gain_index:"?")+" · "+clips+" clipped"+(act?" · blue=base red=active":"");
}
function drawSubg(scan){
  var c=document.getElementById("subgCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle="#070b16";ctx.fillRect(0,0,c.width,c.height);
  if(!scan||!scan.channels){ctx.fillStyle="#64748b";ctx.fillText("Load CC1101 scan JSON (--subg-json)",16,30);return;}
  var chs=scan.channels,pad=36,w=c.width-50,h=c.height-42,lo=-105,hi=-60;
  function yAt(v){return 14+h-((Math.max(lo,Math.min(hi,v))-lo)/(hi-lo))*h;}
  function xAt(i){return pad+(i/Math.max(1,chs.length-1))*w;}
  var yf=yAt(scan.band_median_dbm);ctx.strokeStyle="#475569";ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(pad,yf);ctx.lineTo(pad+w,yf);ctx.stroke();ctx.setLineDash([]);
  ctx.strokeStyle="#38bdf8";ctx.lineWidth=1.5;ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.median);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  ctx.strokeStyle="#f97316";ctx.lineWidth=1.8;ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.max);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  ctx.fillStyle="#94a3b8";ctx.font="10px monospace";ctx.fillText(chs[0].mhz.toFixed(2)+" MHz",pad,c.height-10);ctx.fillText(chs[chs.length-1].mhz.toFixed(2)+" MHz",pad+w-64,c.height-10);
  var top=(scan.top_peaks&&scan.top_peaks[0])||null;
  document.getElementById("sMeta").textContent="floor "+scan.band_median_dbm+" dBm"+(top?" · peak "+top.mhz+" MHz ("+top.max+" dBm)":"");
}
function render(st){
  document.getElementById("srcPill").textContent="source: "+st.source;
  document.getElementById("ratePill").textContent=(st.rate_hz||0).toFixed(1)+" Hz";
  var sp=document.getElementById("statePill");
  if(!st.calibrated){sp.textContent="CALIBRATING";sp.className="pill";}
  else if(st.latest&&st.latest.motion){sp.textContent="MOVEMENT";sp.className="pill motion";}
  else{sp.textContent="QUIET";sp.className="pill ok";}
  document.getElementById("evCount").textContent=st.latest?st.latest.events:0;
  document.getElementById("thrVal").textContent=st.threshold!=null?st.threshold:"--";
  document.getElementById("curScore").textContent=st.latest?st.latest.score.toFixed(4):"--";
  document.getElementById("cadPeak").textContent=st.cadence?(st.cadence.peak_hz+" Hz ("+st.cadence.band+")"):"--";
  document.getElementById("markCount").textContent=(st.marks||[]).length;
  document.getElementById("csiMeta").textContent=st.total_packets+" packets · "+(st.calibrated?"locked":"warming up");
  drawHeatmap(st.heatmap);drawTrace(st.scores,st.threshold);drawCadence(st.cadence);
  drawEnergy(st.energy_base,st.energy_active);drawSubg(st.subg_scan);
}
async function poll(){try{var r=await fetch("/api/state");render(await r.json());}catch(e){}}
async function markWalk(){await fetch("/api/mark",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({label:"walk-through"})});poll();}
poll();setInterval(poll,350);
</script></body></html>"""


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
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

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, "text/html; charset=utf-8", HTML_PAGE)
            elif self.path == "/api/state":
                self._send(200, "application/json", json.dumps(state.snapshot(), allow_nan=False))
            else:
                self._send(404, "application/json", '{"error":"not found"}')

        def do_POST(self):
            if self.path == "/api/mark":
                length = min(int(self.headers.get("Content-Length", "0") or 0), 1024)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except ValueError:
                    body = {}
                entry = state.add_mark(body.get("label", "walk-through"))
                self._send(200, "application/json", json.dumps(entry))
            else:
                self._send(404, "application/json", '{"error":"not found"}')
    return Handler


def generate_demo_stream(state, stop_event, step_s=0.05):
    """Feed a realistic synthetic through-wall CSI stream (calibration + periodic 1.45 Hz walks)."""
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


def start_server(state, host="127.0.0.1", port=8765):
    return ThreadingHTTPServer((host, port), make_handler(state))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo", action="store_true", help="stream synthetic through-wall CSI demo data")
    ap.add_argument("--replay-csi", type=Path, help="replay a local C6 CSI CSV file")
    ap.add_argument("--csi-port", help="bound C6 USB-serial port running esp_sideband_c6_csi")
    ap.add_argument("--location", help="USB location for --csi-port")
    ap.add_argument("--serial-sha256", help="USB serial SHA-256 for --csi-port")
    ap.add_argument("--channel", type=int, help="Wi-Fi channel 1..13 for --csi-port")
    ap.add_argument("--energy-json", type=Path, help="load baseline 2.4 GHz sweep JSON")
    ap.add_argument("--energy-active-json", type=Path, help="optional active A/B 2.4 GHz sweep JSON")
    ap.add_argument("--subg-json", type=Path, help="load CC1101 433 MHz band survey JSON")
    args = ap.parse_args(argv)
    energy_base = json.loads(args.energy_json.read_text()) if args.energy_json else None
    energy_act = json.loads(args.energy_active_json.read_text()) if args.energy_active_json else None
    subg_scan = json.loads(args.subg_json.read_text()) if args.subg_json else None
    label = "live-c6-csi" if args.csi_port else ("demo-csi" if args.demo else (args.replay_csi.name if args.replay_csi else "static"))
    state = ConsoleState(energy_base=energy_base, energy_active=energy_act,
                         subg_scan=subg_scan, source_label=label)
    stop = threading.Event()
    if args.csi_port:
        from . import sweep
        import serial, subprocess
        if not (args.location and args.serial_sha256):
            ap.error("--csi-port requires --location and --serial-sha256")
        sweep.check_binding(args.csi_port, args.location, args.serial_sha256)
        busy = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", args.csi_port,
                               args.csi_port.replace("/cu.", "/tty.")], capture_output=True, timeout=5)
        if busy.returncode != 1 or busy.stdout or busy.stderr:
            ap.error("port busy or unavailable")
        def live_serial():
            with serial.Serial(args.csi_port, 115200, timeout=1.0, write_timeout=1.0, exclusive=True) as ser:
                sweep.check_binding(args.csi_port, args.location, args.serial_sha256)
                ser.write(b"PING\n"); ser.flush()
                if args.channel:
                    ser.write(f"CH {args.channel}\n".encode()); ser.flush()
                while not stop.is_set():
                    raw = ser.readline(16385)
                    if raw:
                        try: state.push_csi_line(raw.decode("ascii", errors="ignore"))
                        except ValueError: pass
        threading.Thread(target=live_serial, daemon=True).start()
    elif args.demo:
        threading.Thread(target=generate_demo_stream, args=(state, stop, 0.05), daemon=True).start()
    elif args.replay_csi:
        def replay():
            for line in args.replay_csi.read_text().splitlines():
                if stop.is_set():
                    break
                state.push_csi_line(line + "\n")
                time.sleep(0.03)
        threading.Thread(target=replay, daemon=True).start()
    server = start_server(state, args.host, args.port)
    addr, bound_port = server.server_address
    print(f"ESP-Sideband console listening on http://{addr}:{bound_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
