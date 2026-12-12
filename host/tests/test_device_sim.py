import time

import pytest

from buslink import CanFrame, CanMode, Device, LinRole, LinStatus, NackError, SIM_URL
from buslink import protocol as p
from buslink.logfile import CandumpWriter, parse_frame_spec


@pytest.fixture
def dev():
    with Device(SIM_URL) as d:
        yield d


def wait_for(dev, kind, timeout=1.0, pred=lambda m: True):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        m = dev.recv(timeout=0.05)
        if isinstance(m, kind) and pred(m):
            return m
    raise AssertionError(f"no {kind.__name__} within {timeout}s")


def test_info(dev):
    assert dev.info.protocol == p.PROTOCOL_VERSION
    assert p.Caps.CAN in dev.info.caps


def test_loopback_tx_and_rx(dev):
    dev.can_open(500_000, CanMode.LOOPBACK)
    dev.send(CanFrame(0x123, b"\x01\x02\x03"))
    done = wait_for(dev, p.CanTxDone)
    rx = wait_for(dev, p.CanRx, pred=lambda m: type(m) is p.CanRx)
    assert done.frame.id == rx.frame.id == 0x123
    assert rx.frame.data == b"\x01\x02\x03"
    assert rx.frame.timestamp_us >= done.frame.timestamp_us


def test_obd_request_gets_answer(dev):
    dev.can_open(500_000)
    dev.send(CanFrame(0x7DF, bytes.fromhex("02010C0000000000")))
    reply = wait_for(dev, p.CanRx, pred=lambda m: m.frame.id == 0x7E8)
    assert reply.frame.data[1:3] == b"\x41\x0C"


def test_filters(dev):
    dev.set_filter(0, 0x4C1, 0x7FF)
    dev.can_open(500_000)
    ids = set()
    end = time.monotonic() + 0.8
    while time.monotonic() < end:
        m = dev.recv(timeout=0.05)
        if isinstance(m, p.CanRx):
            ids.add(m.frame.id)
    assert ids == {0x4C1}


def test_nacks(dev):
    with pytest.raises(NackError) as e:
        dev.send(CanFrame(0x1, b""))
    assert e.value.code == p.NackCode.NOT_OPEN
    with pytest.raises(NackError) as e:
        dev.can_open(123_456)
    assert e.value.code == p.NackCode.BAD_PARAM
    dev.can_open(250_000, CanMode.LISTEN_ONLY)
    with pytest.raises(NackError) as e:
        dev.can_open(250_000)
    assert e.value.code == p.NackCode.BUSY
    with pytest.raises(NackError) as e:
        dev.send(CanFrame(0x1, b""))
    assert e.value.code == p.NackCode.NOT_SUPPORTED


def test_unknown_command_is_nacked(dev):
    class Bogus(p.Message):
        pass
    Bogus.TYPE = 0x3E  # not registered on purpose
    with pytest.raises(NackError) as e:
        dev.request(Bogus())
    assert e.value.code == p.NackCode.UNKNOWN_COMMAND


def test_lin_master(dev):
    dev.lin_open(19_200, LinRole.MASTER)
    dev.lin_set_response(0x22, b"\xAA\xBB")
    dev.lin_header(0x22)
    m = wait_for(dev, p.LinRx)
    assert (m.id, m.status, m.data) == (0x22, LinStatus.OK, b"\xAA\xBB")
    dev.lin_header(0x05)
    m = wait_for(dev, p.LinRx)
    assert m.status == LinStatus.NO_RESPONSE


def test_stats_and_no_lost_events(dev):
    dev.can_open(1_000_000)
    time.sleep(0.3)
    stats = dev.get_stats()
    assert stats.can_rx > 10
    assert dev.lost_events == 0
    assert dev.decode_errors == 0


def test_timestamp_unwrap():
    from buslink.device import _TimestampUnwrapper
    u = _TimestampUnwrapper()
    assert u(0xFFFFFF00) == 0xFFFFFF00
    assert u(0x00000010) == 0x1_00000010


@pytest.mark.parametrize("spec,expected", [
    ("123#DEADBEEF", (0x123, False, False, 4, b"\xDE\xAD\xBE\xEF")),
    ("18DAF110#02.01", (0x18DAF110, True, False, 2, b"\x02\x01")),
    ("00000123#", (0x123, True, False, 0, b"")),
    ("7FF#R8", (0x7FF, False, True, 8, b"")),
])
def test_frame_spec(spec, expected):
    f = parse_frame_spec(spec)
    assert (f.id, f.extended, f.remote, f.dlc, f.data) == expected


def test_candump_line():
    import io
    buf = io.StringIO()
    CandumpWriter(buf).write(CanFrame(0x18DAF110, b"\x02\x01", True, timestamp_us=5))
    assert buf.getvalue().split(" ", 1)[1] == "can0 18DAF110#0201\n"


def test_usb_transport_with_mock_serial(monkeypatch):
    from unittest.mock import Mock

    import serial

    from buslink.sim import SimTransport

    simulator = SimTransport()
    pending = bytearray()

    def read(size):
        if not pending:
            pending.extend(simulator.read(0.05))
        data = bytes(pending[:size])
        del pending[:size]
        port.in_waiting = len(pending)
        return data

    port = Mock(in_waiting=0)
    port.read.side_effect = read
    port.write.side_effect = simulator.write
    port.close.side_effect = simulator.close
    serial_open = Mock(return_value=port)
    monkeypatch.setattr(serial, "Serial", serial_open)

    simulator.open()
    with Device("/dev/mock-buslink-usb") as dev:
        dev.can_open(500_000, CanMode.LOOPBACK)
        dev.send(CanFrame(0x123, b"\xAB"))
        done = wait_for(dev, p.CanTxDone)
        received = wait_for(dev, p.CanRx, pred=lambda msg: type(msg) is p.CanRx)
        assert done.frame.id == received.frame.id == 0x123
        assert done.frame.data == received.frame.data == b"\xAB"
        dev.can_close()

    serial_open.assert_called_once_with("/dev/mock-buslink-usb", 115200,
                                        timeout=0.05, write_timeout=1.0)
    port.close.assert_called_once()
