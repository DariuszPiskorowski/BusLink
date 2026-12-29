import csv
import os
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from buslink.gui.app import MainWindow
from buslink.gui.discovery import ASCII, DECIMAL, MAX_ROWS, DiscoveryPanel, IsoTpReceiver
from buslink.protocol import CanFrame, CanRx, CanState, CanStatus
from buslink.socketcan import CanFdFrame


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_passive_isotp_reassembles_sequence_wrap_and_extended_length():
    receiver = IsoTpReceiver()
    payload = bytes(range(256)) * 17
    assert receiver.feed(b"\x10\x00" + len(payload).to_bytes(4, "big") + payload[:2], False) is None
    chunks = [payload[n:n + 7] for n in range(2, len(payload), 7)]
    for number, chunk in enumerate(chunks, 1):
        result = receiver.feed(bytes([0x20 | (number & 15)]) + chunk, False)
        assert result == (payload if number == len(chunks) else None)
    with pytest.raises(ValueError, match="sequence"):
        receiver.feed(b"\x22\xab", False)


def test_simulated_ecu_29_bit_correlates_did_and_pending(app, tmp_path):
    panel = DiscoveryPanel()
    request_id, response_id = 0x18DA10F1, 0x18DAF110
    panel.request_id.setText(f"{request_id:X}")
    panel.response_id.setText(f"{response_id:X}")
    panel.extended.setChecked(True)
    panel.negative_check.setChecked(True)
    panel.start()

    def frame(can_id, payload):
        return CanFrame(can_id, payload, extended=True), False

    with patch("buslink.gui.discovery.time.monotonic", return_value=0) as clock:
        panel.observe([frame(request_id, b"\x03\x22\x01\x02"),
                       frame(response_id, b"\x04\x62\x01\x03X"),
                       frame(response_id, b"\x03\x7f\x22\x78")])
        assert panel.positive == 0 and panel.negative == 1
        clock.return_value = 2
        panel.observe([frame(response_id, b"\x10\x0A\x62\x01\x02ABC"),
                       frame(response_id, b"\x21DEFG")])
        assert panel.positive == 1 and panel.timeouts == 0
        panel.observe([frame(request_id, b"\x03\x22\x01\x04"),
                       frame(response_id, b"\x03\x7f\x22\x21")])
        assert panel.negative == 2 and not panel.pending
        panel.observe([frame(request_id, b"\x03\x22\x01\x03")])
        clock.return_value = 4
        panel.observe([])
        assert panel.timeouts == 1
        panel.observe([frame(request_id, b"\x03\x22\xff\xff"),
                       frame(response_id, b"\x03\x7f\x22\x31")])
        assert panel.negative == 3

    path = tmp_path / "report.csv"
    panel.write_csv(path)
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["Status"] == "NRC 78"
    assert rows[1]["Response HEX"] == "62 01 02 41 42 43 44 45 46 47"
    assert rows[1]["Decimal"] == "98 1 2 65 66 67 68 69 70 71"
    assert rows[1]["ASCII"] == "b..ABCDEFG"
    assert panel.model.index(1, DECIMAL).data() == rows[1]["Decimal"]
    assert panel.model.index(1, ASCII).data() == rows[1]["ASCII"]
    assert rows[1]["CAN ID"] == "18DAF110"
    assert rows[2]["Status"] == "NRC 21"
    assert rows[3]["Status"] == "NRC 31"


def test_can_fd_single_frame():
    data = b"\x62\x01\x02abcdefgh"
    frame = CanFdFrame(0x7E8, b"\x00" + bytes([len(data)]) + data + bytes(3))
    assert IsoTpReceiver().feed(frame.data, True) == data


def test_raw_capture_is_bounded_and_pause_stop_do_not_capture(app):
    panel = DiscoveryPanel()
    frames = [(CanFrame(0x123, b"hello"), False)] * (MAX_ROWS + 10)
    panel.observe(frames)
    assert not panel.model.rows
    panel.mode.setCurrentIndex(1)
    panel.start()
    panel.observe(frames)
    assert panel.model.rowCount() == MAX_ROWS
    assert panel.model.rows[-1].description == "Uncorrelated"
    assert panel.model.index(panel.model.rowCount() - 1, DECIMAL).data() == "104 101 108 108 111"
    panel.toggle_pause()
    panel.observe([(CanFrame(0x456), False)])
    assert panel.model.rows[-1].can_id == "123"
    panel.toggle_pause()
    panel.observe([(CanFrame(0x456), False)])
    assert panel.model.rows[-1].can_id == "456"
    panel.stop_button.click()
    assert panel.message.text() == "Stopped"
    panel.observe(frames)
    assert panel.model.rows[-1].can_id == "456"


