import os
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from buslink.gui.app import MainWindow
from buslink.gui.can_config import CanConfig, ConnectionSettings
from buslink.socketcan import URL_PREFIX


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_restores_last_can_port_interface_bitrate_without_connecting(app, tmp_path):
    path = tmp_path / "can.json"
    with patch("buslink.gui.app.available_channels", return_value=["can0", "can1"]), \
            patch("buslink.gui.app.list_ports", return_value=[]), \
            patch("buslink.gui.app.SocketCanConnectThread.start") as start:
        first = MainWindow(path)
        try:
            first.port.setCurrentIndex(first.port.findData(URL_PREFIX + "can1"))
            first.interface.setCurrentIndex(1)
            first.bitrate.setCurrentIndex(first.bitrate.findData(250_000))
            first.transmit.add_row(cyclic=True)
            QTest.qWait(400)
            assert CanConfig(path).connection == ConnectionSettings(URL_PREFIX + "can1", True, 250_000)
        finally:
            first.close()
        restored = MainWindow(path)
        try:
            assert restored.port.currentData() == URL_PREFIX + "can1"
            assert restored.interface.currentData() is True
            assert restored.bitrate.currentData() == 250_000
            assert restored.transmit.definitions()[0].cyclic is True
            assert not restored.transmit.enabled_for_sending
            assert not restored.connect_btn.isChecked()
            assert restored.device is None and restored.sender.device is None
            start.assert_not_called()
            for size in (32, 48):
                assert not restored.windowIcon().pixmap(size, size).isNull()
            restored.interface.setCurrentIndex(0)
            restored.bitrate.setCurrentIndex(restored.bitrate.findData(125_000))
        finally:
            restored.close()
        assert CanConfig(path).connection == ConnectionSettings(URL_PREFIX + "can1", False, 125_000)


def test_missing_saved_port_disables_connect_and_refresh_recovers_it(app, tmp_path):
    path = tmp_path / "can.json"
    config = CanConfig(path)
    config.connection = ConnectionSettings(URL_PREFIX + "can1", True, 250_000)
    config.save([])
    with patch("buslink.gui.app.available_channels", return_value=["can0"]) as channels, \
            patch("buslink.gui.app.list_ports", return_value=[]):
        win = MainWindow(path)
        try:
            assert win.port.currentIndex() == -1
            assert win.port.currentText() == ""
            assert "can1" in win.port.lineEdit().placeholderText()
            assert not win.connect_btn.isEnabled()
            win.connect_device()
            assert win.device is None and win._socketcan_connect is None
            assert not win.transmit.enabled_for_sending
            channels.return_value = ["can0", "can1"]
            win.refresh_ports()
            assert win.port.currentData() == URL_PREFIX + "can1"
            assert win.connect_btn.isEnabled()
            assert not win.connect_btn.isChecked()
        finally:
            win.close()
    assert CanConfig(path).connection == config.connection


def test_raspberry_pi_desktop_entry_targets_group_launcher():
    packaging = Path(__file__).resolve().parents[2] / "packaging" / "raspberry-pi"
    desktop = QSettings(str(packaging / "buslink.desktop"), QSettings.Format.IniFormat)
    desktop.beginGroup("Desktop Entry")
    assert desktop.value("Name") == "BusLink"
    assert desktop.value("Comment") == "CAN / CAN FD Analyzer"
    assert desktop.value("Icon") == "buslink"
    assert desktop.value("Terminal") == "false"
    assert desktop.value("Exec") == desktop.value("TryExec") == "/home/pi/.local/bin/buslink-launch"
    launcher = (packaging / "buslink-launch").read_text()
    assert 'sg buslink-can -c' in launcher
    assert '$HOME/.venvs/buslink/bin/buslink-gui' in launcher
