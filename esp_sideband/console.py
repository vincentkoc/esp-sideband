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
<html lang="en" data-theme="paper"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>ESP-SIDEBAND</title><style>
:root,[data-theme="paper"]{--bg:#f2eee3;--card:#faf7ee;--ink:#161614;--dim:#6e6a5e;--grid:#dcd6c4;--hi:#e64a19;--hi2:#2d6a4f;--shade1:#e5e0d0;--shade2:#bfb8a4;--shade3:#635f54;--shade4:#161614;}
[data-theme="dmg"]{--bg:#9bbc0f;--card:#cadc9f;--ink:#0f380f;--dim:#306230;--grid:#8bac0f;--hi:#0f380f;--hi2:#306230;--shade1:#9bbc0f;--shade2:#8bac0f;--shade3:#306230;--shade4:#0f380f;}
[data-theme="crt"]{--bg:#0e0c09;--card:#16120c;--ink:#ffb000;--dim:#9c6b08;--grid:#2d2210;--hi:#ff4d00;--hi2:#ffb000;--shade1:#22190c;--shade2:#5c3d08;--shade3:#b87a08;--shade4:#ffb000;}
*{box-sizing:border-box;border-radius:0}
body{margin:0;background:var(--bg);color:var(--ink);font:12px/1.4 ui-monospace,"SF Mono","Menlo","Consolas",monospace;font-variant-numeric:tabular-nums;-webkit-font-smoothing:none}
.wrap{max-width:1240px;margin:0 auto;padding:14px}
header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;background:var(--card);border:2px solid var(--ink);box-shadow:4px 4px 0 var(--ink);padding:10px 14px;margin-bottom:12px}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:14px;letter-spacing:1.4px}
.led{width:10px;height:10px;background:var(--hi2);border:2px solid var(--ink);display:inline-block}
.led.hot{background:var(--hi)}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.tag{border:2px solid var(--ink);padding:2px 8px;font-weight:700;font-size:11px;letter-spacing:.6px;background:var(--bg)}
.tag.inv{background:var(--ink);color:var(--card)}
.tag.hot{background:var(--hi);color:#fff;border-color:var(--ink)}
button{font:700 11px/1 inherit;letter-spacing:.6px;padding:5px 10px;border:2px solid var(--ink);background:var(--card);color:var(--ink);cursor:pointer;box-shadow:2px 2px 0 var(--ink)}
button:active{transform:translate(2px,2px);box-shadow:none}
button.pri{background:var(--ink);color:var(--card)}
button.on{background:var(--hi);color:#fff}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:900px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:2px solid var(--ink);box-shadow:4px 4px 0 var(--ink);padding:12px 14px}
.card.full{grid-column:1 / -1}
.head{display:flex;justify-content:space-between;align-items:baseline;gap:12px;border-bottom:2px solid var(--ink);padding-bottom:6px;margin-bottom:12px}
.head h2{margin:0;font-size:12px;letter-spacing:1.2px;text-transform:uppercase}
.meta{font-size:11px;color:var(--dim);white-space:nowrap}
canvas{width:100%;display:block;border:2px solid var(--ink);background:var(--bg);image-rendering:pixelated}
.subgrid{display:grid;grid-template-columns:1.55fr 1fr;gap:12px;margin-top:9px}
@media(max-width:760px){.subgrid{grid-template-columns:1fr}}
.meters{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin-top:9px}
@media(max-width:760px){.meters{grid-template-columns:repeat(2,1fr)}}
.cell{border:2px solid var(--ink);background:var(--bg);padding:6px 8px}
.cell .k{font-size:10px;color:var(--dim);letter-spacing:.8px;text-transform:uppercase}
.cell .v{font-size:15px;font-weight:700;margin-top:2px}
.cap{display:flex;justify-content:space-between;font-size:10px;color:var(--dim);margin-top:5px;letter-spacing:.5px}
</style></head><body><div class="wrap">
<header>
  <div class="brand"><span class="led" id="led"></span>ESP-SIDEBAND</div>
  <div class="bar">
    <span class="tag">RX-ONLY</span>
    <span class="tag" id="srcTag">--</span>
    <span class="tag" id="rateTag">0.0 HZ</span>
    <span class="tag inv" id="stateTag">WAIT</span>
    <button class="pri" onclick="markWalk()">+ MARK</button>
    <button id="sfxBtn" onclick="toggleSfx()">SFX OFF</button>
    <button onclick="setTheme('paper')">PAPER</button>
    <button onclick="setTheme('dmg')">DMG</button>
    <button onclick="setTheme('crt')">CRT</button>
  </div>
</header>
<div class="grid">
  <section class="card full">
    <div class="head"><h2>01 // THROUGH-WALL WI-FI CSI</h2><span class="meta" id="csiMeta">WAITING FOR STREAM</span></div>
    <canvas id="heatCanvas" width="960" height="124"></canvas>
    <div class="subgrid">
      <div><canvas id="traceCanvas" width="600" height="114"></canvas><div class="cap"><span>MOTION DISTANCE</span><span>DASH = THRESHOLD</span></div></div>
      <div><canvas id="cadCanvas" width="360" height="114"></canvas><div class="cap"><span>0.1 HZ</span><span>CADENCE FFT (WALK 0.8-2.5 HZ)</span><span>4.0 HZ</span></div></div>
    </div>
    <div class="meters">
      <div class="cell"><div class="k">EVENTS</div><div class="v" id="evCount">00</div></div>
      <div class="cell"><div class="k">THRESHOLD</div><div class="v" id="thrVal">--</div></div>
      <div class="cell"><div class="k">SCORE</div><div class="v" id="curScore">--</div></div>
      <div class="cell"><div class="k">CADENCE</div><div class="v" id="cadPeak">--</div></div>
      <div class="cell"><div class="k">MARKS</div><div class="v" id="markCount">00</div></div>
    </div>
  </section>
  <section class="card">
    <div class="head"><h2>02 // 2.4 GHZ CHANNELS</h2><span class="meta" id="eMeta">NO SWEEP</span></div>
    <canvas id="energyCanvas" width="540" height="172"></canvas>
    <div class="cap"><span>ZIGBEE 11-26</span><span>SOLID=BASE · ACCENT=ACTIVE</span></div>
  </section>
  <section class="card">
    <div class="head"><h2>03 // 433 MHZ SUB-G</h2><span class="meta" id="sMeta">NO SCAN</span></div>
    <canvas id="subgCanvas" width="540" height="172"></canvas>
    <div class="cap"><span id="sLo">432.80</span><span>CC1101 RSSI · PEAK / MEDIAN</span><span id="sHi">434.80</span></div>
  </section>
</div></div>
<script>
var SFX=false,LAST_EV=0,LAST_ST=null;
function css(v){return getComputedStyle(document.documentElement).getPropertyValue(v).trim();}
function setTheme(t){document.documentElement.setAttribute("data-theme",t);if(LAST_ST)render(LAST_ST);}
function bleep(hz,ms){if(!SFX)return;try{var a=new (window.AudioContext||window.webkitAudioContext)(),o=a.createOscillator(),g=a.createGain();o.type="square";o.frequency.value=hz;g.gain.value=0.05;o.connect(g);g.connect(a.destination);o.start();setTimeout(function(){o.stop();a.close();},ms);}catch(e){}}
function toggleSfx(){SFX=!SFX;var b=document.getElementById("sfxBtn");b.textContent=SFX?"SFX ON":"SFX OFF";b.className=SFX?"on":"";if(SFX)bleep(880,55);}
function drawGrid(ctx,w,h,nx,ny){
  ctx.strokeStyle=css("--grid");ctx.lineWidth=1;
  for(var i=1;i<nx;i++){var x=Math.round(i*w/nx)+0.5;ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,h);ctx.stroke();}
  for(var j=1;j<ny;j++){var y=Math.round(j*h/ny)+0.5;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke();}
}
function drawHeatmap(rows){
  var c=document.getElementById("heatCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle=css("--bg");ctx.fillRect(0,0,c.width,c.height);
  if(!rows||!rows.length){ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("NO CSI FRAMES",12,24);return;}
  var pal=[css("--bg"),css("--shade1"),css("--shade2"),css("--shade3"),css("--shade4"),css("--hi")];
  var cols=rows.length,nSub=26,cw=Math.floor(c.width/Math.max(cols,64)),ch=Math.floor(c.height/nSub);
  var ox=c.width-cols*cw;
  for(var x=0;x<cols;x++){
    var row=rows[x],step=Math.max(1,Math.floor(row.length/nSub));
    for(var y=0;y<nSub;y++){
      var v=row[Math.min(row.length-1,y*step)];
      var q=v<0.006?0:v<0.015?1:v<0.028?2:v<0.045?3:v<0.068?4:5;
      if(q===0)continue;
      ctx.fillStyle=pal[q];
      ctx.fillRect(ox+x*cw,c.height-(y+1)*ch,Math.max(1,cw-1),Math.max(1,ch-1));
    }
  }
}
function drawTrace(scores,thr){
  var c=document.getElementById("traceCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle=css("--bg");ctx.fillRect(0,0,c.width,c.height);
  drawGrid(ctx,c.width,c.height,8,4);
  if(!scores||!scores.length){ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("CALIBRATING (10S)",12,24);return;}
  var maxY=Math.max((thr||0.06)*2.1,0.08);scores.forEach(function(s){if(s.score>maxY)maxY=s.score*1.12;});
  var pad=10,w=c.width-20,h=c.height-20;
  function xAt(i){return Math.round(pad+(i/Math.max(1,scores.length-1))*w);}
  function yAt(v){return Math.round(pad+h-(v/maxY)*h);}
  scores.forEach(function(s,i){if(s.motion){ctx.fillStyle=css("--shade1");ctx.fillRect(xAt(i)-2,pad,4,h);}});
  if(thr){var yt=yAt(thr)+0.5;ctx.strokeStyle=css("--hi");ctx.lineWidth=2;ctx.setLineDash([6,4]);ctx.beginPath();ctx.moveTo(pad,yt);ctx.lineTo(pad+w,yt);ctx.stroke();ctx.setLineDash([]);}
  ctx.strokeStyle=css("--ink");ctx.lineWidth=2;ctx.beginPath();
  scores.forEach(function(s,i){var x=xAt(i),y=yAt(s.score);if(i===0)ctx.moveTo(x,y);else{ctx.lineTo(x,y);}});ctx.stroke();
}
function drawCadence(cad){
  var c=document.getElementById("cadCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle=css("--bg");ctx.fillRect(0,0,c.width,c.height);
  drawGrid(ctx,c.width,c.height,6,4);
  if(!cad||!cad.bins_hz||!cad.bins_hz.length){ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("FFT WARMUP",12,24);return;}
  var maxM=0.015;cad.mags.forEach(function(v){if(v>maxM)maxM=v*1.1;});
  var pad=12,w=c.width-24,h=c.height-24,n=cad.bins_hz.length,bw=Math.floor(w/n);
  var segH=6,gap=2;
  cad.bins_hz.forEach(function(hz,i){
    var bh=Math.round((cad.mags[i]/maxM)*h);
    var segs=Math.max(1,Math.floor(bh/(segH+gap)));
    var col=(hz>=0.8&&hz<=2.5)?css("--hi"):css("--ink");
    ctx.fillStyle=col;
    for(var s=0;s<segs;s++){ctx.fillRect(pad+i*bw,c.height-pad-(s+1)*(segH+gap),Math.max(3,bw-3),segH);}
  });
}
function drawEnergy(base,act){
  var c=document.getElementById("energyCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle=css("--bg");ctx.fillRect(0,0,c.width,c.height);
  drawGrid(ctx,c.width,c.height,8,4);
  if(!base||!base.channels){ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("LOAD --energy-json",12,24);return;}
  var chs=base.channels,padL=14,padR=14,padT=24,padB=22,w=c.width-padL-padR,h=c.height-padT-padB,slot=w/chs.length;
  [[0,4,"WIFI 1"],[5,9,"WIFI 6"],[10,14,"WIFI 11"]].forEach(function(b){
    var x0=Math.round(padL+b[0]*slot),x1=Math.round(padL+b[1]*slot)-2;
    ctx.strokeStyle=css("--dim");ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x0,16);ctx.lineTo(x0,12);ctx.lineTo(x1,12);ctx.lineTo(x1,16);ctx.stroke();
    ctx.fillStyle=css("--dim");ctx.font="10px monospace";ctx.fillText(b[2],x0+4,10);
  });
  var actMap={};if(act&&act.channels)act.channels.forEach(function(r){actMap[r.channel]=r;});
  var maxPct=35;chs.forEach(function(r){if(r.elevated_pct>maxPct)maxPct=r.elevated_pct*1.12;});
  if(act&&act.channels)act.channels.forEach(function(r){if(r.elevated_pct>maxPct)maxPct=r.elevated_pct*1.12;});
  chs.forEach(function(r,i){
    var x=Math.round(padL+i*slot+2),bw=act?Math.max(4,Math.floor(slot*0.38)):Math.max(6,Math.floor(slot*0.68));
    var bh=Math.round((r.elevated_pct/maxPct)*h);
    ctx.fillStyle=css("--ink");ctx.fillRect(x,padT+h-bh,bw,bh);
    if(act&&actMap[r.channel]){
      var ah=Math.round((actMap[r.channel].elevated_pct/maxPct)*h);
      ctx.fillStyle=css("--hi");ctx.fillRect(x+bw+1,padT+h-ah,bw,ah);
    }
    ctx.fillStyle=css("--ink");ctx.font="10px monospace";ctx.fillText(String(r.channel),x+1,c.height-6);
  });
  var clips=chs.reduce(function(a,r){return a+(r.clipped||0);},0);
  document.getElementById("eMeta").textContent="GAIN "+(base.gain_index!=null?base.gain_index:"?")+" · "+clips+" CLIP";
}
function drawSubg(scan){
  var c=document.getElementById("subgCanvas"),ctx=c.getContext("2d");
  ctx.fillStyle=css("--bg");ctx.fillRect(0,0,c.width,c.height);
  drawGrid(ctx,c.width,c.height,8,4);
  if(!scan||!scan.channels){ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("LOAD --subg-json",12,24);return;}
  var chs=scan.channels,pad=14,w=c.width-28,h=c.height-28,lo=-104,hi=-62;
  function yAt(v){return Math.round(pad+h-((Math.max(lo,Math.min(hi,v))-lo)/(hi-lo))*h);}
  function xAt(i){return Math.round(pad+(i/Math.max(1,chs.length-1))*w);}
  var yf=yAt(scan.band_median_dbm)+0.5;
  ctx.strokeStyle=css("--dim");ctx.lineWidth=1;ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(pad,yf);ctx.lineTo(pad+w,yf);ctx.stroke();ctx.setLineDash([]);
  ctx.fillStyle=css("--shade1");ctx.beginPath();
  chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.max);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});
  ctx.lineTo(xAt(chs.length-1),yf);ctx.lineTo(xAt(0),yf);ctx.closePath();ctx.fill();
  ctx.strokeStyle=css("--dim");ctx.lineWidth=2;ctx.beginPath();
  chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.median);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  ctx.strokeStyle=css("--ink");ctx.lineWidth=2;ctx.beginPath();
  chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.max);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  var top=(scan.top_peaks&&scan.top_peaks[0])||null;
  if(top){
    var ti=chs.findIndex(function(r){return r.mhz===top.mhz;});
    if(ti>=0){ctx.fillStyle=css("--hi");ctx.fillRect(xAt(ti)-3,yAt(top.max)-3,7,7);}
  }
  document.getElementById("sLo").textContent=chs[0].mhz.toFixed(2)+" MHZ";
  document.getElementById("sHi").textContent=chs[chs.length-1].mhz.toFixed(2)+" MHZ";
  document.getElementById("sMeta").textContent="FLOOR "+scan.band_median_dbm+" DBM"+(top?" · PK "+top.mhz+" ("+top.max+")":"");
}
function pad2(n){return n<10?"0"+n:String(n);}
function render(st){
  LAST_ST=st;
  document.getElementById("srcTag").textContent=String(st.source||"--").toUpperCase();
  document.getElementById("rateTag").textContent=(st.rate_hz||0).toFixed(1)+" HZ";
  var sp=document.getElementById("stateTag"),led=document.getElementById("led");
  if(!st.calibrated){sp.textContent="CAL";sp.className="tag";led.className="led";}
  else if(st.latest&&st.latest.motion){sp.textContent="MOTION";sp.className="tag hot";led.className="led hot";}
  else{sp.textContent="QUIET";sp.className="tag inv";led.className="led";}
  var ev=st.latest?st.latest.events:0;
  if(ev>LAST_EV){bleep(660,70);LAST_EV=ev;}
  document.getElementById("evCount").textContent=pad2(ev);
  document.getElementById("thrVal").textContent=st.threshold!=null?st.threshold.toFixed(4):"--";
  document.getElementById("curScore").textContent=st.latest?st.latest.score.toFixed(4):"--";
  document.getElementById("cadPeak").textContent=st.cadence?(st.cadence.peak_hz.toFixed(2)+" HZ"):"--";
  document.getElementById("markCount").textContent=pad2((st.marks||[]).length);
  document.getElementById("csiMeta").textContent=st.total_packets+" PKTS · "+(st.calibrated?"LOCKED":"WARMUP");
  drawHeatmap(st.heatmap);drawTrace(st.scores,st.threshold);drawCadence(st.cadence);
  drawEnergy(st.energy_base,st.energy_active);drawSubg(st.subg_scan);
}
async function poll(){try{var r=await fetch("/api/state");render(await r.json());}catch(e){}}
async function markWalk(){bleep(1040,45);await fetch("/api/mark",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({label:"walk-through"})});poll();}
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
