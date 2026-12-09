"""BusLink protocol v1: packets, framing and typed messages.

See docs/protocol.md for the specification.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import ClassVar

from . import cobs
from .crc import crc16

PROTOCOL_VERSION = 1
MAX_PAYLOAD = 256
DELIMITER = 0x00


class MsgType(IntEnum):
    # commands, host -> device
    GET_INFO = 0x01
    CAN_OPEN = 0x02
    CAN_CLOSE = 0x03
    CAN_TX = 0x04
    CAN_FILTER = 0x05
    LIN_OPEN = 0x06
    LIN_CLOSE = 0x07
    LIN_HEADER = 0x08
    LIN_RESPONSE = 0x09
    GET_STATS = 0x0A
    RESET_STATS = 0x0B
    ENTER_BOOTLOADER = 0x0C
    # replies and events, device -> host
    ACK = 0x80
    NACK = 0x81
    INFO = 0x82
    CAN_RX = 0x83
    CAN_TX_DONE = 0x84
    CAN_STATUS = 0x85
    LIN_RX = 0x86
    STATS = 0x87


REPLY_TYPES = {MsgType.ACK, MsgType.NACK, MsgType.INFO, MsgType.STATS}
EVENT_TYPES = {MsgType.CAN_RX, MsgType.CAN_TX_DONE, MsgType.CAN_STATUS, MsgType.LIN_RX}


class CanMode(IntEnum):
    NORMAL = 0
    LISTEN_ONLY = 1
    LOOPBACK = 2
    SILENT_LOOPBACK = 3


class CanState(IntEnum):
    ERROR_ACTIVE = 0
    ERROR_WARNING = 1
    ERROR_PASSIVE = 2
    BUS_OFF = 3


class LinRole(IntEnum):
    MASTER = 0
    SLAVE = 1


class LinChecksum(IntEnum):
    CLASSIC = 0
    ENHANCED = 1


class LinStatus(IntEnum):
    OK = 0
    NO_RESPONSE = 1
    CHECKSUM_ERROR = 2
    FRAMING_ERROR = 3


class NackCode(IntEnum):
    UNKNOWN_COMMAND = 1
    BAD_LENGTH = 2
    BAD_PARAM = 3
    NOT_OPEN = 4
    TX_FULL = 5
    NOT_SUPPORTED = 6
    BUSY = 7


class Caps(IntFlag):
    CAN = 1 << 0
    LIN = 1 << 1
    SLCAN = 1 << 2
    HW_TIMESTAMP = 1 << 3


CAN_BITRATES = (10_000, 20_000, 50_000, 83_333, 100_000, 125_000,
                250_000, 500_000, 800_000, 1_000_000)
CAN_FLAG_EXT = 0x01
CAN_FLAG_RTR = 0x02
FILTER_CLEAR_ALL = 0xFF


# ---------------------------------------------------------------- packets

@dataclass(frozen=True)
class Packet:
    type: int
    seq: int
    payload: bytes = b""

    def to_bytes(self) -> bytes:
        """Raw packet (before COBS), CRC included."""
        if len(self.payload) > MAX_PAYLOAD:
            raise ValueError(f"payload too long: {len(self.payload)} > {MAX_PAYLOAD}")
        body = struct.pack("<BBH", self.type, self.seq & 0xFF, len(self.payload)) + self.payload
        return body + struct.pack("<H", crc16(body))

    def encode(self) -> bytes:
        """Wire frame: COBS(packet) followed by the 0x00 delimiter."""
        return cobs.encode(self.to_bytes()) + bytes([DELIMITER])

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Packet":
        if len(raw) < 6:
            raise ValueError("packet too short")
        ptype, seq, length = struct.unpack_from("<BBH", raw, 0)
        if length > MAX_PAYLOAD or len(raw) != 4 + length + 2:
            raise ValueError("length field does not match packet size")
        (crc,) = struct.unpack_from("<H", raw, 4 + length)
        if crc != crc16(raw[:4 + length]):
            raise ValueError("CRC mismatch")
        return cls(ptype, seq, bytes(raw[4:4 + length]))


class FrameDecoder:
    """Turns a byte stream into packets. Bad frames are counted and skipped."""

    MAX_FRAME = 2 * (4 + MAX_PAYLOAD + 2)

    def __init__(self) -> None:
        self._buf = bytearray()
        self.errors = 0

    def feed(self, data: bytes) -> list[Packet]:
        packets: list[Packet] = []
        for byte in data:
            if byte != DELIMITER:
                if len(self._buf) < self.MAX_FRAME:
                    self._buf.append(byte)
                else:  # runaway frame: drop until the next delimiter
                    self._buf.clear()
                    self.errors += 1
                continue
            if not self._buf:
                continue
            frame = bytes(self._buf)
            self._buf.clear()
            try:
                packets.append(Packet.from_bytes(cobs.decode(frame)))
            except ValueError:
                self.errors += 1
        return packets


# ---------------------------------------------------------------- messages

_REGISTRY: dict[int, type["Message"]] = {}


class Message:
    """Base class: one class per message type, with pack()/unpack()."""

    TYPE: ClassVar[MsgType]

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if "TYPE" in cls.__dict__:
            _REGISTRY[int(cls.TYPE)] = cls

    def pack(self) -> bytes:
        return b""

    @classmethod
    def unpack(cls, payload: bytes) -> "Message":
        if payload:
            raise ValueError(f"{cls.__name__} takes no payload")
        return cls()

    def to_packet(self, seq: int) -> Packet:
        return Packet(int(self.TYPE), seq, self.pack())


def parse(packet: Packet) -> Message:
    """Typed message from a packet. Raises ValueError for unknown or malformed ones."""
    cls = _REGISTRY.get(packet.type)
    if cls is None:
        raise ValueError(f"unknown message type 0x{packet.type:02X}")
    try:
        return cls.unpack(packet.payload)
    except struct.error as exc:
        raise ValueError(f"malformed {cls.__name__}: {exc}") from exc


@dataclass
class CanFrame:
    """One classic CAN frame."""

    id: int
    data: bytes = b""
    extended: bool = False
    remote: bool = False
    dlc: int | None = None  # only needed for remote frames; defaults to len(data)
    timestamp_us: int = 0

    def __post_init__(self) -> None:
        self.data = bytes(self.data)
        if self.dlc is None:
            self.dlc = len(self.data)
        limit = 0x1FFFFFFF if self.extended else 0x7FF
        if not 0 <= self.id <= limit:
            raise ValueError(f"CAN ID 0x{self.id:X} out of range for "
                             f"{'extended' if self.extended else 'standard'} frame")
        if not 0 <= self.dlc <= 8:
            raise ValueError(f"DLC {self.dlc} out of range 0..8")
        if self.remote:
            self.data = b""
        elif len(self.data) != self.dlc:
            raise ValueError("data length does not match DLC")

    @property
    def flags(self) -> int:
        return (CAN_FLAG_EXT if self.extended else 0) | (CAN_FLAG_RTR if self.remote else 0)

    def pack_body(self) -> bytes:
        return struct.pack("<IBB", self.id, self.flags, self.dlc) + self.data

    @classmethod
    def unpack_body(cls, payload: bytes, timestamp_us: int = 0) -> "CanFrame":
        can_id, flags, dlc = struct.unpack_from("<IBB", payload, 0)
        remote = bool(flags & CAN_FLAG_RTR)
        data = b"" if remote else payload[6:6 + dlc]
        if dlc > 8 or (not remote and len(payload) != 6 + dlc) or (remote and len(payload) != 6):
            raise ValueError("bad CAN frame length")
        return cls(can_id, data, bool(flags & CAN_FLAG_EXT), remote, dlc, timestamp_us)


# --- commands

class GetInfo(Message):
    TYPE = MsgType.GET_INFO


@dataclass
class CanOpen(Message):
    TYPE: ClassVar = MsgType.CAN_OPEN
    bitrate: int = 500_000
    mode: CanMode = CanMode.NORMAL

    def pack(self) -> bytes:
        return struct.pack("<IB", self.bitrate, int(self.mode))

    @classmethod
    def unpack(cls, payload):
        bitrate, mode = struct.unpack("<IB", payload)
        return cls(bitrate, CanMode(mode))


class CanClose(Message):
    TYPE = MsgType.CAN_CLOSE


@dataclass
class CanTx(Message):
    TYPE: ClassVar = MsgType.CAN_TX
    frame: CanFrame = field(default_factory=lambda: CanFrame(0))

    def pack(self) -> bytes:
        return self.frame.pack_body()

    @classmethod
    def unpack(cls, payload):
        return cls(CanFrame.unpack_body(payload))


@dataclass
class CanFilter(Message):
    TYPE: ClassVar = MsgType.CAN_FILTER
    index: int = FILTER_CLEAR_ALL
    id: int = 0
    mask: int = 0
    extended: bool = False

    def pack(self) -> bytes:
        return struct.pack("<BIIB", self.index, self.id, self.mask, CAN_FLAG_EXT if self.extended else 0)

    @classmethod
    def unpack(cls, payload):
        index, can_id, mask, flags = struct.unpack("<BIIB", payload)
        return cls(index, can_id, mask, bool(flags & CAN_FLAG_EXT))


@dataclass
class LinOpen(Message):
    TYPE: ClassVar = MsgType.LIN_OPEN
    baud: int = 19_200
    role: LinRole = LinRole.MASTER

    def pack(self) -> bytes:
        return struct.pack("<IB", self.baud, int(self.role))

    @classmethod
    def unpack(cls, payload):
        baud, role = struct.unpack("<IB", payload)
        return cls(baud, LinRole(role))


class LinClose(Message):
    TYPE = MsgType.LIN_CLOSE


@dataclass
class LinHeader(Message):
    TYPE: ClassVar = MsgType.LIN_HEADER
    id: int = 0

    def pack(self) -> bytes:
        return struct.pack("<B", self.id)

    @classmethod
    def unpack(cls, payload):
        (lin_id,) = struct.unpack("<B", payload)
        return cls(lin_id)


@dataclass
class LinResponse(Message):
    TYPE: ClassVar = MsgType.LIN_RESPONSE
    id: int = 0
    data: bytes = b""
    checksum: LinChecksum = LinChecksum.ENHANCED

    def pack(self) -> bytes:
        return struct.pack("<BBB", self.id, int(self.checksum), len(self.data)) + bytes(self.data)

    @classmethod
    def unpack(cls, payload):
        lin_id, checksum, length = struct.unpack_from("<BBB", payload, 0)
        if len(payload) != 3 + length:
            raise ValueError("bad LIN response length")
        return cls(lin_id, payload[3:], LinChecksum(checksum))


class GetStats(Message):
    TYPE = MsgType.GET_STATS


class ResetStats(Message):
    TYPE = MsgType.RESET_STATS


class EnterBootloader(Message):
    TYPE = MsgType.ENTER_BOOTLOADER


# --- replies

class Ack(Message):
    TYPE = MsgType.ACK


@dataclass
class Nack(Message):
    TYPE: ClassVar = MsgType.NACK
    code: int = 0

    def pack(self) -> bytes:
        return struct.pack("<B", self.code)

    @classmethod
    def unpack(cls, payload):
        (code,) = struct.unpack("<B", payload)
        return cls(code)

    @property
    def reason(self) -> str:
        try:
            return NackCode(self.code).name
        except ValueError:
            return f"code {self.code}"


@dataclass
class Info(Message):
    TYPE: ClassVar = MsgType.INFO
    protocol: int = PROTOCOL_VERSION
    firmware: tuple[int, int, int] = (0, 0, 0)
    caps: Caps = Caps(0)
    uid: bytes = bytes(12)
    name: str = ""

    def pack(self) -> bytes:
        return (struct.pack("<BBBBH", self.protocol, *self.firmware, int(self.caps))
                + bytes(self.uid).ljust(12, b"\0")[:12] + self.name.encode())

    @classmethod
    def unpack(cls, payload):
        proto, major, minor, patch, caps = struct.unpack_from("<BBBBH", payload, 0)
        if len(payload) < 18:
            raise ValueError("INFO too short")
        return cls(proto, (major, minor, patch), Caps(caps), payload[6:18],
                   payload[18:].decode(errors="replace"))

    @property
    def firmware_str(self) -> str:
        return ".".join(map(str, self.firmware))


STATS_FIELDS = ("uptime_ms", "can_rx", "can_tx", "can_err", "lin_rx", "lin_err",
                "rx_overrun", "usb_drop")


@dataclass
class Stats(Message):
    TYPE: ClassVar = MsgType.STATS
    uptime_ms: int = 0
    can_rx: int = 0
    can_tx: int = 0
    can_err: int = 0
    lin_rx: int = 0
    lin_err: int = 0
    rx_overrun: int = 0
    usb_drop: int = 0

    def pack(self) -> bytes:
        return struct.pack("<8I", *(getattr(self, f) & 0xFFFFFFFF for f in STATS_FIELDS))

    @classmethod
    def unpack(cls, payload):
        return cls(*struct.unpack("<8I", payload))


# --- events

@dataclass
class CanRx(Message):
    TYPE: ClassVar = MsgType.CAN_RX
    frame: CanFrame = field(default_factory=lambda: CanFrame(0))

    def pack(self) -> bytes:
        return struct.pack("<I", self.frame.timestamp_us & 0xFFFFFFFF) + self.frame.pack_body()

    @classmethod
    def unpack(cls, payload):
        (ts,) = struct.unpack_from("<I", payload, 0)
        return cls(CanFrame.unpack_body(payload[4:], ts))


class CanTxDone(CanRx):
    TYPE = MsgType.CAN_TX_DONE


@dataclass
class CanStatus(Message):
    TYPE: ClassVar = MsgType.CAN_STATUS
    timestamp_us: int = 0
    state: CanState = CanState.ERROR_ACTIVE
    tec: int = 0
    rec: int = 0
    lec: int = 0

    def pack(self) -> bytes:
        return struct.pack("<IBBBB", self.timestamp_us & 0xFFFFFFFF, int(self.state),
                           self.tec, self.rec, self.lec)

    @classmethod
    def unpack(cls, payload):
        ts, state, tec, rec, lec = struct.unpack("<IBBBB", payload)
        return cls(ts, CanState(state), tec, rec, lec)


@dataclass
class LinRx(Message):
    TYPE: ClassVar = MsgType.LIN_RX
    timestamp_us: int = 0
    id: int = 0
    status: LinStatus = LinStatus.OK
    data: bytes = b""

    def pack(self) -> bytes:
        return struct.pack("<IBBB", self.timestamp_us & 0xFFFFFFFF, self.id, int(self.status),
                           len(self.data)) + bytes(self.data)

    @classmethod
    def unpack(cls, payload):
        ts, lin_id, status, length = struct.unpack_from("<IBBB", payload, 0)
        if len(payload) != 7 + length:
            raise ValueError("bad LIN_RX length")
        return cls(ts, lin_id, LinStatus(status), payload[7:])


# ---------------------------------------------------------------- LIN helpers

def lin_protected_id(frame_id: int) -> int:
    """6-bit LIN frame ID -> protected ID with parity bits P0/P1."""
    if not 0 <= frame_id <= 0x3F:
        raise ValueError("LIN ID must be 0..63")
    b = [(frame_id >> i) & 1 for i in range(6)]
    p0 = b[0] ^ b[1] ^ b[2] ^ b[4]
    p1 = 1 - (b[1] ^ b[3] ^ b[4] ^ b[5])
    return frame_id | (p0 << 6) | (p1 << 7)


def lin_checksum(data: bytes, frame_id: int | None = None) -> int:
    """Classic checksum when frame_id is None, enhanced (includes protected ID) otherwise."""
    total = lin_protected_id(frame_id) if frame_id is not None else 0
    for byte in data:
        total += byte
        if total > 0xFF:
            total -= 0xFF
    return (~total) & 0xFF
