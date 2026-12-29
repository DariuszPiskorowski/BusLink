import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "PySide6 required")
class ProfileFramesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import json
        from buslink.gui.app import MainWindow
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "can.json"
        self.path.write_text(json.dumps({
            "version": 2, "connection": {"port": "socketcan://can1", "fd": True, "fd_profile": "Driver"},
            "fd_profiles": [dict(name=name, bitrate=500000, data_bitrate=500000)
                            for name in ("Driver", "Door")],
            "tx_frames": [dict(can_id=0x123, extended=False, payload="AA BB", dlc=2, rtr=False,
                               cyclic=True, cycle_ms=75, description="LED")],
            "trace_descriptions": [], "legacy_trace_descriptions": []}))
        channels = patch("buslink.gui.app.available_channels", return_value=["can1"])
        channels.start()
        self.addCleanup(channels.stop)
        self.win = MainWindow(self.path)
        self.addCleanup(self.win.close)

    def select(self, name):
        self.win.fd_profile.setCurrentIndex(self.win.fd_profile.findData(name))

    def test_isolation_and_restart(self):
        from PySide6.QtCore import Qt
        from buslink.gui.app import MainWindow
        from buslink.gui.transmit import COL_ACTIVE, COL_ID
        panel = self.win.transmit
        original = panel.definitions()
        self.assertEqual(original[0].can_id, 0x123)
        panel.table.item(0, COL_ID).setText("456")
        panel.add_row("1BFE5200", "AA " * 64, extended=True)
        driver = panel.definitions()
        self.select("Door")
        self.assertEqual(panel.definitions(), original)
        panel.table.item(0, COL_ID).setText("789")
        door = panel.definitions()
        self.select("Driver")
        self.assertEqual(panel.definitions(), driver)
        self.assertEqual(panel.table.item(0, COL_ACTIVE).checkState(), Qt.CheckState.Unchecked)
        self.win.interface.setCurrentIndex(0)
        self.assertEqual(panel.definitions(), original)
        self.win.interface.setCurrentIndex(1)
        self.assertEqual(panel.definitions(), driver)
        self.win.close()
        reopened = MainWindow(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.transmit.definitions(), driver)
        reopened.fd_profile.setCurrentIndex(reopened.fd_profile.findData("Door"))
        self.assertEqual(reopened.transmit.definitions(), door)

    def test_bad_edit_blocks_switch(self):
        from buslink.gui.transmit import COL_ID
        item = self.win.transmit.table.item(0, COL_ID)
        item.setText("ZZ")
        self.select("Door")
        self.assertEqual(self.win.fd_profile.currentData(), "Driver")
        self.assertEqual(item.text(), "ZZ")
        item.setText("123")
        self.select("Door")
        self.assertEqual(self.win.fd_profile.currentData(), "Door")

    def test_copy_and_empty_list(self):
        from buslink.gui.fd_profiles import ProfileDialog
        from buslink.gui.can_config import CanConfig
        def copy(dialog):
            dialog.name.setText("Passenger")
            dialog.save()
            return dialog.result()

        panel = self.win.transmit
        panel.add_row("777", "00")
        driver = panel.definitions()
        with patch.object(ProfileDialog, "exec", copy):
            self.win._edit_profile()
        self.assertEqual(panel.definitions(), driver)
        panel.table.setRowCount(0)
        self.select("Driver")
        self.assertEqual(panel.definitions(), driver)
        self.win.close()
        self.assertEqual(CanConfig(self.path).profile_frames["Passenger"], [])
