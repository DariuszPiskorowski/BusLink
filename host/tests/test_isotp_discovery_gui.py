import os
import socket
import struct
from collections import deque
from unittest.mock import patch

from socketcan_fakes import fake_isotp_socket

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from buslink.gui.app import MainWindow
from buslink.gui.can_config import CanConfig
from buslink.gui.discovery import ASCII, DECIMAL, HEX, REQUEST, DiscoveryPanel
from buslink.protocol import CanFrame


TX_ID = 0x744
RX_ID = 0x7AE


class SimulatedIsoTp:
    """Fake the datagram boundary while retaining the corresponding simulated wire frames."""

    def __init__(self) -> None:
        self.options = {}
        self.writes = []
        self.pending = deque()
        self.closed = False
        self.address = None

    def setblocking(self, value):
        assert value is False

    def setsockopt(self, level, option, payload):
        self.options[level, option] = payload

    def bind(self, address):
        self.address = address

    def send(self, payload):
        flags, _, _, padding, _, _ = struct.unpack("=IIBBBB", self.options[106, 1])
        wire = bytes((len(payload),)) + payload
        if flags & 4:
            wire = wire.ljust(8, bytes((padding,)))
        self.writes.append((payload, wire))
        return len(payload)

    def recvmsg(self, size):
        if not self.pending:
            raise BlockingIOError
        payload = self.pending.popleft()
        if isinstance(payload, Exception):
            raise payload
        return payload, [], 0, self.address

    def close(self):
        self.closed = True


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def configure_panel(panel):
    panel.set_read_connection(CanFrame, "can1")
    panel.mode.setCurrentIndex(2)
    panel.request_id.setText("744")
    panel.response_id.setText("7AE")
    panel.sid.setText("22")
    panel.parameter.setText("49AC")
    return panel


def wire_frame(can_id, data, tx=False):
    return CanFrame(can_id, bytes.fromhex(data)), tx


def test_native_read_uses_linux_isotp_and_padded_wire_example(app):
    transport = SimulatedIsoTp()
    panel = configure_panel(DiscoveryPanel())
    with fake_isotp_socket(transport) as create:
        panel.observe([])
        assert transport.writes == []
        panel.read_button.click()
        create.assert_called_once_with(socket.AF_CAN, socket.SOCK_DGRAM, socket.CAN_ISOTP)
        assert transport.address == ("can1", RX_ID, TX_ID)
        assert transport.options == {(106, 1): struct.pack("=IIBBBB", 4, 0, 0, 0xAA, 0, 0)}
        assert transport.writes == [(bytes.fromhex("22 49 AC"), bytes.fromhex("03 22 49 AC AA AA AA AA"))]
        assert "accepted by SocketCAN ISO-TP" in panel.message.text()

        transport.pending.append(bytes.fromhex("62 49 AC 05 01 04"))
        panel.observe([wire_frame(TX_ID, "03 22 49 AC AA AA AA AA"),
                       wire_frame(RX_ID, "06 62 49 AC 05 01 04 55")])
        assert panel.filtered.index(0, REQUEST).data() == "22 49 AC"
        assert panel.filtered.index(0, HEX).data() == "62 49 AC 05 01 04"
        assert panel.filtered.index(0, DECIMAL).data() == "98 73 172 5 1 4"
        assert transport.closed
        panel.mask.setChecked(False)
        assert panel.filtered.index(0, REQUEST).data() == "03 22 49 AC AA AA AA AA"
        assert panel.filtered.index(0, HEX).data() == "06 62 49 AC 05 01 04 55"


def test_tester_present_is_serialized_with_multiframe_and_stops(app):
    transport = SimulatedIsoTp()
    panel = configure_panel(DiscoveryPanel())
    panel.extended_timeout.setValue(5000)
    panel.tester.setChecked(True)
    with fake_isotp_socket(transport), \
            patch("buslink.gui.discovery.time.monotonic", return_value=1) as clock:
        panel.observe([])
        assert not transport.writes
        panel.read_button.click()
        transport.pending.append(bytes.fromhex("7F 22 78"))
        panel.observe([wire_frame(RX_ID, "03 7F 22 78 55 55 55 55")])
        clock.return_value = 3.1
        panel.observe([wire_frame(RX_ID, "10 0A 62 49 AC AA 55 01")])
        assert len(transport.writes) == 1
        assert not panel.read_button.isEnabled()

        transport.pending.append(bytes.fromhex("62 49 AC AA 55 01 02 03 04 05"))
        panel.observe([wire_frame(TX_ID, "30 00 00 AA AA AA AA AA"),
                       wire_frame(RX_ID, "21 02 03 04 05 55 55 55")])
        assert len(transport.writes) == 1
        result_row = panel.filtered.rowCount() - 1
        assert panel.filtered.index(result_row, HEX).data() == "62 49 AC AA 55 01 02 03 04 05"
        assert panel.filtered.index(result_row, DECIMAL).data() == "98 73 172 170 85 1 2 3 4 5"
        panel.observe([])
        assert transport.writes[-1] == (bytes.fromhex("3E 00"), bytes.fromhex("02 3E 00 AA AA AA AA AA"))
        transport.pending.append(bytes.fromhex("7E 00"))
        panel.observe([wire_frame(TX_ID, "02 3E 00 AA AA AA AA AA"),
                       wire_frame(RX_ID, "02 7E 00 55 55 55 55 55")])
        assert panel.filtered.rowCount() == 2  # NRC 78 and the matching 0x62, no TesterPresent row
        assert panel.model.rowCount() == 3
        panel.mask.setChecked(False)
        assert panel.filtered.rowCount() == 3
        assert panel.filtered.index(2, HEX).data() == "02 7E 00 55 55 55 55 55"
        assert "10 0A 62 49 AC AA 55 01 | 21 02 03 04 05 55 55 55" == panel.filtered.index(1, HEX).data()
        clock.return_value = 5.09
        panel.observe([])
        assert len(transport.writes) == 2
        clock.return_value = 5.11
        panel.observe([])
        assert len(transport.writes) == 3
        panel.stop_button.click()
        clock.return_value = 20
        panel.observe([])
        assert len(transport.writes) == 3
        assert transport.closed


