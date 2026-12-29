"""Transmit list: one-shot and cyclic CAN frames, sent from a worker thread."""
from __future__ import annotations

import queue
import time
from threading import Event

from PySide6.QtCore import QSignalBlocker, QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..device import Device, DeviceError
from ..protocol import CanFrame
from ..socketcan import CanFdFrame, SocketCanDevice
from .can_config import TxDefinition


class SenderThread(QThread):
    """Sends frames off the GUI thread, so waiting for ACKs never blocks the UI."""

    error = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._queue: queue.Queue[tuple[Device | SocketCanDevice, CanFrame, Event | None]] = queue.Queue(maxsize=1000)
        self._running = True
        self.device: Device | SocketCanDevice | None = None

    def submit(self, frame: CanFrame, cancelled: Event | None = None) -> bool:
        dev = self.device
        if dev is None:
            return False
        try:
            self._queue.put_nowait((dev, frame, cancelled))
            return True
        except queue.Full:
            return False

    def run(self) -> None:
        while self._running:
            try:
                dev, frame, cancelled = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if dev is not self.device or (cancelled is not None and cancelled.is_set()):
                continue
            try:
                dev.send(frame)
            except DeviceError as exc:
                self.error.emit(str(exc))

    def stop(self) -> None:
        self._running = False
        self.wait(1000)


COL_ACTIVE, COL_ID, COL_EXT, COL_RTR, COL_DATA, COL_CYCLE, COL_SENT, COL_SEND, COL_DESCRIPTION = range(9)
HEADERS = ("Cyclic", "ID (hex)", "Ext", "RTR", "Data (hex)", "Cycle [ms]", "Sent", "", "Description")
# The check box is the runtime state: armed rows are sent in this connection only. The saved
# preference ("cyclic" in the configuration) lives in this role. Disarming a row without editing
# its preference keeps the preference.
CYCLIC_PREFERENCE_ROLE = Qt.ItemDataRole.UserRole
SAVED_CYCLIC_TIP = "Saved as cyclic. Check to start sending in this connection."


