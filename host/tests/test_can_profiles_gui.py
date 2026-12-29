"""Classic CAN profiles for the USB adapter: own bit rate and TX list, compatible storage."""
import json
import os
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from buslink import SIM_URL
from buslink import protocol as p
from buslink.fd_profile import CanProfile
from buslink.gui.app import MainWindow
from buslink.gui.can_config import CanConfig
from buslink.gui.can_profiles import CanProfileDialog
from buslink.gui.transmit import COL_ACTIVE, COL_CYCLE, COL_DATA, COL_DESCRIPTION, COL_ID

LEGACY = {
    "version": 2,
    "connection": {"port": "socketcan://can1", "fd": True, "bitrate": 500000, "fd_profile": "Bench FD"},
    "fd_profiles": [{"name": "Bench FD", "bitrate": 500000, "data_bitrate": 2000000,
                     "nominal": None, "data": None}],
    "profile_frames": {"Bench FD": [dict(can_id=0x1BFE5200, extended=True, payload="AA " * 11 + "AA",
                                         dlc=12, rtr=False, cyclic=False, cycle_ms=10, description="FD")]},
    "theme": "light",
    "discovery_masked": False,
    "tx_frames": [dict(can_id=0x123, extended=False, payload="01 02", dlc=2, rtr=False,
                       cyclic=True, cycle_ms=75, description="Default row")],
    "trace_descriptions": [],
    "legacy_trace_descriptions": [{"id": 1}],
}


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def open_window(path):
    with patch("buslink.gui.app.available_channels", return_value=["can1"]):
        return MainWindow(path)


def run_dialog(win, configure):
    def fake_exec(dialog):
        configure(dialog)
        return dialog.result()

    with patch.object(CanProfileDialog, "exec", fake_exec):
        win._edit_profile()


def select_usb(win):
    win.port.setCurrentIndex(win.port.findData(SIM_URL))


def test_legacy_file_loads_and_saves_compatibly(app, tmp_path):
    path = tmp_path / "can.json"
    path.write_text(json.dumps(LEGACY))
    config = CanConfig(path)
    assert not config.load_error and config.can_profiles == {} and config.can_profile == ""
    config.save(config.tx_frames)
    saved = json.loads(path.read_text())
    for key in ("connection", "fd_profiles", "profile_frames", "tx_frames", "theme", "discovery_masked",
                "legacy_trace_descriptions"):
        assert saved[key] == LEGACY[key], key
    assert saved["version"] == 2
    assert (saved["can_profiles"], saved["can_profile_frames"], saved["can_profile"]) == ([], {}, "")


@pytest.mark.parametrize("damage", [
    {"can_profiles": [{"name": "A", "bitrate": 12345}]},
    {"can_profiles": [{"name": "A", "bitrate": 500000}] * 2},
    {"can_profile_frames": {"Missing": []}},
    {"can_profiles": [{"name": "A", "bitrate": 500000}],
     "can_profile_frames": {"A": LEGACY["profile_frames"]["Bench FD"]}},  # 12 bytes on classic CAN
])
def test_invalid_classic_profiles_preserve_the_file(app, tmp_path, damage):
    path = tmp_path / "can.json"
    text = json.dumps({**LEGACY, **damage})
    path.write_text(text)
    win = open_window(path)
    try:
        assert win._can_config.load_error
        win.close()
        assert path.read_text() == text
    finally:
        win.close()


