import json
import os
from pathlib import Path
import socket
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from wavedeck import device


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
        for key, value in (("vid", "ffff"), ("pid", "0045"), ("location", "*"),
                           ("location", "0x00000000"), ("extra", "auto")):
            with self.subTest(key=key, value=value), patch.dict(self.row, {key: value}):
                self.save()
                with self.assertRaises(ValueError):
                    device.Binding.load(self.path, self.port)

    def test_identity(self):
        good = b"2886 8045 0xabc00000 789\n"
        with patch.object(device, "run_checked") as run:
            run.return_value = CompletedProcess([], 0, good, b"")
            self.assertEqual(device.registry(self.binding), b"789")
            self.assertEqual(run.call_args.args[0][1:], [self.port, self.binding.tty])
            for bad in (b"", good + good, good.replace(b"abc", b"abd"),
                        good.replace(b"8045", b"0045"), good.replace(b"2886", b"1234")):
                run.return_value = CompletedProcess([], 0, bad, b"")
                with self.assertRaises(ValueError):
                    device.registry(self.binding)

    def test_ownership_both_aliases_and_ambiguous_results(self):
        with patch.object(device, "run_checked") as run:
            run.return_value = CompletedProcess([], 1, b"", b"")
            device.check_holders(self.binding)
            self.assertEqual(run.call_args.args[0][-2:], [self.port, self.binding.tty])
            for code, out, err in ((0, b"p5\n", b""), (1, b"", b"warning"),
                                   (2, b"", b""), (0, b"", b"")):
                run.return_value = CompletedProcess([], code, out, err)
                with self.assertRaises(ValueError):
                    device.check_holders(self.binding)
            ours = f"p{os.getpid()}\n".encode()
            run.return_value = CompletedProcess([], 0, ours, b"")
            device.check_holders(self.binding, opened=True)
            run.return_value = CompletedProcess([], 0, ours + b"p5\n", b"")
            with self.assertRaises(ValueError):
                device.check_holders(self.binding, opened=True)

    def test_no_open_on_failed_preflight_or_selection_only(self):
        with patch.object(device, "preflight") as preflight, patch.object(os, "open") as opened:
            preflight.side_effect = ValueError("busy")
            with self.assertRaises(ValueError):
                device.device_command(self.binding, "caps")
            preflight.side_effect = None
            preflight.return_value = (b"123", ())
            self.assertFalse(device.device_command(self.binding, "select")["opened"])
            opened.assert_not_called()

    @patch("wavedeck.device.check_holders")
    @patch("wavedeck.device.nodes")
    @patch("wavedeck.device.registry")
    def test_replacement_aborts_before_serial_data(self, registry, nodes, holders):
        import fcntl
        registry.side_effect = [b"1", b"2"]
        nodes.return_value = ((1, 2, 3), (4, 5, 6))
        with patch.object(device.sys, "platform", "darwin"), patch.object(os, "open", return_value=4), \
                patch.object(os, "fstat"), patch.object(os, "close") as close, \
                patch.object(fcntl, "ioctl"), patch.object(device, "exchange") as exchange:
            with self.assertRaisesRegex(ValueError, "changed"):
                device.device_command(self.binding, "caps")
            close.assert_called_once_with(4)
            exchange.assert_not_called()

    def test_command_wire_roundtrip_and_truncation(self):
        for response in (b"WD/1 PONG\n", b"truncated"):
            with self.subTest(response=response):
                client, peer = socket.socketpair()
                with client, peer:
                    def serve():
                        buf = b""
                        while not buf.endswith(b"\n"):
                            buf += peer.recv(16)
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
