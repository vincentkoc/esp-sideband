import io
import threading
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from esp_sideband import __main__ as cli
from esp_sideband import app, console, tui
from tests.test_motion import packet


class AppAndCliTest(unittest.TestCase):
    def test_app_stays_alive_when_browser_hands_off_window(self):
        with (
            patch.object(console, "start_server") as start,
            patch.object(app, "build_browser_command", return_value=["browser"]),
            patch.object(app.subprocess, "Popen") as launch,
            patch.object(threading, "Thread") as thread,
            patch("builtins.print"),
        ):
            start.return_value.server_address = ("127.0.0.1", 8765)
            app.main([])
        launch.assert_called_once()
        thread.return_value.join.assert_called_once()
        launch.return_value.terminate.assert_not_called()
        start.return_value.server_close.assert_called_once()

    def test_usb_help_is_available_without_optional_pyserial(self):
        for command in ("sweep", "csi-live"):
            with self.subTest(command=command), patch.dict("sys.modules", serial=None):
                buf = io.StringIO()
                with redirect_stdout(buf), self.assertRaises(SystemExit) as exc:
                    cli.main([command, "--help"])
                self.assertEqual(exc.exception.code, 0)
                self.assertIn("--serial-sha256", buf.getvalue())

    def test_browser_command_desktop_and_pocket(self):
        desk = app.build_browser_command("http://127.0.0.1:9000/", pocket=False, browser="/bin/chrome")
        self.assertEqual(desk, ["/bin/chrome", "--app=http://127.0.0.1:9000/", "--window-size=1180,680"])
        pock = app.build_browser_command("http://127.0.0.1:9000/", pocket=True, browser="/bin/chrome")
        self.assertEqual(pock, ["/bin/chrome", "--app=http://127.0.0.1:9000/", "--window-size=480,270"])

    def test_tui_live_sse_watch(self):
        st = console.ConsoleState(source_label="sse-tui")
        for i in range(1320):
            st.push_csi_line(packet(i, shift=8 if 1260 <= i < 1272 else 0))
        srv = console.start_server(st, "127.0.0.1", 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            buf = io.StringIO()
            n = tui.watch_sse(f"http://127.0.0.1:{port}", band="csi", width=40, max_frames=1, out=buf)
            self.assertEqual(n, 1)
            out = buf.getvalue()
            self.assertIn("ESP-SIDEBAND · CSI", out)
            self.assertTrue(all(len(line) <= 40 for line in out.splitlines()))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_unified_cli_dispatches_tui(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["tui", "--band", "menu", "--width", "36"])
        self.assertIn("ESP-SIDEBAND // MENU", buf.getvalue())