def test_create_edit_duplicate_delete_with_independent_rates_and_rows(app, tmp_path):
    path = tmp_path / "can.json"
    path.write_text(json.dumps(LEGACY))
    win = open_window(path)
    try:
        select_usb(win)
        panel = win.transmit
        assert win._can_profile_action.isVisible() and not win._profile_action.isVisible()
        assert win._edit_action.isVisible() and win._rate_actions[1].isVisible()
        default_rows = panel.definitions()
        assert [row.description for row in default_rows] == ["Default row"]

        def create(dialog):
            dialog.name.setText("Body 125k")
            dialog.rate.setCurrentIndex(dialog.rate.findData(125_000))
            dialog.finish("create")
        run_dialog(win, create)
        assert win.can_profile.currentData() == "Body 125k"
        assert panel.table.rowCount() == 0
        assert not win._rate_actions[1].isVisible()
        assert win.bitrate.currentData() == 500_000 and win._selected_bitrate() == 125_000
        panel.add_row("7A0", "10 20 30", 250, cyclic=False, description="Body ping")
        panel.table.item(0, COL_ACTIVE).setCheckState(Qt.CheckState.Checked)  # cyclic preference
        body = panel.definitions()
        assert body[0].cyclic and body[0].cycle_ms == 250

        def duplicate(dialog):
            assert dialog.original == "Body 125k"
            dialog.name.setText("Body copy")
            dialog.rate.setCurrentIndex(dialog.rate.findData(250_000))
            dialog.finish("duplicate")
        run_dialog(win, duplicate)
        assert win.can_profile.currentData() == "Body copy"
        assert panel.definitions() == body
        # Switching restores the rows but never arms cyclic sending.
        assert panel.table.item(0, COL_ACTIVE).checkState() == Qt.CheckState.Unchecked
        panel.table.item(0, COL_DATA).setText("FF")
        panel.table.item(0, COL_DESCRIPTION).setText("Changed in copy")
        copy_rows = panel.definitions()

        def rename(dialog):
            dialog.name.setText("Body renamed")
            dialog.finish("update")
        run_dialog(win, rename)
        assert list(win._can_config.can_profiles) == ["Body 125k", "Body renamed"]
        assert win._can_config.can_profiles["Body renamed"].bitrate == 250_000
        assert panel.definitions() == copy_rows

        win.can_profile.setCurrentIndex(win.can_profile.findData("Body 125k"))
        assert panel.definitions() == body
        win.can_profile.setCurrentIndex(0)
        assert panel.definitions() == default_rows and win._rate_actions[1].isVisible()
        win.can_profile.setCurrentIndex(win.can_profile.findData("Body renamed"))

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            run_dialog(win, lambda dialog: dialog.delete_button.click())
        assert win.can_profile.currentData() == "" and panel.definitions() == default_rows
        assert list(win._can_config.can_profiles) == ["Body 125k"]

        win.can_profile.setCurrentIndex(win.can_profile.findData("Body 125k"))
        win.close()
        saved = json.loads(path.read_text())
        assert saved["can_profile"] == "Body 125k"
        assert saved["can_profiles"] == [{"name": "Body 125k", "bitrate": 125_000}]
        assert saved["can_profile_frames"]["Body 125k"][0]["description"] == "Body ping"
        assert saved["profile_frames"] == LEGACY["profile_frames"]  # FD profiles untouched
        assert saved["fd_profiles"] == LEGACY["fd_profiles"]

        reopened = open_window(path)
        try:
            assert reopened.can_profile.currentData() == "Body 125k"
            assert reopened.transmit.definitions() == body
            assert reopened.transmit.table.item(0, COL_ACTIVE).checkState() == Qt.CheckState.Unchecked
            reopened.port.setCurrentIndex(reopened.port.findData("socketcan://can1"))
            reopened.interface.setCurrentIndex(1)
            assert reopened.fd_profile.currentData() == "Bench FD"
            assert reopened.transmit.definitions()[0].dlc == 12
            assert reopened._profile_action.isVisible() and not reopened._can_profile_action.isVisible()
        finally:
            reopened.close()
    finally:
        win.close()


def test_profile_bitrate_opens_the_usb_device_and_cyclic_waits_for_the_user(app, tmp_path):
    path = tmp_path / "can.json"
    win = open_window(path)
    try:
        select_usb(win)

        def create(dialog):
            dialog.name.setText("Chassis")
            dialog.rate.setCurrentIndex(dialog.rate.findData(83_333))
            dialog.finish("create-from-current")
        win.transmit.add_row("321", "01", 5, cyclic=True)
        run_dialog(win, create)
        assert win.transmit.definitions()[0].cyclic
        device = MagicMock()
        device.info.name, device.info.firmware_str = "Sim", "0.1.0"
        with patch("buslink.gui.app.Device", return_value=device):
            win.connect_device()
        device.can_open.assert_called_once_with(83_333, p.CanMode.NORMAL)
        assert "83.333 kbit/s · Chassis" in win.st_device.text()
        assert not win.can_profile.isEnabled() and not win.profile_btn.isEnabled()
        win.transmit._tick()
        device.send.assert_not_called()  # a saved cyclic row is not sent until checked again
        win.disconnect_device()
    finally:
        win.close()


def test_classic_profile_rejects_fd_rows_and_duplicate_names(app, tmp_path):
    path = tmp_path / "can.json"
    win = open_window(path)
    try:
        select_usb(win)
        run_dialog(win, lambda d: (d.name.setText("Short"), d.finish("create")))
        win.transmit.add_row("123", "00 " * 12)
        win.can_profile.setCurrentIndex(0)
        assert win.can_profile.currentData() == "Short"  # bad row blocks the switch
        assert "8 data bytes" in win.st_problem.text()
        win.transmit.table.item(0, COL_DATA).setText("00")
        with patch.object(QMessageBox, "warning") as warning:
            def taken(dialog):
                dialog.name.setText("Short")
                dialog.finish("duplicate")
            run_dialog(win, taken)
            warning.assert_called_once()
        assert list(win._can_config.can_profiles) == ["Short"]
        assert CanProfile("Short", 500_000) == win._can_config.can_profiles["Short"]
        for bad in ("", " ", "x" * 61):
            with pytest.raises(ValueError):
                CanProfile(bad, 500_000)
        with pytest.raises(ValueError):
            CanProfile("Rate", 123)
    finally:
        win.close()


def test_interval_and_ids_round_trip_in_profile(app, tmp_path):
    path = tmp_path / "can.json"
    win = open_window(path)
    try:
        select_usb(win)
        run_dialog(win, lambda d: (d.name.setText("Rows"), d.finish("create")))
        panel = win.transmit
        panel.add_row("18DAF110", "02 10 01", 1000, True, description="extended id")
        panel.add_row("7FF", "", 20, rtr=True, description="remote")
        panel.table.item(1, COL_CYCLE).setText("40")
        panel.table.item(1, COL_ID).setText("700")
        rows = panel.definitions()
        win.close()
        assert CanConfig(path).can_profile_frames["Rows"] == rows
        assert [(r.can_id, r.extended, r.cycle_ms, r.rtr) for r in rows] == [
            (0x18DAF110, True, 1000, False), (0x700, False, 40, True)]
    finally:
        win.close()
