"""Read-only UDS Discovery over the USB adapter's frame path (software ISO-TP), end to end
through the real Device, SenderThread and simulator. No physical bus is involved."""
import json
import os
import time
from threading import Event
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
    """Wait in Qt's dispatcher so the production window timer still delivers events."""
    from PySide6.QtCore import QEventLoop, QTimer

    if condition():
        return True
    loop = QEventLoop(app)
    poll = QTimer(loop)
    deadline = QTimer(loop)
    deadline.setSingleShot(True)

    def check_condition():
        if condition():
            loop.quit()

    poll.timeout.connect(check_condition)
    deadline.timeout.connect(loop.quit)
    poll.start(10)
    deadline.start(round(timeout * 1000))
    loop.exec()
    poll.stop()
    deadline.stop()
    loop.setParent(None)
    return condition()


def _queued_uds_frames(window, request_id, response_id):
    return [(type(msg).__name__, msg.frame.data.hex(" ")) for msg in tuple(window._inbox)
            if (type(msg) is p.CanRx and msg.frame.id == response_id)
            or (type(msg) is p.CanTxDone and msg.frame.id == request_id)]


def _diagnose(window, request_id=UDS_REQUEST_ID, response_id=UDS_RESPONSE_ID) -> str:
    return (f"{window.discovery.message.text()} | sender queue {window.sender._queue.qsize()}"
            f" | matching queued events {_queued_uds_frames(window, request_id, response_id)}")


def _read(app, window, sid, parameter, request_id="7E0", response_id="7E8"):
    panel = window.discovery
    panel.mode.setCurrentIndex(2)
    panel.request_id.setText(request_id)
    panel.response_id.setText(response_id)
    panel.extended.setChecked(False)
    panel.sid.setText(sid)
    panel.parameter.setText(parameter)
    rows = len(panel.model.rows)
    panel.read_button.click()
    assert _wait(app, lambda: panel._manual is None and len(panel.model.rows) > rows), (
        _diagnose(window, int(request_id, 16), int(response_id, 16)))
    return panel.model.rows[-1]


@needs_qt
def test_usb_multiframe_read_dtc_and_pending_through_the_gui(app, window):
    panel = window.discovery
    assert panel.read_button.isEnabled()  # USB classic CAN in Normal mode may read
    row = _read(app, window, "22", "F190")
    assert row.status == "Positive"
    assert row.response == b"\x62\xF1\x90" + SIM_DIDS[0xF190]
    assert row.raw_tx == (single_frame(b"\x22\xF1\x90", False), PADDED_FC)
    assert [frame[0] for frame in row.raw_rx] == [0x10, 0x21, 0x22]
    row = _read(app, window, "22", "0200")  # 123-byte answer, sequence number wraps after 15
    assert row.status == "Positive" and row.response[3:] == SIM_DIDS[0x0200]
    assert [frame[0] for frame in row.raw_rx][15:18] == [0x2F, 0x20, 0x21]
    row = _read(app, window, "19", "FF")
    assert row.status == "Positive" and "C12345 (09), 010203 (08)" in row.description
    row = _read(app, window, "22", f"{SIM_PENDING_DID:04X}")
    assert row.status == "Positive" and row.response == b"\x62\x01\x01\x5A"
    assert panel.model.rows[-2].status == "NRC 78"
    row = _read(app, window, "22", "1234")
    assert row.status == "NRC 31"
    # Discovery observes frames; the trace still receives every one of them, unrelated ECUs included.
    trace_ids = {window.trace.index(r, 2).data() for r in range(window.trace.rowCount())}
    assert {"7E0", "7E8", "0C9"} <= {text.strip() for text in trace_ids if text}
    assert window.transmit.table.rowCount() == 0


@needs_qt
def test_usb_timeout_and_listen_only_gating(app, window):
    panel = window.discovery
    panel.timeout.setValue(100)
    row = _read(app, window, "22", "F190", request_id="7E1", response_id="7E9")
    assert row.status == "Timeout" and row.description == "no response from ECU"
    window.disconnect_device()
    window.mode.setCurrentIndex(window.mode.findData(p.CanMode.LISTEN_ONLY))
    window.connect_device()
    assert not panel.read_button.isEnabled()


def _start_read(panel, parameter, timeout_ms):
    panel.mode.setCurrentIndex(2)
    panel.request_id.setText("7E0")
    panel.response_id.setText("7E8")
    panel.extended.setChecked(False)
    panel.sid.setText("22")
    panel.parameter.setText(parameter)
    panel.timeout.setValue(timeout_ms)
    rows = len(panel.model.rows)
    panel.read_button.click()
    return lambda: panel._manual is None and len(panel.model.rows) > rows


@needs_qt
def test_starved_ui_pump_reproduces_awaiting_response_although_the_request_was_sent(app, window):
    panel = window.discovery
    request = single_frame(b"\x22\xF1\x90", False)
    first = bytes((0x10, 3 + len(SIM_DIDS[0xF190]))) + b"\x62\xF1\x90" + SIM_DIDS[0xF190][:3]
    window._ui_timer.stop()
    try:
        done = _start_read(panel, "F190", 100)
        deadline = panel._manual.deadline

        def response_is_waiting_past_p2():
            queued = _queued_uds_frames(window, UDS_REQUEST_ID, UDS_RESPONSE_ID)
            return (time.monotonic() >= deadline and ("CanTxDone", request.hex(" ")) in queued
                    and ("CanRx", first.hex(" ")) in queued)

        assert _wait(app, response_is_waiting_past_p2), _diagnose(window)
        assert not done()
        assert panel.message.text().endswith("queued for CAN adapter · awaiting response")
        window._drain()  # Deliberately recover the frozen consumer only in this reproduction.
    finally:
        window._ui_timer.start()
    assert _wait(app, done), _diagnose(window)
    assert panel.model.rows[-1].status == "Positive"
    assert panel.model.rows[-1].raw_tx == (request, PADDED_FC)


