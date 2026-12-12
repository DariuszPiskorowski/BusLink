"""Native Linux CAN backend with an optional privileged configuration helper."""
from __future__ import annotations

import json
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import protocol as p
from .fd_profile import FDProfile
from .device import DeviceError, Listener

URL_PREFIX = "socketcan://"
DEFAULT_DATA_BITRATE = 2_000_000
CONFIG_HELPER = "/usr/local/libexec/buslink-can-config"
CONFIG_CHANNELS = ("can0", "can1")
CAN_MTU, CANFD_MTU = 16, 72
EFF, RTR, ERR = 0x80000000, 0x40000000, 0x20000000
CANFD_BRS, CANFD_ESI, CANFD_FDF = 1, 2, 4
FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)
HEADER = struct.Struct("=IBB2x")


@dataclass
class CanFdFrame(p.CanFrame):
    bitrate_switch: bool = True
    error_state_indicator: bool = False

    def __post_init__(self) -> None:
        self.data = bytes(self.data)
        if not 0 <= self.id <= (0x1FFFFFFF if self.extended else 0x7FF):
            raise ValueError(f"CAN FD ID 0x{self.id:X} out of range")
        if self.remote:
            raise ValueError("CAN FD does not support remote frames")
        if self.dlc is None:
            self.dlc = len(self.data)
        if self.dlc != len(self.data) or self.dlc not in FD_LENGTHS:
            raise ValueError("CAN FD payload must be 0–8, 12, 16, 20, 24, 32, 48 or 64 bytes")

    def pack_body(self) -> bytes:
        raise ValueError("CAN FD requires SocketCAN")


def encode_frame(frame: p.CanFrame) -> bytes:
    can_id = frame.id | (EFF if frame.extended else 0) | (RTR if frame.remote else 0)
    if isinstance(frame, CanFdFrame):
        flags = CANFD_FDF
        if frame.bitrate_switch:
            flags |= CANFD_BRS
        if frame.error_state_indicator:
            flags |= CANFD_ESI
        mtu = CANFD_MTU
    else:
        flags = 0
        mtu = CAN_MTU
    return (HEADER.pack(can_id, frame.dlc, flags) + frame.data).ljust(mtu, b"\0")


def decode_frame(raw: bytes, timestamp_us: int) -> p.CanFrame:
    if len(raw) not in (CAN_MTU, CANFD_MTU):
        raise ValueError("invalid SocketCAN frame size")
    can_id, length, flags = HEADER.unpack_from(raw)
    if can_id & ERR:
        raise ValueError("unexpected SocketCAN error frame")
    extended = bool(can_id & EFF)
    remote = bool(can_id & RTR)
    identifier = can_id & 0x1FFFFFFF
    data = b"" if remote else raw[HEADER.size:HEADER.size + length]
    if len(raw) == CANFD_MTU:
        return CanFdFrame(identifier, data, extended, remote, length, timestamp_us,
                          bool(flags & CANFD_BRS), bool(flags & CANFD_ESI))
    return p.CanFrame(identifier, data, extended, remote, length, timestamp_us)


def available_channels() -> list[str]:
    if not hasattr(socket, "AF_CAN"):
        return []
    return [name for name in CONFIG_CHANNELS
            if Path("/sys/class/net", name).exists()]


def read_link(channel: str) -> dict:
    try:
        result = subprocess.run(["ip", "-details", "-json", "link", "show", "dev", channel],
                                capture_output=True, text=True, timeout=1, check=True)
        return json.loads(result.stdout)[0]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        raise DeviceError(f"Cannot inspect {channel} with iproute2: {detail.strip()}") from exc


