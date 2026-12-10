import os
import socket
import time
import unittest
from threading import Event
from unittest.mock import Mock, patch

from test_socketcan import link

try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication is not None and hasattr(socket, "AF_CAN"),
                     "PySide6 and Linux socket constants required")
class SocketCanGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def wait_until(self, predicate, timeout=2):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate())

    def test_select_connect_display_and_disconnect(self):
        from buslink.gui.app import MainWindow
        from buslink.socketcan import CanFdFrame, URL_PREFIX, encode_frame

        with patch("buslink.gui.app.available_channels", return_value=["can0"]):
            win = MainWindow()
        try:
            self.assertFalse(win._interface_actions[1].isVisible())
            self.assertEqual(win.port.findData(URL_PREFIX + "can1"), -1)
            win.port.setCurrentIndex(win.port.findData(URL_PREFIX + "can0"))
            self.assertTrue(win._interface_actions[1].isVisible())
            self.assertEqual([win.interface.itemText(i) for i in range(win.interface.count())],
                             ["CAN", "CAN FD"])
            self.assertNotIn("#2ea043", win.st_interface.styleSheet())
            win.interface.setCurrentIndex(1)
            win.bitrate.setCurrentIndex(win.bitrate.findData(250_000))
            configured = link(True)
            configured["linkinfo"]["info_data"]["bittiming"]["bitrate"] = 250_000

            sock = Mock()
            sock.bind.side_effect = OSError("bind failed")
            with patch("buslink.socketcan.read_link",
                       side_effect=[link(True), configured, configured]), \
                    patch("buslink.socketcan.configure_link") as configure, \
                    patch("buslink.socketcan.socket.socket", return_value=sock), \
                    patch.object(QMessageBox, "warning") as warn:
                win.connect_btn.setChecked(True)
                self.wait_until(lambda: win._socketcan_connect is None)
                warn.assert_called_once()
                configure.assert_called_once_with("can0", 250_000, 2_000_000)
                self.assertIsNone(win.device)
                self.assertNotIn("#2ea043", win.st_interface.styleSheet())

                sock.bind.side_effect = None
                raw = encode_frame(CanFdFrame(0x123, bytes(12)))
                # Hold the receive loop so the confirmed connection can be observed first.
                receive = Event()

                def recvmsg(size):
                    if not receive.wait(1):
                        raise socket.timeout
                    return next(replies)

                def datagrams():
                    yield raw, [], 0, ("can0",)
                    raise OSError("link removed")

                replies = datagrams()
                sock.recvmsg.side_effect = recvmsg
                win.connect_btn.setChecked(True)
                self.wait_until(lambda: win._socketcan_connect is None)
                self.assertTrue(win.device.connected)
                self.assertIn("#2ea043", win.st_interface.styleSheet())
                self.assertIsInstance(win.transmit.frame_at(0), CanFdFrame)
                receive.set()
                win.device._thread.join(timeout=1)
                win._drain()
                self.assertEqual(win.trace.data(win.trace.index(0, 1)), "RX FD")
                self.assertIsNone(win.device)
                self.assertNotIn("#2ea043", win.st_interface.styleSheet())
        finally:
            win.close()

    def test_gui_remains_responsive_and_allows_disconnect(self):
        self._cancel_during_configuration(close_window=False)

    def test_close_during_configuration_defers_teardown(self):
        self._cancel_during_configuration(close_window=True)

    def _cancel_during_configuration(self, *, close_window):
        from buslink.gui.app import MainWindow
        from buslink.socketcan import URL_PREFIX

        with patch("buslink.gui.app.available_channels", return_value=["can0"]):
            win = MainWindow()
        win.show()
        win.port.setCurrentIndex(win.port.findData(URL_PREFIX + "can0"))
        before = link()
        before["flags"] = []
        entered, release, heartbeat = Event(), Event(), Event()

        def configure(*args):
            entered.set()
            if not release.wait(5):
                raise OSError("test did not release helper")

        try:
            with patch("buslink.socketcan.read_link", return_value=before), \
                    patch("buslink.socketcan.configure_link", side_effect=configure) as apply, \
                    patch("buslink.socketcan.socket.socket") as create, \
                    patch.object(QMessageBox, "warning") as warn:
                try:
                    win.connect_btn.click()
                    self.wait_until(entered.is_set)
                    QTimer.singleShot(0, heartbeat.set)
                    self.wait_until(heartbeat.is_set)
                    self.assertIsNone(win.device)
                    self.assertIsNone(win.sender.device)
                    self.assertFalse(win.transmit.enabled_for_sending)
                    self.assertNotIn("#2ea043", win.st_interface.styleSheet())
                    if close_window:
                        self.assertFalse(win.close())
                        self.assertTrue(win.isVisible())
                    else:
                        win.connect_btn.click()
                        self.assertFalse(win.connect_btn.isEnabled())
                    self.assertIsNotNone(win._socketcan_connect)
                finally:
                    release.set()
                    self.wait_until(lambda: win._socketcan_connect is None)
                if close_window:
                    self.wait_until(lambda: not win.isVisible())
                else:
                    self.assertTrue(win.connect_btn.isEnabled())
                apply.assert_called_once_with("can0", 500_000, None)
                create.assert_not_called()
                warn.assert_not_called()
                self.assertIsNone(win.device)
                self.assertNotIn("#2ea043", win.st_interface.styleSheet())
        finally:
            win.close()
