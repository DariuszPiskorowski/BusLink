"""Read-only UDS Discovery over the USB adapter's frame path (software ISO-TP), end to end
through the real Device, SenderThread and simulator. No physical bus is involved."""
import json
import os
import time
from unittest.mock import patch

import pytest

from buslink import SIM_URL, CanFrame, CanMode, Device
from buslink import protocol as p
from buslink.gui.isotp_socket import FLOW_CONTROL, adapter_frame, single_frame
from buslink.sim import SIM_DIDS, SIM_PENDING_DID, UDS_REQUEST_ID, UDS_RESPONSE_ID

PADDED_FC = bytes.fromhex("30 00 05 AA AA AA AA AA")


def test_adapter_frames_are_padded_like_the_linux_isotp_socket():
    assert single_frame(b"\x22\xF1\x90", False) == bytes.fromhex("03 22 F1 90 AA AA AA AA")
    assert adapter_frame(FLOW_CONTROL, False) == PADDED_FC
    # CAN FD keeps the minimal valid length; padding there is left to the socket.
    assert single_frame(b"\x3E\x00", True) == bytes.fromhex("02 3E 00")
    for bad in (b"", bytes(8)):
        with pytest.raises(ValueError):
            single_frame(bad, False)
    with pytest.raises(ValueError, match="8 data bytes"):
        adapter_frame(bytes(9), False)


def _sim_frames(dev, timeout=0.5):
    frames, end = [], time.monotonic() + timeout
    while time.monotonic() < end:
        msg = dev.recv(timeout=0.02)
        if type(msg) is p.CanRx and msg.frame.id == UDS_RESPONSE_ID:
            frames.append(msg.frame.data)
    return frames


def test_simulated_ecu_segments_after_flow_control_and_never_writes():
    with Device(SIM_URL) as dev:
        dev.can_open(500_000, CanMode.NORMAL)
        dev.send(CanFrame(UDS_REQUEST_ID, single_frame(b"\x22\xF1\x90", False)))
        first = _sim_frames(dev)
        value = SIM_DIDS[0xF190]
        assert first == [bytes((0x10, 3 + len(value))) + b"\x62\xF1\x90" + value[:3]]
        dev.send(CanFrame(UDS_REQUEST_ID, adapter_frame(b"\x31\x00\x00", False)))  # FC wait
        assert _sim_frames(dev, 0.2) == []
        dev.send(CanFrame(UDS_REQUEST_ID, PADDED_FC))
        rest = _sim_frames(dev)
        assert [frame[0] for frame in rest] == [0x21, 0x22]
        assert all(len(frame) == 8 for frame in rest)
        assert (first[0][2:] + b"".join(frame[1:] for frame in rest))[:3 + len(value)] == b"\x62\xF1\x90" + value
        # A write request is refused with serviceNotSupported; the simulator stores nothing.
        dev.send(CanFrame(UDS_REQUEST_ID, single_frame(b"\x2E\xF1\x90\x01", False)))
        assert _sim_frames(dev) == [bytes.fromhex("03 7F 2E 11 55 55 55 55")]


def test_flow_control_is_not_an_obd_request_and_cannot_resume_after_can_close():
    with Device(SIM_URL) as dev:
        dev.can_open(500_000, CanMode.NORMAL)
        # Block size 1 and STmin 0x0C must not look like mode 01 PID 0C.
        dev.send(CanFrame(UDS_REQUEST_ID, adapter_frame(b"\x30\x01\x0C", False)))
        assert _sim_frames(dev, 0.15) == []
        dev.send(CanFrame(UDS_REQUEST_ID, single_frame(b"\x22\xF1\x90", False)))
        assert [frame[0] for frame in _sim_frames(dev, 0.15)] == [0x10]
        dev.can_close()
        dev.can_open(500_000, CanMode.NORMAL)
        dev.send(CanFrame(UDS_REQUEST_ID, PADDED_FC))
        assert _sim_frames(dev, 0.15) == []


try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

needs_qt = pytest.mark.skipif(QApplication is None, reason="PySide6 required")


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from buslink.gui.app import MainWindow
    with patch("buslink.gui.app.available_channels", return_value=[]):
        win = MainWindow(tmp_path / "can.json")
    win.port.setCurrentIndex(win.port.findData(SIM_URL))
    win.connect_device()
    assert isinstance(win.device, Device)
    yield win
    win.close()


def _wait(app, condition, timeout=3.0):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()
    return condition()


def _read(app, panel, sid, parameter, request_id="7E0", response_id="7E8"):
    panel.mode.setCurrentIndex(2)
    panel.request_id.setText(request_id)
    panel.response_id.setText(response_id)
    panel.extended.setChecked(False)
    panel.sid.setText(sid)
    panel.parameter.setText(parameter)
    rows = len(panel.model.rows)
    panel.read_button.click()
    assert _wait(app, lambda: panel._manual is None and len(panel.model.rows) > rows), panel.message.text()
    return panel.model.rows[-1]