def test_gui_discovery_never_submits_and_stops_on_bus_off_or_disconnect(app, tmp_path):
    with patch("buslink.gui.app.available_channels", return_value=[]):
        window = MainWindow(tmp_path / "can.json")
    try:
        with patch.object(window.sender, "submit") as submit:
            panel = window.discovery
            assert not panel.running
            panel.mode.setCurrentIndex(1)
            panel.start()
            window._inbox.append(CanRx(CanFrame(0x123, b"test")))
            window._drain()
            assert panel.model.rowCount() == 1
            window._inbox.append(CanStatus(state=CanState.BUS_OFF))
            window._drain()
            assert not panel.running
            panel.start()
            window.disconnect_device()
            assert not panel.running
            submit.assert_not_called()
    finally:
        window.close()


def test_long_reassembled_decimal_is_complete_in_csv(app, tmp_path):
    panel = DiscoveryPanel()
    panel.start()
    payload = bytes.fromhex("62 01 02") + bytes(range(256)) * 2
    frames = [(CanFrame(0x7E0, bytes.fromhex("03 22 01 02")), False),
              (CanFrame(0x7E8, (0x1000 | len(payload)).to_bytes(2, "big") + payload[:6]), False)]
    for sequence, start in enumerate(range(6, len(payload), 7), 1):
        header = bytes([0x20 | (sequence & 15)])
        frames.append((CanFrame(0x7E8, header + payload[start:start + 7]), False))
    panel.observe(frames)
    decimal = panel.model.index(0, DECIMAL).data()
    assert decimal.startswith("98 1 2 0 1 2 ")
    assert "double-click for full payload" in decimal
    path = tmp_path / "long.csv"
    panel.write_csv(path)
    with path.open(newline="") as stream:
        result = next(csv.DictReader(stream))
    assert result["Decimal"] == " ".join(map(str, payload))
    assert bytes.fromhex(result["Response HEX"]) == payload


def _manual_panel(submit):
    panel = DiscoveryPanel(submit=submit)
    panel.set_read_connection(CanFrame)
    panel.mode.setCurrentIndex(2)
    panel.request_id.setText("7E0")
    panel.response_id.setText("7E8")
    return panel


def test_manual_read_requires_supported_service_and_explicit_address(app):
    sent = []
    panel = DiscoveryPanel(submit=lambda frame, _: sent.append(frame) or True)
    panel.set_read_connection(CanFrame)
    panel.mode.setCurrentIndex(2)
    assert panel.sid.text() == panel.request_id.text() == panel.response_id.text() == ""
    panel.parameter.setText("FF")
    panel.sid.setText("19")
    panel.read_button.click()
    assert sent == []
    panel.request_id.setText("7E0")
    panel.response_id.setText("7E8")
    for unsupported in ("14", "1903"):
        panel.sid.setText(unsupported)
        panel.read_button.click()
        assert sent == []
    panel.sid.setText("19")
    panel.request_id.setText("7DF")
    panel.read_button.click()
    assert sent == []
    panel.request_id.setText("7E0")
    panel.read_button.click()
    panel.read_button.click()
    assert [(frame.id, frame.data) for frame in sent] == [(0x7E0, bytes.fromhex("03 19 02 FF AA AA AA AA"))]
    panel.observe([(CanFrame(0x7E8, bytes.fromhex("03 7F 19 31")), False)])
    assert panel.model.rows[-1].status == "NRC 31"
    panel.read_button.click()
    panel.stop_button.click()
    panel.observe([(CanFrame(0x7E8, bytes.fromhex("10 0B 59 02 FF 12 34 56")), False)])
    assert panel._manual is None
    assert len(sent) == 2


def test_manual_22_pending_address_filter_and_timeout(app):
    sent = []
    panel = _manual_panel(lambda frame, cancelled: sent.append((frame, cancelled)) or True)
    panel.sid.setText("22")
    panel.parameter.setText("F190")
    with patch("buslink.gui.discovery.time.monotonic", return_value=0) as clock:
        panel.read_button.click()
        frame, cancelled = sent[0]
        assert frame.data == bytes.fromhex("03 22 F1 90 AA AA AA AA")
        panel.observe([(CanFrame(0x7E9, bytes.fromhex("04 62 F1 90 01")), False),
                       (CanFrame(0x7E8, bytes.fromhex("04 62 F1 91 01")), False),
                       (CanFrame(0x7E8, bytes.fromhex("03 7F 22 78")), False)])
        assert panel.positive == 0
        assert panel.model.rows[-1].status == "NRC 78"
        clock.return_value = 2
        panel.observe([(CanFrame(0x7E8, bytes.fromhex("04 62 F1 90 01")), False)])
        assert panel.model.rows[-1].status == "Positive"
        assert cancelled.is_set()
        assert len(sent) == 1
        panel.read_button.click()
        clock.return_value = 4
        panel.observe([])
        assert panel.model.rows[-1].status == "Timeout"
        assert len(sent) == 2


