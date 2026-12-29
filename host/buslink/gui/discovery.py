"""Passive CAN observation, one-shot diagnostic reads and DID sweeps."""
from __future__ import annotations

import csv
import re
import time
from collections import deque
from dataclasses import dataclass, field, replace
from html import escape
from pathlib import Path
from threading import Event
from typing import Callable

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QStandardPaths, Qt,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QTableView,
                               QVBoxLayout, QWidget)

from ..protocol import CanFrame
from ..socketcan import CanFdFrame
from .did_library import (DiagnosticAddress, add_to_library, check_library_location, confirmed_did,
                          library_dids, read_candump, save_library)
from .did_library_view import DidLibraryDialog
from .isotp_socket import FLOW_CONTROL, IsoTpReceiver, IsoTpSocket, MAX_PDU, adapter_frame, single_frame
from .theme import mono_font
from .trace import ASCII_TRANSLATION, format_decimal

COLUMNS = ("Request", "Response HEX", "Decimal", "ASCII", "CAN ID", "Status", "Time", "Description")
REQUEST, HEX, DECIMAL, ASCII, CAN_ID, STATUS, TIMESTAMP, DESCRIPTION = range(len(COLUMNS))
PAYLOAD_COLUMNS = (HEX, DECIMAL, ASCII)
MAX_ROWS = 2_000
MAX_RESULT_BYTES = 8 * MAX_PDU
TESTER_PRESENT = bytes.fromhex("3E 00")
TESTER_REPLY = bytes.fromhex("7E 00")
TESTER_INTERVAL = 2.0
READ_MODE, SWEEP_MODE = 2, 3
SWEEP_POLL_MS = 5
SWEEP_FIRST_SILENT = 3      # no answer to the first requests: wrong IDs or ECU offline
SWEEP_MAX_SILENT = 100      # consecutive timeouts later in the sweep: ECU stopped answering
SWEEP_BUSY_DELAY = 0.2      # NRC 21 busyRepeatRequest: retry the same DID after this delay
SWEEP_MAX_RETRIES = 10
# The service itself is refused, so no other DID can succeed in this session.
SWEEP_NEW, SWEEP_RANGE, SWEEP_KNOWN = range(3)
SWEEP_SCOPES = ("Range, skip DIDs already in library", "Range, re-read known DIDs too",
                "Only DIDs in library (refresh values)")
SWEEP_FATAL_NRC = {0x11: "service 22 not supported", 0x7F: "service 22 not supported in active session"}


