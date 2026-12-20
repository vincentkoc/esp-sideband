"""Offline sample-aligned DF17 extended squitters at 2 MS/s."""

from pathlib import Path

from .cap20 import MAX_SAMPLES

# Synthetic identification message: zero address, test callsign SIDEBAND.
LAB_FRAME = bytes.fromhex("8d000000085c15851050cbb850ba")
PREAMBLE = (0, 2, 7, 9)
FRAME_SAMPLES = 16 + 2 * 112


def syndrome(frame):
    remainder = int.from_bytes(frame, "big")
    while remainder.bit_length() > 24:
        remainder ^= 0x1FFF409 << (remainder.bit_length() - 25)
    return remainder


def inspect_frame(frame):
    if len(frame) != 14 or frame[0] >> 3 != 17:
        raise ValueError("expected a 112-bit DF17 extended squitter")
    if syndrome(frame):
        raise ValueError("Mode S CRC mismatch")
    return {"df": 17, "type_code": frame[4] >> 3, "crc": "ok"}


def lab_iq():
    pulses = [n in PREAMBLE for n in range(16)]
    for byte in LAB_FRAME:
        for shift in reversed(range(8)):
            bit = (byte >> shift) & 1
            pulses.extend((bit, 1 - bit))
    return [0j] * 11 + [complex(70, 40) * pulse for pulse in pulses] + [0j] * 8


def read_cu8(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError("CU8 input must be a regular file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_SAMPLES * 2 + 1)
    if not raw or len(raw) % 2 or len(raw) > MAX_SAMPLES * 2:
        raise ValueError("invalid CU8 length")
    return [complex(raw[i] - 127.5, raw[i + 1] - 127.5) for i in range(0, len(raw), 2)]


def decode_iq(samples):
    power = [s.real * s.real + s.imag * s.imag for s in samples]
    offset = 0
    frames = []
    while offset + FRAME_SAMPLES <= len(power):
        # At 2 MS/s, one sample corresponds to one half-bit pulse slot.
        preamble = power[offset : offset + 16]
        high = min(preamble[n] for n in PREAMBLE)
        low = max(preamble[n] for n in range(16) if n not in PREAMBLE)
        if high > 3 * low:
            threshold = (low + high) / 2
            bits = 0
            for i in range(offset + 16, offset + FRAME_SAMPLES, 2):
                first, second = power[i : i + 2]
                if (first > threshold) == (second > threshold):
                    break
                bits = (bits << 1) | (first > second)
            else:
                frame = bits.to_bytes(14, "big")
                if frame[0] >> 3 == 17 and syndrome(frame) == 0:
                    frames.append({"sample": offset, **inspect_frame(frame)})
                    offset += FRAME_SAMPLES
                    continue
        offset += 1
    return frames
