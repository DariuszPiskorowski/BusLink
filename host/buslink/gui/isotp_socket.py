"""Nonblocking Linux SocketCAN ISO-TP for explicitly started diagnostic sessions."""
import socket
import struct

SOL_CAN_ISOTP = getattr(socket, "SOL_CAN_ISOTP", 106)
CAN_ISOTP_OPTS = 1
CAN_ISOTP_LL_OPTS = 5
CAN_ISOTP_TX_PADDING = 0x004
CAN_EFF_FLAG = 0x80000000
TX_PADDING = 0xAA
MAX_PDU = 1_048_576
CLASSIC_DATA_LENGTH = 8
# ContinueToSend, block size 0 (no further flow control), STmin 5 ms.
FLOW_CONTROL = bytes((0x30, 0x00, 0x05))


def adapter_frame(data: bytes, fd: bool) -> bytes:
    """Wire data of one ISO-TP frame sent through the adapter's own CAN frame path.

    Classic CAN frames are padded to 8 bytes with the same byte the Linux ISO-TP socket uses,
    so a USB adapter and SocketCAN put identical frames on the bus.
    """
    if fd:
        return bytes(data)
    if len(data) > CLASSIC_DATA_LENGTH:
        raise ValueError("Classic CAN frames carry at most 8 data bytes")
    return bytes(data).ljust(CLASSIC_DATA_LENGTH, bytes((TX_PADDING,)))


def single_frame(request: bytes, fd: bool) -> bytes:
    """ISO-TP single frame for a short diagnostic request (no segmentation is ever needed)."""
    if not 0 < len(request) <= 7:
        raise ValueError("Diagnostic request must be 1 to 7 bytes")
    return adapter_frame(bytes((len(request),)) + request, fd)


class IsoTpSocket:
    def __init__(self, channel: str, tx_id: int, rx_id: int, extended: bool, fd: bool):
        if not hasattr(socket, "CAN_ISOTP"):
            raise OSError("SocketCAN ISO-TP is unavailable on this platform")
        sock = socket.socket(socket.AF_CAN, socket.SOCK_DGRAM, socket.CAN_ISOTP)
        try:
            sock.setblocking(False)
            sock.setsockopt(SOL_CAN_ISOTP, CAN_ISOTP_OPTS,
                            struct.pack("=IIBBBB", CAN_ISOTP_TX_PADDING, 0, 0, TX_PADDING, 0, 0))
            if fd:
                sock.setsockopt(SOL_CAN_ISOTP, CAN_ISOTP_LL_OPTS, bytes((72, 64, 1)))
            flags = CAN_EFF_FLAG if extended else 0
            sock.bind((channel, rx_id | flags, tx_id | flags))
        except OSError:
            sock.close()
            raise
        self.socket = sock

    def send(self, payload: bytes) -> None:
        if self.socket.send(payload) != len(payload):
            raise OSError("Incomplete ISO-TP write")

    def receive(self) -> bytes | None:
        try:
            payload, _, flags, _ = self.socket.recvmsg(MAX_PDU)
        except BlockingIOError:
            return None
        if flags & socket.MSG_TRUNC:
            raise OSError("ISO-TP response exceeded the receive limit")
        return payload

    def close(self) -> None:
        self.socket.close()


class IsoTpReceiver:
    """Reassemble normal-addressing traffic already present on the bus."""

    def __init__(self) -> None:
        self.total = 0
        self.sequence = 1
        self.payload = bytearray()

    def feed(self, data: bytes, fd: bool) -> bytes | None:
        if not data:
            raise ValueError("Empty ISO-TP frame")
        kind, nibble = divmod(data[0], 16)
        if kind == 3:
            return None
        if kind == 0:
            self.total = 0
            self.payload.clear()
            length, offset = nibble, 1
            if fd and len(data) > 8:
                if nibble or len(data) < 2:
                    raise ValueError("Invalid CAN FD single-frame header")
                length, offset = data[1], 2
            if not 0 < length <= len(data) - offset:
                raise ValueError("Invalid single-frame length")
            return data[offset:offset + length]
        if kind == 1:
            if len(data) < 2:
                raise ValueError("Incomplete first-frame header")
            length = (nibble << 8) | data[1]
            offset = 2
            if length == 0:
                if len(data) < 7:
                    raise ValueError("Incomplete extended length")
                length, offset = int.from_bytes(data[2:6], "big"), 6
            if not len(data) - offset < length <= MAX_PDU:
                raise ValueError("Invalid or oversized first-frame length")
            self.total, self.sequence = length, 1
            self.payload = bytearray(data[offset:])
            return None
        if kind != 2 or not self.total or nibble != self.sequence or len(data) < 2:
            raise ValueError("Unexpected ISO-TP frame or sequence number")
        self.sequence = (self.sequence + 1) & 0xF
        remaining = self.total - len(self.payload)
        self.payload.extend(data[1:1 + remaining])
        if len(self.payload) < self.total:
            return None
        result = bytes(self.payload)
        self.payload.clear()
        self.total = 0
        return result
