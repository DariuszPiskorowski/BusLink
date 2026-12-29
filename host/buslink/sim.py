"""Software model of the BusLink firmware.

It speaks the real wire protocol (bytes in, bytes out), so the host library, CLI and GUI
can be developed and tested without hardware. It also serves as an executable
reference for the firmware's behaviour.

Simulated bus:
  * CAN: a few periodic ECU frames, plus an OBD-II responder on 0x7DF/0x7E0 -> 0x7E8.
    The same physical address answers read-only UDS (0x22, 0x19 02, 0x3E) with invented
    values; long answers use ISO-TP segmentation and wait for the tester's flow control.
  * LIN: slave nodes answering IDs 0x10 and 0x21.
"""
from __future__ import annotations

import queue
import random
import struct
import threading
import time

from . import protocol as p
from .transport import Transport

SIM_FIRMWARE = (0, 1, 0)
SIM_UID = bytes.fromhex("42554c53494d303030303031")  # "BULSIM000001"
SIM_NAME = "BusLink Simulator"

COMMAND_TYPES = {int(t) for t in p.MsgType if t < 0x80}

UDS_REQUEST_ID, UDS_RESPONSE_ID = 0x7E0, 0x7E8
UDS_PADDING = b"\x55"
# Invented simulator values only. They identify no real vehicle or ECU.
SIM_DIDS = {
    0xF187: b"SIM-PART-0001",
    0xF18C: b"SIM000001",
    0xF190: b"SIMULATEDVIN0001X",
    0x0100: bytes.fromhex("12 34"),
    0x0200: bytes(range(120)),  # 18 consecutive frames: the sequence number wraps
}
SIM_PENDING_DID = 0x0101       # answers NRC 78 (response pending) before the value
SIM_DTCS = (bytes.fromhex("C1 23 45 09"), bytes.fromhex("01 02 03 08"))


