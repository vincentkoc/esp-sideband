"""Single-screen dark-OLED radio console for ESP-Sideband (desktop & pocket screens)."""
import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import subprocess
import threading
import time
import numpy as np

from . import motion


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
    """Thread-safe radio state with one unified event feed (never stores MACs or raw payloads)."""
    def __init__(self, energy_base=None, energy_active=None, subg_scan=None, source_label="idle"):
        self.lock = threading.Lock()
        self.source_label = source_label
        self.energy_base = energy_base
        self.energy_active = energy_active
        self.subg_scan = subg_scan
        self.marks = []
        self.feed = deque(maxlen=40)
        self.detector = motion.Detector()
        self.link_filter = motion.LinkFilter(lock_packets=25)
        self.heatmap = deque(maxlen=96)
        self.baseline_vec = None
        self.scores = deque(maxlen=160)
        self.raw_score_ring = deque(maxlen=64)
        self.total_packets = 0
        self.rate_hz = 0.0
        self.t0 = time.monotonic()
        self._last_motion = False
        self._seed_feed()

    def _log(self, band, freq, metric, tag):
        self.feed.appendleft({
            "t": time.strftime("%H:%M:%S"),
            "band": band,
            "freq": freq,
            "metric": metric,
            "tag": tag,
        })

    def _seed_feed(self):
        if self.subg_scan and self.subg_scan.get("top_peaks"):
            pk = self.subg_scan["top_peaks"][0]
            self._log("SUB-G", f"{pk['mhz']:.3f} MHz", f"{pk['max']:.1f} dBm", "PEAK")
        if self.energy_base and self.energy_base.get("channels"):
            top = max(self.energy_base["channels"], key=lambda r: r["elevated_pct"])
            self._log("2.4G", f"{top['mhz']}.000 MHz", f"CH{top['channel']} {top['elevated_pct']:.1f}%", top.get("wifi", "BUSY").upper())
        if self.energy_active and self.energy_active.get("channels"):
            top_a = max(self.energy_active["channels"], key=lambda r: r["elevated_pct"])
            self._log("2.4G", f"{top_a['mhz']}.000 MHz", f"CH{top_a['channel']} {top_a['elevated_pct']:.1f}%", "ACTIVE")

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
                        self._log("CSI", "2462.000 MHz", f"DIST {res['score']:.3f}", f"EV#{res['events']:02d}")
                    self._last_motion = bool(res["motion"])
            return latest

    def add_mark(self, label="mark"):
        with self.lock:
            ms = self.scores[-1]["ms"] if self.scores else int((time.monotonic() - self.t0) * 1000)
            entry = {"ms": ms, "label": str(label)[:32], "wall_s": round(time.monotonic() - self.t0, 1)}
            self.marks.append(entry)
            self._log("MARK", f"{entry['wall_s']:.1f}s", entry["label"].upper(), f"#{len(self.marks):02d}")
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
                "feed": list(self.feed)[:6],
                "energy_base": self.energy_base,
                "energy_active": self.energy_active,
                "subg_scan": self.subg_scan,
            }


