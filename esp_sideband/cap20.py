"""One offline ESP-SDR burst. Input codes are I and inverted Q, LSB first."""

import math
import os
import re
import stat
import zlib
from pathlib import Path

MAX_SAMPLES = 1 << 20
MAX_BYTES = (20 * MAX_SAMPLES + 7) // 8
HEADER = re.compile(rb"DATA ([0-9]{1,8}) ([0-9A-Fa-f]{1,8}) ([0-9]{1,12})\r?\n")


def decode(payload, count=None):
    if count is None:
        count = len(payload) * 8 // 20
    if not 1 <= count <= MAX_SAMPLES or len(payload) != (20 * count + 7) // 8:
        raise ValueError("invalid CAP20 sample count or byte length")
    samples = []
    for start in range(0, len(payload), 5):
        pair = int.from_bytes(payload[start:start + 5], "little")
        for shift in (0, 20):
            if len(samples) == count:
                break
            i = (((pair >> shift) & 1023) ^ 512) - 512
            neg_q = (((pair >> (shift + 10)) & 1023) ^ 512) - 512
            samples.append(complex(i, -neg_q))
    return samples


def encode(samples):
    if not 1 <= len(samples) <= MAX_SAMPLES:
        raise ValueError("sample count outside supported range")
    payload = bytearray()
    bits = pending = 0
    for sample in samples:
        i, neg_q = int(sample.real), -int(sample.imag)
        if (i != sample.real or neg_q != -sample.imag
                or not -512 <= i <= 511 or not -512 <= neg_q <= 511):
            raise ValueError("CAP20 needs integer I and inverted Q in [-512, 511]")
        pending |= ((i & 1023) | ((neg_q & 1023) << 10)) << bits
        bits += 20
        while bits >= 8:
            payload.append(pending & 255)
            pending >>= 8
            bits -= 8
    if bits:
        payload.append(pending)
    return bytes(payload)


def read_burst(path, framed=False):
    path = Path(path)
    if not path.is_file():
        raise ValueError("input must be a regular offline file")
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES + 64:
            raise ValueError("invalid or oversized burst file")
        count = None
        if framed:
            match = HEADER.fullmatch(stream.readline(64))
            if not match:
                raise ValueError("invalid DATA header")
            count = int(match[1])
        payload = stream.read(MAX_BYTES + 1)
        if framed and zlib.crc32(payload) != int(match[2], 16):
            raise ValueError("burst CRC32 mismatch")
    return decode(payload, count)


def demo_tone(count=4096):
    # Change frequency midway so both IQ orientation and frame order are visible.
    samples = []
    for n in range(count):
        cycles = 1 / 8 if n < count // 2 else -1 / 4
        angle = 2 * math.pi * n * cycles
        samples.append(complex(round(320 * math.cos(angle)), round(320 * math.sin(angle))))
    return samples