@needs_qt
def test_usb_multiframe_read_dtc_and_pending_through_the_gui(app, window):
    panel = window.discovery
    assert panel.read_button.isEnabled()  # USB classic CAN in Normal mode may read
    row = _read(app, panel, "22", "F190")
    assert row.status == "Positive"
    assert row.response == b"\x62\xF1\x90" + SIM_DIDS[0xF190]
    assert row.raw_tx == (single_frame(b"\x22\xF1\x90", False), PADDED_FC)
    assert [frame[0] for frame in row.raw_rx] == [0x10, 0x21, 0x22]
    row = _read(app, panel, "22", "0200")  # 123-byte answer, sequence number wraps after 15
    assert row.status == "Positive" and row.response[3:] == SIM_DIDS[0x0200]
    assert [frame[0] for frame in row.raw_rx][15:18] == [0x2F, 0x20, 0x21]
    row = _read(app, panel, "19", "FF")
    assert row.status == "Positive" and "C12345 (09), 010203 (08)" in row.description
    row = _read(app, panel, "22", f"{SIM_PENDING_DID:04X}")
    assert row.status == "Positive" and row.response == b"\x62\x01\x01\x5A"
    assert panel.model.rows[-2].status == "NRC 78"
    row = _read(app, panel, "22", "1234")
    assert row.status == "NRC 31"
    # Discovery observes frames; the trace still receives every one of them, unrelated ECUs included.
    trace_ids = {window.trace.index(r, 2).data() for r in range(window.trace.rowCount())}
    assert {"7E0", "7E8", "0C9"} <= {text.strip() for text in trace_ids if text}
    assert window.transmit.table.rowCount() == 0


@needs_qt
def test_usb_timeout_and_listen_only_gating(app, window):
    panel = window.discovery
    panel.timeout.setValue(100)
    row = _read(app, panel, "22", "F190", request_id="7E1", response_id="7E9")
    assert row.status == "Timeout" and row.description == "no response from ECU"
    window.disconnect_device()
    window.mode.setCurrentIndex(window.mode.findData(p.CanMode.LISTEN_ONLY))
    window.connect_device()
    assert not panel.read_button.isEnabled()


@needs_qt
def test_usb_sweep_writes_only_positive_answers_to_library(app, window, tmp_path):
    from buslink.gui.did_library import DiagnosticAddress, library_dids
    from buslink.gui.discovery import SWEEP_MODE
    panel = window.discovery
    library = tmp_path / "sim.json"
    panel.mode.setCurrentIndex(SWEEP_MODE)
    panel.request_id.setText("7E0")
    panel.response_id.setText("7E8")
    panel.sweep_from.setText("00FF")
    panel.sweep_to.setText("0101")
    panel._ask_sweep_library = lambda: library
    panel.sweep_button.click()
    assert _wait(app, lambda: panel._sweep is None, 5), panel.message.text()
    assert panel.message.text().startswith("Sweep finished")
    dids = library_dids(library, DiagnosticAddress(SIM_URL, 0x7E0, 0x7E8, False))
    assert sorted(dids) == [0x0100, SIM_PENDING_DID]
    stored = json.loads(library.read_text())
    assert "12 34" in json.dumps(stored) or "1234" in json.dumps(stored).replace(" ", "")


@needs_qt
def test_sequence_error_and_cancellation_on_adapter_path(app):
    from buslink.gui.discovery import DiscoveryPanel
    sent = []
    panel = DiscoveryPanel(submit=lambda frame, cancelled: sent.append((frame, cancelled)) or True)
    panel.set_read_connection(CanFrame)
    panel.mode.setCurrentIndex(2)
    panel.request_id.setText("7E0")
    panel.response_id.setText("7E8")
    panel.sid.setText("22")
    panel.parameter.setText("F190")
    with patch("buslink.gui.discovery.time.monotonic", return_value=0):
        panel.read_button.click()
        first = CanFrame(0x7E8, bytes.fromhex("10 14 62 F1 90 41 42 43"))
        unrelated = CanFrame(0x7E9, bytes.fromhex("21 00 00 00 00 00 00 00"))
        panel.observe([(unrelated, False), (first, False)])
        assert [frame.data for frame, _ in sent] == [single_frame(b"\x22\xF1\x90", False), PADDED_FC]
        panel.observe([(CanFrame(0x7E8, PADDED_FC), False)])
        assert panel._manual.raw_rx == [first.data]
        panel.observe([(CanFrame(0x7E8, bytes.fromhex("22 44 45 46 47 48 49 4A")), False)])
        assert panel.model.rows[-1].status == "ISO-TP error"
        assert "sequence" in panel.model.rows[-1].description
        assert panel._manual is None and sent[0][1].is_set()
        # Cancel while segments are still expected: later frames start nothing and send no FC.
        panel.read_button.click()
        panel.observe([(first, False)])
        assert len(sent) == 4
        panel.stop_button.click()
        assert sent[2][1].is_set() and sent[3][1].is_set()
        panel.observe([(CanFrame(0x7E8, bytes.fromhex("21 44 45 46 47 48 49 4A")), False),
                       (first, False)])
        assert len(sent) == 4 and panel._manual is None
