"""Draw the console screenshots from synthetic signals. No radio is opened."""

import argparse
import json
import math
import random
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from esp_sideband import console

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
        made.ingest_airsea(dict(mode="adsb", accepted=184, types={"4": 12, "11": 96, "19": 76}))
        made.ingest_airsea(dict(mode="ais", accepted=41, types={"1": 28, "18": 13}))
        for target, bearing, reach in zip(
            made.airsea["targets"], (38, 112, 205, 290, 335), (0.5, 0.8, 0.6, 0.85, 0.4)
        ):
            target.update(bearing_deg=bearing, range_norm=reach)
        clock.return_value = packets * 0.05
        console.generate_demo_stream(made, Finished(packets), 0)
        made.add_mark("doorway")
        return made.snapshot()


def shots(out):
    snap = state()
    large = dict(state=snap, width=1180, height=680, zoom=2)
    return [
        dict(large, band="csi", out=str(out / "console-csi.png")),
        dict(large, band="24g", out=str(out / "console-24g.png")),
        dict(large, band="subg", out=str(out / "console-subg.png")),
        dict(large, band="airsea", out=str(out / "console-airsea.png")),
        dict(large, band="lora", out=str(out / "console-lora.png")),
        dict(large, band="csi", menu=True, out=str(out / "console-menu.png")),
        dict(
            state=snap,
            width=480,
            height=270,
            zoom=2,
            band="csi",
            theme="paper",
            out=str(out / "pocket-csi.png"),
        ),
        dict(
            state=snap,
            width=480,
            height=270,
            zoom=2,
            band="24g",
            theme="amber",
            out=str(out / "pocket-24g.png"),
        ),
        dict(
            state=snap,
            width=480,
            height=270,
            zoom=2,
            band="subg",
            theme="dmg",
            out=str(out / "pocket-subg.png"),
        ),
        dict(state=snap, width=480, height=270, zoom=2, band="airsea", out=str(out / "pocket-airsea.png")),
        dict(state=snap, width=480, height=270, zoom=2, band="lora", out=str(out / "pocket-lora.png")),
        dict(
            state=snap, width=480, height=270, zoom=2, band="csi", menu=True, out=str(out / "pocket-menu.png")
        ),
        dict(state=snap, width=375, height=812, zoom=2, band="csi", out=str(out / "phone-csi.png")),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / "build/screens")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json") as plan:
        json.dump(shots(args.output), plan)
        plan.flush()
        subprocess.run(["node", ROOT / "tools/screens.mjs", plan.name], check=True)


if __name__ == "__main__":
    main()