def did_library_location() -> Path | None:
    """Default folder for DID libraries without touching the disk (None: no data location)."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    return Path(base) / "did-libraries" if base else None


def did_library_folder() -> Path:
    """Default folder for DID libraries, created only when a library is opened or saved."""
    folder = did_library_location()
    if folder is None:
        raise OSError("no application data folder is available")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def format_payload(payload: bytes, column: int) -> str:
    if column == HEX:
        return payload.hex(" ").upper()
    if column == DECIMAL:
        return format_decimal(payload)
    return payload.translate(ASCII_TRANSLATION).decode("ascii")


@dataclass(frozen=True)
class Result:
    request: bytes
    response: bytes
    can_id: str
    status: str
    timestamp: float
    description: str = ""
    raw_tx: tuple[bytes, ...] = ()
    raw_rx: tuple[bytes, ...] = ()
    source: tuple[int, DiagnosticAddress] | None = None

    @property
    def tester_present(self) -> bool:
        return self.request == TESTER_PRESENT and self.response in (b"", TESTER_REPLY)

    @property
    def size(self) -> int:
        return len(self.response) + sum(map(len, self.raw_tx)) + sum(map(len, self.raw_rx))

    def text(self, column: int, preview: bool = False, masked: bool = True) -> str:
        frames = self.raw_tx if column == REQUEST else self.raw_rx
        if not masked and frames and column in (REQUEST, *PAYLOAD_COLUMNS):
            render_column = HEX if column == REQUEST else column
            if preview:
                frames = frames[:16]
            text = " | ".join(format_payload(frame, render_column) for frame in frames)
            if preview and len(frames) < len(self.raw_tx if column == REQUEST else self.raw_rx):
                text += " … (double-click for full payload)"
            return text
        if column in PAYLOAD_COLUMNS:
            payload = self.response[:256] if preview else self.response
            text = format_payload(payload, column)
            if len(payload) < len(self.response):
                text += " … (double-click for full payload)"
            return text
        if column == REQUEST:
            return self.request.hex(" ").upper()
        if column == CAN_ID:
            return self.can_id
        if column == STATUS:
            return self.status
        if column == TIMESTAMP:
            return f"{self.timestamp:.6f}"
        return self.description

    def csv_cells(self) -> list[str]:
        cells = [self.text(column) for column in range(len(COLUMNS))]
        if cells[ASCII].lstrip()[:1] in ("=", "+", "-", "@"):
            cells[ASCII] = "'" + cells[ASCII]
        return cells


class ResultsModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: deque[Result] = deque()
        self.payload_bytes = 0
        self.masked = True
        self.dropped = 0  # rows discarded to stay within MAX_ROWS / MAX_RESULT_BYTES

    def append(self, results: list[Result]) -> None:
        retained = deque()
        new_bytes = 0
        for result in reversed(results[-MAX_ROWS:]):
            size = result.size
            if new_bytes + size > MAX_RESULT_BYTES:
                break
            retained.appendleft(result)
            new_bytes += size
        if not retained:
            return
        drop = 0
        remaining_bytes = self.payload_bytes
        for row in self.rows:
            if (len(self.rows) - drop + len(retained) <= MAX_ROWS
                    and remaining_bytes + new_bytes <= MAX_RESULT_BYTES):
                break
            drop += 1
            remaining_bytes -= row.size
        self.dropped += drop + len(results) - len(retained)
        if drop:
            self.beginRemoveRows(QModelIndex(), 0, drop - 1)
            for _ in range(drop):
                self.rows.popleft()
            self.endRemoveRows()
        first = len(self.rows)
        self.beginInsertRows(QModelIndex(), first, first + len(retained) - 1)
        self.rows.extend(retained)
        self.payload_bytes = remaining_bytes + new_bytes
        self.endInsertRows()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            text = self.rows[index.row()].text(index.column(), preview=True, masked=self.masked)
            if role == Qt.ItemDataRole.ToolTipRole:
                return f"<pre>{escape(text)}</pre>"
            return text

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]


    def set_masked(self, masked: bool) -> None:
        self.masked = masked
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(COLUMNS) - 1))


class ResultsFilter(QSortFilterProxyModel):
    def filterAcceptsRow(self, row, parent):
        source = self.sourceModel()
        return not source.masked or not source.rows[row].tester_present


@dataclass
class ManualRead:
    tx_id: int
    rx_id: int
    extended: bool
    frame_type: type[CanFrame]
    request: bytes
    deadline: float
    hard_deadline: float
    cancelled: Event
    receiver: IsoTpReceiver
    raw_tx: list[bytes] = field(default_factory=list)
    raw_rx: list[bytes] = field(default_factory=list)
    last_rx: float = 0.0
    raw_segmented: bool = False
    saw_rx: bool = False

    @property
    def response_prefix(self) -> bytes:
        if self.request[0] == 0x22:
            return b"\x62" + self.request[1:]
        return b"\x59\x02"

    @property
    def can_id_text(self) -> str:
        return f"{self.rx_id:08X}" if self.extended else f"{self.rx_id:03X}"

    def frame(self, payload: bytes) -> CanFrame:
        return self.frame_type(self.tx_id, payload, extended=self.extended)

    def result(self, response: bytes, status: str, timestamp: float, description: str = "") -> Result:
        return Result(self.request, response, self.can_id_text, status, timestamp, description,
                      tuple(self.raw_tx), tuple(self.raw_rx))


@dataclass
class DidSweep:
    """ReadDataByIdentifier over a DID range; positive answers go straight into a library."""
    address: tuple[int, int, bool]
    library: Path
    targets: list[int]
    index: int = 0
    current: int | None = None
    outcome: str | None = None
    retries: int = 0
    resume_at: float = 0.0
    answered: bool = False
    silent: int = 0
    confirmed: int = 0
    added: int = 0

    @property
    def next_did(self) -> int | None:
        return self.targets[self.index] if self.index < len(self.targets) else None

    @property
    def request(self) -> bytes | None:
        return None if self.current is None else b"\x22" + self.current.to_bytes(2, "big")


class DiscoveryPanel(QWidget):
    """Keep passive capture separate from explicitly requested reads."""

    mask_changed = Signal(bool)

    def __init__(self, parent=None, *,
                 submit: Callable[[CanFrame, Event], bool] | None = None,
                 can_read: Callable[[CanFrame], bool] | None = None,
                 pump: Callable[[], None] | None = None,
                 masked: bool = True) -> None:
        super().__init__(parent)
        self.running = False
        self._submit = submit
        # Delivers queued frames to observe(); without it the sweep timer only checks deadlines.
        self._pump = pump
        self._can_read = can_read
        self._channel: str | None = None
        self._capture_channel = ""
        self._capture_session = 0
        self._socket: IsoTpSocket | None = None
        self._session_address: tuple[int, int, bool] | None = None
        self._tester_due = 0.0
        self._send_message = ""
        self._passive_raw: dict[tuple[int, bool], list[bytes]] = {}
        self._passive_raw_tx: tuple[bytes, ...] = ()
        self._read_frame_type: type[CanFrame] | None = None
        self._manual: ManualRead | None = None
        self._sweep: DidSweep | None = None
        self._sweep_library: Path | None = None
        self._sweep_timer = QTimer(self)
        self._sweep_timer.setInterval(SWEEP_POLL_MS)
        self._sweep_timer.timeout.connect(self._sweep_tick)
        self._passive_address = ("7E0", "7E8", False)
        self._manual_address = ("", "", False)
        self._manual_mode = False
        self.paused = False
        self.pending = b""
        self.deadline = 0.0
        self.receivers: dict[tuple[int, bool], IsoTpReceiver] = {}
        self.positive = self.negative = self.timeouts = 0
        self.mode = QComboBox()
        self.mode.addItems(["UDS / ISO-TP (passive)", "Raw CAN (passive)", "Read one UDS value",
                            "Sweep DIDs (0x22) to library"])
        self.request_id = QLineEdit("7E0")
        self.response_id = QLineEdit("7E8")
        self.extended = QCheckBox("29-bit")
        self.sid = QLineEdit()
        self.sid.setPlaceholderText("22 or 19")
        self.sid.setMaximumWidth(105)
        self.parameter = QLineEdit()
        self.parameter.setPlaceholderText("DID (49 7C) or DTC mask (FF)")
        self.read_button = QPushButton("Send one read")
        self.sweep_from = QLineEdit("0000")
        self.sweep_to = QLineEdit("FFFF")
        for field in (self.sweep_from, self.sweep_to):
            field.setMaximumWidth(70)
            field.setMaxLength(4)
        self.sweep_scope = QComboBox()
        self.sweep_scope.addItems(SWEEP_SCOPES)
        self.sweep_button = QPushButton("Start sweep…")
        self.sweep_button.clicked.connect(self.start_sweep)
        self.timeout = QSpinBox()
        self.timeout.setRange(50, 60_000)
        self.timeout.setValue(1000)
        self.timeout.setSuffix(" ms")
        self.extended_timeout = QSpinBox()
        self.extended_timeout.setRange(50, 60_000)
        self.extended_timeout.setValue(5000)
        self.extended_timeout.setSuffix(" ms")
        self.negative_check = QCheckBox("Show negatives")
        self.mask = QCheckBox("Maskuj Dane")
        self.mask.setChecked(masked)
        self.tester = QCheckBox("TesterPresent (2 s)")
        self.tester.toggled.connect(self._controls)
        self.start_button = QPushButton("Start monitoring")
        self.pause_button = QPushButton("Pause")
        self.stop_button = QPushButton("Stop")
        export = QPushButton("Export CSV")
        save_dids = QPushButton("Save DID library")
        import_dids = QPushButton("Import candump")
        self.start_button.clicked.connect(self.start)
        self.pause_button.clicked.connect(self.toggle_pause)
        self.read_button.clicked.connect(self.read_once)
        self.mode.currentIndexChanged.connect(self._change_mode)
        self.stop_button.clicked.connect(lambda: self.stop())
        export.clicked.connect(self.export)
        save_dids.clicked.connect(self._save_observed_dids)
        import_dids.clicked.connect(self._import_dids)
        self.edit_library = QPushButton("DID library…")
        self.edit_library.setToolTip("View stored values, edit descriptions and export the complete library as text")
        self.edit_library.clicked.connect(self.open_library_editor)
        self.open_libraries = QPushButton("Open DID folder")
        # Startup must not create or require the data folder: it can be missing or read-only.
        location = did_library_location()
        self.open_libraries.setToolTip(str(location) if location is not None
                                       else "No application data folder available")
        self.open_libraries.clicked.connect(self.open_library_folder)
        self.summary = QLabel()
        self.message = QLabel("Receive-only observation of existing traffic")
        self.model = ResultsModel(self)
        self.model.masked = masked
        self.filtered = ResultsFilter(self)
        self.filtered.setDynamicSortFilter(False)
        self.filtered.setSourceModel(self.model)
        self.mask.toggled.connect(self._mask_changed)
        self.view = QTableView()
        self.view.setModel(self.filtered)
        self.view.setAlternatingRowColors(True)
        self.view.horizontalHeader().setStretchLastSection(True)
        self.view.setWordWrap(False)
        self.view.doubleClicked.connect(self._show_payload)
        layout = QVBoxLayout(self)
        fields = QHBoxLayout()
        fields.addWidget(self.mode)
        for label, field in (("Request CAN ID", self.request_id), ("Response CAN ID", self.response_id),
                             ("P2", self.timeout), ("P2*", self.extended_timeout)):
            fields.addWidget(QLabel(label))
            fields.addWidget(field)
        fields.addWidget(self.extended)
        layout.addLayout(fields)
        self.read_controls = QWidget()
        read_layout = QHBoxLayout(self.read_controls)
        read_layout.setContentsMargins(0, 0, 0, 0)
        read_layout.addWidget(QLabel("Service (hex)"))
        read_layout.addWidget(self.sid)
        read_layout.addWidget(QLabel("DID / DTC mask (hex)"))
        read_layout.addWidget(self.parameter)
        read_layout.addWidget(self.read_button)
        read_layout.addWidget(self.tester)
        read_layout.addStretch()
        layout.addWidget(self.read_controls)
        self.sweep_controls = QWidget()
        sweep_layout = QHBoxLayout(self.sweep_controls)
        sweep_layout.setContentsMargins(0, 0, 0, 0)
        for label, field in (("DID from (hex)", self.sweep_from), ("to", self.sweep_to)):
            sweep_layout.addWidget(QLabel(label))
            sweep_layout.addWidget(field)
        sweep_layout.addWidget(self.sweep_scope)
        sweep_layout.addWidget(self.sweep_button)
        sweep_layout.addStretch()
        layout.addWidget(self.sweep_controls)
        actions = QHBoxLayout()
        for widget in (self.start_button, self.pause_button, self.stop_button, self.negative_check, self.mask, export, save_dids, import_dids,
                       self.edit_library, self.open_libraries):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addWidget(self.message)
        layout.addWidget(self.summary)
        layout.addWidget(self.view)
        self._controls()
        self._summary()

    def _change_mode(self) -> None:
        manual = self.mode.currentIndex() >= READ_MODE
        if manual != self._manual_mode:
            address = self.request_id.text(), self.response_id.text(), self.extended.isChecked()
            if manual:
                self._passive_address = address
                tx_id, rx_id, extended = self._manual_address
            else:
                self._manual_address = address
                tx_id, rx_id, extended = self._passive_address
            self.request_id.setText(tx_id)
            self.response_id.setText(rx_id)
            self.extended.setChecked(extended)
            self._manual_mode = manual
        if self.mode.currentIndex() == SWEEP_MODE:
            self.message.setText("Reads every DID in the range with 0x22; positive answers are added to a library")
        else:
            self.message.setText("Enter CAN IDs and a read-only UDS service" if manual
                                 else "Receive-only observation of existing traffic")
        self._controls()

    def _mask_changed(self, masked: bool) -> None:
        self.model.set_masked(masked)
        self.filtered.invalidate()
        self.mask_changed.emit(masked)

    def start_capture_session(self, channel: str) -> None:
        self._capture_channel = channel
        self._capture_session += 1
        self._reset_transaction()

    def _capture_source(self, tx_id: int, rx_id: int, extended: bool) -> tuple[int, DiagnosticAddress]:
        return self._capture_session, DiagnosticAddress(self._capture_channel, tx_id, rx_id, extended)

    def set_read_connection(self, frame_type: type[CanFrame] | None,
                            channel: str | None = None) -> None:
        self._read_frame_type = frame_type
        self._channel = channel
        if frame_type is None and (self._manual is not None or self._socket is not None):
            self.stop("Disconnected")
        self._controls()

    def _controls(self) -> None:
        sweeping = self._sweep is not None
        sweep_mode = self.mode.currentIndex() == SWEEP_MODE
        busy = self.running or self._manual is not None or sweeping
        self.start_button.setVisible(not self._manual_mode)
        self.start_button.setEnabled(not busy)
        self.pause_button.setVisible(not self._manual_mode or sweep_mode)
        self.pause_button.setEnabled(self.running or sweeping)
        self.stop_button.setEnabled(busy or self._socket is not None)
        self.pause_button.setText("Resume" if self.paused else "Pause")
        self.read_controls.setVisible(self._manual_mode and not sweep_mode)
        self.sweep_controls.setVisible(sweep_mode)
        self.tester.setEnabled(self._channel is not None and not busy and self._socket is None)
        self.read_button.setEnabled(not busy and self._read_frame_type is not None)
        # Clickable whenever no request is in flight: start_sweep says what is missing.
        self.sweep_button.setEnabled(self._manual is None and not sweeping)
        for field in (self.mode, self.request_id, self.response_id, self.extended,
                      self.timeout, self.extended_timeout, self.sid, self.parameter,
                      self.sweep_from, self.sweep_to, self.sweep_scope):
            field.setEnabled(not busy and (self._socket is None
                             or field not in (self.mode, self.request_id, self.response_id, self.extended)))

    def _address(self) -> tuple[int, int, bool]:
        extended = self.extended.isChecked()
        limit = 0x1FFFFFFF if extended else 0x7FF
        values = [field.text().strip() for field in (self.request_id, self.response_id)]
        if not all(re.fullmatch(r"[0-9a-fA-F]{1,8}", value) for value in values):
            raise ValueError("Enter two distinct CAN IDs for the selected format")
        tx_id, rx_id = (int(value, 16) for value in values)
        if max(tx_id, rx_id) > limit:
            raise ValueError("Enable 29-bit for IDs above 7FF" if not extended
                             else "29-bit CAN IDs must be at most 1FFFFFFF")
        if tx_id == rx_id:
            raise ValueError("Request and response CAN IDs must be different")
        return tx_id, rx_id, extended

    def _physical_address(self) -> tuple[int, int, bool]:
        tx_id, rx_id, extended = address = self._address()
        if tx_id == 0x7DF or (extended and tx_id & 0x1FFF0000 == 0x18DB0000):
            raise ValueError("Enter the ECU's physical request ID")
        return address

    def read_once(self) -> None:
        if (not self._manual_mode or self._manual is not None or self.running
                or self._sweep is not None or self._read_frame_type is None):
            return
        try:
            tx_id, rx_id, extended = self._physical_address()
            sid, parameter = self.sid.text().strip().upper(), self.parameter.text().strip()
            if sid == "22" and re.fullmatch(r"[0-9a-fA-F]{2}\s*[0-9a-fA-F]{2}", parameter):
                request = b"\x22" + bytes.fromhex(parameter)
            elif sid == "19" and re.fullmatch(r"[0-9a-fA-F]{2}", parameter):
                request = b"\x19\x02" + bytes.fromhex(parameter)
            else:
                raise ValueError("Enter a DID like 497C or 49 7C for 22, or a status mask like FF for 19")
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self._start_manual(request, (tx_id, rx_id, extended))

    def _start_manual(self, request: bytes, address: tuple[int, int, bool]) -> None:
        frame_type = self._read_frame_type
        if frame_type is None:
            return
        tx_id, rx_id, extended = address
        now = time.monotonic()
        read = ManualRead(tx_id, rx_id, extended, frame_type, request,
                          now + self.timeout.value() / 1000, now + 60,
                          Event(), IsoTpReceiver())
        frame = read.frame(single_frame(request, frame_type is CanFdFrame))
        details = f"TX {tx_id:X} → RX {rx_id:X} · UDS {request.hex(' ').upper()}"
        if self._can_read is not None and not self._can_read(frame):
            self._finish_manual(f"{details} · CAN unavailable or cyclic TX is active")
            return
        try:
            if self._channel is not None:
                if self._socket is None:
                    self._socket = IsoTpSocket(self._channel, *address, frame_type is CanFdFrame)
                    self._session_address = address
                elif self._session_address != address:
                    raise OSError("Stop the current diagnostic session before changing IDs")
                else:
                    # Discard late responses from the previous transaction before a new write.
                    for _ in range(32):
                        if self._socket.receive() is None:
                            break
                    else:
                        raise OSError("Too much unrelated ISO-TP traffic before write")
                self._socket.send(request)
                self._send_message = f"{self._channel} · {details} · accepted by SocketCAN ISO-TP"
            elif self._submit is not None and self._submit(frame, read.cancelled):
                read.raw_tx.append(frame.data)
                self._send_message = f"{details} · queued for CAN adapter"
            else:
                raise OSError("Unable to queue the CAN frame")
        except OSError as exc:
            self._finish_manual(f"{details} · transport error: {exc}")
            return
        self._manual = read
        self._tester_due = now + TESTER_INTERVAL
        self.message.setText(f"{self._send_message} · awaiting response")
        self._controls()

    def _close_socket(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        self._session_address = None

    def _finish_manual(self, message: str, *, keep: bool = False) -> None:
        if self._manual is not None:
            self._manual.cancelled.set()
            self._manual = None
        if not keep or not (self.tester.isChecked() or self._sweep is not None):
            self._close_socket()
        self.message.setText(message)
        self._controls()
        self._summary()

    def transport_error(self, message: str) -> None:
        if self._manual is not None and self._socket is None:
            self._finish_manual(f"{self._send_message} · transmit error: {message}")

    def _summary(self) -> None:
        self.summary.setText(f"Positive {self.positive}   Negative {self.negative}   Timeouts {self.timeouts}")

    def start(self) -> None:
        if self.running or self._manual_mode:
            return
        self.raw = self.mode.currentIndex() == 1
        if not self.raw:
            try:
                self.tx_id, self.rx_id, self.is_extended = self._address()
            except ValueError as exc:
                self.message.setText(str(exc))
                return
        self.running = True
        self.message.setText("Monitoring existing traffic")
        self._controls()

    def _reset_transaction(self) -> None:
        self.pending = b""
        self.receivers.clear()
        self._passive_raw.clear()
        self._passive_raw_tx = ()

    def toggle_pause(self) -> None:
        if self._sweep is not None:
            self.paused = not self.paused
            if self.paused:
                sweep = self._sweep
                at = sweep.next_did if sweep.current is None else sweep.current
                self.message.setText("Sweep paused" + ("" if at is None else f" at DID {at:04X}"))
            self._controls()
            return
        if self.running:
            self.paused = not self.paused
            self._reset_transaction()
            self.message.setText("Paused" if self.paused else "Monitoring existing traffic")
            self._controls()

    def stop(self, reason: str = "Stopped") -> None:
        if self._manual is not None or self._socket is not None:
            self._finish_manual(reason)
        if self._sweep is not None:
            self._end_sweep(reason)
        if self.running:
            self.running = self.paused = False
            self._reset_transaction()
            self.message.setText(reason)
            self._controls()

    def observe(self, frames: list[tuple[CanFrame, bool]], now: float | None = None) -> None:
        """Process frames delivered up to ``now``; deadlines are checked against that same instant.

        The window samples ``now`` before draining the inbox. Process that batch before checking
        for a timeout, without charging trace rendering time to the response deadline.
        """
        if now is None:
            now = time.monotonic()
        if self._socket is not None or self._manual is not None or self._sweep is not None:
            if self._socket is not None:
                self._poll_socket(frames, now)
            elif self._manual is not None:
                self._observe_manual(frames, now)
            if self._sweep is not None:
                self._advance_sweep(now)
            return
        if not self.running or self.paused:
            return
        results = deque(maxlen=MAX_ROWS)
        if self.pending and now >= self.deadline:
            self.timeouts += 1
            self._reset_transaction()
        for frame, tx in frames:
            can_id = f"{frame.id:08X}" if frame.extended else f"{frame.id:03X}"
            timestamp = frame.timestamp_us / 1e6
            if self.raw:
                if not tx:
                    results.append(Result(b"", frame.data, can_id, "Observed RX", timestamp,
                                          "RTR" if frame.remote else "Uncorrelated"))
                continue
            if (frame.remote or frame.extended != self.is_extended
                    or frame.id not in (self.tx_id, self.rx_id) or tx and frame.id == self.rx_id):
                continue
            fd = isinstance(frame, CanFdFrame)
            key = frame.id, fd
            if key not in self.receivers:
                self.receivers[key] = IsoTpReceiver()
            kind = frame.data[0] >> 4 if frame.data else -1
            if kind in (0, 1):
                self._passive_raw[key] = [frame.data]
            elif kind == 2 and key in self._passive_raw and len(self._passive_raw[key]) < MAX_PDU // 7 + 1:
                self._passive_raw[key].append(frame.data)
            try:
                payload = self.receivers[key].feed(frame.data, fd)
            except ValueError as exc:
                self.receivers.pop(key)
                self._passive_raw.pop(key, None)
                results.append(Result(b"", frame.data, can_id, "ISO-TP error", timestamp, str(exc)))
                continue
            if payload is None:
                continue
            raw = tuple(self._passive_raw.pop(key, ()))
            if frame.id == self.tx_id:
                diagnostic = (len(payload) == 3 and payload[0] == 0x22) or payload == TESTER_PRESENT
                self.pending = payload if not self.pending and diagnostic else b""
                self._passive_raw_tx = raw
                self.pending_fd = fd
                self.deadline = now + self.timeout.value() / 1000
                continue
            if not self.pending or fd != self.pending_fd:
                continue
            positive = (payload == TESTER_REPLY if self.pending == TESTER_PRESENT
                        else payload[:3] == b"\x62" + self.pending[1:])
            if positive:
                if self.pending != TESTER_PRESENT:
                    self.positive += 1
                results.append(Result(self.pending, payload, can_id, "Positive", timestamp,
                                      raw_tx=self._passive_raw_tx, raw_rx=raw,
                                      source=self._capture_source(self.tx_id, self.rx_id, self.is_extended)))
                self.pending = b""
            elif len(payload) == 3 and payload[:2] == bytes((0x7F, self.pending[0])):
                nrc = payload[2]
                self.negative += 1
                if self.negative_check.isChecked():
                    results.append(Result(self.pending, payload, can_id, f"NRC {nrc:02X}", timestamp,
                                          raw_tx=self._passive_raw_tx, raw_rx=raw))
                if nrc == 0x78:
                    self.deadline = now + self.extended_timeout.value() / 1000
                else:
                    self.pending = b""
        self.model.append(list(results))
        self._summary()

    def _poll_socket(self, frames: list[tuple[CanFrame, bool]], now: float) -> None:
        channel_socket = self._socket
        if channel_socket is None:
            return
        read = self._manual
        if read is None:
            if (self.tester.isChecked() and self._sweep is None and now >= self._tester_due
                    and self._session_address is not None):
                self._start_manual(TESTER_PRESENT, self._session_address)
            return
        for frame, tx in frames:
            if frame.remote or frame.extended != read.extended or type(frame) is not read.frame_type:
                continue
            if frame.id == read.tx_id and frame.data:
                payload = frame.data
                if (payload.startswith(bytes((len(read.request),)) + read.request)
                        or payload[0] >> 4 == 3 and read.raw_rx):
                    if len(read.raw_tx) < MAX_PDU // 7 + 1:
                        read.raw_tx.append(payload)
            elif not tx and frame.id == read.rx_id and frame.data:
                read.saw_rx = True
                self._capture_raw_response(read, frame, now)
        try:
            # One request is outstanding. Ignore unrelated PDUs without monopolizing the UI.
            for _ in range(32):
                payload = channel_socket.receive()
                if payload is None:
                    break
                read.saw_rx = True
                if self._handle_manual_payload(read, payload, now, read.last_rx):
                    return
        except OSError as exc:
            self.model.append([read.result(b"", "Transport error", read.last_rx, str(exc))])
            self._finish_manual(f"{self._send_message} · transport error: {exc}")
            return
        self._check_timeout(read, now)

    def _capture_raw_response(self, read: ManualRead, frame: CanFrame, now: float) -> None:
        # The socket supplies the decoded PDU; this path only retains its wire representation.
        data = frame.data
        kind = data[0] >> 4
        fd = read.frame_type is CanFdFrame
        prefix = TESTER_REPLY if read.request == TESTER_PRESENT else read.response_prefix
        if kind == 0:
            length, offset = data[0] & 15, 1
            if fd and len(data) > 8:
                length, offset = data[1], 2
            span = data[offset:offset + length]
            if not (span.startswith(prefix) or span.startswith(bytes((0x7F, read.request[0])))):
                return
            read.raw_segmented = False
        elif kind == 1:
            if len(data) < 2:
                return
            offset = 2 if (data[0] & 15 or data[1]) else 6
            if not data[offset:].startswith(prefix):
                return
            read.raw_segmented = True
        elif kind != 2 or not read.raw_segmented:
            return
        if len(read.raw_rx) < MAX_PDU // 7 + 1:
            read.raw_rx.append(data)
        read.last_rx = frame.timestamp_us / 1e6
        if kind in (1, 2):
            read.deadline = now + self.timeout.value() / 1000

    def _check_timeout(self, read: ManualRead, now: float) -> None:
        if now < min(read.deadline, read.hard_deadline):
            return
        self.timeouts += 1
        detail = ("no complete matching UDS response" if read.saw_rx
                  else "no response from ECU")
        sweep = self._sweep_for(read)
        if sweep is not None:
            sweep.outcome = "timeout"
        if sweep is None or self.negative_check.isChecked():
            self.model.append([read.result(b"", "Timeout", read.last_rx, detail)])
        self._finish_manual(f"{self._send_message} · timeout: {detail}", keep=sweep is not None)

    def _observe_manual(self, frames: list[tuple[CanFrame, bool]], now: float) -> None:
        read = self._manual
        if read is None:
            return
        for frame, tx in frames:
            if (tx or frame.remote or frame.id != read.rx_id or frame.extended != read.extended
                    or type(frame) is not read.frame_type or not frame.data):
                continue
            kind = frame.data[0] >> 4
            if kind not in (0, 1, 2):
                continue
            read.saw_rx = True
            if kind == 1:
                if len(frame.data) < 2:
                    continue
                offset = 2 if (frame.data[0] & 15 or frame.data[1]) else 6
                if not frame.data[offset:].startswith(read.response_prefix):
                    continue
            elif kind == 2 and not read.receiver.total:
                continue
            elif read.receiver.total and kind == 0:
                continue
            read.last_rx = frame.timestamp_us / 1e6
            if len(read.raw_rx) < MAX_PDU // 7 + 1:
                read.raw_rx.append(frame.data)
            try:
                payload = read.receiver.feed(frame.data, read.frame_type is CanFdFrame)
            except ValueError as exc:
                self.model.append([read.result(frame.data, "ISO-TP error", read.last_rx, str(exc))])
                self._finish_manual(f"{self._send_message} · ISO-TP error: {exc}")
                return
            if kind == 1:
                flow = read.frame(adapter_frame(FLOW_CONTROL, read.frame_type is CanFdFrame))
                if self._submit is None or not self._submit(flow, read.cancelled):
                    self._finish_manual(f"{self._send_message} · could not send ISO-TP flow control")
                    return
                read.raw_tx.append(flow.data)
            if read.receiver.total:
                read.deadline = now + self.timeout.value() / 1000
                continue
            if payload and self._handle_manual_payload(read, payload, now, read.last_rx):
                return
        self._check_timeout(read, now)

    def _handle_manual_payload(self, read: ManualRead, payload: bytes, now: float,
                               timestamp: float) -> bool:
        tester = read.request == TESTER_PRESENT
        positive = payload == TESTER_REPLY if tester else payload.startswith(read.response_prefix)
        if positive:
            if not tester:
                self.positive += 1
            result = read.result(payload, "Positive", timestamp, self._dtc_summary(read.request, payload))
            self.model.append([replace(result, source=self._capture_source(read.tx_id, read.rx_id,
                                                                            read.extended))])
            sweep = self._sweep_for(read)
            if sweep is not None:
                self._record_sweep_hit(sweep, payload)
            self._finish_manual(f"{self._send_message} · positive response", keep=True)
            return True
        if len(payload) == 3 and payload[:2] == bytes((0x7F, read.request[0])):
            nrc = payload[2]
            self.negative += 1
            sweep = self._sweep_for(read)
            if sweep is None or (self.negative_check.isChecked() and nrc != 0x31):
                self.model.append([read.result(payload, f"NRC {nrc:02X}", timestamp)])
            if sweep is not None and nrc != 0x78:
                sweep.outcome = ("retry" if nrc == 0x21 else f"fatal:NRC {nrc:02X}, {SWEEP_FATAL_NRC[nrc]}"
                                 if nrc in SWEEP_FATAL_NRC else "negative")
            if nrc == 0x78:
                read.deadline = now + self.extended_timeout.value() / 1000
                read.raw_rx.clear()
                self.message.setText(f"{self._send_message} · NRC 78: response pending")
                self._summary()
            else:
                self._finish_manual(f"{self._send_message} · ECU returned NRC {nrc:02X}",
                                    keep=not tester)
                return True
        return False

    # --- DID sweep -------------------------------------------------------------------------

    def start_sweep(self) -> None:
        if self._sweep is not None or self._manual is not None:
            return
        if self._read_frame_type is None:
            self.message.setText("Connect a CAN interface first (the USB adapter must not be in Listen-only "
                                 "mode), then start the sweep")
            return
        if self.running:
            self.stop("Passive monitoring stopped for the sweep")
        try:
            address = self._physical_address()
            bounds = [field.text().strip() for field in (self.sweep_from, self.sweep_to)]
            if not all(re.fullmatch(r"[0-9a-fA-F]{1,4}", bound) for bound in bounds):
                raise ValueError("Enter the DID range as hex, for example 0000 to FFFF")
            first, last = (int(bound, 16) for bound in bounds)
            if first > last:
                raise ValueError("The first DID must not be above the last DID")
            library = self._ask_sweep_library()
            if library is None:
                return
            known = library_dids(library, self._library_address(address))
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))
            return
        scope = self.sweep_scope.currentIndex()
        if scope == SWEEP_KNOWN:
            targets = sorted(did for did in known if first <= did <= last)
        else:
            targets = [did for did in range(first, last + 1) if scope == SWEEP_RANGE or did not in known]
        self._sweep_library = library
        if not targets:
            self.message.setText(f"Nothing to read: no DIDs of {library.name} in {first:04X}–{last:04X}"
                                 if scope == SWEEP_KNOWN else "Every DID in this range is already in the library")
            return
        self._sweep = DidSweep(address, library, targets)
        self.paused = False
        self._sweep_timer.start()
        self._controls()
        self._advance_sweep(time.monotonic())

    def _ask_sweep_library(self) -> Path | None:
        """Pick an existing library to extend or type a new name to create one."""
        start = self._library_start(self._sweep_library)
        while True:
            target = self._ask_library_path(
                "DID library: pick an existing file to add to, or enter a new name", start)
            if target is None:
                return None
            try:
                # Every positive answer is written at once: refuse a location that cannot take it.
                check_library_location(target)
            except OSError as exc:
                self.message.setText(f"Cannot write {target}: {exc} · choose another location")
                start = target
                continue
            return target

    def _library_start(self, last: Path | None = None) -> Path:
        """Where a library dialog opens: the last library, the DID folder or, if that folder
        cannot be created, the home folder so that the user can choose another location."""
        if last is not None:
            return last
        try:
            return did_library_folder()
        except OSError as exc:
            self.message.setText(f"Cannot create the DID folder: {exc} · choose another location")
            return Path.home()

    def _ask_library_path(self, title: str, start: Path) -> Path | None:
        path, _ = QFileDialog.getSaveFileName(self, title, str(start), "JSON (*.json)",
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return None
        target = Path(path)
        return target if target.suffix.lower() == ".json" else target.with_name(target.name + ".json")

    def _library_address(self, address: tuple[int, int, bool]) -> DiagnosticAddress:
        return DiagnosticAddress(self._capture_channel, *address)

    def _sweep_for(self, read: ManualRead) -> DidSweep | None:
        sweep = self._sweep
        return sweep if sweep is not None and read.request == sweep.request else None

    def _record_sweep_hit(self, sweep: DidSweep, response: bytes) -> None:
        sweep.outcome = "positive"
        sweep.confirmed += 1
        try:
            # Written on every hit so an interrupted sweep keeps everything found so far.
            sweep.added += add_to_library(sweep.library, self._library_address(sweep.address),
                                          {sweep.current: response[3:]}, "sweep")
        except (OSError, ValueError) as exc:
            sweep.outcome = f"fatal:could not update {sweep.library.name}: {exc}"

    def _advance_sweep(self, now: float) -> None:
        sweep = self._sweep
        if sweep is None or self._manual is not None:
            return
        if sweep.current is not None:
            outcome, sweep.outcome = sweep.outcome, None
            if outcome is None:
                self._end_sweep(f"Stopped at DID {sweep.current:04X} ({self.message.text()})")
                return
            if outcome.startswith("fatal:"):
                self._end_sweep(f"Stopped at DID {sweep.current:04X}: {outcome[6:]}")
                return
            if outcome == "retry" and sweep.retries < SWEEP_MAX_RETRIES:
                sweep.retries += 1
                sweep.resume_at = now + SWEEP_BUSY_DELAY
                sweep.current = None
                return
            if outcome == "timeout":
                sweep.silent += 1
                if not sweep.answered and sweep.silent >= SWEEP_FIRST_SILENT:
                    self._end_sweep("Stopped: the ECU did not answer, check the CAN IDs and bit rate")
                    return
                if sweep.silent >= SWEEP_MAX_SILENT:
                    self._end_sweep(f"Stopped at DID {sweep.current:04X}: "
                                    f"no answer to {SWEEP_MAX_SILENT} requests in a row")
                    return
            else:
                sweep.answered = True
                sweep.silent = 0
            sweep.index += 1
            sweep.current = None
            sweep.retries = 0
        if self.paused or now < sweep.resume_at:
            return
        if sweep.next_did is None:
            self._end_sweep("Sweep finished")
            return
        sweep.current = sweep.next_did
        self._start_manual(sweep.request, sweep.address)
        if self._manual is not None:
            self.message.setText(f"Sweeping DID {sweep.current:04X} ({sweep.index}/{len(sweep.targets)}) · "
                                 f"answered {sweep.confirmed} · new in {sweep.library.name}: {sweep.added}")

    def _sweep_tick(self) -> None:
        # Deadlines are checked only after the frames that already arrived have been handled:
        # an NRC 78 or a positive answer waiting in the window inbox must never become a timeout.
        if self._pump is not None:
            self._pump()
        else:
            self.observe([])

    def _end_sweep(self, reason: str) -> None:
        sweep, self._sweep = self._sweep, None
        self._sweep_timer.stop()
        self.paused = False
        if self._manual is not None:
            self._finish_manual(reason)
        elif not self.tester.isChecked():
            self._close_socket()
        if sweep is not None:
            reason = (f"{reason} · read {sweep.index} of {len(sweep.targets)} DIDs · "
                      f"{sweep.confirmed} answered · {sweep.added} new saved to {sweep.library.name}")
        self.message.setText(reason)
        self._controls()
        self._summary()

    @staticmethod
    def _dtc_summary(request: bytes, response: bytes) -> str:
        if request[0] != 0x19:
            return ""
        if len(response) < 3 or (len(response) - 3) % 4:
            return "Unexpected DTC record length"
        count = (len(response) - 3) // 4
        if not count:
            return "No matching DTCs"
        codes = ", ".join(f"{response[i:i + 3].hex().upper()} ({response[i + 3]:02X})"
                          for i in range(3, min(len(response), 3 + 32 * 4), 4))
        return f"{count} DTCs (code / status): {codes}" + (" …" if count > 32 else "")

    def _show_payload(self, index) -> None:
        column = index.column()
        if column not in (REQUEST, *PAYLOAD_COLUMNS):
            return
        result = self.model.rows[self.filtered.mapToSource(index).row()]
        raw = result.raw_tx if column == REQUEST else result.raw_rx
        if not self.model.masked and raw:
            render_column = HEX if column == REQUEST else column
            text = "\n".join(format_payload(frame, render_column) for frame in raw)
        else:
            payload = result.request if column == REQUEST else result.response
            render_column = HEX if column == REQUEST else column
            width = 24 if column == DECIMAL else 32
            text = "\n".join(format_payload(payload[i:i + width], render_column)
                             for i in range(0, len(payload), width))
        dialog = QDialog(self)
        dialog.setWindowTitle(COLUMNS[column])
        viewer = QPlainTextEdit(dialog)
        viewer.setReadOnly(True)
        viewer.setFont(mono_font())
        viewer.setPlainText(text)
        layout = QVBoxLayout(dialog)
        layout.addWidget(viewer)
        dialog.resize(780, 500)
        dialog.exec()

    def _save_observed_dids(self) -> None:
        try:
            session, address = self._capture_source(*self._address())
            if not address.channel:
                raise ValueError("Connect an interface and capture DID responses first")
            dids = {did: row.response[3:] for row in self.model.rows if row.source == (session, address)
                    and (did := confirmed_did(row.request, row.response)) is not None}
            self._choose_library_file(address, dids, "Discovery")
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))

    def _import_dids(self) -> None:
        try:
            tx_id, rx_id, extended = self._address()
            log, _ = QFileDialog.getOpenFileName(self, "Open candump log", "",
                                                  "CAN logs (*.log *.txt);;All files (*)")
            if not log:
                return
            channel, accepted = QInputDialog.getText(self, "CAN interface in log", "Interface",
                                                       text=self._capture_channel)
            if not accepted:
                return
            channel = channel.strip()
            if not channel or any(char.isspace() for char in channel):
                raise ValueError("Enter an interface name as shown in the candump log")
            address = DiagnosticAddress(channel, tx_id, rx_id, extended)
            with open(log, encoding="utf-8", errors="replace") as stream:
                dids = read_candump(stream, address)
            self._choose_library_file(address, dids, "candump")
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))

    def _choose_library_file(self, address: DiagnosticAddress, dids: dict[int, bytes], source: str) -> None:
        if not dids:
            raise ValueError("No positive 0x22 responses matched the selected interface and CAN IDs")
        start = self._library_start()
        while True:
            target = self._ask_library_path(f"Save new DID library ({len(dids)} DIDs)", start)
            if target is None:
                return
            try:
                save_library(target, address, dids, source)
            except FileExistsError:
                self.message.setText(f"{target.name} already exists · choose a new filename")
                start = target
                continue
            except OSError as exc:
                # Nothing was saved: keep the DIDs and let the user pick a writable location.
                self.message.setText(f"Cannot save {target}: {exc} · choose another location")
                start = target
                continue
            self.message.setText(f"Saved {len(dids)} DIDs to {target.name}")
            return

    def open_library_editor(self) -> None:
        start = self._library_start(self._sweep_library)
        path, _ = QFileDialog.getOpenFileName(self, "Open DID library", str(start), "JSON (*.json)")
        if not path:
            return
        try:
            dialog = DidLibraryDialog(Path(path), self)
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))
            return
        dialog.exec()

    def open_library_folder(self) -> None:
        try:
            folder = did_library_folder()
        except OSError as exc:
            self.message.setText(f"Cannot create the DID folder: {exc}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self.message.setText(f"No file manager available · DID libraries are in {folder}")

    def export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export observations", "discovery.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            self.write_csv(path)
        except OSError as exc:
            self.message.setText(str(exc))
            return
        text = f"Exported {len(self.model.rows)} rows to {Path(path).name}"
        if self.model.dropped:
            text += (f" · {self.model.dropped} older rows were no longer in the table (it keeps the last "
                     f"{MAX_ROWS}); for complete sweep results use DID library… → Export TXT")
        self.message.setText(text)

    def write_csv(self, path: str) -> None:
        with open(path, "w", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            writer.writerow(COLUMNS)
            writer.writerows(result.csv_cells() for result in self.model.rows)
