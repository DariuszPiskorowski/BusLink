"""BusLink main window."""
from __future__ import annotations

import argparse
import collections
import re
import sys
import time

from PySide6.QtCore import QPersistentModelIndex, Qt, QThread, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFileDialog, QHeaderView,
                               QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QSplitter,
                               QTabWidget, QTableView, QToolBar, QVBoxLayout, QWidget)

from .. import __version__
from .. import protocol as p
from ..device import Device, DeviceError
from ..logfile import open_writer
from ..socketcan import URL_PREFIX, SocketCanDevice, available_channels
from ..transport import SIM_URL, list_ports
from .lin import LinPanel
from .theme import ACCENT, apply_theme, mono_font
from .trace import DATA_COLUMN, TraceDataDelegate, TraceFilter, TraceModel
from .transmit import SenderThread, TransmitPanel

MODES = (("Normal", p.CanMode.NORMAL), ("Listen only", p.CanMode.LISTEN_ONLY),
         ("Loopback", p.CanMode.LOOPBACK), ("Silent loopback", p.CanMode.SILENT_LOOPBACK))
STATE_COLORS = {p.CanState.ERROR_ACTIVE: "#2ea043", p.CanState.ERROR_WARNING: "#d29922",
                p.CanState.ERROR_PASSIVE: "#db6d28", p.CanState.BUS_OFF: "#f85149"}


def _fmt_bitrate(b: int) -> str:
    return f"{b / 1e6:g} Mbit/s" if b >= 1_000_000 else f"{b / 1000:g} kbit/s"


