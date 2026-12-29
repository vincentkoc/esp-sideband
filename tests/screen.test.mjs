import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import test from "node:test";
import { BANDS, EVENT, KEY, THEMES } from "../esp_sideband/web/screen.js";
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
    for (const band of BANDS)
      for (const theme of width < 1000 ? THEMES : ["oled"])
        for (const menu of [false, true]) {
          const { image } = await render(state, { band, width, height, zoom, theme, menu });
          assert.ok(lit(image), `${band} ${width}x${height} ${theme}`);
        }
});

test("an empty console explains what to do", async () => {
  for (const band of BANDS) await render({}, { band, width: 1180, height: 680, zoom: 2 });
  const { screen } = await render({}, { band: "24g", width: 1180, height: 680, zoom: 2 });
  assert.ok(words(screen).some((line) => line.includes("--energy-json")));
});

test("readings match the state they came from", async () => {
  const csi = words((await render(state, { band: "csi", width: 1180, height: 680, zoom: 2 })).screen);
  assert.ok(csi.includes("2462.000 MHZ"));
  assert.ok(csi.includes("MOTION"));
  assert.ok(csi.includes(`LIMIT, ${state.threshold.toFixed(4)}`));
  assert.ok(csi.includes(`SCORE, ${state.latest.score.toFixed(4)}`));
  const top = state.subg_scan.top_peaks[0];
  const subg = words((await render(state, { band: "subg", width: 1180, height: 680, zoom: 2 })).screen);
  assert.ok(subg.includes(`${top.mhz.toFixed(3)} MHZ`));
  assert.ok(subg.includes(`PEAK DBM, ${top.max.toFixed(1)}`));
});

test("a bar on the graph can be clicked, and the arrow keys move from there", async () => {
  const { screen } = await render(state, { band: "24g", width: 1180, height: 680, zoom: 2 });
  screen.core.touch(100, 200, 1);
  screen.core.touch(100, 200, 0);
  screen.draw(20);
  assert.ok(words(screen).includes("2405.000 MHZ"));
  screen.core.move_cursor(1);
  screen.draw(40);
  assert.ok(words(screen).includes("2410.000 MHZ"));
  screen.core.move_cursor(-9);
  screen.draw(60);
  assert.ok(words(screen).includes("2405.000 MHZ"));
});

test("the menu can be used with the keyboard alone", async () => {
  const { screen } = await render(state, { band: "csi", width: 1180, height: 680, zoom: 2, menu: true });
  const pressed = new Map();
  for (let i = 0; i < 12; i++) {
    screen.core.key(KEY.NEXT);
    screen.draw(100 * i + 20);
    const name = screen.read(screen.core.selected_said());
    if (!["EXPORT SESSION", "MARK"].includes(name)) continue;
    screen.core.key(KEY.OK);
    pressed.set(name, screen.draw(100 * i + 60));
  }
  assert.equal(pressed.get("EXPORT SESSION"), EVENT.EXPORT);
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
