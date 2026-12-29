import json
import os
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QSaveFile, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from buslink.gui.app import MainWindow
from buslink.gui.can_config import CanConfig, TxDefinition
from buslink.gui.trace import COUNT_COLUMN
from buslink.gui.transmit import COL_ACTIVE, COL_DATA, COL_DESCRIPTION
from buslink.protocol import CanFrame, CanRx
from buslink.socketcan import CanFdFrame


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    windows = []

    def make():
        with patch("buslink.gui.app.available_channels", return_value=[]):
            win = MainWindow(tmp_path / "settings" / "can.json")
        windows.append(win)
        return win

    yield make
    for win in windows:
        if win.sender.isRunning():
            win.close()


def wait_for(predicate):
    for _ in range(100):
        if predicate():
            return
        QTest.qWait(10)
    assert predicate()


def test_versioned_round_trip_and_interrupted_save(app, tmp_path):
    path = tmp_path / "settings" / "can.json"
    config = CanConfig(path)
    assert config.tx_frames == []
    assert config.load_error == ""
    rows = [TxDefinition(0x123, False, "AA BB", 2, False, True, 50, "Żółty"),
            TxDefinition(0x123, False, "CC", 1, True, False, 100, "Łódź"),
            TxDefinition(0x1BFE2200, True, "00 " * 64, 64, False, False, 900, "CAN FD")]
    config.save(rows)
    original = path.read_bytes()
    assert "Żółty" in original.decode("utf-8")
    assert json.loads(original)["version"] == 2
    assert CanConfig(path).tx_frames == rows

    class InterruptedSave(QSaveFile):
        def commit(self):
            self.cancelWriting()
            return super().commit()

    with patch("buslink.gui.can_config.QSaveFile", InterruptedSave):
        with pytest.raises(OSError):
            config.save(rows[1:])
    assert path.read_bytes() == original
    assert list(path.parent.iterdir()) == [path]
    assert CanConfig(path).tx_frames == rows


def test_autosave_add_edit_remove_and_flush_open_editor(app, window):
    win = window()
    win.show()
    app.processEvents()
    path = win._can_config.path
    table = win.transmit.table
    assert table.rowCount() == 0
    assert not path.exists()

    win.transmit.add_row("123", "11 22", 30, description="Pierwszy")
    win.transmit.add_row("123", "AA", 40, rtr=True, description="Drugi")
    assert not path.exists()
    wait_for(path.exists)
    assert [row.description for row in CanConfig(path).tx_frames] == ["Pierwszy", "Drugi"]
    reopened = window()
    assert reopened.transmit.definitions() == win.transmit.definitions()
    assert reopened.transmit.frame_at(1).remote
    assert reopened.transmit.frame_at(1).dlc == 1
    reopened.close()

    table.item(0, COL_DESCRIPTION).setText("Zażółć gęślą jaźń")
    table.item(0, COL_ACTIVE).setCheckState(Qt.CheckState.Checked)
    wait_for(lambda: CanConfig(path).tx_frames[0].description == "Zażółć gęślą jaźń")
    assert CanConfig(path).tx_frames[0].cyclic

    table.setCurrentCell(1, COL_DESCRIPTION)
    win.transmit.remove_selected()
    wait_for(lambda: len(CanConfig(path).tx_frames) == 1)

    table.setCurrentCell(0, COL_DESCRIPTION)
    table.editItem(table.item(0, COL_DESCRIPTION))
    app.processEvents()
    editor = app.focusWidget()
    assert isinstance(editor, QLineEdit) and table.isAncestorOf(editor)
    editor.setText("Ostatnia edycja przed zamknięciem")
    win.close()

    restored = window()
    tx = restored.transmit
    assert tx.table.rowCount() == 1
    assert tx.table.item(0, COL_DESCRIPTION).text() == "Ostatnia edycja przed zamknięciem"
    assert tx.definitions()[0].cyclic
    assert tx.table.item(0, COL_ACTIVE).checkState() == Qt.CheckState.Unchecked
    sent = []
    tx.send_frame.connect(sent.append)
    restored.connect_btn.click()
    assert restored.device is not None
    QTest.qWait(100)
    assert sent == []
    tx.table.item(0, COL_ACTIVE).setCheckState(Qt.CheckState.Checked)
    wait_for(lambda: bool(sent))
    assert sent[0].id == 0x123


