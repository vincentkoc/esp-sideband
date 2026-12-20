"""Explicit, allocation-bound macOS USB selection. Importing does no I/O."""

import json
import os
import re
import select
import stat
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USB_IDS = ("2886", "8045")
PORT = re.compile(r"/dev/cu\.usbmodem[A-Za-z0-9]+")
CAPS = {b"SB/1 USB LORA=NONE RF=IDLE": "none", b"SB/1 USB LORA=SX1262_RX RF=IDLE": "external-sx1262-rx"}


@dataclass(frozen=True)
class Binding:
    port: str
    tty: str
    location: str

    @classmethod
    def load(cls, path, requested):
        path = Path(path)
        if path.resolve().is_relative_to(ROOT) or path.is_symlink():
            raise ValueError("use a private binding file outside the checkout")
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("binding must be a regular file")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as stream:
            st = os.fstat(stream.fileno())
            if (
                not os.path.samestat(before, st)
                or not stat.S_ISREG(st.st_mode)
                or st.st_uid != os.getuid()
                or st.st_mode & 0o077
                or st.st_size > 1024
            ):
                raise ValueError("binding must be a private owner-only file")
            data = json.loads(stream.read(1025))
        if not isinstance(data, dict) or set(data) != {"vid", "pid", "location", "port"}:
            raise ValueError("invalid binding fields")
        if (data["vid"], data["pid"]) != USB_IDS:
            raise ValueError("binding must name the XIAO Sense application USB IDs")
        if not PORT.fullmatch(requested) or data["port"] != requested:
            raise ValueError("explicit port does not match the allocation")
        location = data["location"]
        if (
            not isinstance(location, str)
            or not re.fullmatch(r"0x[0-9a-f]{8}", location)
            or int(location, 16) == 0
        ):
            raise ValueError("expected a nonzero physical USB location ID")
        return cls(requested, requested.replace("/cu.", "/tty.", 1), location)


def run_checked(args):
    try:
        return subprocess.run(args, capture_output=True, timeout=5, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("device ownership or identity check timed out") from exc


def registry(binding):
    result = run_checked([ROOT / "build/usb-identity", binding.port, binding.tty])
    fields = result.stdout.split()
    expected = [field.encode() for field in (*USB_IDS, binding.location)]
    if (
        result.returncode
        or result.stderr
        or len(fields) != 5
        or fields[:3] != expected
        or not fields[3].isdigit()
        or fields[4] not in (b"0", b"1")
    ):
        raise ValueError("USB registry identity or location mismatch")
    return fields[3], fields[4] == b"1"


def nodes(binding):
    identity = []
    for name in (binding.port, binding.tty):
        info = os.lstat(name)
        if not stat.S_ISCHR(info.st_mode):
            raise ValueError("both serial aliases must be character devices")
        identity.append((info.st_dev, info.st_ino, info.st_rdev))
    return tuple(identity)


def check_holders(binding, opened_fd=None):
    result = run_checked(["/usr/sbin/lsof", "-nP", "-Fpf", "--", binding.port, binding.tty])
    if result.stderr:
        raise ValueError("cannot establish serial alias ownership")
    if opened_fd is None and result.returncode == 1 and not result.stdout:
        return
    # Darwin lsof returns 1 when one of the two selected names has no holder.
    if opened_fd is not None and result.returncode in (0, 1):
        ours = [f"p{os.getpid()}".encode(), f"f{opened_fd}".encode()]
        if result.stdout.splitlines() == ours:
            return
    raise ValueError("serial alias is busy or ownership is uncertain")


def preflight(binding):
    if sys.platform != "darwin":
        raise ValueError("USB selection requires macOS")
    key = registry(binding)
    identities = nodes(binding)
    check_holders(binding)
    return key, identities


def exchange(fd, command):
    deadline = time.monotonic() + 2
    pending = command + b"\n"
    while pending:
        _, writable, _ = select.select([], [fd], [], max(0, deadline - time.monotonic()))
        if not writable:
            raise ValueError("USB command timed out")
        pending = pending[os.write(fd, pending) :]
    reply = bytearray()
    while len(reply) < 64:
        ready, _, _ = select.select([fd], [], [], max(0, deadline - time.monotonic()))
        if not ready:
            break
        byte = os.read(fd, 1)
        if byte == b"\n":
            return bytes(reply)
        if not byte:
            break
        reply.extend(byte)
    raise ValueError("missing or invalid ESP-Sideband response")


def device_command(binding, action):
    import fcntl
    import termios
    import tty

    key, identities = preflight(binding)
    if action == "select":
        return {"selected": "xiao-nrf52840-sense", "transport": "usb", "opened": False}
    if not key[1]:
        raise ValueError("bound board is not running ESP-Sideband USB firmware")
    if action not in ("caps", "lora-rx"):
        raise ValueError("unknown device action")
    fd = os.open(binding.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        fcntl.ioctl(fd, termios.TIOCEXCL)
        info = os.fstat(fd)
        if (
            registry(binding) != key
            or nodes(binding) != identities
            or identities[0] != (info.st_dev, info.st_ino, info.st_rdev)
        ):
            raise ValueError("serial device changed during selection")
        check_holders(binding, opened_fd=fd)
        attrs = termios.tcgetattr(fd)
        tty.cfmakeraw(attrs)
        attrs[4:6] = [termios.B115200, termios.B115200]
        termios.tcsetattr(fd, termios.TCSAFLUSH, attrs)
        fcntl.ioctl(fd, termios.TIOCMBIS, struct.pack("i", termios.TIOCM_DTR))
        capability = CAPS.get(exchange(fd, b"CAPS?"))
        if capability is None:
            raise ValueError("unrecognized ESP-Sideband capability response")
        if action == "caps":
            return {"protocol": 1, "transport": "usb", "lora_profile": capability, "rf": "idle"}
        if capability != "external-sx1262-rx":
            raise ValueError("external SX1262 profile required")
        response = exchange(fd, b"LORA RX")
        results = {b"SB/1 LAB MATCH": "match", b"SB/1 LAB MISS": "no-match", b"SB/1 LAB TIMEOUT": "timeout"}
        if response not in results:
            raise ValueError("external radio unavailable or invalid response")
        return {"lab_packet": results[response]}
    except termios.error as exc:
        raise ValueError("serial configuration failed") from exc
    finally:
        os.close(fd)