@needs_qt
def test_transport_delays_end_in_a_result_never_in_a_pending_read(app, window):
    panel = window.discovery
    device = window.device
    entered, release, sent = Event(), Event(), Event()
    send = device.send

    def gated_send(frame):
        entered.set()
        if release.wait(3):
            try:
                send(frame)
            finally:
                sent.set()

    with patch.object(device, "send", side_effect=gated_send):
        try:
            done = _start_read(panel, "F190", 100)
            assert _wait(app, entered.is_set), _diagnose(window)
            assert _wait(app, done), _diagnose(window)
            assert (panel.model.rows[-1].status, panel.model.rows[-1].description) == (
                "Timeout", "no response from ECU")
            release.set()
            assert _wait(app, sent.is_set), _diagnose(window)
        finally:
            release.set()

    # A new read with another DID must finish even if the previous reply arrives late.
    row = _read(app, window, "22", "0200")
    assert row.status == "Positive" and row.response == b"\x62\x02\x00" + SIM_DIDS[0x0200]
    assert row.raw_tx == (single_frame(b"\x22\x02\x00", False), PADDED_FC)


@needs_qt
def test_pending_simulator_acks_do_not_block_gui_dispatch(app, window):
    panel = window.discovery
    sim = window.device._transport.device
    send = sim._send
    gates = [(Event(), Event()), (Event(), Event())]
    acknowledgements = iter(gates)

    def gated_ack(seq, message):
        if type(message) is p.Ack:
            gate = next(acknowledgements, None)
            if gate is not None:
                entered, release = gate
                entered.set()
                if not release.wait(3):
                    return
        send(seq, message)

    with patch.object(sim, "_send", side_effect=gated_ack):
        try:
            done = _start_read(panel, "F190", 1000)
            for entered, release in gates:
                assert _wait(app, entered.is_set), _diagnose(window)
                assert not done()
                release.set()
            assert _wait(app, done), _diagnose(window)
        finally:
            for _, release in gates:
                release.set()

    row = panel.model.rows[-1]
    assert row.status == "Positive" and row.response == b"\x62\xF1\x90" + SIM_DIDS[0xF190]
    assert row.raw_tx == (single_frame(b"\x22\xF1\x90", False), PADDED_FC)


@needs_qt
def test_closed_windows_stop_their_timers_and_leave_dispatch_to_the_open_window(app, window, tmp_path):
    # The local suite retained closed windows with active timers. Keep references here and
    # verify that only the open window runs its timers and drains the diagnostic response.
    from PySide6.QtCore import QTimer
    from buslink.gui.app import MainWindow
    closed = []
    for index in range(3):
        with patch("buslink.gui.app.available_channels", return_value=[]):
            other = MainWindow(tmp_path / f"closed{index}.json")
        other.port.setCurrentIndex(other.port.findData(SIM_URL))
        other.connect_device()
        assert other._ui_timer.isActive() and other.transmit._timer.isActive()
        other.close()
        closed.append(other)
    for other in closed:
        assert [timer.objectName() or repr(timer) for timer in other.findChildren(QTimer)
                if timer.isActive()] == []
        assert other.device is None and not other.sender.isRunning()
    assert window._ui_timer.isActive()  # the open window keeps its normal periodic pump
    row = _read(app, window, "22", "F190")
    assert row.status == "Positive" and row.raw_tx == (single_frame(b"\x22\xF1\x90", False), PADDED_FC)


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
    assert _wait(app, lambda: panel._sweep is None, 5), _diagnose(window)
    assert panel.message.text().startswith("Sweep finished")
    dids = library_dids(library, DiagnosticAddress(SIM_URL, 0x7E0, 0x7E8, False))
    assert sorted(dids) == [0x0100, SIM_PENDING_DID]
    stored = json.loads(library.read_text())
    assert "12 34" in json.dumps(stored) or "1234" in json.dumps(stored).replace(" ", "")


@needs_qt
def test_usb_sweep_keeps_pending_did_when_the_ui_pump_is_starved(app, window, tmp_path):
    # ARM64 lost DID 0101 (NRC 78, then the value) in a sweep. Freeze the window's own pump so
    # that only the 5 ms sweep timer runs: answers must still be read before P2 can expire.
    from buslink.gui.did_library import DiagnosticAddress, library_dids
    from buslink.gui.discovery import SWEEP_MODE
    panel = window.discovery
    library = tmp_path / "pending.json"
    panel.mode.setCurrentIndex(SWEEP_MODE)
    panel.request_id.setText("7E0")
    panel.response_id.setText("7E8")
    panel.sweep_from.setText(f"{SIM_PENDING_DID:04X}")
    panel.sweep_to.setText(f"{SIM_PENDING_DID:04X}")
    panel.timeout.setValue(50)
    panel._ask_sweep_library = lambda: library
    window._ui_timer.stop()
    try:
        panel.sweep_button.click()
        assert _wait(app, lambda: panel._sweep is None, 5), _diagnose(window)
    finally:
        window._ui_timer.start()
    assert panel.message.text().startswith("Sweep finished"), panel.message.text()
    assert panel.timeouts == 0
    assert library_dids(library, DiagnosticAddress(SIM_URL, 0x7E0, 0x7E8, False)) == {SIM_PENDING_DID}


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