@pytest.mark.parametrize("fixed", [False, True])
def test_trace_description_tracks_channel_and_format(app, window, fixed):
    win = window()
    win.trace.set_fixed(fixed)
    win._trace_channel = "socketcan://can0"
    win._inbox.extend([CanRx(CanFrame(0x123)), CanRx(CanFrame(0x123, extended=True))])
    win._drain()
    win._trace_channel = "socketcan://can1"
    win._inbox.append(CanRx(CanFrame(0x123)))
    win._drain()
    win._trace_channel = "socketcan://can0"
    win._inbox.extend([CanRx(CanFrame(0x123, b"\x01")), CanRx(CanFrame(0x234))])
    win._drain()

    win.filter_id.setText("123")
    proxy = win.trace_view.model()
    col = win.trace.description_column
    first = next(proxy.index(row, col) for row in range(proxy.rowCount())
                 if proxy.index(row, 2).data() == "123" and proxy.index(row, 4).data() == "01")
    assert first.flags() & Qt.ItemFlag.ItemIsEditable
    assert not proxy.index(0, 2).flags() & Qt.ItemFlag.ItemIsEditable
    win.show()
    app.processEvents()
    win.trace_view.setCurrentIndex(first)
    win.trace_view.edit(first)
    app.processEvents()
    editor = app.focusWidget()
    assert isinstance(editor, QLineEdit) and win.trace_view.isAncestorOf(editor)
    editor.setText("Ciśnienie")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    wait_for(lambda: first.data() == "Ciśnienie")
    by_channel = {}
    for row in range(proxy.rowCount()):
        idx = proxy.index(row, col)
        channel = idx.data(Qt.ItemDataRole.ToolTipRole)
        can_id = proxy.index(row, 2).data()
        by_channel.setdefault((channel, can_id), []).append(idx.data())
    assert by_channel == {
        ("socketcan://can0", "123"): ["Ciśnienie"] if fixed else ["", "Ciśnienie"],
        ("socketcan://can0", "00000123"): [""],
        ("socketcan://can1", "123"): [""],
    }
    win.close()

    restored = window()
    restored.trace.add_frames([(CanFrame(0x123, b"\x01"), False)], "socketcan://can0")
    restored.trace.add_frames([(CanFrame(0x123), False)], "socketcan://can1")
    assert restored.trace.index(0, restored.trace.description_column).data() == "Ciśnienie"
    assert restored.trace.index(1, restored.trace.description_column).data() == ""


@pytest.mark.parametrize("damage", ["json", "can_id", "dlc", "payload", "cycle_ms", "cyclic", "version"])
def test_invalid_config_is_preserved(app, window, damage):
    probe = window()
    path = probe._can_config.path
    probe.close()
    path.parent.mkdir(exist_ok=True)
    frame = {"can_id": 0x123, "extended": False, "payload": "01", "dlc": 1,
             "rtr": False, "cyclic": False, "cycle_ms": 100, "description": ""}
    raw = {"version": 1, "tx_frames": [frame], "trace_descriptions": []}
    invalid_values = {"can_id": 0x800, "dlc": 8, "payload": "GG",
                      "cycle_ms": 0, "cyclic": "yes"}
    if damage in invalid_values:
        frame[damage] = invalid_values[damage]
    if damage == "version":
        raw["version"] = 99
    original = b'{"version":' if damage == "json" else json.dumps(raw).encode("utf-8")
    path.write_bytes(original)

    win = window()
    assert win.transmit.table.rowCount() == 0
    assert win._can_config.load_error
    win.transmit.add_row()
    win.close()
    assert path.read_bytes() == original


def test_description_signature_and_selective_removal(app, window):
    win = window()
    trace = win.trace
    a = CanFrame(0x123, b"\x01")
    b = CanFrame(0x123, b"\x02")
    variants = [a, b, CanFdFrame(0x123, a.data), CanFrame(0x123, a.data, extended=True),
                CanFrame(0x123, remote=True, dlc=1), CanFrame(0x123)]
    trace.add_frames([(frame, False) for frame in variants] + [(a, True)], "socketcan://can0")
    trace.add_frames([(a, False)], "socketcan://can1")
    col = trace.description_column
    for row, text in enumerate(("Pierwsza", "Druga", "FD", "Extended", "RTR", "Pusta", "TX", "CAN1")):
        assert trace.setData(trace.index(row, col), text)
    trace.add_frames([(a, False), (b, False)], "socketcan://can0")
    assert [trace.index(i, col).data() for i in range(trace.rowCount())] == [
        "Pierwsza", "Druga", "FD", "Extended", "RTR", "Pusta", "TX", "CAN1", "Pierwsza", "Druga",
    ]
    assert trace.setData(trace.index(8, col), "")
    assert [trace.index(i, col).data() for i in (0, 1, 7, 8, 9)] == ["", "Druga", "CAN1", "", "Druga"]
    win.close()

    reopened = window().trace
    reopened.add_frames([(a, False), (b, False)], "socketcan://can0")
    reopened.add_frames([(a, False)], "socketcan://can1")
    assert [reopened.index(i, col).data() for i in range(3)] == ["", "Druga", "CAN1"]


