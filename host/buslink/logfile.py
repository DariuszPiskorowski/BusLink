"""Trace log writers and the text format used for CAN frames on the command line."""
from __future__ import annotations

import csv
import re
import time
from typing import TextIO

from .protocol import CanFrame
from .socketcan import CANFD_BRS, CANFD_ESI, CanFdFrame

_SPEC = re.compile(r"^([0-9A-Fa-f]{1,8})#(R\d?|[0-9A-Fa-f.]*)$")


def parse_frame_spec(text: str) -> CanFrame:
    """
    Parse the can-utils style frame notation:
      123#DEADBEEF     standard ID, 4 data bytes
      1F334455#1122    extended ID (written with 8 hex digits)
      123#DE.AD.BE.EF  dots are allowed between bytes
      123#R  / 123#R4  remote frame (optional DLC)
    """
    m = _SPEC.match(text.strip())
    if not m:
        raise ValueError(f"cannot parse frame '{text}', expected e.g. 123#DEADBEEF")
    id_text, body = m.groups()
    can_id = int(id_text, 16)
    extended = len(id_text) == 8 or can_id > 0x7FF
    if body.upper().startswith("R"):
        dlc = int(body[1:]) if len(body) > 1 else 0
        return CanFrame(can_id, extended=extended, remote=True, dlc=dlc)
    hex_data = body.replace(".", "")
    if len(hex_data) % 2:
        raise ValueError("data must have an even number of hex digits")
    return CanFrame(can_id, bytes.fromhex(hex_data), extended)


def format_id(frame: CanFrame) -> str:
    return f"{frame.id:08X}" if frame.extended else f"{frame.id:03X}"


def format_data(frame: CanFrame) -> str:
    return "remote" if frame.remote else " ".join(f"{b:02X}" for b in frame.data)


class _ClockMapper:
    """Maps device microseconds onto host wall-clock time (fixed at the first frame)."""

    def __init__(self) -> None:
        self._offset: float | None = None

    def wall(self, timestamp_us: int) -> float:
        if self._offset is None:
            self._offset = time.time() - timestamp_us / 1e6
        return self._offset + timestamp_us / 1e6


class CandumpWriter:
    """can-utils log format, readable by canplayer, SavvyCAN, python-can."""

    def __init__(self, fh: TextIO, channel: str = "can0") -> None:
        self._fh = fh
        self._channel = channel
        self._clock = _ClockMapper()

    def write(self, frame: CanFrame, tx: bool = False) -> None:
        ts = self._clock.wall(frame.timestamp_us)
        body = f"R{frame.dlc if frame.dlc else ''}" if frame.remote else frame.data.hex().upper()
        if isinstance(frame, CanFdFrame):
            flags = (CANFD_BRS if frame.bitrate_switch else 0) | (CANFD_ESI if frame.error_state_indicator else 0)
            body = f"#{flags:X}{body}"
        self._fh.write(f"({ts:.6f}) {self._channel} {format_id(frame)}#{body}\n")


class CsvWriter:
    def __init__(self, fh: TextIO) -> None:
        self._w = csv.writer(fh)
        self._w.writerow(["time_s", "dir", "id", "extended", "remote", "dlc", "data"])

    def write(self, frame: CanFrame, tx: bool = False) -> None:
        self._w.writerow([f"{frame.timestamp_us / 1e6:.6f}", "TX" if tx else "RX", format_id(frame),
                          int(frame.extended), int(frame.remote), frame.dlc, frame.data.hex().upper()])


def open_writer(path: str, channel: str = "can0"):
    fh = open(path, "w", newline="", encoding="utf-8")
    writer = CsvWriter(fh) if path.lower().endswith(".csv") else CandumpWriter(fh, channel)
    return fh, writer
