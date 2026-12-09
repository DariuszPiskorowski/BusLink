"""LIN tab: master header polling with a simple schedule, published responses, frame log."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLineEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..device import Device, DeviceError
from ..protocol import LinChecksum, LinRole, LinRx, LinStatus, lin_protected_id

BAUDS = (19_200, 10_400, 9_600, 20_000, 2_400)
MAX_LOG_ROWS = 5_000


class LinPanel(QWidget):
    problem = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.device: Device | None = None
        self.is_open = False

        # --- bus settings
        self.baud = QComboBox()
        for b in BAUDS:
            self.baud.addItem(f"{b} bit/s", b)
        self.role = QComboBox()
        self.role.addItem("Master", LinRole.MASTER)
        self.role.addItem("Slave / monitor", LinRole.SLAVE)
        self.open_btn = QPushButton("Open LIN")
        self.open_btn.setCheckable(True)
        self.open_btn.toggled.connect(self._toggle_open)
        bus = QGroupBox("Bus")
        f = QFormLayout(bus)
        f.addRow("Baud rate", self.baud)
        f.addRow("Role", self.role)
        f.addRow(self.open_btn)

        # --- master: headers
        self.header_id = QSpinBox()
        self.header_id.setRange(0, 0x3F)
        self.header_id.setDisplayIntegerBase(16)
        self.header_id.setPrefix("0x")
        self.header_id.setValue(0x10)
        send_header = QPushButton("Send header")
        send_header.clicked.connect(lambda: self._header(self.header_id.value()))
        self.schedule = QLineEdit("10 21")
        self.schedule.setPlaceholderText("IDs in hex, e.g. 10 21 3C")
        self.slot_ms = QSpinBox()
        self.slot_ms.setRange(5, 5000)
        self.slot_ms.setValue(50)
        self.slot_ms.setSuffix(" ms")
        self.run_btn = QPushButton("Run schedule")
        self.run_btn.setCheckable(True)
        self.run_btn.toggled.connect(self._toggle_schedule)
        master = QGroupBox("Master")
        f = QFormLayout(master)
        row = QHBoxLayout()
        row.addWidget(self.header_id)
        row.addWidget(send_header)
        f.addRow("Header", row)
        f.addRow("Schedule", self.schedule)
        f.addRow("Slot time", self.slot_ms)
        f.addRow(self.run_btn)

        # --- published responses
        self.resp_id = QSpinBox()
        self.resp_id.setRange(0, 0x3F)
        self.resp_id.setDisplayIntegerBase(16)
        self.resp_id.setPrefix("0x")
        self.resp_id.setValue(0x22)
        self.resp_data = QLineEdit("01 02 03 04")
        self.resp_sum = QComboBox()
        self.resp_sum.addItem("Enhanced", LinChecksum.ENHANCED)
        self.resp_sum.addItem("Classic", LinChecksum.CLASSIC)
        publish = QPushButton("Publish")
        publish.clicked.connect(self._publish)
        unpublish = QPushButton("Remove")
        unpublish.clicked.connect(lambda: self._publish(remove=True))
        resp = QGroupBox("Response published by this device")
        f = QFormLayout(resp)
        f.addRow("ID", self.resp_id)
        f.addRow("Data (hex)", self.resp_data)
        f.addRow("Checksum", self.resp_sum)
        row = QHBoxLayout()
        row.addWidget(publish)
        row.addWidget(unpublish)
        f.addRow(row)

        left = QVBoxLayout()
        for box in (bus, master, resp):
            left.addWidget(box)
        left.addStretch(1)

        # --- log
        self.log = QTableWidget(0, 5)
        self.log.setHorizontalHeaderLabels(("Time [s]", "ID", "PID", "Status", "Data"))
        self.log.verticalHeader().setVisible(False)
        self.log.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.log.horizontalHeader().setStretchLastSection(True)
        clear = QPushButton("Clear log")
        clear.clicked.connect(lambda: self.log.setRowCount(0))
        right = QVBoxLayout()
        right.addWidget(self.log)
        right.addWidget(clear)

        layout = QHBoxLayout(self)
        layout.addLayout(left, 0)
        layout.addLayout(right, 1)

        self._sched_timer = QTimer(self)
        self._sched_timer.timeout.connect(self._next_slot)
        self._sched_pos = 0
        self._t0: int | None = None
        self.set_device(None)

    # ------------------------------------------------------------ device

    def set_device(self, device: Device | None) -> None:
        self.device = device
        if device is None:
            self.run_btn.setChecked(False)
            self.open_btn.setChecked(False)
            self.is_open = False
        self.open_btn.setEnabled(device is not None)

    def _call(self, fn, *args) -> bool:
        if self.device is None:
            return False
        try:
            fn(*args)
            return True
        except (DeviceError, ValueError) as exc:
            self.problem.emit(f"LIN: {exc}")
            return False

    def _toggle_open(self, on: bool) -> None:
        if on and not self.is_open:
            ok = self._call(self.device.lin_open, self.baud.currentData(), self.role.currentData())
            self.is_open = ok
            if not ok:
                self.open_btn.setChecked(False)
        elif not on and self.is_open:
            self.run_btn.setChecked(False)
            self._call(self.device.lin_close)
            self.is_open = False
        self.open_btn.setText("Close LIN" if self.is_open else "Open LIN")
        self.baud.setEnabled(not self.is_open)
        self.role.setEnabled(not self.is_open)

    def _header(self, lin_id: int) -> None:
        if self.is_open:
            self._call(self.device.lin_header, lin_id)

    def _publish(self, remove: bool = False) -> None:
        try:
            data = b"" if remove else bytes.fromhex(self.resp_data.text().replace(" ", ""))
        except ValueError:
            self.problem.emit("LIN: response data must be hex bytes, e.g. 01 02 03")
            return
        self._call(self.device.lin_set_response, self.resp_id.value(), data, self.resp_sum.currentData())

    def _toggle_schedule(self, on: bool) -> None:
        if on:
            self._sched_pos = 0
            self._sched_timer.start(self.slot_ms.value())
        else:
            self._sched_timer.stop()

    def _next_slot(self) -> None:
        try:
            ids = [int(t, 16) for t in self.schedule.text().split()]
        except ValueError:
            ids = []
        if not ids or not self.is_open:
            self.run_btn.setChecked(False)
            return
        self._header(ids[self._sched_pos % len(ids)])
        self._sched_pos += 1

    # ------------------------------------------------------------ events

    def add_events(self, events: list[LinRx]) -> None:
        if not events:
            return
        if self._t0 is None:
            self._t0 = events[0].timestamp_us
        for ev in events:
            r = self.log.rowCount()
            self.log.insertRow(r)
            values = (f"{(ev.timestamp_us - self._t0) / 1e6:.6f}", f"{ev.id:02X}",
                      f"{lin_protected_id(ev.id):02X}", ev.status.name.replace("_", " ").lower(),
                      " ".join(f"{b:02X}" for b in ev.data))
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                if ev.status != LinStatus.OK:
                    item.setForeground(self.palette().placeholderText())
                self.log.setItem(r, c, item)
        overflow = self.log.rowCount() - MAX_LOG_ROWS
        for _ in range(max(0, overflow)):
            self.log.removeRow(0)
        self.log.scrollToBottom()
