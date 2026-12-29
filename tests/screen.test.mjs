import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import test from "node:test";
import { PAGES, EVENT, KEY, THEMES, messageKinds } from "../esp_sideband/web/screen.js";
import { png, render } from "../tools/screens.mjs";

const python = process.env.PYTHON || ".venv/bin/python";
const state = JSON.parse(execFileSync(python, ["-c", "import json; from tools.screenshots import state; print(json.dumps(state()))"], { maxBuffer: 1 << 26 }));
const SIZES = [
  [1180, 680, 2],
  [2360, 1360, 4],
  [480, 270, 2],
  [240, 135, 1],
  [375, 812, 2],
  [128, 64, 1],
  [3840, 2160, 6],
];
const words = (screen) => screen.read(screen.core.all_said()).split("\n");
const lit = (image) => image.some((v, i) => i % 4 < 3 && v > 40);

test("every page draws at every size and theme", async () => {
  for (const [width, height, zoom] of SIZES)
    for (const band of PAGES)
      for (const theme of width < 1000 ? THEMES : ["oled"])
        for (const menu of [false, true]) {
          const { image } = await render(state, { band, width, height, zoom, theme, menu });
          assert.ok(lit(image), `${band} ${width}x${height} ${theme}`);
        }
});

test("an empty console explains what to do", async () => {
  for (const band of PAGES) await render({}, { band, width: 1180, height: 680, zoom: 2 });
  const { screen } = await render({}, { band: "24g", width: 1180, height: 680, zoom: 2 });
  assert.ok(words(screen).some((line) => line.includes("--energy-json")));
});

test("readings match the state they came from", async () => {
  const csi = words((await render(state, { band: "csi", width: 1180, height: 680, zoom: 2 })).screen);
  assert.ok(csi.includes("LAST MOVED, NOW"));
  assert.ok(csi.includes("MOTION"));
  assert.ok(csi.includes(`LIMIT, ${state.threshold.toFixed(4)}`));
  assert.ok(csi.includes(`SCORE, ${state.latest.score.toFixed(4)}`));
  const top = state.subg_scan.top_peaks[0];
  const subg = words((await render(state, { band: "subg", width: 1180, height: 680, zoom: 2 })).screen);
  assert.ok(subg.includes(`${top.mhz.toFixed(3)} MHZ`));
  assert.ok(subg.includes(`ABOVE NOISE, ${Math.trunc(top.max - state.subg_scan.band_median_dbm)} DB`));
});

test("a bar on the graph can be clicked, and the arrow keys move from there", async () => {
  const { screen } = await render(state, { band: "24g", width: 1180, height: 680, zoom: 2 });
  screen.core.touch(70, 200, 1);
  screen.core.touch(70, 200, 0);
  screen.draw(20);
  assert.ok(words(screen).includes("MHZ, 2405"));
  screen.core.move_cursor(1);
  screen.draw(40);
  assert.ok(words(screen).includes("MHZ, 2410"));
  screen.core.move_cursor(-9);
  screen.draw(60);
  assert.ok(words(screen).includes("MHZ, 2405"));
});

test("the menu can be used with the keyboard alone", async () => {
  const { screen } = await render(state, { band: "csi", width: 1180, height: 680, zoom: 2, menu: true });
  const pressed = new Map();
  for (let i = 0; i < 12; i++) {
    screen.core.key(KEY.NEXT);
    screen.draw(100 * i + 20);
    const name = screen.read(screen.core.selected_said());
    if (!["SAVE SESSION", "CLEAR MARKS", "LOOK FOR DEVICES", "MARK"].includes(name)) continue;
    screen.core.key(KEY.OK);
    pressed.set(name, screen.draw(100 * i + 60));
  }
  assert.equal(pressed.get("SAVE SESSION"), EVENT.EXPORT);
  assert.equal(pressed.get("CLEAR MARKS"), EVENT.CLEAR);
  assert.equal(pressed.get("LOOK FOR DEVICES"), EVENT.PROBE);
  assert.equal(pressed.get("MARK"), EVENT.MARK);
});

test("text from the state cannot break the screen", async () => {
  const feed = [{ t: "12:00:00", band: "CSI", freq: "\u{1f4e1}".repeat(40), metric: "é–·", tag: "x".repeat(500) }];
  const hardware = Array.from({ length: 40 }, (_, i) => ({ name: "N".repeat(90) + i, status: "READY".repeat(20) }));
  for (const menu of [false, true]) await render({ ...state, feed, hardware }, { band: "csi", width: 1180, height: 680, zoom: 2, menu });
});

