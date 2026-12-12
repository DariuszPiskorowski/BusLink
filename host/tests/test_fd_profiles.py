import os
import socket
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from buslink.fd_profile import FDProfile, Timing
from buslink.socketcan import CONFIG_HELPER, SocketCanDevice, configure_link
from buslink.device import DeviceError


TSG3 = FDProfile("Bench", 500000, 500000, Timing(125, 6, 6, 3, 3), Timing(50, 13, 14, 12, 12))


class ProfileTests(unittest.TestCase):
    def test_bad_timing(self):
        for timing in (replace(TSG3.data, sjw=13), replace(TSG3.data, tq=51)):
            with self.assertRaises(ValueError):
                replace(TSG3, data=timing)

    def test_older_helper_rejected(self):
        from subprocess import CalledProcessError
        error = CalledProcessError(1, ["buslink-can-config"], stderr="Usage: buslink-can-config")
        with patch("buslink.socketcan.subprocess.run", side_effect=error):
            with self.assertRaisesRegex(DeviceError, "updated"):
                configure_link("can1", 500000, 500000, TSG3)

    def test_exact_arguments(self):
        with patch("buslink.socketcan.subprocess.run") as run:
            configure_link("can1", 500000, 500000, TSG3)
        self.assertEqual(run.call_args.args[0], [CONFIG_HELPER, "can1", "fd", "500000",
                         "500000", "125", "6", "6", "3", "3", "50", "13", "14", "12", "12"])

    @unittest.skipUnless(hasattr(socket, "AF_CAN"), "Linux CAN required")
    def test_matching_link(self):
        dev = SocketCanDevice("can1", fd=True, profile=TSG3)
        config = {"state": "ERROR-ACTIVE",
                  "bittiming": dict(bitrate=500000, **asdict(TSG3.nominal)),
                  "data_bittiming": dict(bitrate=500000, **asdict(TSG3.data))}
        link = {"flags": ["UP"], "mtu": 72, "linkinfo": {"info_kind": "can", "info_data": config}}
        with patch("buslink.socketcan.read_link", return_value=link), \
                patch("buslink.socketcan.configure_link") as apply, \
                patch("buslink.socketcan.socket.socket"), patch("buslink.socketcan.threading.Thread"):
            dev.can_open()
            dev.close()
            apply.assert_not_called()
            config["data_bittiming"]["sjw"] = 1
            with self.assertRaises(DeviceError):
                dev.can_open()
            apply.assert_called_once_with("can1", 500000, 500000, TSG3)

    def test_gui_save_and_restore(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PySide6 required")
        from buslink.gui.app import MainWindow
        from buslink.gui.fd_profiles import ProfileDialog
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root, patch("buslink.gui.app.available_channels", return_value=["can1"]):
            path = Path(root) / "can.json"
            path.write_text('{"version":2,"connection":{"port":"socketcan://can1","fd":true,'
                            '"bitrate":250000},"tx_frames":[],"trace_descriptions":[],'
                            '"legacy_trace_descriptions":[]}', encoding="utf-8")
            win = MainWindow(path)
            try:
                self.assertEqual(win.fd_profile.currentData(), "")
                self.assertEqual(win.bitrate.currentData(), 250000)
                win.port.setCurrentIndex(win.port.findData("socketcan://can1"))
                win.interface.setCurrentIndex(1)
                self.assertEqual(win.fd_profile.count(), 1)
                win._can_config.fd_profiles[TSG3.name] = TSG3
                win._populate_profiles("")
                win.fd_profile.setCurrentIndex(win.fd_profile.findData(TSG3.name))
                self.assertTrue(win._profile_action.isVisible())
                self.assertFalse(win._rate_actions[1].isVisible())
                with patch("buslink.gui.app.SocketCanConnectThread") as worker:
                    win.connect_device()
                    worker.assert_called_once_with("socketcan://can1", 500000, True, win, TSG3)
                    win._socketcan_connect = None
                    win._set_connected(False)

                def copy_profile(dialog):
                    dialog.name.setText("Test bench")
                    dialog.save()
                    return dialog.result()

                with patch.object(ProfileDialog, "exec", copy_profile):
                    win._edit_profile()
                self.assertEqual(win.fd_profile.currentData(), "Test bench")
            finally:
                win.close()
                app.processEvents()
            win = MainWindow(path)
            try:
                self.assertEqual(win.fd_profile.currentData(), "Test bench")
                self.assertEqual(win._can_config.fd_profiles["Test bench"], replace(TSG3, name="Test bench"))
                win.interface.setCurrentIndex(0)
                self.assertFalse(win._profile_action.isVisible())
                self.assertTrue(win._rate_actions[1].isVisible())
            finally:
                win.close()
