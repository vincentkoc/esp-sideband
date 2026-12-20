import json
import os
import socket
import threading
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from esp_sideband import device


class Selection(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name, "allocation.json")
        self.port = "/dev/cu.usbmodemLAB"
        self.row = dict(vid="2886", pid="8045", port=self.port, location="0xabc00000")
        self.save()
        self.binding = device.Binding.load(self.path, self.port)

    def save(self):
        self.path.write_text(json.dumps(self.row))
        self.path.chmod(0o600)

    def test_binding_private_exact_and_complete(self):
        self.assertEqual(self.binding.tty, "/dev/tty.usbmodemLAB")
        for requested in (self.binding.tty, self.port + "2", "auto"):
            with self.assertRaises(ValueError):
                device.Binding.load(self.path, requested)
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            device.Binding.load(self.path, self.port)
        for key, value in (
            ("vid", "ffff"),
            ("pid", "0045"),
            ("location", "*"),
            ("location", "0x00000000"),
            ("extra", "auto"),
        ):
            with self.subTest(key=key, value=value), patch.dict(self.row, {key: value}):
                self.save()
                with self.assertRaises(ValueError):
                    device.Binding.load(self.path, self.port)

    def test_nonregular_binding_is_rejected_before_open(self):
        fifo = self.path.with_suffix(".fifo")
        os.mkfifo(fifo)
        with patch.object(os, "open") as opened, self.assertRaises(ValueError):
            device.Binding.load(fifo, self.port)
        opened.assert_not_called()

    def test_identity(self):
        good = b"2886 8045 0xabc00000 789 1\n"
        with patch.object(device, "run_checked") as run:
            run.return_value = CompletedProcess([], 0, good, b"")
            self.assertEqual(device.registry(self.binding), (b"789", True))
            self.assertEqual(run.call_args.args[0][1:], [self.port, self.binding.tty])
            for bad in (
                b"",
                good + good,
                good.replace(b"abc", b"abd"),
                good.replace(b"8045", b"0045"),
                good.replace(b"2886", b"1234"),
            ):
                run.return_value = CompletedProcess([], 0, bad, b"")
                with self.assertRaises(ValueError):
                    device.registry(self.binding)

    def test_ownership_both_aliases_and_ambiguous_results(self):
        with patch.object(device, "run_checked") as run:
            run.return_value = CompletedProcess([], 1, b"", b"")
            device.check_holders(self.binding)
            self.assertEqual(run.call_args.args[0][-2:], [self.port, self.binding.tty])
            for code, out, err in ((0, b"p5\n", b""), (1, b"", b"warning"), (2, b"", b""), (0, b"", b"")):
                run.return_value = CompletedProcess([], code, out, err)
                with self.assertRaises(ValueError):
                    device.check_holders(self.binding)
            ours = f"p{os.getpid()}\nf42\n".encode()
            run.return_value = CompletedProcess([], 0, ours, b"")
            device.check_holders(self.binding, opened_fd=42)
            run.return_value = CompletedProcess([], 0, ours + b"p5\n", b"")
            with self.assertRaises(ValueError):
                device.check_holders(self.binding, opened_fd=42)

    def test_no_open_on_failed_preflight_or_selection_only(self):
        with patch.object(device, "preflight") as preflight, patch.object(os, "open") as opened:
            preflight.side_effect = ValueError("busy")
            with self.assertRaises(ValueError):
                device.device_command(self.binding, "caps")
            preflight.side_effect = None
            preflight.return_value = ((b"123", False), ())
            self.assertFalse(device.device_command(self.binding, "select")["opened"])
            with self.assertRaisesRegex(ValueError, "firmware"):
                device.device_command(self.binding, "caps")
            opened.assert_not_called()

    @patch("esp_sideband.device.check_holders")
    @patch("esp_sideband.device.nodes")
    @patch("esp_sideband.device.registry")
    def test_replacement_aborts_before_serial_data(self, registry, nodes, holders):
        import fcntl

        registry.side_effect = [(b"1", True), (b"2", True)]
        nodes.return_value = ((1, 2, 3), (4, 5, 6))
        with (
            patch.object(device.sys, "platform", "darwin"),
            patch.object(os, "open", return_value=4),
            patch.object(os, "fstat"),
            patch.object(os, "close") as close,
            patch.object(fcntl, "ioctl"),
            patch.object(device, "exchange") as exchange,
        ):
            with self.assertRaisesRegex(ValueError, "changed"):
                device.device_command(self.binding, "caps")
            close.assert_called_once_with(4)
            exchange.assert_not_called()

    def test_command_wire_roundtrip_and_truncation(self):
        for response in (b"SB/1 PONG\n", b"truncated"):
            with self.subTest(response=response):
                client, peer = socket.socketpair()
                with client, peer:

                    def serve():
                        buf = b""
                        while not buf.endswith(b"\n"):
                            chunk = peer.recv(16)
                            if not chunk:
                                return
                            buf += chunk
                        if buf == b"PING\n":
                            peer.sendall(response)
                        peer.shutdown(socket.SHUT_WR)

                    worker = threading.Thread(target=serve)
                    worker.start()
                    try:
                        if response.endswith(b"\n"):
                            self.assertEqual(device.exchange(client.fileno(), b"PING"), response[:-1])
                        else:
                            with self.assertRaises(ValueError):
                                device.exchange(client.fileno(), b"PING")
                    finally:
                        worker.join(3)

    def test_negotiation_over_owned_pty(self):
        # Actual raw tty setup and byte exchange, with synthetic registry/ownership.
        import fcntl
        import pty
        import termios

        for action, caps, expected in (
            ("caps", b"SB/1 USB LORA=NONE RF=IDLE", "none"),
            ("lora-rx", b"SB/1 USB LORA=SX1262_RX RF=IDLE", "match"),
            ("lora-rx", b"SB/1 USB LORA=NONE RF=IDLE", None),
            ("caps", b"UNKNOWN", None),
        ):
            with self.subTest(action=action, caps=caps):
                master, slave = pty.openpty()
                info = os.fstat(slave)
                ids = ((info.st_dev, info.st_ino, info.st_rdev), ())
                key = (b"321", True)
                requests = []

                def serve():
                    from select import select

                    for reply in (caps, b"SB/1 LAB MATCH"):
                        if not select([master], [], [], 1)[0]:
                            return
                        cmd = os.read(master, 64)
                        requests.append(cmd)
                        os.write(master, reply + b"\n")
                        if action == "caps" or expected is None:
                            return

                thread = threading.Thread(target=serve)
                thread.start()
                try:
                    with (
                        patch.object(device, "preflight", return_value=(key, ids)),
                        patch.object(device, "registry", return_value=key),
                        patch.object(device, "nodes", return_value=ids),
                        patch.object(device, "check_holders"),
                        patch.object(os, "open", return_value=os.dup(slave)),
                        patch.object(fcntl, "ioctl") as ioctl,
                    ):
                        if expected is None:
                            with self.assertRaises(ValueError):
                                device.device_command(self.binding, action)
                        else:
                            result = device.device_command(self.binding, action)
                            field = "lora_profile" if action == "caps" else "lab_packet"
                            self.assertEqual(result[field], expected)
                        self.assertEqual(ioctl.call_args_list[0].args[1], termios.TIOCEXCL)
                    self.assertEqual(
                        requests, [b"CAPS?\n", b"LORA RX\n"] if expected == "match" else [b"CAPS?\n"]
                    )
                finally:
                    thread.join(2)
                    os.close(master)
                    os.close(slave)

    @unittest.skipUnless(device.sys.platform == "darwin", "macOS lsof")
    def test_real_holder_parser_on_owned_pty(self):
        import pty

        master, slave = pty.openpty()
        other_master, other_slave = pty.openpty()
        try:
            # Keep a second fixture node present with no open slave descriptor.
            fixture = device.Binding(os.ttyname(slave), os.ttyname(other_slave), self.binding.location)
            os.close(other_slave)
            with self.assertRaises(ValueError):
                device.check_holders(fixture)
            device.check_holders(fixture, opened_fd=slave)
            second = os.dup(slave)
            try:
                with self.assertRaises(ValueError):
                    device.check_holders(fixture, opened_fd=slave)
            finally:
                os.close(second)
        finally:
            os.close(other_master)
            os.close(slave)
            os.close(master)
