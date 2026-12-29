export const PAGES = ["all", "24g", "subg", "csi", "lora", "airsea"];
export const THEMES = ["oled", "amber", "flipper", "dmg", "paper"];
export const EVENT = { MARK: 1, SCAN: 2, SWEEP: 3, EXPORT: 4, THEME: 5, COMPARE: 6, TUNE: 7, PROBE: 8, CLEAR: 9 };
export const KEY = { NEXT: 0, PREV: 1, OK: 2, BACK: 3 };
export const NEVER = 0xffffffff;

const UNKNOWN = -2147483648;
const PHASE = { SEARCHING: 0, CALIBRATING: 1, WATCHING: 2 };
const COLS = 96, SWEEPS = 36, STEPS = 128, TARGETS = 16, LINES = 4, DEVICES = 8, PEAKS = 3, KINDS = 7;

const AIRCRAFT = [[1, 4, "NAME"], [5, 8, "POSITION, GROUND"], [9, 18, "POSITION"], [19, 19, "SPEED"], [20, 22, "POSITION"], [28, 31, "STATUS"]];
const SHIPS = [[1, 3, "POSITION, SHIP"], [4, 4, "SHORE STATION"], [9, 9, "RESCUE AIRCRAFT"], [10, 11, "TIME"], [18, 19, "POSITION, SMALL BOAT"], [22, 23, "CHANNEL CONTROL"], [24, 24, "NAME"], [27, 27, "POSITION, LONG RANGE"]];

export function messageKinds(targets, kind) {
  const counts = new Map();
  for (const { label, detail } of targets.filter((t) => t.kind === kind)) {
    const code = Number.parseInt(label.replace(/^\D+/, ""), 10);
    const name = (kind === "air" ? AIRCRAFT : SHIPS).find(([from, to]) => code >= from && code <= to)?.[2] ?? "OTHER";
    counts.set(name, (counts.get(name) ?? 0) + (Number.parseInt(detail, 10) || 0));
  }
  return [...counts].sort((a, b) => b[1] - a[1]).slice(0, KINDS);
}

const scaled = (value, by) => (Number.isFinite(value) ? Math.round(value * by) : UNKNOWN);
const plain = (value) => String(value ?? "").replace(/[–—·]/g, "-").replace(/[^\x20-\x7e]/g, "?");
const encoder = new TextEncoder();
const decoder = new TextDecoder();

export class Screen {
  static async load(source, flush) {
    const env = { flush: (x, y, w, h, at) => screen.flush(x, y, w, h, at) };
    const { instance } = await WebAssembly.instantiate(source, { env });
    const screen = new Screen(instance.exports, flush);
    return screen;
  }

  constructor(core, flush) {
    this.core = core;
    this.show = flush;
  }

  flush(x, y, w, h, at) {
    this.show(x, y, w, h, new Uint8ClampedArray(this.core.memory.buffer, at, w * h * 4));
  }

  open(width, height, zoom, theme) {
    if (!this.core.open(width, height, zoom, theme)) throw new Error("the screen is too large");
  }

  read(at) {
    const bytes = new Uint8Array(this.core.memory.buffer, at);
    return decoder.decode(bytes.subarray(0, bytes.indexOf(0)));
  }

  write(value) {
    const { written } = encoder.encodeInto(plain(value).slice(0, 200), new Uint8Array(this.core.memory.buffer, this.core.text(), 255));
    new Uint8Array(this.core.memory.buffer, this.core.text(), 256)[written] = 0;
  }

  feed(state) {
    this.header(state);
    this.energy(state.energy_base, state.energy_active);
    this.subg(state.subg_scan, state.subg_history ?? [], state.subg_live);
    this.csi(state);
    this.lora(state.lora ?? {});
    this.airsea(state.airsea ?? {});
  }

  header(state) {
    const { core } = this;
    const can = state.available_actions ?? [];
    const trigger = (name) => (!can.includes(name) ? 0 : state.busy_action === name ? 2 : 1);
    this.write((state.source ?? "").toUpperCase());
    core.set_header(trigger("scan-subg"), trigger("sweep-24g"), state.marks?.length ?? 0, can.includes("channel") ? 1 : 0);
    const lines = (state.feed ?? []).slice(0, LINES);
    if (!lines.length) core.set_line(0, 0);
    lines.forEach((e, i) => {
      this.write([e.t, e.band, e.freq, e.metric, e.tag].join("  "));
      core.set_line(i, lines.length);
    });
    const devices = (state.hardware ?? []).slice(0, DEVICES);
    devices.forEach((d, i) => {
      this.write(d.name);
      core.set_device(i, devices.length);
      this.write(d.status);
      core.set_device_status(i);
    });
  }