def test_fixed_editor_keeps_original_signature_during_receive(app, window):
    win = window()
    trace = win.trace
    trace.set_fixed(True)
    a, b = CanFrame(0x123, b"\x01"), CanFrame(0x123, b"\x02")
    trace.add_frames([(a, False)], "socketcan://can0")
    col = trace.description_column
    win.show()
    app.processEvents()
    index = win.trace_view.model().index(0, col)
    win.trace_view.setCurrentIndex(index)
    win.trace_view.edit(index)
    app.processEvents()
    editor = app.focusWidget()
    assert isinstance(editor, QLineEdit)
    editor.setText("Ramka pierwotna")
    trace.add_frames([(b, False)], "socketcan://can0")
    assert editor.text() == "Ramka pierwotna"
    QTest.keyClick(editor, Qt.Key.Key_Return)
    wait_for(lambda: bool(win._can_config.descriptions))
    assert index.data() == ""
    trace.add_frames([(a, False)], "socketcan://can0")
    assert index.data() == "Ramka pierwotna"
    assert index.siblingAtColumn(COUNT_COLUMN).data() == "3"


def test_v1_descriptions_are_archived_without_matching_any_payload(app, window):
    probe = window()
    path = probe._can_config.path
    probe.close()
    path.parent.mkdir(exist_ok=True)
    tx = {"can_id": 0x123, "extended": False, "payload": "ab", "dlc": 1,
          "rtr": False, "cyclic": True, "cycle_ms": 100, "description": "TX Łódź"}
    legacy = {"channel": "socketcan://can0", "extended": False, "can_id": 0x123,
              "description": "Stary opis"}
    path.write_text(json.dumps({"version": 1, "tx_frames": [tx],
                                "trace_descriptions": [legacy]}), encoding="utf-8")
    win = window()
    assert win._can_config.load_error == ""
    trace = win.trace
    trace.add_frames([(CanFrame(0x123, b"\x01"), False), (CanFrame(0x123, b"\x02"), False)],
                     "socketcan://can0")
    col = trace.description_column
    assert [trace.index(i, col).data() for i in range(2)] == ["", ""]
    wait_for(lambda: json.loads(path.read_text(encoding="utf-8"))["version"] == 2)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["legacy_trace_descriptions"] == [legacy]
    assert raw["trace_descriptions"] == []
    assert raw["tx_frames"] == [tx]
    assert trace.setData(trace.index(1, col), "Nowy opis")
    win.close()
    loaded = CanConfig(path)
    assert loaded.legacy_descriptions == [legacy]
    assert list(loaded.descriptions.values()) == ["Nowy opis"]
    assert json.loads(path.read_text(encoding="utf-8"))["tx_frames"] == [tx]


def _armed(panel):
    return [r for r in range(panel.table.rowCount())
            if panel.table.item(r, COL_ACTIVE).checkState() == Qt.CheckState.Checked]


