import json
import os
import socket
import time
from queue import Empty, Queue
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from threading import Event
from unittest.mock import Mock, patch

from test_socketcan import link

try:
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest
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

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config_path = Path(directory.name) / "can.json"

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
            win = MainWindow(self.config_path)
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
                win.transmit.add_row()
                self.assertIsInstance(win.transmit.frame_at(0), CanFdFrame)
                receive.set()
                win.device._thread.join(timeout=1)
                win._drain()
                self.assertEqual(win.trace.data(win.trace.index(0, 1)), "RX FD")
                description = win.trace.index(0, win.trace.description_column)
                self.assertEqual(description.data(Qt.ItemDataRole.ToolTipRole), URL_PREFIX + "can0")
                self.assertIsNone(win.device)
                self.assertNotIn("#2ea043", win.st_interface.styleSheet())
        finally:
            win.close()

    def test_switch_theme_keeps_active_socketcan_rx_and_cyclic_tx(self):
        from buslink.gui.app import MainWindow
        from buslink.gui.trace import ASCII_COLUMN, CHANGED_BYTES_ROLE, DATA_COLUMN
        from buslink.gui.transmit import COL_ACTIVE
        from buslink.protocol import CanFrame, CanState, CanStatus
        from buslink.socketcan import URL_PREFIX, encode_frame

        with patch("buslink.gui.app.available_channels", return_value=["can0"]):
            win = MainWindow(self.config_path)
        win.port.setCurrentIndex(win.port.findData(URL_PREFIX + "can0"))
        win.filter_id.setText("123")
        win.color_changes.click()
        win.transmit.add_row(cycle=20, description="TX")
        frames = Queue()
        sock = Mock()

        def recvmsg(size):
            try:
                return frames.get(timeout=0.02), [], 0, ("can0",)
            except Empty:
                raise socket.timeout from None

        sock.recvmsg.side_effect = recvmsg
        sock.send.side_effect = len
        frames.put(encode_frame(CanFrame(0x123, b"A0")))
        try:
            with patch("buslink.socketcan.read_link", return_value=link()), \
                    patch("buslink.socketcan.configure_link"), \
                    patch("buslink.socketcan.socket.socket", return_value=sock):
                win.connect_btn.click()
                self.wait_until(lambda: win.device is not None and win.trace.rowCount() == 1)
                dev = win.device
                tx_active = win.transmit.table.item(0, COL_ACTIVE)
                tx_active.setCheckState(Qt.CheckState.Checked)
                self.wait_until(lambda: sock.send.call_count > 0)
                proxy = win.trace_view.model()
                desc = proxy.index(0, win.trace.description_column)
                self.assertTrue(proxy.setData(desc, "RX"))
                win._inbox.append(CanStatus(state=CanState.ERROR_WARNING))
                self.wait_until(lambda: "error warning" in win.st_state.text())

                before = sock.send.call_count
                settings = win._can_config.connection
                win.theme_button.click()
                self.assertIs(win.device, dev)
                self.assertTrue(dev.connected)
                self.assertIn(win._theme.warning, win.st_state.text())
                self.assertIn(win._theme.connected, win.st_interface.styleSheet())
                self.assertEqual(win._can_config.connection, settings)
                self.assertEqual(win.filter_id.text(), "123")
                self.assertEqual(desc.data(), "RX")
                self.assertEqual(win.transmit.definitions()[0].description, "TX")
                frames.put(encode_frame(CanFrame(0x123, b"A1")))
                self.wait_until(lambda: win.trace.rowCount() == 2 and sock.send.call_count > before)
                self.assertEqual(proxy.index(1, ASCII_COLUMN).data(), "A1")
                self.assertEqual(proxy.index(1, DATA_COLUMN).data(CHANGED_BYTES_ROLE), (1,))
                sock.close.assert_not_called()
        finally:
            win.close()

    def test_cyclic_tx_stops_on_link_loss_and_disconnect_and_never_resumes(self):
        from buslink.gui.app import MainWindow
        from buslink.gui.transmit import COL_ACTIVE
        from buslink.socketcan import URL_PREFIX

        with patch("buslink.gui.app.available_channels", return_value=["can0"]):
            win = MainWindow(self.config_path)
        win.port.setCurrentIndex(win.port.findData(URL_PREFIX + "can0"))
        win.transmit.add_row("456", "01", 5, description="SocketCAN cyclic")
        lost = Event()
        sock = Mock()
        sock.send.side_effect = len

        def recvmsg(size):
            if lost.wait(0.02):
                raise OSError("link removed")
            raise socket.timeout

        sock.recvmsg.side_effect = recvmsg
        active = win.transmit.table.item(0, COL_ACTIVE)

        def connect():
            win.connect_btn.click()
            self.wait_until(lambda: win.device is not None and win.device.connected)

        def assert_silent():
            before = sock.send.call_count
            QTest.qWait(60)
            self.assertEqual(sock.send.call_count, before)
            self.assertEqual(active.checkState(), Qt.CheckState.Unchecked)
            self.assertTrue(win.transmit.definitions()[0].cyclic)

        def arm():
            before = sock.send.call_count
            active.setCheckState(Qt.CheckState.Checked)
            self.wait_until(lambda: sock.send.call_count > before + 2)

        try:
            with patch("buslink.socketcan.read_link", return_value=link()), \
                    patch("buslink.socketcan.configure_link"), \
                    patch("buslink.socketcan.socket.socket", return_value=sock):
                connect()
                arm()
                win.connect_btn.click()  # disconnect
                self.assertIsNone(win.device)
                assert_silent()
                connect()
                assert_silent()
                arm()
                lost.set()
                self.wait_until(lambda: win.device is None)
                assert_silent()
                lost.clear()
                connect()
                assert_silent()
        finally:
            win.close()
        saved = json.loads(self.config_path.read_text())
        self.assertEqual([(row["can_id"], row["cyclic"]) for row in saved["tx_frames"]], [(0x456, True)])

    def test_gui_remains_responsive_and_allows_disconnect(self):
        self._cancel_during_configuration(close_window=False)

    def test_close_during_configuration_defers_teardown(self):
        self._cancel_during_configuration(close_window=True)

    def _cancel_during_configuration(self, *, close_window):
        from buslink.gui.app import MainWindow
        from buslink.socketcan import URL_PREFIX

        with patch("buslink.gui.app.available_channels", return_value=["can0"]):
            win = MainWindow(self.config_path)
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
