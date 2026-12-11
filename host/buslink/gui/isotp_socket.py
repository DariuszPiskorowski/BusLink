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
