"""High-level device API: request/reply handling, events and timestamps."""
from __future__ import annotations

import queue
import threading
from typing import Callable

from . import protocol as p
from .transport import Transport, open_transport


class DeviceError(Exception):
    pass


class NackError(DeviceError):
    def __init__(self, command: str, nack: p.Nack) -> None:
        super().__init__(f"{command} rejected by device: {nack.reason}")
        self.code = nack.code


class ReplyTimeout(DeviceError):
    pass


class _TimestampUnwrapper:
    """Extends the device's 32-bit microsecond clock to 64 bits."""

    def __init__(self) -> None:
        self._last = None
        self._high = 0

    def __call__(self, ts32: int) -> int:
        if self._last is not None and ts32 < self._last and self._last - ts32 > 0x80000000:
            self._high += 1 << 32
        self._last = ts32
        return self._high + ts32


class _Pending:
    __slots__ = ("done", "packet")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.packet: p.Packet | None = None


Listener = Callable[[p.Message], None]


class Device:
    """
    Usage:
        with Device("COM5") as dev:          # or Device("sim://")
            print(dev.get_info())
            dev.can_open(500_000)
            dev.send(CanFrame(0x123, b"\\x01\\x02"))
            event = dev.recv(timeout=1.0)
    """

    def __init__(self, url: str, reply_timeout: float = 1.0, transport: Transport | None = None) -> None:
        self.url = url
        self.reply_timeout = reply_timeout
        self._transport = transport or open_transport(url)
        self._decoder = p.FrameDecoder()
        self._pending: dict[int, _Pending] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._seq = 0
        self._events: queue.Queue[p.Message] = queue.Queue(maxsize=200_000)
        self._listeners: list[Listener] = []
        self._unwrap = _TimestampUnwrapper()
        self._last_event_seq: int | None = None
        self._running = False
        self._thread: threading.Thread | None = None
        self.lost_events = 0
        self.dropped_events = 0  # host queue overflow
        self.info: p.Info | None = None

    # ------------------------------------------------------------ lifecycle

    def open(self) -> "Device":
        self._transport.open()
        self._running = True
        self._thread = threading.Thread(target=self._reader, name="buslink-reader", daemon=True)
        self._thread.start()
        self.info = self.get_info()
        if self.info.protocol != p.PROTOCOL_VERSION:
            self.close()
            raise DeviceError(f"device speaks protocol v{self.info.protocol}, "
                              f"this host supports v{p.PROTOCOL_VERSION}")
        return self

    def close(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1)
            self._thread = None
        self._transport.close()

    def __enter__(self) -> "Device":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def connected(self) -> bool:
        """False once the reader has stopped: closed, or the port failed (adapter unplugged)."""
        return self._running

    @property
    def decode_errors(self) -> int:
        return self._decoder.errors

    # ------------------------------------------------------------ plumbing

    def _reader(self) -> None:
        while self._running:
            try:
                data = self._transport.read(0.05)
            except Exception:  # port unplugged etc.
                self._running = False
                break
            for packet in self._decoder.feed(data):
                self._dispatch(packet)

    def _dispatch(self, packet: p.Packet) -> None:
        if packet.type in p.REPLY_TYPES:
            with self._lock:
                slot = self._pending.get(packet.seq)
            if slot is not None:
                slot.packet = packet
                slot.done.set()
            return
        if packet.type not in p.EVENT_TYPES:
            return
        if self._last_event_seq is not None:
            gap = (packet.seq - self._last_event_seq - 1) & 0xFF
            self.lost_events += gap
        self._last_event_seq = packet.seq
        try:
            msg = p.parse(packet)
        except ValueError:
            self._decoder.errors += 1
            return
        self._fix_timestamp(msg)
        for listener in list(self._listeners):
            listener(msg)
        try:
            self._events.put_nowait(msg)
        except queue.Full:
            self.dropped_events += 1

    def _fix_timestamp(self, msg: p.Message) -> None:
        if isinstance(msg, p.CanRx):  # includes CanTxDone
            msg.frame.timestamp_us = self._unwrap(msg.frame.timestamp_us)
        elif isinstance(msg, (p.CanStatus, p.LinRx)):
            msg.timestamp_us = self._unwrap(msg.timestamp_us)

    def request(self, msg: p.Message, timeout: float | None = None) -> p.Message:
        """Send a command and wait for its reply. Raises NackError / ReplyTimeout."""
        with self._lock:
            seq = self._seq
            self._seq = (self._seq + 1) & 0xFF
            slot = _Pending()
            self._pending[seq] = slot
        try:
            with self._write_lock:
                self._transport.write(msg.to_packet(seq).encode())
            if not slot.done.wait(self.reply_timeout if timeout is None else timeout):
                raise ReplyTimeout(f"no reply to {type(msg).__name__}")
        finally:
            with self._lock:
                self._pending.pop(seq, None)
        reply = p.parse(slot.packet)
        if isinstance(reply, p.Nack):
            raise NackError(type(msg).__name__, reply)
        return reply

    # ------------------------------------------------------------ events

    def recv(self, timeout: float | None = None) -> p.Message | None:
        try:
            return self._events.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> list[p.Message]:
        out = []
        while True:
            try:
                out.append(self._events.get_nowait())
            except queue.Empty:
                return out

    def add_listener(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def remove_listener(self, fn: Listener) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    # ------------------------------------------------------------ commands

    def get_info(self) -> p.Info:
        return self.request(p.GetInfo())

    def can_open(self, bitrate: int = 500_000, mode: p.CanMode = p.CanMode.NORMAL) -> None:
        self.request(p.CanOpen(bitrate, mode))

    def can_close(self) -> None:
        self.request(p.CanClose())

    def send(self, frame: p.CanFrame) -> None:
        self.request(p.CanTx(frame))

    def set_filter(self, index: int, can_id: int, mask: int, extended: bool = False) -> None:
        self.request(p.CanFilter(index, can_id, mask, extended))

    def clear_filters(self) -> None:
        self.request(p.CanFilter(p.FILTER_CLEAR_ALL))

    def lin_open(self, baud: int = 19_200, role: p.LinRole = p.LinRole.MASTER) -> None:
        self.request(p.LinOpen(baud, role))

    def lin_close(self) -> None:
        self.request(p.LinClose())

    def lin_header(self, lin_id: int) -> None:
        self.request(p.LinHeader(lin_id))

    def lin_set_response(self, lin_id: int, data: bytes,
                         checksum: p.LinChecksum = p.LinChecksum.ENHANCED) -> None:
        self.request(p.LinResponse(lin_id, bytes(data), checksum))

    def get_stats(self) -> p.Stats:
        return self.request(p.GetStats())

    def reset_stats(self) -> None:
        self.request(p.ResetStats())

    def enter_bootloader(self) -> None:
        self.request(p.EnterBootloader())