class SocketCanConnectThread(QThread):
    """Complete the link transaction before handing a session to the GUI."""

    def __init__(self, url: str, bitrate: int, fd: bool, parent) -> None:
        super().__init__(parent)
        self.url = url
        self.bitrate = bitrate
        self.fd = fd
        self.device: SocketCanDevice | None = None
        self.error = ""
        self.inbox: collections.deque = collections.deque()

    def run(self) -> None:
        dev = None
        try:
            if self.isInterruptionRequested():
                return
            dev = SocketCanDevice(self.url[len(URL_PREFIX):], fd=self.fd)
            dev.add_listener(self.inbox.append)
            dev.can_open(self.bitrate, cancelled=self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.device = dev
                return
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        if dev is not None:
            dev.close()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"BusLink {__version__}")
        self.resize(1200, 760)
        self.device: Device | SocketCanDevice | None = None
        self._socketcan_connect: SocketCanConnectThread | None = None
        self._connect_cancelled = False
        self._close_pending = False
        self._inbox: collections.deque = collections.deque()
        self._log_fh = None
        self._log_writer = None
        self._rx_total = self._tx_total = 0
        self._rate_window: collections.deque = collections.deque()

        self._build_toolbar()
        self._build_central()
        self._build_statusbar()

        self.sender = SenderThread(self)
        self.sender.error.connect(self.show_problem)
        self.sender.start()

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(40)
        self._ui_timer.timeout.connect(self._drain)
        self._ui_timer.start()
        self.refresh_ports()
        self._set_connected(False)

    # ------------------------------------------------------------ layout

    def _build_toolbar(self) -> None:
        tb = QToolBar("Connection")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.port = QComboBox()
        self.port.setMinimumWidth(230)
        self.port.setEditable(True)
        refresh = self.refresh_btn = QPushButton("↻")
        refresh.setToolTip("Refresh port list")
        refresh.clicked.connect(self.refresh_ports)
        self.bitrate = QComboBox()
        for b in p.CAN_BITRATES:
            self.bitrate.addItem(_fmt_bitrate(b), b)
        self.bitrate.setCurrentIndex(p.CAN_BITRATES.index(500_000))
        self.mode = QComboBox()
        for name, mode in MODES:
            self.mode.addItem(name, mode)
        self.interface = QComboBox()
        self.interface.addItem("CAN", False)
        self.interface.addItem("CAN FD", True)
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setObjectName("connect")
        self.connect_btn.setCheckable(True)
        self.connect_btn.toggled.connect(self._toggle_connection)

        for label, w in (("Port", self.port), (None, refresh), ("Interface", self.interface),
                         ("Bit rate", self.bitrate), ("Mode", self.mode), (None, self.connect_btn)):
            if label:
                label_action = tb.addWidget(QLabel(label))
            action = tb.addWidget(w)
            if w is self.interface:
                self._interface_actions = (label_action, action)
        self.port.currentTextChanged.connect(self._update_interface_controls)
        tb.addSeparator()

        self.fixed_btn = QPushButton("Fixed view")
        self.fixed_btn.setCheckable(True)
        self.fixed_btn.setToolTip("One row per ID with count and cycle time")
        self.fixed_btn.toggled.connect(lambda on: self.trace.set_fixed(on))
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: self.trace.clear())
        self.log_btn = QPushButton("Record…")
        self.log_btn.setCheckable(True)
        self.log_btn.toggled.connect(self._toggle_log)
        for w in (self.fixed_btn, self.pause_btn, clear, self.log_btn):
            tb.addWidget(w)

        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        self.addAction(quit_action)

    def _build_central(self) -> None:
        self.trace = TraceModel()
        self.trace_filter = TraceFilter(self.trace, self)
        self.trace_view = QTableView()
        self.trace_view.setModel(self.trace_filter)
        self.trace_view.setItemDelegateForColumn(DATA_COLUMN, TraceDataDelegate(self.trace_view))
        self.trace_view.setFont(mono_font())
        self.trace_view.verticalHeader().setVisible(False)
        self.trace_view.verticalHeader().setDefaultSectionSize(22)
        self.trace_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.trace_view.setAlternatingRowColors(True)
        self.trace_view.horizontalHeader().setStretchLastSection(True)
        self.trace_filter.modelReset.connect(self._size_columns)
        self._size_columns()

        self.transmit = TransmitPanel()
        self.transmit.send_frame.connect(self._submit_frame)
        self.transmit.problem.connect(self.show_problem)
        self.transmit.add_row("7DF", "02 01 0C 00 00 00 00 00", 500)
        self.transmit.add_row("18DAF110", "02 10 03 00 00 00 00 00", 1000, extended=True)

        split = QSplitter(Qt.Orientation.Vertical)
        trace_panel = QWidget()
        trace_layout = QVBoxLayout(trace_panel)
        trace_layout.setContentsMargins(0, 0, 0, 0)
        controls = QToolBar()
        self.filter_id = QLineEdit()
        self.filter_id.setMaximumWidth(110)
        self.filter_id.setPlaceholderText("All IDs")
        filter_label = QLabel("&Filter ID")
        filter_label.setBuddy(self.filter_id)
        self.filter_id.textChanged.connect(self._set_trace_filter)
        self._set_trace_filter("")
        controls.addWidget(filter_label)
        controls.addWidget(self.filter_id)
        self.color_changes = QPushButton("Color changes")
        self.color_changes.setCheckable(True)
        self.color_changes.toggled.connect(self.trace.set_color_changes)
        controls.addWidget(self.color_changes)
        trace_layout.addWidget(controls)
        trace_layout.addWidget(self.trace_view)
        split.addWidget(trace_panel)
        split.addWidget(self.transmit)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)

        self.lin = LinPanel()
        self.lin.problem.connect(self.show_problem)

        tabs = QTabWidget()
        tabs.addTab(split, "CAN")
        tabs.addTab(self.lin, "LIN")
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.addWidget(tabs)
        self.setCentralWidget(container)

    def _set_trace_filter(self, text: str) -> None:
        text = text.strip()
        can_id = None
        if re.fullmatch(r"(?:0x)?[0-9a-f]{1,8}", text, re.IGNORECASE):
            can_id = int(text, 16)
        invalid = bool(text) and (can_id is None or can_id > 0x1FFFFFFF)
        self.filter_id.setStyleSheet("border: 1px solid #f85149;" if invalid else "")
        self.filter_id.setToolTip(
            "Enter a hexadecimal CAN ID from 0 to 1FFFFFFF, or leave empty for all IDs."
            if not invalid else "Invalid CAN ID. The previous filter is still active.")
        if not invalid:
            self.trace_filter.set_can_id(can_id)

    def _size_columns(self) -> None:
        hdr = self.trace_view.horizontalHeader()
        widths = (110, 60, 90, 40, 260, 70, 80)
        for col in range(self.trace.columnCount()):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.trace_view.setColumnWidth(col, widths[col])
        hdr.setStretchLastSection(not self.trace.fixed)

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.st_device = QLabel("Not connected")
        self.st_state = QLabel("")
        self.st_rate = QLabel("")
        self.st_counts = QLabel("")
        self.st_problem = QLabel("")
        self.st_problem.setStyleSheet("color: #f85149;")
        for w in (self.st_device, self.st_state, self.st_rate, self.st_counts):
            sb.addWidget(w)
        self.st_interface = QLabel("● Interface connected")
        self.st_interface.hide()
        sb.addPermanentWidget(self.st_interface)
        sb.addPermanentWidget(self.st_problem)

    # ------------------------------------------------------------ connection

    def refresh_ports(self) -> None:
        current = self.port.currentData() or self.port.currentText()
        self.port.clear()
        self.port.addItem("Simulator (sim://)", SIM_URL)
        preferred = 0
        for info in list_ports():
            label = f"{info.device} — {info.description}"
            if info.likely_ours:
                label += "  ★"
                preferred = preferred or self.port.count()
            self.port.addItem(label, info.device)
        for channel in available_channels():
            self.port.addItem(f"{channel} — SocketCAN", URL_PREFIX + channel)
        idx = self.port.findData(current)
        self.port.setCurrentIndex(idx if idx >= 0 else preferred)
        if idx < 0 and current.startswith(URL_PREFIX):
            self.port.setEditText(current)

    def _port_url(self) -> str:
        data = self.port.currentData()
        text = self.port.currentText().strip()
        if data and self.port.itemText(self.port.currentIndex()) == text:
            return data
        return text.split(" ")[0]

    def _toggle_connection(self, on: bool) -> None:
        if on and self.device is None:
            self.connect_device()
        elif not on and (self.device is not None or self._socketcan_connect is not None):
            self.disconnect_device()

    def connect_device(self) -> None:
        if self._close_pending or self.device is not None or self._socketcan_connect is not None:
            return
        url = self._port_url()
        if url.startswith(URL_PREFIX):
            self._drain()
            worker = SocketCanConnectThread(url, self.bitrate.currentData(),
                                            self.interface.currentData(), self)
            self._socketcan_connect = worker
            self._connect_cancelled = False
            worker.finished.connect(self._finish_socketcan_connection)
            self.st_device.setText("Connecting…")
            self._set_connected(False)
            worker.start()
            return

        dev = None
        try:
            dev = Device(url)
            dev.open()
            dev.add_listener(self._inbox.append)
            dev.can_open(self.bitrate.currentData(), self.mode.currentData())
        except (DeviceError, OSError, ValueError) as exc:
            if dev is not None:
                try:
                    dev.close()
                except Exception:
                    pass
            self._connection_error(url, str(exc))
            return
        self._accept_connection(dev)

    def _finish_socketcan_connection(self) -> None:
        worker, self._socketcan_connect = self._socketcan_connect, None
        dev = worker.device
        worker.deleteLater()
        if self._connect_cancelled:
            if dev is not None:
                dev.close()
            self.st_device.setText("Not connected")
            self._set_connected(False)
            if worker.error and not self._close_pending:
                self.show_problem(worker.error)
        elif dev is not None and dev.connected:
            self._inbox = worker.inbox
            self._accept_connection(dev)
        else:
            error = worker.error
            if dev is not None:
                error = dev.problem
                dev.close()
            self._connection_error(worker.url, error or "SocketCAN disconnected during setup")
        if self._close_pending:
            QTimer.singleShot(0, self.close)

    def _connection_error(self, url: str, error: str) -> None:
        self.st_device.setText("Not connected")
        self._set_connected(False)
        QMessageBox.warning(self, "BusLink", f"Cannot connect to {url}:\n{error}")

    def _accept_connection(self, dev: Device | SocketCanDevice) -> None:
        self.device = dev
        self.sender.device = dev
        rate = _fmt_bitrate(self.bitrate.currentData())
        if isinstance(dev, SocketCanDevice):
            self.st_device.setText(f"{dev.channel} · {self.interface.currentText()} · {rate}")
        else:
            self.lin.set_device(dev)
            info = dev.info
            self.st_device.setText(f"{info.name} · fw {info.firmware_str} · "
                                   f"{rate} · {self.mode.currentText()}")
        self._set_connected(True)

    def disconnect_device(self) -> None:
        if self._socketcan_connect is not None:
            self._connect_cancelled = True
            self._socketcan_connect.requestInterruption()
            self.st_device.setText("Cancelling connection…")
            self._set_connected(False)
            return
        dev, self.device = self.device, None
        self.sender.device = None
        self.lin.set_device(None)
        if dev is not None:
            dev.remove_listener(self._inbox.append)
            for fn in ((dev.can_close, dev.close) if isinstance(dev, Device) else (dev.close,)):
                try:
                    fn()
                except Exception:
                    pass
        self.st_device.setText("Not connected")
        self.st_state.setText("")
        self._set_connected(False)

    def _set_connected(self, connected: bool) -> None:
        pending = self._socketcan_connect is not None
        can_disconnect = connected or (pending and not self._connect_cancelled)
        self.connect_btn.blockSignals(True)
        self.connect_btn.setChecked(can_disconnect)
        self.connect_btn.setText("Disconnect" if can_disconnect else "Connect")
        self.connect_btn.setEnabled(not pending or can_disconnect)
        self.connect_btn.blockSignals(False)
        for w in (self.port, self.bitrate):
            w.setEnabled(not connected and not pending)
        self.refresh_btn.setEnabled(not pending)
        self.transmit.enabled_for_sending = connected
        self.transmit.fd = isinstance(self.device, SocketCanDevice) and self.device.fd
        self._update_interface_controls()

    def _update_interface_controls(self) -> None:
        native = self._port_url().startswith(URL_PREFIX)
        for action in self._interface_actions:
            action.setVisible(native)
        idle = self.device is None and self._socketcan_connect is None
        self.mode.setEnabled(idle and not native)
        self.interface.setEnabled(idle)
        self.st_interface.setVisible(native)
        active = isinstance(self.device, SocketCanDevice) and self.device.connected
        self.st_interface.setStyleSheet("color: #2ea043;" if active else "color: #8b949e;")

    def _submit_frame(self, frame: p.CanFrame) -> None:
        if not self.sender.submit(frame):
            self.show_problem("transmit queue full")

    # ------------------------------------------------------------ recording

    def _toggle_log(self, on: bool) -> None:
        if on:
            path, _ = QFileDialog.getSaveFileName(
                self, "Record trace", f"trace_{time.strftime('%Y%m%d_%H%M%S')}.log",
                "candump log (*.log);;CSV (*.csv)")
            if not path:
                self.log_btn.setChecked(False)
                return
            self.start_log(path)
        else:
            self.stop_log()

    def start_log(self, path: str) -> None:
        channel = self.device.channel if isinstance(self.device, SocketCanDevice) else "can0"
        self._log_fh, self._log_writer = open_writer(path, channel)
        self.log_btn.setText("Recording ●")

    def stop_log(self) -> None:
        if self._log_fh:
            self._log_fh.close()
        self._log_fh = self._log_writer = None
        self.log_btn.setText("Record…")

    # ------------------------------------------------------------ event pump

    def _drain(self) -> None:
        if isinstance(self.device, SocketCanDevice) and not self.device.connected:
            problem = self.device.problem
            self.disconnect_device()
            if problem:
                self.show_problem(problem)
        frames, lin_events = [], []
        status = None
        inbox = self._inbox
        while inbox:
            msg = inbox.popleft()
            if isinstance(msg, p.CanRx):
                tx = isinstance(msg, p.CanTxDone)
                frames.append((msg.frame, tx))
                if tx:
                    self._tx_total += 1
                else:
                    self._rx_total += 1
            elif isinstance(msg, p.LinRx):
                lin_events.append(msg)
            elif isinstance(msg, p.CanStatus):
                status = msg
        if self._log_writer:
            for frame, tx in frames:
                self._log_writer.write(frame, tx)
        if frames and not self.pause_btn.isChecked():
            view = self.trace_view.verticalScrollBar()
            last_row = None
            if not self.trace.fixed and view.value() >= view.maximum() - 2:
                last_row = QPersistentModelIndex(
                    self.trace_filter.index(self.trace_filter.rowCount() - 1, 0))
            self.trace.add_frames(frames)
            visible_rows = self.trace_filter.rowCount()
            if visible_rows and last_row is not None and last_row.row() != visible_rows - 1:
                self.trace_view.scrollToBottom()
        self.trace.refresh_highlights()
        self.lin.add_events(lin_events)
        if status:
            color = STATE_COLORS[status.state]
            self.st_state.setText(f"<span style='color:{color}'>●</span> "
                                  f"{status.state.name.replace('_', ' ').lower()} "
                                  f"· TEC {status.tec} · REC {status.rec}")
        self._update_rates(len(frames))

    def _update_rates(self, n: int) -> None:
        now = time.monotonic()
        self._rate_window.append((now, n))
        while self._rate_window and now - self._rate_window[0][0] > 1.0:
            self._rate_window.popleft()
        rate = sum(c for _, c in self._rate_window)
        if self.device:
            self.st_rate.setText(f"{rate} frames/s")
            lost = self.device.lost_events + self.device.dropped_events
            self.st_counts.setText(f"RX {self._rx_total} · TX {self._tx_total}"
                                   + (f" · lost {lost}" if lost else ""))

    def show_problem(self, text: str) -> None:
        self.st_problem.setText(text)
        QTimer.singleShot(6000, lambda: self.st_problem.text() == text and self.st_problem.setText(""))

    def closeEvent(self, event) -> None:
        if self._socketcan_connect is not None:
            self._close_pending = True
            self.disconnect_device()
            event.ignore()
            return
        self.stop_log()
        self.disconnect_device()
        self.sender.stop()
        super().closeEvent(event)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="buslink-gui")
    ap.add_argument("--port", help="serial port, sim:// or socketcan://can0 to select at start")
    ap.add_argument("--connect", action="store_true", help="connect immediately")
    args, qt_args = ap.parse_known_args(argv)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("BusLink")
    apply_theme(app)
    win = MainWindow()
    if args.port:
        idx = win.port.findData(args.port)
        if idx >= 0:
            win.port.setCurrentIndex(idx)
        else:
            win.port.setEditText(args.port)
    if args.connect:
        win.connect_btn.setChecked(True)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
