"""Run the C6 board's screen code on this computer. Build it first with make c6-host."""

import ctypes
import os
from pathlib import Path

LIBRARY = Path(os.environ.get("C6_HOST", Path(__file__).resolve().parents[1] / "build/c6_host.so"))
WIDTH, HEIGHT = 128, 64
HP_ERR_MEMORY = 4


class Board:
    def __init__(self):
        self.c = ctypes.CDLL(str(LIBRARY))
        self.c.host_feed.argtypes = [ctypes.c_char_p, *[ctypes.c_int] * 3, ctypes.c_uint32, ctypes.c_char_p]
        self.c.host_quiet.argtypes = [ctypes.c_uint64]
        self.c.host_tick.argtypes = [ctypes.c_uint32]
        self.c.host_draw.argtypes = [ctypes.c_uint32, ctypes.c_char_p]
        for name in ("host_score", "host_limit"):
            getattr(self.c, name).restype = ctypes.c_float
        if not self.c.host_open():
            raise RuntimeError("the screen needs more memory")

    def feed(self, ts, iq, station=1, channel=11):
        packed = bytes(value & 255 for value in iq)
        return self.c.host_feed(bytes([2, 0, 0, 0, 0, station]), channel, 1, len(iq), ts % 2**32, packed)

    def draw(self, now):
        frame = ctypes.create_string_buffer(WIDTH * HEIGHT // 8)
        if self.c.host_draw(now % 2**32, frame) >= HP_ERR_MEMORY:
            raise RuntimeError("the screen does not fit")
        return frame.raw


def pixels(frame):
    return [[frame[y // 8 * WIDTH + x] >> y % 8 & 1 for x in range(WIDTH)] for y in range(HEIGHT)]
