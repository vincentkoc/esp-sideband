"""Draw the console screenshots from synthetic signals. No radio is opened."""

import argparse
import ast
import json
import math
import os
import random
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import numpy as np
from matplotlib.image import imsave

from esp_sideband import console
from tools.c6_board import Board, pixels

ROOT = Path(__file__).resolve().parents[1]
CLOCK = "14:07:21"


def bump(x, center, width):
    return math.exp(-(((x - center) / width) ** 2))


def sweep(rng, active):
    rows = []
    for number in range(11, 27):
        busy = 5 + 22 * bump(number, 17.5, 1.8) + 12 * bump(number, 12.5, 1.5) + 9 * bump(number, 22.5, 1.5)
        busy += 24 * bump(number, 22.5, 1.3) * active + 3 * rng.random()
        name = next(
            (n for n, last in (("WiFi 1", 14), ("gap", 15), ("WiFi 6", 19), ("gap", 20)) if number <= last),
            None,
        )
        rows.append(
            dict(
                channel=number,
                mhz=2405 + 5 * (number - 11),
                clipped=0,
                p95_dbfs=round(busy / 2 - 52, 1),
                elevated_pct=round(busy, 1),
                wifi=name or ("WiFi 11" if number <= 24 else "edge"),
            )
        )
    return dict(channels=rows, gain_index=34, rounds=4)


def scan(rng, turn):
    rows = []
    for step in range(41):
        mhz = round(432.8 + 0.05 * step, 3)
        peak = -96 + 3 * rng.random() + 14 * bump(mhz, 434.42, 0.05)
        peak += (30 + 4 * math.sin(turn)) * bump(mhz, 433.92, 0.06) * (turn % 3 != 1)
        rows.append(dict(mhz=mhz, median=round(2 * rng.random() - 99, 1), max=round(peak, 1)))
    top = sorted(rows, key=lambda row: -row["max"])[:3]
    return dict(start_mhz=432.8, stop_mhz=434.8, band_median_dbm=-98.0, channels=rows, top_peaks=top)


class Finished(threading.Event):
    def __init__(self, packets):
        super().__init__()
        self.left = packets

    def is_set(self):
        self.left -= 1
        return self.left < 0


def state(packets=276):
    rng = random.Random(7)
    with (
        patch.object(console.time, "strftime", return_value=CLOCK),
        patch.object(console.time, "monotonic") as clock,
    ):
        clock.return_value = 0.0
        made = console.ConsoleState(
            energy_base=sweep(rng, False), energy_active=sweep(rng, True), source_label="demo"
        )
        for turn in range(24):
            made.update_subg(scan(rng, turn))
        made.ingest_airsea(dict(mode="adsb", accepted=184, types={"4": 12, "7": 9, "11": 96, "19": 67}))
        made.ingest_airsea(dict(mode="ais", accepted=41, types={"1": 22, "4": 6, "18": 9, "24": 4}))
        clock.return_value = packets * 0.05
        console.generate_demo_stream(made, Finished(packets), 0)
        made.add_mark("doorway")
        return made.snapshot()


class Recorder:
    def __init__(self):
        self.packets = []

    def push_csi_line(self, line):
        fields = line.split(",", 14)
        self.packets.append((int(fields[9]), ast.literal_eval(fields[14].strip().strip('"'))))


def save_oled(rows, path, zoom=5, border=6):
    lit = np.pad(np.array(rows, dtype=bool), border).repeat(zoom, 0).repeat(zoom, 1)
    imsave(path, np.where(lit[..., None], (238, 246, 255), (8, 10, 12)).astype(np.uint8))


def oled(out):
    recorder, board, moments = (
        Recorder(),
        Board(),
        {150: "oled-learning", 280: "oled-motion", 500: "oled-quiet"},
    )
    console.generate_demo_stream(recorder, Finished(501), 0)
    for number, (ts, iq) in enumerate(recorder.packets):
        board.feed(ts, iq)
        if number % 4 == 0 or number in moments:
            frame = board.draw(ts)
        if number in moments:
            save_oled(pixels(frame), out / f"{moments[number]}.png")


def lora(out):
    with tempfile.TemporaryDirectory() as made:
        subprocess.run(
            ["make", "test-firmware"], cwd=ROOT, env=os.environ | {"LAB_SCREENS": made}, check=True
        )
        bits = Path(made, "lora-match.pbm").read_text().split()[3:]
    rows = [[int(bit) for bit in bits[at : at + 128]] for at in range(0, len(bits), 128)]
    save_oled(rows, out / "oled-lora.png")


SIZES = {"console": (1180, 680), "pocket": (480, 270), "phone": (375, 812)}
SHOTS = (
    *(("console", page, "oled") for page in ("all", "csi", "24g", "subg", "airsea", "lora", "menu")),
    ("pocket", "all", "oled"),
    ("pocket", "csi", "paper"),
    ("pocket", "24g", "amber"),
    ("pocket", "subg", "dmg"),
    ("pocket", "airsea", "oled"),
    ("pocket", "lora", "oled"),
    ("pocket", "menu", "oled"),
    ("phone", "all", "oled"),
    ("phone", "csi", "oled"),
)


def shots(out):
    snap = state()
    for size, page, theme in SHOTS:
        width, height = SIZES[size]
        menu = page == "menu"
        yield dict(
            state=snap,
            width=width,
            height=height,
            zoom=2,
            band="csi" if menu else page,
            menu=menu,
            theme=theme,
            out=str(out / f"{size}-{page}.png"),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / "build/screens")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    oled(args.output)
    lora(args.output)
    with tempfile.NamedTemporaryFile("w", suffix=".json") as plan:
        json.dump(list(shots(args.output)), plan)
        plan.flush()
        subprocess.run(["node", ROOT / "tools/screens.mjs", plan.name], check=True)


if __name__ == "__main__":
    main()