test("the same state always gives the same picture", async () => {
  const shot = { band: "csi", width: 480, height: 270, zoom: 2 };
  const [a, b] = [await render(state, shot), await render(state, shot)];
  assert.ok(png(480, 270, a.image).equals(png(480, 270, b.image)));
});

test("the overview gives each receiver's answer and opens its page", async () => {
  for (const [width, height] of [[1180, 680], [480, 270]]) {
    const { screen } = await render(state, { band: "all", width, height, zoom: 2 });
    const lines = words(screen);
    const quiet = state.energy_base.channels.map((c, i) => [Math.max(c.elevated_pct, state.energy_active.channels[i].elevated_pct), c.channel]).sort((a, b) => a[0] - b[0])[0][1];
    for (const line of [`CH ${quiet} QUIET`, `${state.subg_scan.top_peaks[0].mhz.toFixed(3)} MHZ`, "MOTION", "NO DATA", "225 HEARD"]) assert.ok(lines.includes(line), line);
    for (let i = 0; i < 9 && screen.read(screen.core.selected_said()) !== "SUB-G"; i++) {
      screen.core.key(KEY.NEXT);
      screen.draw(20 * i + 20);
    }
    screen.core.key(KEY.OK);
    screen.draw(400);
    assert.equal(PAGES[screen.core.page()], "subg");
  }
});

test("the overview says how to connect what is missing", async () => {
  const { screen } = await render({}, { band: "all", width: 1180, height: 680, zoom: 2 });
  assert.equal(words(screen).filter((line) => line === "NO DATA").length, 5);
});

test("message types are named and added up, and carry no position", () => {
  const targets = [
    { kind: "air", label: "TC9", detail: "4 frames" },
    { kind: "air", label: "TC11", detail: "6 frames" },
    { kind: "air", label: "TC19", detail: "3 frames" },
    { kind: "air", label: "TC0", detail: "1 frames" },
    { kind: "sea", label: "AIS-18", detail: "2 frames" },
  ];
  assert.deepEqual(messageKinds(targets, "air"), [["POSITION", 10], ["SPEED", 3], ["OTHER", 1]]);
  assert.deepEqual(messageKinds(targets, "sea"), [["POSITION, SMALL BOAT", 2]]);
});

test("the Wi-Fi channel can be changed only when a board can be tuned", async () => {
  const shot = { band: "csi", width: 1180, height: 680, zoom: 2 };
  const fixed = await render(state, shot);
  assert.ok(!words(fixed.screen).some((line) => line.startsWith("WI-FI CHANNEL")));
  const { screen } = await render({ ...state, available_actions: ["channel"] }, shot);
  assert.ok(words(screen).includes("WI-FI CHANNEL, 11"));
  for (let i = 0; i < 9 && screen.read(screen.core.selected_said()) !== "WI-FI CHANNEL, 11"; i++) {
    screen.core.key(KEY.NEXT);
    screen.draw(20 * i + 20);
  }
  const events = [KEY.OK, KEY.NEXT, KEY.OK].map((key, i) => {
    screen.core.key(key);
    return screen.draw(400 + 20 * i);
  });
  assert.ok(events.includes(EVENT.TUNE));
  assert.equal(screen.core.tune(), 12);
  screen.feed({ ...state, available_actions: ["channel"] });
  assert.equal(screen.core.tune(), 12);
  screen.feed({ available_actions: ["channel"], csi_channel: 12 });
  screen.draw(500);
  assert.ok(words(screen).includes("LISTENING"));
  assert.ok(words(screen).includes("WI-FI CHANNEL, 12"));
});

test("a second sweep can be taken to compare with the first", async () => {
  const can = { ...state, available_actions: ["sweep-24g"] };
  const { screen } = await render(can, { band: "24g", width: 1180, height: 680, zoom: 2 });
  assert.ok(words(screen).includes("COMPARE"));
  const first = await render({ ...can, energy_base: null, energy_active: null }, { band: "24g", width: 1180, height: 680, zoom: 2 });
  assert.ok(!words(first.screen).includes("COMPARE"));
});