class TransmitPanel(QWidget):
    send_frame = Signal(object)  # CanFrame
    problem = Signal(str)
    definitions_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_DATA, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(COL_DESCRIPTION, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._definition_edited)
        self.table.model().rowsRemoved.connect(lambda *_: self.definitions_changed.emit())

        add = QPushButton("Add frame")
        add.clicked.connect(lambda: self.add_row())
        remove = QPushButton("Remove")
        remove.clicked.connect(self.remove_selected)
        stop_all = QPushButton("Stop all cyclic")
        stop_all.clicked.connect(self.stop_all)

        clear_preference = QPushButton("Clear saved cyclic for selected")
        clear_preference.clicked.connect(self.clear_selected_cyclic_preferences)

        buttons = QHBoxLayout()
        for b in (add, remove, stop_all, clear_preference):
            buttons.addWidget(b)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(buttons)
        layout.addWidget(self.table)

        self._due: dict[int, float] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(2)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._enabled_for_sending = False
        self.fd = False

    @property
    def enabled_for_sending(self) -> bool:
        return self._enabled_for_sending

    @enabled_for_sending.setter
    def enabled_for_sending(self, enabled: bool) -> None:
        # Connect, disconnect, link loss and reconnect all start a new session: nothing that was
        # armed before is sent again until the user checks it in the new connection.
        if enabled != self._enabled_for_sending:
            self._enabled_for_sending = enabled
            self.disarm_all()

    # ------------------------------------------------------------ rows

    def add_row(self, can_id: str = "123", data: str = "11 22 33 44", cycle: int = 100,
                extended: bool = False, *, rtr: bool = False, cyclic: bool = False,
                description: str = "") -> None:
        r = self.table.rowCount()
        with QSignalBlocker(self.table):
            self.table.insertRow(r)
            for col, checked in ((COL_ACTIVE, False), (COL_EXT, extended), (COL_RTR, rtr)):
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                              | Qt.ItemFlag.ItemIsSelectable)
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                if col == COL_ACTIVE:
                    item.setData(CYCLIC_PREFERENCE_ROLE, cyclic)
                    if cyclic:
                        item.setToolTip(SAVED_CYCLIC_TIP)
                self.table.setItem(r, col, item)
            self.table.setItem(r, COL_ID, QTableWidgetItem(can_id))
            self.table.setItem(r, COL_DATA, QTableWidgetItem(data))
            self.table.setItem(r, COL_CYCLE, QTableWidgetItem(str(cycle)))
            self.table.setItem(r, COL_DESCRIPTION, QTableWidgetItem(description))
            sent = QTableWidgetItem("0")
            sent.setFlags(Qt.ItemFlag.ItemIsEnabled)
            sent.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(r, COL_SENT, sent)
            button = QPushButton("Send")
            button.clicked.connect(lambda: self._send_row(self._row_of(button)))
            self.table.setCellWidget(r, COL_SEND, button)
        self.definitions_changed.emit()

    def restore(self, rows: list[TxDefinition]) -> None:
        for row in rows:
            can_id = f"{row.can_id:08X}" if row.extended else f"{row.can_id:03X}"
            self.add_row(can_id, row.payload, row.cycle_ms, row.extended,
                         rtr=row.rtr, cyclic=row.cyclic, description=row.description)

    def _definition_edited(self, item: QTableWidgetItem) -> None:
        if item.column() == COL_SENT:
            return
        if item.column() == COL_ACTIVE:
            # Only a user's click reaches this point; programmatic disarming blocks the signal.
            enabled = item.checkState() == Qt.CheckState.Checked
            with QSignalBlocker(self.table):
                item.setData(CYCLIC_PREFERENCE_ROLE, enabled)
                if enabled and not self._enabled_for_sending:
                    # Not connected: store the preference, but arm nothing for a later connection.
                    item.setCheckState(Qt.CheckState.Unchecked)
                    item.setToolTip(SAVED_CYCLIC_TIP)
                else:
                    item.setToolTip("")
        self.definitions_changed.emit()

    def definitions(self) -> list[TxDefinition]:
        rows = []
        for r in range(self.table.rowCount()):
            try:
                can_id, data, ext, rtr = self._frame_values(r)
                cycle = int(self.table.item(r, COL_CYCLE).text())
                cyclic = self.table.item(r, COL_ACTIVE).data(CYCLIC_PREFERENCE_ROLE)
                description = self.table.item(r, COL_DESCRIPTION).text()
                rows.append(TxDefinition(can_id, ext, data.hex(" ").upper(), len(data),
                                         rtr, cyclic, cycle, description))
            except ValueError as exc:
                raise ValueError(f"Transmit row {r + 1}: {exc}") from exc
        return rows

    def _row_of(self, widget) -> int:
        for r in range(self.table.rowCount()):
            if self.table.cellWidget(r, COL_SEND) is widget:
                return r
        return -1

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        self._due.clear()

    def stop_all(self) -> None:
        """Stop every cyclic row now; saved cyclic preferences (and profiles) stay as they are."""
        self.disarm_all()

    def clear_selected_cyclic_preferences(self) -> None:
        rows = {index.row() for index in self.table.selectedIndexes()}
        changed = False
        for row in rows:
            self._disarm(row)
            item = self.table.item(row, COL_ACTIVE)
            if item.data(CYCLIC_PREFERENCE_ROLE):
                with QSignalBlocker(self.table):
                    item.setData(CYCLIC_PREFERENCE_ROLE, False)
                    item.setToolTip("")
                changed = True
        if changed:
            self.definitions_changed.emit()

    def disarm_all(self) -> None:
        for r in range(self.table.rowCount()):
            self._disarm(r)
        self._due.clear()

    def _disarm(self, r: int) -> None:
        item = self.table.item(r, COL_ACTIVE)
        if item is None or item.checkState() != Qt.CheckState.Checked:
            return
        with QSignalBlocker(self.table):
            item.setCheckState(Qt.CheckState.Unchecked)
            if item.data(CYCLIC_PREFERENCE_ROLE):
                item.setToolTip(SAVED_CYCLIC_TIP)
        self._due.pop(r, None)

    def _frame_values(self, r: int) -> tuple[int, bytes, bool, bool]:
        can_id = int(self.table.item(r, COL_ID).text().strip() or "0", 16)
        ext = self.table.item(r, COL_EXT).checkState() == Qt.CheckState.Checked
        rtr = self.table.item(r, COL_RTR).checkState() == Qt.CheckState.Checked
        text = self.table.item(r, COL_DATA).text().replace(" ", "").replace(".", "")
        return can_id, bytes.fromhex(text), ext, rtr

    def frame_at(self, r: int) -> CanFrame:
        can_id, data, ext, rtr = self._frame_values(r)
        if self.fd:
            return CanFdFrame(can_id, data, ext, remote=rtr)
        if rtr:
            return CanFrame(can_id, extended=ext, remote=True, dlc=len(data))
        return CanFrame(can_id, data, ext)

    def has_cyclic_frame(self, frame: CanFrame) -> bool:
        for row in range(self.table.rowCount()):
            if self.table.item(row, COL_ACTIVE).checkState() != Qt.CheckState.Checked:
                continue
            try:
                cyclic = self.frame_at(row)
            except ValueError:
                continue
            if (cyclic.id, cyclic.extended) == (frame.id, frame.extended):
                return True
        return False

    # ------------------------------------------------------------ sending

    def _send_row(self, r: int) -> None:
        if r < 0 or not self.enabled_for_sending:
            return
        try:
            frame = self.frame_at(r)
        except ValueError as exc:
            self.problem.emit(f"row {r + 1}: {exc}")
            self._disarm(r)
            return
        self.send_frame.emit(frame)
        sent = self.table.item(r, COL_SENT)
        sent.setText(str(int(sent.text()) + 1))

    def _tick(self) -> None:
        if not self.enabled_for_sending:
            self._due.clear()
            return
        now = time.monotonic()
        for r in range(self.table.rowCount()):
            if self.table.item(r, COL_ACTIVE).checkState() != Qt.CheckState.Checked:
                self._due.pop(r, None)
                continue
            try:
                cycle = max(1, int(self.table.item(r, COL_CYCLE).text())) / 1000
            except ValueError:
                continue
            due = self._due.get(r, now)
            if now >= due:
                self._due[r] = max(due + cycle, now - cycle)  # keep cadence, no burst after a stall
                self._send_row(r)