def test_cyclic_preference_is_saved_apart_from_the_armed_state(app):
    from buslink.gui.transmit import CYCLIC_PREFERENCE_ROLE, TransmitPanel
    panel = TransmitPanel()
    sent = []
    panel.send_frame.connect(sent.append)
    panel.add_row("123", "01", 1)
    panel.add_row("124", "02", 1, cyclic=True)
    active = panel.table.item(0, COL_ACTIVE)
    # Not connected: checking records the preference but arms nothing for a later connection.
    active.setCheckState(Qt.CheckState.Checked)
    assert [row.cyclic for row in panel.definitions()] == [True, True] and _armed(panel) == []
    panel.enabled_for_sending = True
    panel._tick()
    assert sent == []
    for row in (0, 1):
        panel.table.item(row, COL_ACTIVE).setCheckState(Qt.CheckState.Checked)
    panel._tick()
    assert {frame.id for frame in sent} == {0x123, 0x124}
    for reason in ("disconnect", "stop all", "invalid frame"):
        if reason == "disconnect":
            panel.enabled_for_sending = False
            panel.enabled_for_sending = True  # reconnect
        elif reason == "stop all":
            panel.stop_all()
        else:
            for row in (0, 1):
                panel.table.item(row, COL_DATA).setText("zz")
            panel._tick()
            for row in (0, 1):
                panel.table.item(row, COL_DATA).setText("01")
        sent.clear()
        panel._tick()
        assert sent == [] and _armed(panel) == [], reason
        assert [row.cyclic for row in panel.definitions()] == [True, True], reason
        assert panel.table.item(1, COL_ACTIVE).toolTip().startswith("Saved as cyclic")
        for row in (0, 1):
            panel.table.item(row, COL_ACTIVE).setCheckState(Qt.CheckState.Checked)
    # An explicit uncheck updates the saved preference.
    panel.table.item(0, COL_ACTIVE).setCheckState(Qt.CheckState.Unchecked)
    assert [row.cyclic for row in panel.definitions()] == [False, True]
    assert panel.table.item(1, COL_ACTIVE).data(CYCLIC_PREFERENCE_ROLE) is True
    panel.enabled_for_sending = False
    assert _armed(panel) == []
    panel.table.selectRow(1)
    panel.clear_selected_cyclic_preferences()
    assert [row.cyclic for row in panel.definitions()] == [False, False]
    assert _armed(panel) == []


def test_usb_cyclic_tx_never_resumes_after_disconnect_loss_reconnect_or_profile_switch(app, window, tmp_path):
    from buslink import SIM_URL
    from buslink.fd_profile import CanProfile
    win = window()
    path = tmp_path / "settings" / "can.json"
    win.port.setCurrentIndex(win.port.findData(SIM_URL))
    win.transmit.add_row("321", "01", 5, description="USB cyclic")
    active = win.transmit.table.item(0, COL_ACTIVE)
    active.setCheckState(Qt.CheckState.Checked)  # not connected: saved preference only
    wait_for(lambda: path.exists() and CanConfig(path).tx_frames[0].cyclic)
    sent = []
    win.transmit.send_frame.connect(sent.append)

    def assert_silent():
        sent.clear()
        QTest.qWait(60)
        assert sent == [] and _armed(win.transmit) == []
        assert win.transmit.definitions()[0].cyclic

    def arm():
        active.setCheckState(Qt.CheckState.Checked)
        wait_for(lambda: len(sent) > 2)
        assert win.device is not None and win.transmit.definitions()[0].cyclic

    win.connect_device()
    assert_silent()  # a saved cyclic row waits for the user after connecting
    arm()
    win.disconnect_device()
    assert_silent()
    win.connect_device()
    assert_silent()

    arm()
    with patch.object(win.device._transport, "read", side_effect=OSError("device unplugged")):
        wait_for(lambda: win.device is None)
    assert "USB adapter connection lost" in win.st_problem.text()
    assert_silent()
    win.connect_device()
    assert win.device is not None
    assert_silent()
    win.disconnect_device()

    # Switching to another profile and back restores the rows unarmed with their preference.
    win._can_config.can_profiles["Body"] = CanProfile("Body", 125_000)
    win._populate_can_profiles("")
    win.can_profile.setCurrentIndex(win.can_profile.findData("Body"))
    assert win.transmit.table.rowCount() == 0
    win.can_profile.setCurrentIndex(0)
    active = win.transmit.table.item(0, COL_ACTIVE)
    assert _armed(win.transmit) == [] and win.transmit.definitions()[0].cyclic
    win.close()
    restored = CanConfig(path)
    assert [(row.can_id, row.cyclic, row.description) for row in restored.tx_frames] == [
        (0x321, True, "USB cyclic")]
    assert restored.can_profile_frames == {"Body": []}


def test_startup_survives_an_unavailable_configuration_folder(app):
    with patch("buslink.gui.can_config.QStandardPaths.writableLocation", return_value=""):
        config = CanConfig()
        assert config.path is None and config.load_error == ""
        with pytest.raises(OSError, match="no configuration folder"):
            config.save([])
        with patch("buslink.gui.app.available_channels", return_value=[]):
            win = MainWindow()
    try:
        win.transmit.add_row()
        wait_for(lambda: "no configuration folder" in win.st_problem.text())
        assert win.transmit.table.rowCount() == 1
    finally:
        win.close()
