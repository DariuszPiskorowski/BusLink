import io
import queue
import socket
import struct
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from buslink import protocol as p
from buslink.device import DeviceError
from buslink.logfile import CandumpWriter
from buslink.socketcan import CONFIG_HELPER, CanFdFrame, SocketCanDevice, decode_frame, encode_frame


def link(fd=False):
    return {"flags": ["UP", "LOWER_UP"], "mtu": 72 if fd else 16,
            "linkinfo": {"info_kind": "can", "info_data": {
                "state": "ERROR-ACTIVE", "bittiming": {"bitrate": 500_000},
                "data_bittiming": {"bitrate": 2_000_000} if fd else {}}}}


class FrameTests(unittest.TestCase):
    def test_classic_extended_remote(self):
        raw = struct.pack("=IB3x8s", 0xC0123456, 8, bytes(8))
        frame = p.CanFrame(0x123456, extended=True, remote=True, dlc=8)
        self.assertEqual(encode_frame(frame), raw)
        self.assertEqual(decode_frame(raw, 0), frame)

    def test_fd_flags_and_long_payload(self):
        payload = bytes(range(64))
        raw = struct.pack("=IBB2x64s", 0x80123456, 64, 7, payload)
        frame = CanFdFrame(0x123456, payload, True, error_state_indicator=True)
        self.assertEqual(encode_frame(frame), raw)
        self.assertEqual(decode_frame(raw, 0), frame)
        with self.assertRaises(ValueError):
            p.CanTx(frame).pack()

    def test_fd_invalid_length_and_rtr(self):
        with self.assertRaises(ValueError):
            CanFdFrame(0x123, bytes(9))
        with self.assertRaises(ValueError):
            CanFdFrame(0x123, remote=True)

    def test_candump_fd_format(self):
        fh = io.StringIO()
        CandumpWriter(fh, "can1").write(CanFdFrame(0x123, b"\xAA"))
        self.assertTrue(fh.getvalue().endswith("can1 123##1AA\n"))