@pytest.mark.parametrize("reason", ["disconnect", "error", "timeout"])
def test_periodic_session_stops_on_faults(app, reason):
    transport = SimulatedIsoTp()
    panel = configure_panel(DiscoveryPanel())
    panel.tester.setChecked(True)
    with fake_isotp_socket(transport), \
            patch("buslink.gui.discovery.time.monotonic", return_value=1) as clock:
        panel.read_button.click()
        if reason == "disconnect":
            panel.set_read_connection(None)
        elif reason == "error":
            transport.pending.append(OSError("simulated receive failure"))
            panel.observe([])
            assert "transport error" in panel.message.text()
        else:
            clock.return_value = 2.01
            panel.observe([])
            assert "accepted by SocketCAN ISO-TP · timeout: no response from ECU" in panel.message.text()
        assert transport.closed
        clock.return_value = 20
        panel.observe([])
        assert len(transport.writes) == 1


def test_passive_tester_mask_and_raw_monitor(app):
    panel = DiscoveryPanel()
    panel.start()
    panel.observe([wire_frame(0x7E0, "02 3E 00 AA AA AA AA AA", True),
                   wire_frame(0x7E8, "02 7E 00 55 55 55 55 55"),
                   wire_frame(0x7E0, "03 22 49 AC AA AA AA AA", True),
                   wire_frame(0x7E8, "06 62 49 AC 7E AA 55 55")])
    assert panel.filtered.rowCount() == 1
    assert panel.filtered.index(0, HEX).data() == "62 49 AC 7E AA 55"
    assert panel.filtered.index(0, ASCII).data() == "bI.~.U"
    panel.mask.setChecked(False)
    assert panel.filtered.rowCount() == 2
    panel.stop()
    panel.mode.setCurrentIndex(1)
    panel.start()
    panel.mask.setChecked(True)
    panel.observe([wire_frame(0x7E8, "02 7E 00 55 55 55 55 55")])
    assert panel.filtered.index(1, HEX).data() == "02 7E 00 55 55 55 55 55"


def test_mask_persists_in_can_json(app, tmp_path):
    path = tmp_path / "can.json"
    with patch("buslink.gui.app.available_channels", return_value=[]):
        first = MainWindow(path)
        first.discovery.mask.setChecked(False)
        first.close()
        assert CanConfig(path).discovery_masked is False
        reopened = MainWindow(path)
        try:
            assert not reopened.discovery.mask.isChecked()
        finally:
            reopened.close()


def test_main_window_uses_native_channel_and_bus_off_stops_keepalive(app, tmp_path):
    from unittest.mock import Mock

    from buslink.protocol import CanRx, CanState, CanStatus
    from buslink.socketcan import SocketCanDevice

    transport = SimulatedIsoTp()
    dev = Mock(spec=SocketCanDevice)
    dev.connected, dev.fd, dev.channel = True, False, "can1"
    dev.lost_events = dev.dropped_events = 0
    with patch("buslink.gui.app.available_channels", return_value=["can1"]), \
            fake_isotp_socket(transport):
        window = MainWindow(tmp_path / "can.json")
        try:
            window._accept_connection(dev)
            panel = window.discovery
            assert panel._channel == "can1"
            panel.mode.setCurrentIndex(2)
            panel.request_id.setText("744")
            panel.response_id.setText("7AE")
            panel.sid.setText("22")
            panel.parameter.setText("49AC")
            panel.tester.setChecked(True)
            panel.read_button.click()
            assert transport.address == ("can1", RX_ID, TX_ID)
            dev.send.assert_not_called()  # The request used the dedicated ISO-TP socket.
            window._inbox.append(CanRx(CanFrame(RX_ID, bytes.fromhex("06 62 49 AC 05 01 04 55"))))
            transport.pending.append(bytes.fromhex("62 49 AC 05 01 04"))
            window._drain()
            assert panel.model.rows[-1].status == "Positive"
            assert not transport.closed
            window._inbox.append(CanStatus(state=CanState.BUS_OFF))
            window._drain()
            assert transport.closed
            assert panel.message.text() == "CAN bus-off"
        finally:
            window.close()


def test_production_guard_without_can_isotp_and_fake_constants_do_not_leak(monkeypatch):
    from buslink.gui.isotp_socket import IsoTpSocket
    from socketcan_fakes import LINUX_SOCKETCAN
    monkeypatch.delattr(socket, "CAN_ISOTP", raising=False)
    monkeypatch.delattr(socket, "AF_CAN", raising=False)
    with patch("buslink.gui.isotp_socket.socket.socket") as create:
        with pytest.raises(OSError, match="ISO-TP is unavailable"):
            IsoTpSocket("can1", TX_ID, RX_ID, False, False)
    create.assert_not_called()
    with fake_isotp_socket(SimulatedIsoTp()) as create:
        assert (socket.AF_CAN, socket.CAN_ISOTP) == (LINUX_SOCKETCAN["AF_CAN"], LINUX_SOCKETCAN["CAN_ISOTP"])
        IsoTpSocket("can1", TX_ID, RX_ID, False, False).close()
        create.assert_called_once_with(socket.AF_CAN, socket.SOCK_DGRAM, socket.CAN_ISOTP)
    assert not hasattr(socket, "CAN_ISOTP") and not hasattr(socket, "AF_CAN")
