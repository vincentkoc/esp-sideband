import { deflateSync } from "node:zlib";
import { readFileSync, writeFileSync } from "node:fs";
import { BANDS, Screen, THEMES } from "../esp_sideband/web/screen.js";

const table = Uint32Array.from({ length: 256 }, (_, n) => {
  for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
  return n;
});
const crc = (bytes) => ~bytes.reduce((sum, byte) => table[(sum ^ byte) & 255] ^ (sum >>> 8), -1) >>> 0;
const chunk = (type, data) => {
  const out = Buffer.alloc(data.length + 12);
  out.writeUInt32BE(data.length);
  out.write(type, 4, "latin1");
  data.copy(out, 8);
  out.writeUInt32BE(crc(out.subarray(4, data.length + 8)), data.length + 8);
  return out;
};

export function png(width, height, rgba) {
  const head = Buffer.alloc(13);
  head.writeUInt32BE(width);
  head.writeUInt32BE(height, 4);
  head.set([8, 2], 8);
  const rows = Buffer.alloc(height * (width * 3 + 1));
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++) for (let c = 0; c < 3; c++) rows[y * (width * 3 + 1) + 1 + x * 3 + c] = rgba[(y * width + x) * 4 + c];
  const magic = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  return Buffer.concat([magic, chunk("IHDR", head), chunk("IDAT", deflateSync(rows, { level: 9 })), chunk("IEND", Buffer.alloc(0))]);
}

export async function render(state, { band, width, height, zoom = 1, theme = "oled", menu = false, sweep = 40 }) {
  const image = new Uint8Array(width * height * 4);
  const wasm = readFileSync(process.env.SIDEBAND_WASM || new URL("../esp_sideband/web/sideband.wasm", import.meta.url));
  const screen = await Screen.load(wasm, (x, y, w, h, colors) => {
    for (let row = 0; row < h; row++) image.set(colors.subarray(row * w * 4, (row + 1) * w * 4), ((y + row) * width + x) * 4);
  });
  screen.open(width, height, zoom, THEMES.indexOf(theme));
  screen.core.set_compare(1);
  screen.core.set_band(BANDS.indexOf(band));
  screen.core.set_menu(menu ? 1 : 0);
  screen.core.turn_sweep(sweep);
  screen.feed(state);
  screen.draw(0);
  return { image, screen };
}

if (process.argv[1] === import.meta.filename) {
  for (const shot of JSON.parse(readFileSync(process.argv[2], "utf8"))) {
    const { image, screen } = await render(shot.state, shot);
    writeFileSync(shot.out, png(shot.width, shot.height, image));
    console.log(shot.out, screen.core.used(), "bytes of screen memory");
  }
}