class SimDevice:
    def __init__(self, emit) -> None:
        self._emit = emit  # callable(bytes) -> None, delivers wire bytes to the host
        self._lock = threading.RLock()
        self._decoder = p.FrameDecoder()
        self._t0 = time.perf_counter()
        self._event_seq = 0
        self._rng = random.Random(1234)
        self.stats = p.Stats()
        # CAN state
        self.can_open = False
        self.can_mode = p.CanMode.NORMAL
        self.can_bitrate = 0
        self.filters: dict[int, tuple[int, int, bool]] = {}
        # LIN state
        self.lin_open = False
        self.lin_role = p.LinRole.MASTER
        self.lin_baud = 0
        self.lin_responses: dict[int, tuple[bytes, p.LinChecksum]] = {}
        self._schedule_due: dict[int, float] = {}
        self._counter = 0
        self._uds_segments: list[bytes] = []  # consecutive frames waiting for flow control

    # ------------------------------------------------------------ helpers

    def now_us(self) -> int:
        return int((time.perf_counter() - self._t0) * 1_000_000) & 0xFFFFFFFF

    def _send(self, seq: int, msg: p.Message) -> None:
        self._emit(msg.to_packet(seq).encode())

    def _event(self, msg: p.Message) -> None:
        seq = self._event_seq
        self._event_seq = (self._event_seq + 1) & 0xFF
        self._send(seq, msg)

    def _passes_filters(self, frame: p.CanFrame) -> bool:
        if not self.filters:
            return True
        for fid, mask, ext in self.filters.values():
            if ext == frame.extended and (frame.id & mask) == (fid & mask):
                return True
        return False

    def _bus_rx(self, frame: p.CanFrame) -> None:
        """A frame seen on the bus by our controller."""
        if self._passes_filters(frame):
            frame.timestamp_us = self.now_us()
            self.stats.can_rx += 1
            self._event(p.CanRx(frame))

    # ------------------------------------------------------------ host input

    def feed(self, data: bytes) -> None:
        with self._lock:
            for packet in self._decoder.feed(data):
                self._handle(packet)

    def _handle(self, pkt: p.Packet) -> None:
        if pkt.type not in COMMAND_TYPES:
            return self._send(pkt.seq, p.Nack(p.NackCode.UNKNOWN_COMMAND))
        try:
            msg = p.parse(pkt)
        except ValueError:
            return self._send(pkt.seq, p.Nack(p.NackCode.BAD_LENGTH))
        handler = getattr(self, "_on_" + type(msg).__name__)
        reply = handler(msg)
        follow_up = []
        if isinstance(reply, tuple):
            reply, follow_up = reply
        self._send(pkt.seq, reply if reply is not None else p.Ack())
        for event in follow_up:
            event()

    # ------------------------------------------------------------ commands

    def _on_GetInfo(self, msg):
        return p.Info(p.PROTOCOL_VERSION, SIM_FIRMWARE,
                      p.Caps.CAN | p.Caps.LIN | p.Caps.HW_TIMESTAMP, SIM_UID, SIM_NAME)

    def _on_CanOpen(self, msg: p.CanOpen):
        if self.can_open:
            return p.Nack(p.NackCode.BUSY)
        if msg.bitrate not in p.CAN_BITRATES:
            return p.Nack(p.NackCode.BAD_PARAM)
        self.can_open, self.can_mode, self.can_bitrate = True, msg.mode, msg.bitrate
        return None, [lambda: self._event(p.CanStatus(self.now_us(), p.CanState.ERROR_ACTIVE))]

    def _on_CanClose(self, msg):
        self.can_open = False
        self._uds_segments.clear()
        return None

    def _on_CanTx(self, msg: p.CanTx):
        if not self.can_open:
            return p.Nack(p.NackCode.NOT_OPEN)
        if self.can_mode == p.CanMode.LISTEN_ONLY:
            return p.Nack(p.NackCode.NOT_SUPPORTED)
        frame = msg.frame
        return None, [lambda: self._transmit(frame)]

    def _transmit(self, frame: p.CanFrame) -> None:
        sent = p.CanFrame(frame.id, frame.data, frame.extended, frame.remote, frame.dlc, self.now_us())
        self.stats.can_tx += 1
        self._event(p.CanTxDone(sent))
        if self.can_mode in (p.CanMode.LOOPBACK, p.CanMode.SILENT_LOOPBACK):
            self._bus_rx(p.CanFrame(frame.id, frame.data, frame.extended, frame.remote, frame.dlc))
        else:
            self._obd_responder(frame)
            self._uds_responder(frame)

    def _on_CanFilter(self, msg: p.CanFilter):
        if msg.index == p.FILTER_CLEAR_ALL:
            self.filters.clear()
        elif 0 <= msg.index <= 13:
            self.filters[msg.index] = (msg.id, msg.mask, msg.extended)
        else:
            return p.Nack(p.NackCode.BAD_PARAM)
        return None

    def _on_LinOpen(self, msg: p.LinOpen):
        if self.lin_open:
            return p.Nack(p.NackCode.BUSY)
        if not 1_000 <= msg.baud <= 20_000:
            return p.Nack(p.NackCode.BAD_PARAM)
        self.lin_open, self.lin_role, self.lin_baud = True, msg.role, msg.baud
        return None

    def _on_LinClose(self, msg):
        self.lin_open = False
        return None

    def _on_LinHeader(self, msg: p.LinHeader):
        if not self.lin_open:
            return p.Nack(p.NackCode.NOT_OPEN)
        if self.lin_role != p.LinRole.MASTER:
            return p.Nack(p.NackCode.NOT_SUPPORTED)
        if not 0 <= msg.id <= 0x3F:
            return p.Nack(p.NackCode.BAD_PARAM)
        return None, [lambda: self._lin_frame(msg.id)]

    def _on_LinResponse(self, msg: p.LinResponse):
        if not 0 <= msg.id <= 0x3F or len(msg.data) > 8:
            return p.Nack(p.NackCode.BAD_PARAM)
        if msg.data:
            self.lin_responses[msg.id] = (bytes(msg.data), msg.checksum)
        else:
            self.lin_responses.pop(msg.id, None)
        return None

    def _on_GetStats(self, msg):
        s = self.stats
        s.uptime_ms = int((time.perf_counter() - self._t0) * 1000)
        return p.Stats(s.uptime_ms, s.can_rx, s.can_tx, s.can_err, s.lin_rx, s.lin_err,
                       s.rx_overrun, s.usb_drop)

    def _on_ResetStats(self, msg):
        self.stats = p.Stats()
        return None

    def _on_EnterBootloader(self, msg):
        return None  # the real device would reset into DFU here

    # ------------------------------------------------------------ simulated bus

    def _lin_frame(self, lin_id: int) -> None:
        if lin_id in self.lin_responses:
            data = self.lin_responses[lin_id][0]
        elif lin_id == 0x10:
            data = struct.pack("<H", self._counter & 0xFFFF)
        elif lin_id == 0x21:
            data = bytes([0x55, self._counter & 0xFF, 0x00, 0xA0])
        else:
            self.stats.lin_err += 1
            self._event(p.LinRx(self.now_us(), lin_id, p.LinStatus.NO_RESPONSE))
            return
        self.stats.lin_rx += 1
        self._event(p.LinRx(self.now_us(), lin_id, p.LinStatus.OK, data))

    def _obd_responder(self, frame: p.CanFrame) -> None:
        """Answers OBD-II mode 01 requests like an engine ECU."""
        if frame.extended or frame.id not in (0x7DF, 0x7E0) or len(frame.data) < 3:
            return
        if frame.data[:2] != b"\x02\x01":
            return
        pid = frame.data[2]
        values = {
            0x05: bytes([40 + 90]),                                     # coolant 90 C
            0x0C: struct.pack(">H", int((850 + self._rng.randint(-20, 20)) * 4)),  # rpm
            0x0D: bytes([0]),                                           # speed 0 km/h
            0x00: bytes([0x08, 0x18, 0x00, 0x00]),                      # supported PIDs
        }
        if pid not in values:
            return
        payload = bytes([0x41, pid]) + values[pid]
        data = bytes([len(payload)]) + payload
        data = data.ljust(8, b"\x55")
        self._bus_rx(p.CanFrame(0x7E8, data))

    def _uds_send(self, payload: bytes) -> None:
        if len(payload) <= 7:
            self._uds_segments = []
            self._bus_rx(p.CanFrame(UDS_RESPONSE_ID, (bytes((len(payload),)) + payload).ljust(8, UDS_PADDING)))
            return
        self._uds_segments = [
            bytes((0x20 | (n & 0xF),)) + payload[i:i + 7]
            for n, i in enumerate(range(6, len(payload), 7), 1)
        ]
        self._bus_rx(p.CanFrame(UDS_RESPONSE_ID, bytes((0x10 | len(payload) >> 8, len(payload) & 0xFF))
                                + payload[:6]))

    def _uds_responder(self, frame: p.CanFrame) -> None:
        """Read-only diagnostic node on the simulated bus (physical addressing, 11-bit)."""
        data = frame.data
        if frame.extended or frame.remote or frame.id != UDS_REQUEST_ID or not data:
            return
        kind, length = data[0] >> 4, data[0] & 0xF
        if kind == 3:
            segments, self._uds_segments = self._uds_segments, []
            if length == 0:  # ContinueToSend; block size 0 sends the rest
                for segment in segments:
                    self._bus_rx(p.CanFrame(UDS_RESPONSE_ID, segment.ljust(8, UDS_PADDING)))
            elif length == 1:  # Wait: keep the remaining frames for the next flow control
                self._uds_segments = segments
            return
        if kind != 0 or not 0 < length <= len(data) - 1:
            return
        request = data[1:1 + length]
        sid = request[0]
        if sid == 0x01:
            return  # OBD-II mode 01 is answered by the OBD responder
        if sid == 0x3E and request[1:] == b"\x00":
            self._uds_send(b"\x7E\x00")
        elif sid == 0x22 and len(request) == 3:
            did = int.from_bytes(request[1:], "big")
            if did == SIM_PENDING_DID:
                self._uds_send(b"\x7F\x22\x78")
                self._uds_send(b"\x62" + request[1:] + b"\x5A")
            elif did in SIM_DIDS:
                self._uds_send(b"\x62" + request[1:] + SIM_DIDS[did])
            else:
                self._uds_send(b"\x7F\x22\x31")
        elif sid == 0x19 and len(request) == 3 and request[1] == 0x02:
            mask = request[2]
            self._uds_send(b"\x59\x02\xFF" + b"".join(d for d in SIM_DTCS if d[3] & mask))
        elif sid != 0x7F:
            self._uds_send(bytes((0x7F, sid, 0x11)))  # serviceNotSupported: never writes

    def tick(self) -> None:
        """Called periodically by the traffic thread to generate bus traffic."""
        with self._lock:
            now = time.perf_counter()
            self._counter += 1
            if self.can_open and self.can_mode in (p.CanMode.NORMAL, p.CanMode.LISTEN_ONLY):
                for can_id, ext, period, make in self._can_schedule():
                    due = max(self._schedule_due.get(can_id, now), now - 1.0)  # no burst after a stall
                    if now >= due:
                        self._schedule_due[can_id] = due + period
                        self._bus_rx(p.CanFrame(can_id, make(), ext))
            if self.lin_open and self.lin_role == p.LinRole.SLAVE:
                key = -1  # LIN master schedule seen while monitoring
                due = self._schedule_due.get(key, now)
                if now >= due:
                    self._schedule_due[key] = due + 0.05
                    self._lin_frame(0x10 if self._counter % 2 else 0x21)

    def _can_schedule(self):
        c = self._counter
        rpm = 850 + int(30 * ((c // 10) % 7))
        return (
            (0x0C9, False, 0.010, lambda: struct.pack(">HBBBBH", rpm * 4, 0x00, 0x3C, c & 0xFF, 0, 0)),
            (0x1F5, False, 0.100, lambda: bytes([0x03, 0x00, c & 0x0F, 0, 0, 0, 0, 0])),
            (0x3E9, False, 0.100, lambda: struct.pack(">HHHH", 0, 0, 0, 0)),
            (0x18FEF100, True, 0.100, lambda: bytes([0xFF, 0x00, 0x00, 0xC0, 0xFF, 0xFF, 0xFF, 0xFF])),
            (0x4C1, False, 0.500, lambda: bytes([0x5A, 0x00])),
        )


class SimTransport(Transport):
    name = "simulator"

    def __init__(self) -> None:
        self._rx: queue.Queue[bytes] = queue.Queue()
        self.device = SimDevice(self._rx.put)
        self._running = False
        self._thread: threading.Thread | None = None

    def open(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._traffic, name="sim-traffic", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1)

    def _traffic(self) -> None:
        while self._running:
            self.device.tick()
            time.sleep(0.002)

    def write(self, data: bytes) -> None:
        self.device.feed(data)

    def read(self, timeout: float) -> bytes:
        try:
            chunks = [self._rx.get(timeout=timeout)]
        except queue.Empty:
            return b""
        while True:
            try:
                chunks.append(self._rx.get_nowait())
            except queue.Empty:
                return b"".join(chunks)