HTML_PAGE = """<!doctype html>
<html lang="en" data-theme="oled"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>ESP-SIDEBAND</title><style>
:root,[data-theme="oled"]{--bg:#000000;--fg:#e8ece8;--dim:#5b6460;--line:#1b201e;--hi:#ff6b00;--ok:#38e07b;--p1:#0f1412;--p2:#26322d;--p3:#597367;--p4:#c8d8cf;}
[data-theme="amber"]{--bg:#000000;--fg:#ffb000;--dim:#7d5500;--line:#261a00;--hi:#ff4500;--ok:#ffb000;--p1:#171000;--p2:#402b00;--p3:#996800;--p4:#ffb000;}
[data-theme="flipper"]{--bg:#000000;--fg:#ff8200;--dim:#7c3e00;--line:#261300;--hi:#ffd000;--ok:#ff8200;--p1:#1a0d00;--p2:#4d2600;--p3:#b35900;--p4:#ff8200;}
[data-theme="dmg"]{--bg:#cadc9f;--fg:#0f380f;--dim:#306230;--line:#8bac0f;--hi:#0f380f;--ok:#306230;--p1:#9bbc0f;--p2:#8bac0f;--p3:#306230;--p4:#0f380f;}
[data-theme="paper"]{--bg:#f4f1e8;--fg:#141412;--dim:#706c60;--line:#d6d0c0;--hi:#e04416;--ok:#1f6f4a;--p1:#e7e2d3;--p2:#c5beaa;--p3:#6b6659;--p4:#141412;}
*{box-sizing:border-box;border-radius:0}
html,body{height:100%;margin:0;background:var(--bg);color:var(--fg);font:12px/1.35 ui-monospace,"SF Mono","Menlo","Consolas",monospace;font-variant-numeric:tabular-nums}
.app{display:grid;grid-template-rows:auto auto 1fr auto;height:100vh;max-width:1180px;margin:0 auto;padding:12px 16px;gap:10px}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:1px solid var(--line);padding-bottom:8px}
.id{display:flex;align-items:center;gap:8px;font-weight:700;letter-spacing:1.6px;font-size:12px}
.dot{width:7px;height:7px;background:var(--ok);display:inline-block}
.dot.hot{background:var(--hi)}
.bands{display:flex;gap:2px;flex-wrap:wrap}
.tab{background:none;border:1px solid transparent;color:var(--dim);font:700 11px/1 inherit;letter-spacing:.9px;padding:5px 9px;cursor:pointer}
.tab:hover{color:var(--fg)}
.tab.on{color:var(--bg);background:var(--fg);border-color:var(--fg)}
.ctl{display:flex;gap:6px;align-items:center}
.btn{background:none;border:1px solid var(--line);color:var(--dim);font:700 10px/1 inherit;letter-spacing:.8px;padding:5px 8px;cursor:pointer}
.btn:hover,.btn.on{color:var(--fg);border-color:var(--fg)}
.btn.hi{color:var(--hi);border-color:var(--hi)}
.tuner{display:flex;align-items:baseline;justify-content:space-between;gap:12px;padding:2px 0}
.freq{font-size:34px;font-weight:700;letter-spacing:1px;line-height:1}
.freq small{font-size:13px;font-weight:600;color:var(--dim);margin-left:6px;letter-spacing:1.2px}
.rinfo{text-align:right;font-size:11px;color:var(--dim);letter-spacing:.6px;line-height:1.5}
.rinfo b{color:var(--fg)}
.rinfo .hot{color:var(--hi)}
.stage{position:relative;min-height:0;border-top:1px solid var(--line);border-bottom:1px solid var(--line);display:flex;flex-direction:column}
canvas{width:100%;height:100%;display:block;image-rendering:pixelated}
.feed{display:grid;grid-template-columns:1fr auto;gap:12px;align-items:end;padding-top:2px}
.rows{display:flex;flex-direction:column;gap:3px;min-height:52px}
.row{display:grid;grid-template-columns:64px 54px 104px 1fr auto;gap:10px;font-size:11px;color:var(--dim)}
.row:first-child{color:var(--fg)}
.row .b{color:var(--hi);font-weight:700}
.row .tag{color:var(--fg);letter-spacing:.6px}
.keys{font-size:10px;color:var(--dim);letter-spacing:.7px;white-space:nowrap}
@media(max-width:560px){.app{padding:6px 8px;gap:4px}.top{gap:6px;padding-bottom:5px}.freq{font-size:18px}.freq small{font-size:10px}.rinfo,.keys,.id span.name,#sfxBtn,#abBtn{display:none}.tab{padding:3px 5px;font-size:10px;letter-spacing:.3px}.btn{padding:3px 5px;font-size:9px}.rows{min-height:26px;gap:1px}.row{grid-template-columns:42px 84px 1fr;gap:6px;font-size:10px}.row:nth-child(n+3),.row .ts,.row .tag{display:none}}
</style></head><body><div class="app">
<header class="top">
  <div class="id"><span class="dot" id="dot"></span><span class="name">ESP-SIDEBAND</span></div>
  <nav class="bands" id="bands">
    <button class="tab on" data-b="24g" onclick="setBand('24g')">1 2.4G</button>
    <button class="tab" data-b="subg" onclick="setBand('subg')">2 SUB-G</button>
    <button class="tab" data-b="csi" onclick="setBand('csi')">3 CSI</button>
    <button class="tab" data-b="lora" onclick="setBand('lora')">4 LORA</button>
    <button class="tab" data-b="airsea" onclick="setBand('airsea')">5 AIR·SEA</button>
  </nav>
  <div class="ctl">
    <button class="btn" id="abBtn" onclick="toggleAB()">A/B</button>
    <button class="btn" onclick="markNow()">MARK</button>
    <button class="btn" id="sfxBtn" onclick="toggleSfx()">SFX</button>
    <button class="btn" id="thmBtn" onclick="nextTheme()">OLED</button>
  </div>
</header>
<section class="tuner">
  <div class="freq"><span id="freqVal">2462.000</span><small id="freqUnit">MHZ</small></div>
  <div class="rinfo" id="rinfo"><b>RX-ONLY</b> · PASSIVE<br/>READY</div>
</section>
<section class="stage"><canvas id="scope" width="1080" height="440"></canvas></section>
<footer class="feed">
  <div class="rows" id="feedRows"></div>
  <div class="keys">[1-5] BAND · [M] MARK · [T] THEME · [S] SFX</div>
</footer>
</div><script>
var THEMES=["oled","amber","flipper","dmg","paper"],TI=0,BAND="24g",SHOW_AB=true,SFX=false,LAST_EV=0,ST=null;
function css(v){return getComputedStyle(document.documentElement).getPropertyValue(v).trim();}
function bleep(hz,ms){if(!SFX)return;try{var a=new(window.AudioContext||window.webkitAudioContext)(),o=a.createOscillator(),g=a.createGain();o.type="square";o.frequency.value=hz;g.gain.value=0.04;o.connect(g);g.connect(a.destination);o.start();setTimeout(function(){o.stop();a.close();},ms);}catch(e){}}
function nextTheme(){TI=(TI+1)%THEMES.length;var t=THEMES[TI];document.documentElement.setAttribute("data-theme",t);document.getElementById("thmBtn").textContent=t.toUpperCase();bleep(740,35);if(ST)draw(ST);}
function toggleSfx(){SFX=!SFX;var b=document.getElementById("sfxBtn");b.className=SFX?"btn hi":"btn";if(SFX)bleep(880,45);}
function toggleAB(){SHOW_AB=!SHOW_AB;var b=document.getElementById("abBtn");b.className=SHOW_AB?"btn on":"btn";if(ST)draw(ST);}
function setBand(b){BAND=b;document.querySelectorAll(".tab").forEach(function(el){el.className=el.getAttribute("data-b")===b?"tab on":"tab";});bleep(520,25);if(ST)draw(ST);}
function grid(ctx,w,h,nx,ny){ctx.strokeStyle=css("--line");ctx.lineWidth=1;for(var i=1;i<nx;i++){var x=Math.round(i*w/nx)+0.5;ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,h);ctx.stroke();}for(var j=1;j<ny;j++){var y=Math.round(j*h/ny)+0.5;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke();}}
function draw24g(ctx,w,h,st){
  var base=st.energy_base,act=SHOW_AB?st.energy_active:null;
  document.getElementById("freqVal").textContent="2405–2480";
  document.getElementById("freqUnit").textContent="MHZ · 2.4G";
  if(!base||!base.channels){document.getElementById("rinfo").innerHTML="<b>RX-ONLY</b> · C6 ESP-SDR<br/>NO SWEEP LOADED";ctx.fillStyle=css("--dim");ctx.font="13px monospace";ctx.fillText("NO 2.4 GHZ SWEEP LOADED (--energy-json)",20,36);return;}
  var chs=base.channels,clips=chs.reduce(function(a,r){return a+(r.clipped||0);},0);
  document.getElementById("rinfo").innerHTML="<b>RX-ONLY</b> · C6 GAIN "+(base.gain_index!=null?base.gain_index:"?")+" · "+clips+" CLIP<br/>"+(act?"BASE (FG) VS ACTIVE (HI)":"BASELINE 16-US WINDOWS");
  var pL=34,pR=20,pT=34,pB=34,pw=w-pL-pR,ph=h-pT-pB,slot=pw/chs.length;
  grid(ctx,w,h,16,5);
  [[0,4,"WIFI 1"],[5,9,"WIFI 6"],[10,14,"WIFI 11"]].forEach(function(b){
    var x0=Math.round(pL+b[0]*slot),x1=Math.round(pL+b[1]*slot)-4;
    ctx.strokeStyle=css("--dim");ctx.beginPath();ctx.moveTo(x0,24);ctx.lineTo(x0,18);ctx.lineTo(x1,18);ctx.lineTo(x1,24);ctx.stroke();
    ctx.fillStyle=css("--dim");ctx.font="11px monospace";ctx.fillText(b[2],x0+6,14);
  });
  var actMap={};if(act&&act.channels)act.channels.forEach(function(r){actMap[r.channel]=r;});
  var maxP=35;chs.forEach(function(r){if(r.elevated_pct>maxP)maxP=r.elevated_pct*1.12;});
  if(act&&act.channels)act.channels.forEach(function(r){if(r.elevated_pct>maxP)maxP=r.elevated_pct*1.12;});
  var seg=6,gap=2;
  chs.forEach(function(r,i){
    var x=Math.round(pL+i*slot+5),bw=act?Math.max(8,Math.floor(slot*0.36)):Math.max(12,Math.floor(slot*0.66));
    var bh=Math.round((r.elevated_pct/maxP)*ph),nseg=Math.max(r.elevated_pct>0?1:0,Math.floor(bh/(seg+gap)));
    ctx.fillStyle=css("--fg");
    for(var s=0;s<nseg;s++)ctx.fillRect(x,pT+ph-(s+1)*(seg+gap),bw,seg);
    if(act&&actMap[r.channel]){
      var ap=actMap[r.channel].elevated_pct,ah=Math.round((ap/maxP)*ph),aseg=Math.max(ap>0?1:0,Math.floor(ah/(seg+gap)));
      ctx.fillStyle=css("--hi");
      for(var s=0;s<aseg;s++)ctx.fillRect(x+bw+3,pT+ph-(s+1)*(seg+gap),bw,seg);
    }
    ctx.fillStyle=css("--dim");ctx.font="11px monospace";ctx.fillText(String(r.channel),x+2,h-12);
  });
}
function drawSubg(ctx,w,h,st){
  var scan=st.subg_scan;
  var top=(scan&&scan.top_peaks&&scan.top_peaks[0])||null;
  document.getElementById("freqVal").textContent=top?top.mhz.toFixed(3):"433.920";
  document.getElementById("freqUnit").textContent="MHZ · SUB-G";
  if(!scan||!scan.channels){document.getElementById("rinfo").innerHTML="<b>RX-ONLY</b> · CC1101<br/>NO BAND SCAN";ctx.fillStyle=css("--dim");ctx.font="13px monospace";ctx.fillText("NO 433 MHZ SCAN LOADED (--subg-json)",20,36);return;}
  document.getElementById("rinfo").innerHTML="<b>RX-ONLY</b> · CC1101 FLOOR "+scan.band_median_dbm+" DBM<br/>PEAK "+(top?(top.mhz.toFixed(2)+" MHZ · <span class=hot>"+top.max+" DBM</span>"):"--");
  grid(ctx,w,h,10,5);
  var chs=scan.channels,pL=42,pR=20,pT=24,pB=32,pw=w-pL-pR,ph=h-pT-pB,lo=-104,hi=-60;
  function xAt(i){return Math.round(pL+(i/Math.max(1,chs.length-1))*pw);}
  function yAt(v){return Math.round(pT+ph-((Math.max(lo,Math.min(hi,v))-lo)/(hi-lo))*ph);}
  var yf=yAt(scan.band_median_dbm)+0.5;
  ctx.strokeStyle=css("--dim");ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(pL,yf);ctx.lineTo(pL+pw,yf);ctx.stroke();ctx.setLineDash([]);
  var ismIdx=chs.findIndex(function(r){return Math.abs(r.mhz-433.92)<=0.03;});
  if(ismIdx>=0){var xi=xAt(ismIdx)+0.5;ctx.strokeStyle=css("--line");ctx.beginPath();ctx.moveTo(xi,pT);ctx.lineTo(xi,pT+ph);ctx.stroke();ctx.fillStyle=css("--dim");ctx.font="10px monospace";ctx.fillText("433.92 ISM",xi+5,pT+12);}
  ctx.fillStyle=css("--p1");ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.max);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.lineTo(xAt(chs.length-1),yf);ctx.lineTo(xAt(0),yf);ctx.closePath();ctx.fill();
  ctx.strokeStyle=css("--dim");ctx.lineWidth=1.5;ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.median);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  ctx.strokeStyle=css("--fg");ctx.lineWidth=2;ctx.beginPath();chs.forEach(function(r,i){var x=xAt(i),y=yAt(r.max);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
  if(top){var ti=chs.findIndex(function(r){return r.mhz===top.mhz;});if(ti>=0){ctx.fillStyle=css("--hi");ctx.fillRect(xAt(ti)-3,yAt(top.max)-3,7,7);}}
  ctx.fillStyle=css("--dim");ctx.font="11px monospace";
  ctx.fillText(chs[0].mhz.toFixed(2)+" MHZ",pL,h-10);
  ctx.fillText(chs[chs.length-1].mhz.toFixed(2)+" MHZ",pL+pw-74,h-10);
  ctx.fillText("-60",6,pT+8);ctx.fillText("-104",4,pT+ph);
}
function drawCsi(ctx,w,h,st){
  document.getElementById("freqVal").textContent="2462.000";
  document.getElementById("freqUnit").textContent="MHZ · CH11 CSI";
  var stateTxt=!st.calibrated?"CALIBRATING":(st.latest&&st.latest.motion?"<span class=hot>MOTION</span>":"QUIET");
  document.getElementById("rinfo").innerHTML="<b>"+stateTxt+"</b> · "+(st.rate_hz||0).toFixed(1)+" HZ · "+st.total_packets+" PKTS<br/>THR "+(st.threshold!=null?st.threshold.toFixed(4):"--")+" · EV "+(st.latest?st.latest.events:0);
  var split=Math.round(h*0.56);
  var rows=st.heatmap||[],pal=[css("--bg"),css("--p1"),css("--p2"),css("--p3"),css("--p4"),css("--hi")];
  if(rows.length){
    var cols=rows.length,nSub=rows[0].length||1,cw=Math.max(3,Math.floor(w/Math.max(cols,72))),ch=Math.max(2,Math.floor((split-10)/nSub));
    var ox=w-cols*cw;
    for(var x=0;x<cols;x++){var row=rows[x];for(var y=0;y<row.length;y++){
      var v=row[y],q=v<0.006?0:v<0.015?1:v<0.028?2:v<0.045?3:v<0.068?4:5;if(q===0)continue;
      ctx.fillStyle=pal[q];ctx.fillRect(ox+x*cw,split-6-(y+1)*ch,Math.max(1,cw-1),Math.max(1,ch-1));
    }}
  }
  ctx.strokeStyle=css("--line");ctx.beginPath();ctx.moveTo(0,split+0.5);ctx.lineTo(w,split+0.5);ctx.stroke();
  var scores=st.scores||[],thr=st.threshold;
  if(!scores.length){ctx.fillStyle=css("--dim");ctx.font="12px monospace";ctx.fillText("WAITING FOR CSI STREAM",18,split+28);return;}
  var pL=16,pR=16,pT=split+14,pB=16,pw=w-pL-pR,ph=h-pT-pB;
  var maxY=Math.max((thr||0.06)*2.1,0.08);scores.forEach(function(s){if(s.score>maxY)maxY=s.score*1.12;});
  function xAt(i){return Math.round(pL+(i/Math.max(1,scores.length-1))*pw);}
  function yAt(v){return Math.round(pT+ph-(v/maxY)*ph);}
  scores.forEach(function(s,i){if(s.motion){ctx.fillStyle=css("--p1");ctx.fillRect(xAt(i)-2,pT,4,ph);}});
  if(thr){var yt=yAt(thr)+0.5;ctx.strokeStyle=css("--hi");ctx.lineWidth=1.5;ctx.setLineDash([5,4]);ctx.beginPath();ctx.moveTo(pL,yt);ctx.lineTo(pL+pw,yt);ctx.stroke();ctx.setLineDash([]);}
  ctx.strokeStyle=css("--fg");ctx.lineWidth=2;ctx.beginPath();scores.forEach(function(s,i){var x=xAt(i),y=yAt(s.score);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});ctx.stroke();
}
function drawStandby(ctx,w,h,freq,unit,line1,line2,msg){
  document.getElementById("freqVal").textContent=freq;
  document.getElementById("freqUnit").textContent=unit;
  document.getElementById("rinfo").innerHTML="<b>"+line1+"</b><br/>"+line2;
  grid(ctx,w,h,10,5);
  ctx.fillStyle=css("--dim");ctx.font="13px monospace";ctx.fillText(msg,24,Math.round(h/2));
}
function draw(st){
  ST=st;
  var hot=Boolean(st.latest&&st.latest.motion);
  document.getElementById("dot").className=hot?"dot hot":"dot";
  var ev=st.latest?st.latest.events:0;if(ev>LAST_EV){bleep(660,55);LAST_EV=ev;}
  var c=document.getElementById("scope"),ctx=c.getContext("2d");
  var dpr=window.devicePixelRatio||1,cw=Math.max(200,c.clientWidth),ch=Math.max(90,c.clientHeight);
  if(c.width!==Math.round(cw*dpr)||c.height!==Math.round(ch*dpr)){c.width=Math.round(cw*dpr);c.height=Math.round(ch*dpr);}
  ctx.setTransform(dpr,0,0,dpr,0,0);ctx.fillStyle=css("--bg");ctx.fillRect(0,0,cw,ch);
  document.getElementById("abBtn").style.display=(BAND==="24g"&&st.energy_active)?"inline-block":"none";
  if(BAND==="24g")draw24g(ctx,cw,ch,st);
  else if(BAND==="subg")drawSubg(ctx,cw,ch,st);
  else if(BAND==="csi")drawCsi(ctx,cw,ch,st);
  else if(BAND==="lora")drawStandby(ctx,cw,ch,"915.000","MHZ · LORA","SX1262 RX PROFILE","SF7 · BW125 · CR4/5 · IDLE","STANDBY — ATTACH BOUND XIAO NRF52840 + SX1262 TO LISTEN");
  else drawStandby(ctx,cw,ch,"1090.000","MHZ · AIR/SEA","ADS-B DF17 / AIS AIVDM","EXTERNAL RTL-SDR INPUT","STANDBY — PIPE dump1090 OR rtl_ais INTO esp_sideband.airsea");
  var fr=document.getElementById("feedRows");
  var items=(st.feed||[]).slice(0,4);
  fr.innerHTML=items.length?items.map(function(x){return "<div class=row><span class=ts>"+x.t+"</span><span class=b>"+x.band+"</span><span>"+x.freq+"</span><span>"+x.metric+"</span><span class=tag>"+x.tag+"</span></div>";}).join(""):"<div class=row><span class=ts>--:--:--</span><span class=b>IDLE</span><span>--</span><span>NO EVENTS YET</span><span class=tag>RX</span></div>";
}
async function poll(){try{var r=await fetch("/api/state");draw(await r.json());}catch(e){}}
async function markNow(){bleep(980,35);await fetch("/api/mark",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({label:BAND+"-mark"})});poll();}
window.addEventListener("keydown",function(e){if(e.target.tagName==="INPUT")return;var k=e.key.toLowerCase();if(k==="1")setBand("24g");else if(k==="2")setBand("subg");else if(k==="3")setBand("csi");else if(k==="4")setBand("lora");else if(k==="5")setBand("airsea");else if(k==="m")markNow();else if(k==="t")nextTheme();else if(k==="s")toggleSfx();});
var params=new URLSearchParams(location.search);if(params.get("band"))setBand(params.get("band"));if(params.get("theme")){var idx=THEMES.indexOf(params.get("theme"));if(idx>=0){TI=idx;document.documentElement.setAttribute("data-theme",THEMES[TI]);document.getElementById("thmBtn").textContent=THEMES[TI].toUpperCase();}}
window.addEventListener("resize",function(){if(ST)draw(ST);});poll();setInterval(poll,350);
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
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, "text/html; charset=utf-8", HTML_PAGE)
            elif path == "/api/state":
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
                entry = state.add_mark(body.get("label", "mark"))
                self._send(200, "application/json", json.dumps(entry))
            else:
                self._send(404, "application/json", '{"error":"not found"}')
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


def start_server(state, host="127.0.0.1", port=8765):
    return ThreadingHTTPServer((host, port), make_handler(state))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo", action="store_true", help="stream synthetic CSI demo data")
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
    label = "c6-csi" if args.csi_port else ("demo" if args.demo else (args.replay_csi.name if args.replay_csi else "rx"))
    state = ConsoleState(energy_base=energy_base, energy_active=energy_act,
                         subg_scan=subg_scan, source_label=label)
    stop = threading.Event()
    if args.csi_port:
        from . import sweep
        import serial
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
    print(f"ESP-Sideband listening on http://{addr}:{bound_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