def configure_link(channel: str, bitrate: int, data_bitrate: int | None,
                   profile: FDProfile | None = None) -> None:
    if channel not in CONFIG_CHANNELS:
        raise DeviceError("Automatic SocketCAN configuration supports only can0 and can1")
    if not 10_000 <= bitrate <= 1_000_000:
        raise DeviceError(f"Unsupported nominal bitrate: {bitrate} bit/s")
    args = [CONFIG_HELPER, channel, "classic" if data_bitrate is None else "fd", str(bitrate)]
    if data_bitrate is not None:
        if not bitrate <= data_bitrate <= 8_000_000:
            raise DeviceError(f"Invalid CAN FD data bitrate: {data_bitrate} bit/s")
        args.append(str(data_bitrate))
        if profile and profile.nominal:
            args.extend(map(str, profile.nominal.values() + profile.data.values()))
    try:
        subprocess.run(args, capture_output=True, text=True, timeout=12, check=True)
    except FileNotFoundError as exc:
        raise DeviceError(f"Install the SocketCAN configuration helper at {CONFIG_HELPER}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        if profile and profile.nominal and "Usage:" in detail:
            raise DeviceError("Manual CAN FD timing requires the updated buslink-can-config helper") from exc
        raise DeviceError(f"Cannot configure {channel}: {detail.strip()}") from exc


class SocketCanDevice:
    """Expose native CAN RX and confirmed TX to the GUI using its existing events."""

    def __init__(self, channel: str, *, fd: bool = False,
                 data_bitrate: int = DEFAULT_DATA_BITRATE, profile: FDProfile | None = None) -> None:
        if not channel or channel.startswith("-"):
            raise ValueError("Invalid SocketCAN channel")
        self.channel = channel
        self.fd = fd
        self.profile = profile if fd else None
        self.data_bitrate = self.profile.data_bitrate if self.profile else data_bitrate
        self.lost_events = self.dropped_events = 0
        self._listeners: list[Listener] = []
        self._socket: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._lock = threading.Lock()
        self.problem = ""

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def add_listener(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def remove_listener(self, listener: Listener) -> None:
        self._listeners.remove(listener)

    def _verify_link(self, bitrate: int, link: dict) -> None:
        info = link.get("linkinfo", {})
        config = info.get("info_data", {})
        kind = info.get("info_kind")
        if kind not in ("can", "vcan") or "UP" not in link.get("flags", ()):
            raise DeviceError(f"{self.channel} must be an active SocketCAN interface")
        if self.fd and link.get("mtu") != CANFD_MTU:
            raise DeviceError(f"{self.channel} requires CAN FD enabled in Linux")
        if kind == "vcan":
            return
        if not self.fd and link.get("mtu") != CAN_MTU:
            raise DeviceError(f"{self.channel} requires Classical CAN configured in Linux")
        if config.get("state") in ("BUS-OFF", "STOPPED", "SLEEPING"):
            raise DeviceError(f"{self.channel}: {config['state']}")
        if config.get("bittiming", {}).get("bitrate") != bitrate:
            raise DeviceError(f"{self.channel} requires nominal bitrate {bitrate} bit/s in Linux")
        if self.fd and config.get("data_bittiming", {}).get("bitrate") != self.data_bitrate:
            raise DeviceError(f"{self.channel} requires data bitrate {self.data_bitrate} bit/s in Linux")

        if self.profile and self.profile.nominal:
            if (not self.profile.nominal.matches(config["bittiming"])
                    or not self.profile.data.matches(config["data_bittiming"])):
                raise DeviceError(f"{self.channel}: bit timing differs from {self.profile.name}")

    def can_open(self, bitrate: int = 500_000, *,
                 cancelled: Callable[[], bool] | None = None) -> None:
        if self._socket is not None:
            raise DeviceError("SocketCAN session already open")
        if not hasattr(socket, "AF_CAN"):
            raise DeviceError("SocketCAN requires Linux")
        if self.profile:
            bitrate = self.profile.bitrate
        link = read_link(self.channel)
        if cancelled is not None and cancelled():
            return
        try:
            self._verify_link(bitrate, link)
        except DeviceError:
            if link.get("linkinfo", {}).get("info_kind") != "can":
                raise
            if self.profile and self.profile.nominal:
                configure_link(self.channel, bitrate, self.data_bitrate, self.profile)
            else:
                configure_link(self.channel, bitrate, self.data_bitrate if self.fd else None)
            if cancelled is not None and cancelled():
                return
            self._verify_link(bitrate, read_link(self.channel))
        if cancelled is not None and cancelled():
            return
        sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        try:
            if self.fd:
                sock.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FD_FRAMES, 1)
            sock.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_RECV_OWN_MSGS, 1)
            sock.settimeout(0.1)
            sock.bind((self.channel,))
        except BaseException:
            sock.close()
            raise
        self._socket = sock
        self._stop.clear()
        self.problem = ""
        self._connected.set()
        self._thread = threading.Thread(target=self._reader, args=(sock, bitrate),
                                        name="buslink-socketcan", daemon=True)
        self._thread.start()

    def send(self, frame: p.CanFrame) -> None:
        if isinstance(frame, CanFdFrame) and not self.fd:
            raise DeviceError("Select CAN FD to send a CAN FD frame")
        raw = encode_frame(frame)
        with self._lock:
            if self._socket is None or not self.connected:
                raise DeviceError(f"{self.channel}: SocketCAN session is disconnected")
            try:
                if self._socket.send(raw) != len(raw):
                    raise DeviceError("Incomplete SocketCAN write")
            except OSError as exc:
                raise DeviceError(f"{self.channel}: {exc}") from exc

    def _reader(self, sock: socket.socket, bitrate: int) -> None:
        started = time.monotonic_ns()
        next_check = time.monotonic() + 1
        try:
            while not self._stop.is_set():
                if time.monotonic() >= next_check:
                    self._verify_link(bitrate, read_link(self.channel))
                    next_check = time.monotonic() + 1
                try:
                    raw, _, flags, _ = sock.recvmsg(CANFD_MTU)
                except socket.timeout:
                    continue
                try:
                    if flags & socket.MSG_TRUNC:
                        raise ValueError("truncated SocketCAN frame")
                    frame = decode_frame(raw, (time.monotonic_ns() - started) // 1000)
                except ValueError:
                    self.dropped_events += 1
                    continue
                event = p.CanTxDone(frame) if flags & socket.MSG_CONFIRM else p.CanRx(frame)
                for listener in list(self._listeners):
                    listener(event)
        except (OSError, DeviceError) as exc:
            self.problem = str(exc)
        finally:
            self._connected.clear()

    def close(self) -> None:
        self._stop.set()
        self._connected.clear()
        with self._lock:
            if self._socket is not None:
                self._socket.close()
                self._socket = None
        if self._thread is not None:
            self._thread.join()
            self._thread = None