def test_manual_dtc_over_real_gui_sender_with_simulated_ecu(app, tmp_path):
    import time
    from unittest.mock import Mock

    from buslink.socketcan import SocketCanDevice

    with patch("buslink.gui.app.available_channels", return_value=[]):
        window = MainWindow(tmp_path / "can.json")
    dev = Mock(spec=SocketCanDevice)
    dev.connected, dev.fd, dev.channel = True, False, "can0"
    tx_id, rx_id = 0x18DA10F1, 0x18DAF110

    def send(frame):
        assert (frame.id, frame.extended) == (tx_id, True)
        if frame.data == bytes.fromhex("03 19 02 FF AA AA AA AA"):
            window._inbox.append(CanRx(CanFrame(rx_id, bytes.fromhex("10 0B 59 02 FF 12 34 56"),
                                                 extended=True)))
        elif frame.data == bytes.fromhex("30 00 05 AA AA AA AA AA"):
            window._inbox.append(CanRx(CanFrame(rx_id, bytes.fromhex("21 08 AB CD EF 09"),
                                                 extended=True)))
        else:
            pytest.fail(f"Unexpected transmitted frame: {frame.data.hex()}")

    dev.send.side_effect = send
    try:
        window._accept_connection(dev)
        panel = window.discovery
        panel.set_read_connection(CanFrame)  # Exercise the adapter fallback using the real worker.
        panel.mode.setCurrentIndex(2)
        panel.request_id.setText(f"{tx_id:08X}")
        panel.response_id.setText(f"{rx_id:08X}")
        panel.extended.setChecked(True)
        panel.sid.setText("19")
        panel.parameter.setText("FF")
        dev.send.assert_not_called()
        panel.read_button.click()
        deadline = time.monotonic() + 2
        while not panel.model.rows and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        assert [call.args[0].data for call in dev.send.call_args_list] == [
            bytes.fromhex("03 19 02 FF AA AA AA AA"), bytes.fromhex("30 00 05 AA AA AA AA AA"),
        ]
        row = panel.model.rows[-1]
        assert row.response == bytes.fromhex("59 02 FF 12 34 56 08 AB CD EF 09")
        assert "123456 (08), ABCDEF (09)" in row.description
        assert panel.model.index(0, DECIMAL).data() == "89 2 255 18 52 86 8 171 205 239 9"
        assert panel._manual is None
    finally:
        window.close()


def test_sender_drops_cancelled_manual_frame_before_transmission(app):
    from threading import Event
    from unittest.mock import Mock

    from buslink.gui.transmit import SenderThread

    sender = SenderThread()
    device = Mock()
    sender.device = device
    cancelled = Event()
    assert sender.submit(CanFrame(0x7E0, bytes.fromhex("03 22 F1 90")), cancelled)
    cancelled.set()
    unrelated = CanFrame(0x123, b"example")
    assert sender.submit(unrelated)
    sent = Event()
    device.send.side_effect = lambda _: sent.set()
    sender.start()
    try:
        assert sent.wait(1)
        device.send.assert_called_once_with(unrelated)
    finally:
        sender.stop()


@pytest.mark.parametrize("did", ["49 7C", "497C"])
def test_manual_read_spaced_did_and_29_bit_can_ids(app, did):
    sent = []
    panel = _manual_panel(lambda frame, _: sent.append(frame) or True)
    panel.request_id.setText("1BFE2200")
    panel.response_id.setText("1BFE2201")
    panel.sid.setText("22")
    panel.parameter.setText(did)

    panel.read_button.click()
    assert sent == []
    assert panel.message.text() == "Enable 29-bit for IDs above 7FF"

    panel.extended.setChecked(True)
    panel.read_button.click()
    assert [(frame.id, frame.extended, frame.data) for frame in sent] == [
        (0x1BFE2200, True, bytes.fromhex("03 22 49 7C AA AA AA AA")),
    ]
    reply = bytes.fromhex("04 62 49 7C 01")
    panel.observe([(CanFrame(0x1BFE2202, reply, extended=True), False)])
    assert not panel.model.rows
    panel.observe([(CanFrame(0x1BFE2201, reply, extended=True), False)])
    assert panel.model.rows[-1].response == bytes.fromhex("62 49 7C 01")
    assert panel.model.rows[-1].status == "Positive"
