import { PAGES, EVENT, KEY, NEVER, Screen, THEMES } from "/screen.js";

const canvas = document.querySelector("#screen");
const spoken = document.querySelector("#spoken");
const readout = document.querySelector("#readout");
const pen = canvas.getContext("2d", { alpha: false });
const params = new URLSearchParams(location.search);

const ui = await Screen.load(await (await fetch("/sideband.wasm")).arrayBuffer(), (x, y, w, h, colors) => pen.putImageData(new ImageData(colors, w, h), x, y));
const { core } = ui;

let theme = Math.max(0, THEMES.indexOf(params.get("theme")));
let due = 0, asked = false, events = 0, read = 0, tuning;

function size() {
  const { innerWidth: w, innerHeight: h, devicePixelRatio: dots } = window;
  const css = Math.max(1, Math.min(4, Math.floor(Math.max(Math.min(w / 240, h / 135) >= 2 ? 2 : 1, Math.min(w / 540, h / 300)))));
  canvas.width = Math.max(64, Math.round(w * dots));
  canvas.height = Math.max(48, Math.round(h * dots));
  ui.open(canvas.width, canvas.height, Math.max(1, Math.min(8, Math.round(css * dots))), theme);
  document.documentElement.style.background = getComputedStyle(canvas).getPropertyValue(`--${THEMES[theme]}`);
  due = 0;
}

function beep(hz, ms) {
  if (!core.sound()) return;
  const audio = new AudioContext(), tone = audio.createOscillator(), level = audio.createGain();
  tone.type = "square";
  tone.frequency.value = hz;
  level.gain.value = 0.04;
  tone.connect(level).connect(audio.destination);
  tone.onended = () => audio.close();
  tone.start();
  tone.stop(audio.currentTime + ms / 1000);
}

async function send(action, extra = {}) {
  beep(820, 30);
  await fetch("/api/action", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, ...extra }) });
}

function save() {
  const link = document.createElement("a");
  link.href = "/api/bundle";
  link.download = "esp-sideband.bundle.json";
  link.click();
}

function paint(next) {
  theme = (next + THEMES.length) % THEMES.length;
  size();
}

const mark = () => send("mark", { label: core.page() ? `${PAGES[core.page()]}-mark` : "mark" });
const scan = () => ({ 24: () => send("sweep-24g"), su: () => send("scan-subg") })[PAGES[core.page()].slice(0, 2)]?.();

const outcomes = {
  [EVENT.MARK]: mark,
  [EVENT.SCAN]: () => send("scan-subg"),
  [EVENT.SWEEP]: () => send("sweep-24g"),
  [EVENT.EXPORT]: save,
  [EVENT.THEME]: () => paint(core.theme()),
  [EVENT.COMPARE]: () => send("sweep-24g", { active: true }),
  [EVENT.TUNE]: () => {
    clearTimeout(tuning);
    tuning = setTimeout(() => send("channel", { channel: core.tune() }), 700);
  },
  [EVENT.PROBE]: () => send("probe"),
  [EVENT.CLEAR]: () => send("clear-marks"),
};

function draw(now) {
  outcomes[ui.draw(now)]?.();
  if (asked) {
    asked = false;
    const words = ui.read(core.selected_said());
    if (words && words !== spoken.textContent) spoken.textContent = words;
  }
  if (now - read > 2000) {
    read = now;
    readout.textContent = ui.read(core.all_said());
  }
  const wake = core.wake() >>> 0;
  due = now + (wake === NEVER ? 1000 : Math.max(16, wake));
}

function tick(now) {
  if (now >= due) draw(now);
  requestAnimationFrame(tick);
}

function receive(state) {
  ui.feed(state);
  if ((state.latest?.events ?? 0) > events) beep(660, 50);
  events = state.latest?.events ?? 0;
  due = 0;
}

function connect() {
  const stream = new EventSource("/events");
  stream.onmessage = (e) => receive(JSON.parse(e.data));
  stream.onerror = () => {
    stream.close();
    setTimeout(connect, 2000);
  };
}

const touch = (e, down) => {
  const box = canvas.getBoundingClientRect();
  core.touch(Math.floor(((e.clientX - box.left) * canvas.width) / box.width), Math.floor(((e.clientY - box.top) * canvas.height) / box.height), down ? 1 : 0);
  asked = true;
  due = 0;
};
canvas.addEventListener("pointerdown", (e) => {
  canvas.setPointerCapture(e.pointerId);
  touch(e, true);
});
canvas.addEventListener("pointermove", (e) => canvas.hasPointerCapture(e.pointerId) && touch(e, true));
canvas.addEventListener("pointerup", (e) => touch(e, false));
canvas.addEventListener("pointercancel", (e) => touch(e, false));

const pick = (i) => () => {
  core.set_page(i);
  core.set_menu(0);
  beep(520, 25);
};
const menu = () => core.set_menu(core.menu() ? 0 : 1);
const sideways = (by) => () => {
  if (core.editing()) core.key(by > 0 ? KEY.NEXT : KEY.PREV);
  else if (core.menu()) core.key(by > 0 ? KEY.NEXT : KEY.PREV);
  else if (!core.move_cursor(by)) core.set_page((core.page() + by + PAGES.length) % PAGES.length);
};
const keys = {
  ...Object.fromEntries(PAGES.slice(1).map((_, i) => [String(i + 1), pick(i + 1)])),
  h: pick(0),
  0: menu,
  escape: () => (core.editing() ? core.key(KEY.BACK) : menu()),
  r: scan,
  m: mark,
  a: () => core.set_compare(core.compare() ? 0 : 1),
  t: () => paint(theme + 1),
  s: () => core.set_sound(core.sound() ? 0 : 1),
  arrowleft: sideways(-1),
  arrowright: sideways(1),
  arrowdown: () => core.key(KEY.NEXT),
  arrowup: () => core.key(KEY.PREV),
  enter: () => core.key(KEY.OK),
  " ": () => core.key(KEY.OK),
};
addEventListener("keydown", (e) => {
  const act = keys[e.key.toLowerCase()];
  if (!act || e.ctrlKey || e.metaKey || e.altKey) return;
  e.preventDefault();
  act();
  asked = true;
  due = 0;
});

addEventListener("resize", size);
core.set_compare(1);
core.set_page(Math.max(0, PAGES.indexOf(params.get("band"))));
core.set_menu(params.get("menu") === "1" ? 1 : 0);
size();
requestAnimationFrame(tick);
connect();
