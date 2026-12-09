"""Byte transports: a real serial port or the built-in simulator."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

SIM_URL = "sim://"

# USB IDs used during development (ST's generic virtual COM port).
KNOWN_USB_IDS = {(0x0483, 0x5740)}


class Transport(ABC):
    name = "transport"

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def write(self, data: bytes) -> None: ...

    @abstractmethod
    def read(self, timeout: float) -> bytes:
        """Return whatever arrived within `timeout` seconds (possibly b"")."""


class SerialTransport(Transport):
    def __init__(self, port: str) -> None:
        self.name = port
        self._port = port
        self._ser = None

    def open(self) -> None:
        import serial  # imported lazily so the library works without pyserial for the simulator

        self._ser = serial.Serial(self._port, 115200, timeout=0.05, write_timeout=1.0)
        self._ser.reset_input_buffer()

    def close(self) -> None:
        if self._ser is not None:
            self._ser.close()
            self._ser = None

    def write(self, data: bytes) -> None:
        self._ser.write(data)

    def read(self, timeout: float) -> bytes:
        self._ser.timeout = timeout
        first = self._ser.read(1)
        if not first:
            return b""
        waiting = self._ser.in_waiting
        return first + (self._ser.read(waiting) if waiting else b"")


@dataclass
class PortInfo:
    device: str
    description: str
    vid: int | None = None
    pid: int | None = None

    @property
    def likely_ours(self) -> bool:
        return (self.vid, self.pid) in KNOWN_USB_IDS


def list_ports() -> list[PortInfo]:
    try:
        from serial.tools import list_ports as lp
    except ImportError:
        return []
    ports = [PortInfo(p.device, p.description or "", p.vid, p.pid) for p in lp.comports()]
    ports.sort(key=lambda p: (not p.likely_ours, p.device))
    return ports


def open_transport(url: str) -> Transport:
    if url.startswith("sim"):
        from .sim import SimTransport
        return SimTransport()
    return SerialTransport(url)
