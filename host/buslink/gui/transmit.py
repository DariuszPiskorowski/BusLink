"""Transmit list: one-shot and cyclic CAN frames, sent from a worker thread."""
from __future__ import annotations

import queue
import time

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..device import Device, DeviceError
from ..protocol import CanFrame
from ..socketcan import CanFdFrame, SocketCanDevice


class SenderThread(QThread):
    """Sends frames off the GUI thread, so waiting for ACKs never blocks the UI."""

    error = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._queue: queue.Queue[tuple[Device | SocketCanDevice, CanFrame]] = queue.Queue(maxsize=1000)
        self._running = True
        self.device: Device | SocketCanDevice | None = None

    def submit(self, frame: CanFrame) -> bool:
        dev = self.device
        if dev is None:
            return False
        try:
            self._queue.put_nowait((dev, frame))
            return True
        except queue.Full:
            return False

    def run(self) -> None:
        while self._running:
            try:
                dev, frame = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if dev is not self.device:
                continue
            try:
                dev.send(frame)
            except DeviceError as exc:
                self.error.emit(str(exc))

    def stop(self) -> None:
        self._running = False
        self.wait(1000)


COL_ACTIVE, COL_ID, COL_EXT, COL_RTR, COL_DATA, COL_CYCLE, COL_SENT, COL_SEND = range(8)
HEADERS = ("Cyclic", "ID (hex)", "Ext", "RTR", "Data (hex)", "Cycle [ms]", "Sent", "")


class TransmitPanel(QWidget):
    send_frame = Signal(object)  # CanFrame
    problem = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_DATA, QHeaderView.ResizeMode.Stretch)

        add = QPushButton("Add frame")
        add.clicked.connect(lambda: self.add_row())
        remove = QPushButton("Remove")
        remove.clicked.connect(self.remove_selected)
        stop_all = QPushButton("Stop all cyclic")
        stop_all.clicked.connect(self.stop_all)

        buttons = QHBoxLayout()
        for b in (add, remove, stop_all):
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
        self.enabled_for_sending = False
        self.fd = False

    # ------------------------------------------------------------ rows

    def add_row(self, can_id: str = "123", data: str = "11 22 33 44", cycle: int = 100,
                extended: bool = False) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        for col, checked in ((COL_ACTIVE, False), (COL_EXT, extended), (COL_RTR, False)):
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                          | Qt.ItemFlag.ItemIsSelectable)
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self.table.setItem(r, col, item)
        self.table.setItem(r, COL_ID, QTableWidgetItem(can_id))
        self.table.setItem(r, COL_DATA, QTableWidgetItem(data))
        self.table.setItem(r, COL_CYCLE, QTableWidgetItem(str(cycle)))
        sent = QTableWidgetItem("0")
        sent.setFlags(Qt.ItemFlag.ItemIsEnabled)
        sent.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
        self.table.setItem(r, COL_SENT, sent)
        button = QPushButton("Send")
        button.clicked.connect(lambda: self._send_row(self._row_of(button)))
        self.table.setCellWidget(r, COL_SEND, button)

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
        for r in range(self.table.rowCount()):
            self.table.item(r, COL_ACTIVE).setCheckState(Qt.CheckState.Unchecked)

    def frame_at(self, r: int) -> CanFrame:
        can_id = int(self.table.item(r, COL_ID).text().strip() or "0", 16)
        ext = self.table.item(r, COL_EXT).checkState() == Qt.CheckState.Checked
        rtr = self.table.item(r, COL_RTR).checkState() == Qt.CheckState.Checked
        text = self.table.item(r, COL_DATA).text().replace(" ", "").replace(".", "")
        data = bytes.fromhex(text)
        if self.fd:
            return CanFdFrame(can_id, data, ext, remote=rtr)
        if rtr:
            return CanFrame(can_id, extended=ext, remote=True, dlc=len(data))
        return CanFrame(can_id, data, ext)

    # ------------------------------------------------------------ sending

    def _send_row(self, r: int) -> None:
        if r < 0 or not self.enabled_for_sending:
            return
        try:
            frame = self.frame_at(r)
        except ValueError as exc:
            self.problem.emit(f"row {r + 1}: {exc}")
            self.table.item(r, COL_ACTIVE).setCheckState(Qt.CheckState.Unchecked)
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