@unittest.skipUnless(hasattr(socket, "AF_CAN"), "Linux socket constants required")
class SessionTests(unittest.TestCase):
    def test_tx_rx_with_mock_socket(self):
        for fd in (False, True):
            with self.subTest(fd=fd):
                self._exercise_session(fd)

    def _exercise_session(self, fd):
        frame = CanFdFrame(0x123, bytes(range(12))) if fd else p.CanFrame(0x123, b"\x01")
        classic = p.CanFrame(0x456, b"\xFF")
        pending, events = queue.Queue(), queue.Queue()
        sock = Mock()

        def recvmsg(size):
            try:
                raw, flags = pending.get(timeout=0.01)
            except queue.Empty:
                raise socket.timeout from None
            return raw, [], flags, ("can1",)

        def send(raw):
            pending.put((raw, socket.MSG_CONFIRM))
            return len(raw)

        sock.recvmsg.side_effect = recvmsg
        sock.send.side_effect = send
        dev = SocketCanDevice("can1", fd=fd)
        dev.add_listener(events.put)
        with patch("buslink.socketcan.read_link", return_value=link(fd)), \
                patch("buslink.socketcan.socket.socket", return_value=sock):
            self.assertFalse(dev.connected)
            dev.can_open()
            try:
                self.assertTrue(dev.connected)
                sock.bind.assert_called_once_with(("can1",))
                if fd:
                    sock.setsockopt.assert_any_call(socket.SOL_CAN_RAW, socket.CAN_RAW_FD_FRAMES, 1)
                else:
                    with self.assertRaises(DeviceError):
                        dev.send(CanFdFrame(0x123))
                pending.put((encode_frame(classic), 0))
                pending.put((encode_frame(frame), 0))
                dev.send(frame)
                for cls, expected in ((p.CanRx, classic), (p.CanRx, frame), (p.CanTxDone, frame)):
                    event = events.get(timeout=1)
                    self.assertIs(type(event), cls)
                    self.assertGreater(event.frame.timestamp_us, 0)
                    event.frame.timestamp_us = 0
                    self.assertEqual(event.frame, expected)
                sock.send.assert_called_once_with(encode_frame(frame))
            finally:
                dev.close()
            self.assertFalse(dev.connected)
            sock.close.assert_called_once()

    def test_requires_active_matching_interface(self):
        down = link()
        down["flags"] = []
        bus_off = link()
        bus_off["linkinfo"]["info_data"]["state"] = "BUS-OFF"
        for info, fd, nominal, data_rate in (
            (down, False, 500_000, 2_000_000),
            (bus_off, False, 500_000, 2_000_000),
            (link(), True, 500_000, 2_000_000),
            (link(True), False, 500_000, 2_000_000),
            (link(), False, 250_000, 2_000_000),
            (link(True), True, 500_000, 4_000_000),
        ):
            with self.subTest(info=info, fd=fd, nominal=nominal, data_rate=data_rate):
                dev = SocketCanDevice("can0", fd=fd, data_bitrate=data_rate)
                with patch("buslink.socketcan.read_link", return_value=info), \
                        patch("buslink.socketcan.socket.socket") as create, \
                        patch("buslink.socketcan.configure_link"):
                    with self.assertRaises(DeviceError):
                        dev.can_open(nominal)
                    create.assert_not_called()
                    self.assertFalse(dev.connected)

    def test_bind_failure_closes_socket(self):
        sock = Mock()
        sock.bind.side_effect = OSError("bind failed")
        dev = SocketCanDevice("can0")
        with patch("buslink.socketcan.read_link", return_value=link()), \
                patch("buslink.socketcan.socket.socket", return_value=sock):
            with self.assertRaises(OSError):
                dev.can_open()
        self.assertFalse(dev.connected)
        sock.close.assert_called_once()

    def test_reader_failure_clears_connected(self):
        sock = Mock()
        sock.recvmsg.side_effect = OSError("link removed")
        dev = SocketCanDevice("can0")
        with patch("buslink.socketcan.read_link", return_value=link()), \
                patch("buslink.socketcan.socket.socket", return_value=sock):
            dev.can_open()
            try:
                dev._thread.join(timeout=1)
                self.assertFalse(dev.connected)
                self.assertIn("link removed", dev.problem)
            finally:
                dev.close()

    def test_link_is_rechecked_after_bind(self):
        sock = Mock()
        def recvmsg(size):
            time.sleep(0.02)
            raise socket.timeout

        sock.recvmsg.side_effect = recvmsg
        down = link()
        down["flags"] = []
        dev = SocketCanDevice("can0")
        with patch("buslink.socketcan.read_link", side_effect=[link(), down]), \
                patch("buslink.socketcan.socket.socket", return_value=sock):
            dev.can_open()
            try:
                dev._thread.join(timeout=3)
                self.assertFalse(dev.connected)
                self.assertIn("active SocketCAN interface", dev.problem)
            finally:
                dev.close()

    def test_selected_bitrate_is_applied_before_binding(self):
        for fd in (False, True):
            with self.subTest(fd=fd):
                initial = link()
                initial["flags"] = []
                applied = link(fd)
                applied["linkinfo"]["info_data"]["bittiming"]["bitrate"] = 250_000
                sock = Mock()
                sock.recvmsg.side_effect = socket.timeout
                dev = SocketCanDevice("can1", fd=fd)
                order = Mock()
                order.inspect.side_effect = [initial, applied]
                order.create.return_value = sock
                with patch("buslink.socketcan.read_link", order.inspect), \
                        patch("buslink.socketcan.subprocess.run", order.configure), \
                        patch("buslink.socketcan.socket.socket", order.create):
                    try:
                        dev.can_open(250_000)
                        self.assertTrue(dev.connected)
                        args = [CONFIG_HELPER, "can1", "fd" if fd else "classic", "250000"]
                        if fd:
                            args.append("2000000")
                        order.configure.assert_called_once_with(
                            args, capture_output=True, text=True, timeout=12, check=True)
                        self.assertEqual([call[0] for call in order.mock_calls[:4]],
                                         ["inspect", "configure", "inspect", "create"])
                        sock.bind.assert_called_once_with(("can1",))
                    finally:
                        dev.close()

    def test_helper_failure_prevents_open(self):
        dev = SocketCanDevice("can0")
        with patch("buslink.socketcan.read_link", return_value=link()), \
                patch("buslink.socketcan.subprocess.run", side_effect=subprocess.CalledProcessError(
                    1, [CONFIG_HELPER], stderr="Operation not permitted")), \
                patch("buslink.socketcan.socket.socket") as create:
            with self.assertRaisesRegex(DeviceError, "Operation not permitted"):
                dev.can_open(250_000)
        self.assertFalse(dev.connected)
        create.assert_not_called()