  energy(base, active) {
    const channels = base?.channels?.slice(0, 16) ?? [];
    const others = new Map((active?.channels ?? []).map((c) => [c.channel, c]));
    const busiest = channels.reduce((top, c, i) => (c.elevated_pct > channels[top].elevated_pct ? i : top), 0);
    const clipped = channels.reduce((sum, c) => sum + (c.clipped ?? 0), 0);
    this.core.set_energy(channels.length, base?.gain_index ?? UNKNOWN, clipped, others.size ? 1 : 0, busiest);
    channels.forEach((c, i) => {
      this.write((c.wifi ?? "").replace("WiFi ", "CH "));
      this.core.set_channel(i, c.channel, c.mhz, scaled(c.elevated_pct, 10), scaled(others.get(c.channel)?.elevated_pct, 10), scaled(c.p95_dbfs, 10));
    });
  }

  subg(scan, history, live) {
    const steps = scan?.channels?.slice(0, STEPS) ?? [];
    const rows = history.filter((row) => row.length >= steps.length).slice(-SWEEPS);
    const top = scan?.top_peaks?.[0]?.mhz;
    this.core.set_subg(steps.length, scaled(scan?.band_median_dbm, 10), live ? 1 : 0, rows.length, Math.max(0, steps.findIndex((s) => s.mhz === top)));
    steps.forEach((s, i) => this.core.set_step(i, scaled(s.mhz, 1000), scaled(s.max, 10), scaled(s.median, 10)));
    const peaks = (scan?.top_peaks ?? []).map((p) => steps.findIndex((s) => s.mhz === p.mhz)).filter((i) => i >= 0).slice(0, PEAKS);
    this.core.set_peaks(peaks.length);
    peaks.forEach((at, i) => this.core.set_peak(i, at));
    rows.forEach((row, sweep) => steps.forEach((_, i) => this.core.set_sweep(sweep, i, row[i] - (scan.band_median_dbm ?? -100))));
  }

  csi(state) {
    const { core } = this;
    const heat = (state.heatmap ?? []).slice(-COLS);
    const scores = (state.scores ?? []).slice(-COLS);
    const phase = !heat.length ? PHASE.SEARCHING : state.calibrated ? PHASE.WATCHING : PHASE.CALIBRATING;
    const from = scores[0]?.ms ?? 0;
    const marks = (state.marks ?? []).filter((m) => scores.length && m.ms >= from && m.ms <= scores.at(-1).ms).slice(-TARGETS);
    core.set_csi(
      phase,
      state.csi_channel ?? 0,
      scaled(state.rate_hz, 10),
      scaled(state.latest?.score, 10000),
      scaled(state.threshold, 10000),
      state.latest?.events ?? 0,
      scaled(state.cadence?.peak_hz, 100),
      state.latest?.motion ? 1 : 0,
      state.calibration_pct ?? 0,
      state.quiet_ms ?? UNKNOWN,
    );
    core.set_csi_counts(heat.length, scores.length, marks.length);
    heat.forEach((row, col) => row.forEach((change, i) => core.set_cell(col, 31 - i, change)));
    scores.forEach((s, i) => core.set_score(i, s.ms, scaled(s.score, 10000), s.motion ? 1 : 0));
    marks.forEach((m, i) => core.set_mark(i, m.ms));
  }

  lora(radio) {
    this.core.set_lora(scaled(radio.freq_mhz ?? 915, 1000), radio.sf ?? 7, radio.bw_khz ?? 125, radio.matches ?? 0, radio.misses ?? 0, radio.timeouts ?? 0);
    [radio.cr ?? "4/5", radio.sync_word ?? "0x1424", radio.marker ?? "SIDEBAND"].forEach((word, i) => {
      this.write(word);
      this.core.set_lora_text(i);
    });
  }

  airsea(feed) {
    ["air", "sea"].forEach((kind, sea) => {
      const kinds = messageKinds(feed.targets ?? [], kind);
      this.core.set_traffic(sea, kinds.length, (sea ? feed.vessels : feed.aircraft) ?? 0);
      kinds.forEach(([name, count], i) => {
        this.write(name);
        this.core.set_kind(sea, i, count);
      });
    });
  }

  draw(now) {
    const result = this.core.frame(now >>> 0);
    if (result < 0) throw new Error(`the screen could not be drawn (${-result})`);
    return result;
  }
}
