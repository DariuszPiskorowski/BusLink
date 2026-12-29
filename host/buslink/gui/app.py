"""BusLink main window."""
from __future__ import annotations

import argparse
import collections
import re
import sys
import time
from pathlib import Path
from threading import Event

from PySide6.QtCore import QPersistentModelIndex, QSignalBlocker, QSize, Qt, QThread, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFileDialog, QHeaderView,
                               QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QSplitter,
                               QTabWidget, QTableView, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import __version__
from .. import protocol as p
from ..device import Device, DeviceError
from ..logfile import open_writer
from ..fd_profile import CanProfile, FDProfile
from .can_profiles import CREATE, CREATE_FROM_CURRENT, DELETE, DUPLICATE, UPDATE, CanProfileDialog
from .fd_profiles import ProfileDialog
from ..socketcan import DEFAULT_DATA_BITRATE, URL_PREFIX, CanFdFrame, SocketCanDevice, available_channels
from ..transport import SIM_URL, list_ports
from .can_config import CanConfig, ConnectionSettings, classic_rows
from .discovery import DiscoveryPanel
from .lin import LinPanel
from .theme import THEMES, apply_theme, mono_font, toggle_icon
from .trace import (DATA_COLUMN, DESCRIPTION_COLUMN, TraceDataDelegate, TraceDescriptionDelegate,
                    TraceFilter, TraceModel)
from .transmit import SenderThread, TransmitPanel

MODES = (("Normal", p.CanMode.NORMAL), ("Listen only", p.CanMode.LISTEN_ONLY),
         ("Loopback", p.CanMode.LOOPBACK), ("Silent loopback", p.CanMode.SILENT_LOOPBACK))


def _fmt_bitrate(b: int) -> str:
    return f"{b / 1e6:g} Mbit/s" if b >= 1_000_000 else f"{b / 1000:g} kbit/s"


class SocketCanConnectThread(QThread):
    """Complete the link transaction before handing a session to the GUI."""

    def __init__(self, url: str, bitrate: int, fd: bool, parent, profile: FDProfile | None = None) -> None:
        super().__init__(parent)
        self.url = url
        self.bitrate = bitrate
        self.fd = fd
        self.profile = profile
        self.device: SocketCanDevice | None = None
        self.error = ""
        self.inbox: collections.deque = collections.deque()

    def run(self) -> None:
        dev = None
        try:
            if self.isInterruptionRequested():
                return
            dev = SocketCanDevice(self.url[len(URL_PREFIX):], fd=self.fd, profile=self.profile)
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
    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle(f"BusLink {__version__}")
        self.setWindowIcon(QIcon(str(Path(__file__).with_name("buslink.svg"))))
        self.resize(1200, 760)
        self.device: Device | SocketCanDevice | None = None
        self._socketcan_connect: SocketCanConnectThread | None = None
        self._connect_cancelled = False
        self._close_pending = False
        self._trace_channel = ""
        self._can_config = CanConfig(config_path)
        self._theme = THEMES[self._can_config.theme]
        apply_theme(QApplication.instance(), self._can_config.theme)
        self._can_status: p.CanStatus | None = None
        self._invalid_filter = False
        self._config_dirty = False
        self._tx_config_dirty = False
        # "" is the default TX list; ("fd", name) and ("can", name) select a profile's own list.
        self._tx_profile: str | tuple[str, str] = ""
        self._config_error = self._can_config.load_error
        self._inbox: collections.deque = collections.deque()
        self._log_fh = None
        self._log_writer = None
        self._rx_total = self._tx_total = 0
        self._rate_window: collections.deque = collections.deque()

        self._build_toolbar()
        self._build_central()
        self._build_statusbar()
        self._config_timer = QTimer(self)
        self._config_timer.setSingleShot(True)
        self._config_timer.setInterval(250)
        self._config_timer.timeout.connect(self._save_can_config)
        self.transmit.definitions_changed.connect(self._schedule_tx_config_save)
        self.trace.descriptions_changed.connect(self._schedule_config_save)
        if self._config_error:
            self.st_problem.setText(self._config_error)
        if self._can_config.needs_migration:
            self._config_timer.start()

        self.sender = SenderThread(self)
        self.sender.error.connect(self.show_problem)
        self.sender.error.connect(self.discovery.transport_error)
        self.sender.start()

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(40)
        self._ui_timer.timeout.connect(self._drain)
        self._ui_timer.start()
        settings = self._can_config.connection
        self.bitrate.setCurrentIndex(self.bitrate.findData(settings.bitrate))
        self.interface.setCurrentIndex(int(settings.fd))
        self._populate_profiles(settings.fd_profile)
        self._populate_can_profiles(self._can_config.can_profile)
        self.refresh_ports()
        self._set_connected(False)
        self.port.currentIndexChanged.connect(self._remember_port_selection)
        self.port.lineEdit().editingFinished.connect(self._remember_connection)
        self.bitrate.currentIndexChanged.connect(self._remember_connection)
        for combo in (self.interface, self.fd_profile, self.can_profile):
            combo.currentIndexChanged.connect(self._update_interface_controls)
            combo.currentIndexChanged.connect(self._remember_connection)

    # ------------------------------------------------------------ layout

    def _build_toolbar(self) -> None:
        tb = QToolBar("Connection")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.port = QComboBox()
        self.port.setMinimumWidth(230)
        self.port.setEditable(True)
        self.port.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        refresh = self.refresh_btn = QPushButton("↻")
        refresh.setToolTip("Refresh port list")
        refresh.clicked.connect(self.refresh_ports)
        self.bitrate = QComboBox()
        for b in p.CAN_BITRATES:
            self.bitrate.addItem(_fmt_bitrate(b), b)
        self.bitrate.setCurrentIndex(self.bitrate.findData(ConnectionSettings().bitrate))
        self.mode = QComboBox()
        for name, mode in MODES:
            self.mode.addItem(name, mode)
        self.interface = QComboBox()
        self.interface.addItem("CAN", False)
        self.interface.addItem("CAN FD", True)
        self.fd_profile = QComboBox()
        self.fd_profile.setMinimumContentsLength(16)
        self.fd_profile.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.can_profile = QComboBox()
        self.can_profile.setMinimumContentsLength(16)
        self.can_profile.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.can_profile.setToolTip("Classic CAN profile: its own bit rate and TX frames")
        self.profile_btn = QPushButton("Profiles…")
        self.profile_btn.clicked.connect(self._edit_profile)
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setObjectName("connect")
        self.connect_btn.setCheckable(True)
        self.connect_btn.toggled.connect(self._toggle_connection)

        for label, w in (("Port", self.port), (None, refresh), ("Interface", self.interface),
                         ("Bit rate", self.bitrate), ("Mode", self.mode),
                         (None, self.fd_profile), (None, self.can_profile), (None, self.profile_btn),
                         (None, self.connect_btn)):
            if label:
                label_action = tb.addWidget(QLabel(label))
            action = tb.addWidget(w)
            if w is self.mode:
                self._mode_actions = (label_action, action)
            if w is self.bitrate:
                self._rate_actions = (label_action, action)
            if w is self.fd_profile:
                self._profile_action = action
            if w is self.can_profile:
                self._can_profile_action = action
            if w is self.profile_btn:
                self._edit_action = action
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
        self.trace = TraceModel(descriptions=self._can_config.descriptions)
        self.trace_filter = TraceFilter(self.trace, self)
        self.trace_view = QTableView()
        self.trace_view.setModel(self.trace_filter)
        self.trace.set_theme(self._theme)
        self._trace_data_delegate = TraceDataDelegate(self.trace_view)
        self._trace_data_delegate.set_theme(self._theme)
        self.trace_view.setItemDelegateForColumn(DATA_COLUMN, self._trace_data_delegate)
        self.trace_view.setItemDelegateForColumn(DESCRIPTION_COLUMN,
                                                 TraceDescriptionDelegate(self.trace_view))
        self.trace_view.setFont(mono_font())
        self.trace_view.verticalHeader().setVisible(False)
        self.trace_view.verticalHeader().setDefaultSectionSize(22)
        self.trace_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.trace_view.setAlternatingRowColors(True)
        self.trace_filter.modelReset.connect(self._size_columns)
        self._size_columns()

        self.transmit = TransmitPanel()
        self.transmit.send_frame.connect(self._submit_frame)
        self.transmit.problem.connect(self.show_problem)
        self.transmit.restore(self._can_config.tx_frames)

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
        self.discovery = DiscoveryPanel(submit=self._submit_discovery_frame,
                                        can_read=self._can_send_discovery,
                                        pump=self._drain,
                                        masked=self._can_config.discovery_masked)
        self.discovery.mask_changed.connect(self._remember_discovery_mask)
        tabs.addTab(self.discovery, "Discovery")
        self.theme_button = QToolButton(tabs)
        self.theme_button.setObjectName("theme-toggle")
        self.theme_button.setFixedSize(28, 26)
        self.theme_button.setIconSize(QSize(18, 18))
        self.theme_button.clicked.connect(self._toggle_theme)
        tabs.setCornerWidget(self.theme_button, Qt.Corner.TopRightCorner)
        self._update_theme_button()
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.addWidget(tabs)
        self.setCentralWidget(container)

    def _update_theme_button(self) -> None:
        name = self._can_config.theme
        label = "Switch to Light theme" if name == "dark" else "Switch to Dark theme"
        self.theme_button.setIcon(toggle_icon(name))
        self.theme_button.setToolTip(label)
        self.theme_button.setAccessibleName(label)

    def _toggle_theme(self) -> None:
        name = "light" if self._can_config.theme == "dark" else "dark"
        self._can_config.theme = name
        self._theme = THEMES[name]
        apply_theme(QApplication.instance(), name)
        self._update_theme_button()
        self._update_filter_style()
        self._update_interface_status()
        self._update_can_status()
        self.trace.set_theme(self._theme)
        self._trace_data_delegate.set_theme(self._theme)
        self.trace_view.viewport().update()
        self._schedule_config_save()

    def _update_filter_style(self) -> None:
        self.filter_id.setStyleSheet(
            f"border: 1px solid {self._theme.error};" if self._invalid_filter else "")

    def _set_trace_filter(self, text: str) -> None:
        text = text.strip()
        can_id = None
        if re.fullmatch(r"(?:0x)?[0-9a-f]{1,8}", text, re.IGNORECASE):
            can_id = int(text, 16)
        invalid = bool(text) and (can_id is None or can_id > 0x1FFFFFFF)
        self._invalid_filter = invalid
        self._update_filter_style()
        self.filter_id.setToolTip(
            "Enter a hexadecimal CAN ID from 0 to 1FFFFFFF, or leave empty for all IDs."
            if not invalid else "Invalid CAN ID. The previous filter is still active.")
        if not invalid:
            self.trace_filter.set_can_id(can_id)

    def _size_columns(self) -> None:
        hdr = self.trace_view.horizontalHeader()
        widths = (110, 60, 90, 40, 260, 150, 155, 200, 70, 80)
        for col in range(self.trace.columnCount()):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.trace_view.setColumnWidth(col, widths[col])
        hdr.setSectionResizeMode(DESCRIPTION_COLUMN, QHeaderView.ResizeMode.Stretch)

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.st_device = QLabel("Not connected")
        self.st_state = QLabel("")
        self.st_rate = QLabel("")
        self.st_counts = QLabel("")
        self.st_problem = QLabel("")
        self.st_problem.setObjectName("problem")
        for w in (self.st_device, self.st_state, self.st_rate, self.st_counts):
            sb.addWidget(w)
        self.st_interface = QLabel("● Interface connected")
        self.st_interface.hide()
        sb.addPermanentWidget(self.st_interface)
        sb.addPermanentWidget(self.st_problem)

    def _schedule_config_save(self) -> None:
        self._config_dirty = True
        self._config_timer.start()

    def _schedule_tx_config_save(self) -> None:
        self._tx_config_dirty = True
        self._schedule_config_save()

    def _save_can_config(self) -> None:
        if not (self._config_dirty or self._can_config.needs_migration):
            return
        self._config_timer.stop()
        try:
            self._capture_tx_frames()
            self._can_config.save(self._can_config.tx_frames)
        except (OSError, ValueError) as exc:
            self._config_error = f"CAN configuration: {exc}"
            self.st_problem.setText(self._config_error)
        else:
            if self.st_problem.text() == self._config_error:
                self.st_problem.clear()
            self._config_error = ""
            self._config_dirty = False
            self._tx_config_dirty = False

    # ------------------------------------------------------------ connection

    def _tx_store(self, key):
        """The dict holding the TX list of ``key`` and the name inside it (None: default list)."""
        if not key:
            return None, None
        kind, name = key
        return (self._can_config.can_profile_frames if kind == "can"
                else self._can_config.profile_frames), name

    def _capture_tx_frames(self):
        store, name = self._tx_store(self._tx_profile)
        if self._tx_config_dirty:
            rows = self.transmit.definitions()
            if store is None:
                self._can_config.tx_frames = rows
            else:
                store[name] = classic_rows(rows) if store is self._can_config.can_profile_frames else rows
            self._tx_config_dirty = False
        return self._can_config.tx_frames if store is None else store[name]

    def _switch_tx_frames(self, key):
        if key == self._tx_profile:
            return True
        try:
            # A user can switch before the delayed save fires.
            self._capture_tx_frames()
        except ValueError as exc:
            self.st_problem.setText(f"Correct the frame before switching profiles: {exc}")
            return False
        store, name = self._tx_store(key)
        rows = self._can_config.tx_frames
        if store is self._can_config.profile_frames:
            rows = store.setdefault(name, rows.copy())
        elif store is not None:
            rows = store.setdefault(name, [])
        with QSignalBlocker(self.transmit):
            # Rows are restored with cyclic sending off; the saved preference only marks them.
            self.transmit.table.setRowCount(0)
            self.transmit.restore(rows)
        self._tx_profile = key
        return True

    def _selected_tx_key(self):
        """TX list that belongs to the interface and profile selected in the toolbar."""
        if self._port_url().startswith(URL_PREFIX) and self.interface.currentData():
            name = self.fd_profile.currentData()
            return ("fd", name) if name else ""
        name = self.can_profile.currentData()
        return ("can", name) if name else ""

    def _selected_can_profile(self) -> CanProfile | None:
        if self._port_url().startswith(URL_PREFIX) and self.interface.currentData():
            return None
        return self._can_config.can_profiles.get(self.can_profile.currentData())

    def _selected_bitrate(self) -> int:
        profile = self._selected_can_profile()
        return profile.bitrate if profile is not None else self.bitrate.currentData()

    def _populate_can_profiles(self, selected):
        with QSignalBlocker(self.can_profile):
            self.can_profile.clear()
            self.can_profile.addItem("No profile · default TX", "")
            for name, profile in self._can_config.can_profiles.items():
                self.can_profile.addItem(f"{name} · {_fmt_bitrate(profile.bitrate)}", name)
            self.can_profile.setCurrentIndex(max(0, self.can_profile.findData(selected)))

    def _populate_profiles(self, selected):
        with QSignalBlocker(self.fd_profile):
            self.fd_profile.clear()
            self.fd_profile.addItem("Default · data 2 Mbit/s", "")
            for name, profile in self._can_config.fd_profiles.items():
                rates = f"{_fmt_bitrate(profile.bitrate)} / {_fmt_bitrate(profile.data_bitrate)}"
                self.fd_profile.addItem(f"{name} · {rates}", name)
            self.fd_profile.setCurrentIndex(self.fd_profile.findData(selected))

    def _edit_profile(self):
        if not (self._port_url().startswith(URL_PREFIX) and self.interface.currentData()):
            self._edit_can_profile()
            return
        profiles = self._can_config.fd_profiles
        source = profiles.get(self.fd_profile.currentData())
        dialog = ProfileDialog(source or FDProfile("Default", self.bitrate.currentData(),
                                                   DEFAULT_DATA_BITRATE), profiles, self)
        if not dialog.exec():
            return
        profile = dialog.result_profile
        try:
            rows = self._capture_tx_frames()
        except ValueError as exc:
            self.show_problem(str(exc))
            return
        if profile:
            if profile.name not in profiles:
                self._can_config.profile_frames[profile.name] = rows.copy()
            profiles[profile.name] = profile
        else:
            self._switch_tx_frames("")
            del self._can_config.profile_frames[dialog.original]
            del profiles[dialog.original]
        self._populate_profiles(profile.name if profile else "")
        self._remember_connection()
        self._schedule_config_save()
        self._update_interface_controls()

    def _edit_can_profile(self):
        profiles = self._can_config.can_profiles
        frames = self._can_config.can_profile_frames
        source = profiles.get(self.can_profile.currentData())
        try:
            rows = list(self._capture_tx_frames())
        except ValueError as exc:
            self.show_problem(str(exc))
            return
        dialog = CanProfileDialog(source, profiles, self._selected_bitrate(), self)
        if not dialog.exec() or dialog.action is None:
            return
        profile, original = dialog.result_profile, dialog.original
        try:
            if dialog.action in (CREATE_FROM_CURRENT, DUPLICATE):
                frames[profile.name] = classic_rows(rows)
                profiles[profile.name] = profile
            elif dialog.action == CREATE:
                frames[profile.name] = []
                profiles[profile.name] = profile
            elif dialog.action == UPDATE:
                # Rebuild both dicts so a rename keeps the profile's position in the list.
                self._can_config.can_profiles = {
                    (profile.name if name == original else name): (profile if name == original else value)
                    for name, value in profiles.items()}
                self._can_config.can_profile_frames = {
                    (profile.name if name == original else name): value for name, value in frames.items()}
                if self._tx_profile == ("can", original):
                    self._tx_profile = ("can", profile.name)
            elif dialog.action == DELETE:
                if self._tx_profile == ("can", original):
                    self._switch_tx_frames("")
                del profiles[original], frames[original]
                profile = None
        except ValueError as exc:
            self.show_problem(str(exc))
            return
        self._populate_can_profiles(profile.name if profile else "")
        self._remember_connection()
        self._schedule_config_save()
        self._update_interface_controls()

    def refresh_ports(self) -> None:
        current = self._port_url() or self._can_config.connection.port
        with QSignalBlocker(self.port):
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
            idx = self.port.findData(current) if current else preferred
            self.port.setCurrentIndex(idx)
        self.port.lineEdit().setPlaceholderText(
            f"Unavailable: {current}" if idx < 0 else "Select a port")
        self._update_interface_controls()

    def _remember_port_selection(self, index: int) -> None:
        if index >= 0:
            self._remember_connection()

    def _remember_connection(self) -> None:
        settings = ConnectionSettings(
            self._port_url() or self._can_config.connection.port,
            self.interface.currentData(),
            self.bitrate.currentData(),
            self.fd_profile.currentData(),
        )
        if settings != self._can_config.connection:
            self._can_config.connection = settings
            self._schedule_config_save()
        can_profile = self.can_profile.currentData() or ""
        if can_profile != self._can_config.can_profile:
            self._can_config.can_profile = can_profile
            self._schedule_config_save()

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
        if not url:
            self._set_connected(False)
            return
        self._remember_connection()
        self._drain()
        if url.startswith(URL_PREFIX):
            fd = self.interface.currentData()
            profile = self._can_config.fd_profiles.get(self.fd_profile.currentData()) if fd else None
            worker = SocketCanConnectThread(url, profile.bitrate if profile else self._selected_bitrate(),
                                            fd, self, profile)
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
            dev.can_open(self._selected_bitrate(), self.mode.currentData())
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
        rate = _fmt_bitrate(self._selected_bitrate())
        can_profile = self._selected_can_profile()
        if can_profile is not None:
            rate += f" · {can_profile.name}"
        if isinstance(dev, SocketCanDevice):
            if dev.fd:
                nominal = dev.profile.bitrate if dev.profile else self.bitrate.currentData()
                rate = f"{_fmt_bitrate(nominal)} / {_fmt_bitrate(dev.data_bitrate)}"
            self._trace_channel = URL_PREFIX + dev.channel
            self.st_device.setText(f"{dev.channel} · {self.interface.currentText()} · {rate}")
        else:
            self._trace_channel = dev.url
            self.lin.set_device(dev)
            info = dev.info
            self.st_device.setText(f"{info.name} · fw {info.firmware_str} · "
                                   f"{rate} · {self.mode.currentText()}")
        self.discovery.start_capture_session(self._trace_channel.removeprefix(URL_PREFIX))
        self._set_connected(True)

    def disconnect_device(self) -> None:
        self.discovery.stop("Disconnected")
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
        self._can_status = None
        self._update_can_status()
        self._set_connected(False)

    def _set_connected(self, connected: bool) -> None:
        pending = self._socketcan_connect is not None
        can_disconnect = connected or (pending and not self._connect_cancelled)
        self.connect_btn.blockSignals(True)
        self.connect_btn.setChecked(can_disconnect)
        self.connect_btn.setText("Disconnect" if can_disconnect else "Connect")
        self.connect_btn.blockSignals(False)
        for w in (self.port, self.bitrate):
            w.setEnabled(not connected and not pending)
        self.refresh_btn.setEnabled(not pending)
        self.transmit.enabled_for_sending = connected
        self.transmit.fd = isinstance(self.device, SocketCanDevice) and self.device.fd
        writable = connected and (isinstance(self.device, SocketCanDevice)
                                  or self.mode.currentData() != p.CanMode.LISTEN_ONLY)
        frame_type = (CanFdFrame if self.transmit.fd else p.CanFrame) if writable else None
        channel = self.device.channel if isinstance(self.device, SocketCanDevice) else None
        self.discovery.set_read_connection(frame_type, channel)
        self._update_interface_controls()

    def _update_interface_controls(self) -> None:
        port = self._port_url()
        native = port.startswith(URL_PREFIX)
        self.connect_btn.setEnabled(self.device is not None or (
            not self._connect_cancelled if self._socketcan_connect is not None else bool(port)))
        for action in self._interface_actions:
            action.setVisible(native)
        idle = self.device is None and self._socketcan_connect is None
        fd = native and self.interface.currentData()
        if idle and not self._switch_tx_frames(self._selected_tx_key()):
            previous = self._can_config.connection
            with QSignalBlocker(self.fd_profile), QSignalBlocker(self.interface), QSignalBlocker(self.port), \
                    QSignalBlocker(self.can_profile):
                self.fd_profile.setCurrentIndex(self.fd_profile.findData(previous.fd_profile))
                self.can_profile.setCurrentIndex(max(0, self.can_profile.findData(self._can_config.can_profile)))
                self.interface.setCurrentIndex(int(previous.fd))
                if port != previous.port:
                    index = self.port.findData(previous.port)
                    self.port.setCurrentIndex(index)
                    if index < 0:
                        self.port.setEditText(previous.port)
            return
        for action in self._mode_actions:
            action.setVisible(not native)
        for action in self._rate_actions:
            action.setVisible(not (self.fd_profile.currentData() if fd else self.can_profile.currentData()))
        self._profile_action.setVisible(fd)
        self._can_profile_action.setVisible(not fd)
        self._edit_action.setVisible(True)
        self.fd_profile.setToolTip(self.fd_profile.currentText())
        self.fd_profile.setEnabled(idle)
        self.can_profile.setEnabled(idle)
        self.profile_btn.setEnabled(idle)
        self.mode.setEnabled(idle and not native)
        self.interface.setEnabled(idle)
        self.st_interface.setVisible(native)
        self._update_interface_status()

    def _update_interface_status(self) -> None:
        active = isinstance(self.device, SocketCanDevice) and self.device.connected
        color = self._theme.connected if active else self._theme.muted
        self.st_interface.setStyleSheet(f"color: {color};")

    def _update_can_status(self) -> None:
        status = self._can_status
        if status is None:
            self.st_state.clear()
            return
        color = self._theme.state_color(status.state)
        self.st_state.setText(f"<span style='color:{color}'>●</span> "
                              f"{status.state.name.replace('_', ' ').lower()} "
                              f"· TEC {status.tec} · REC {status.rec}")

    def _remember_discovery_mask(self, masked: bool) -> None:
        self._can_config.discovery_masked = masked
        self._schedule_config_save()

    def _can_send_discovery(self, frame: p.CanFrame) -> bool:
        if self.device is not None and not self.device.connected:
            return False
        if self._can_status is not None and self._can_status.state == p.CanState.BUS_OFF:
            return False
        if self.transmit.has_cyclic_frame(frame):
            self.show_problem("Stop cyclic TX on this CAN ID before reading UDS")
            return False
        return self.device is not None

    def _submit_discovery_frame(self, frame: p.CanFrame, cancelled: Event) -> bool:
        return self.sender.submit(frame, cancelled)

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
        if self.device is not None and not self.device.connected:
            # Link lost (SocketCAN interface down, USB adapter unplugged): end the session, so
            # cyclic TX and diagnostic reads stop and nothing resumes on its own.
            problem = (self.device.problem if isinstance(self.device, SocketCanDevice)
                       else "USB adapter connection lost")
            self.disconnect_device()
            if problem:
                self.show_problem(problem)
        frames, lin_events = [], []
        status = None
        bus_off = False
        inbox = self._inbox
        # Every frame queued before this instant is in this batch, so Discovery deadlines
        # checked against it never expire while their answer is still waiting in the inbox.
        now = time.monotonic()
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
                bus_off |= msg.state == p.CanState.BUS_OFF
        if self._log_writer:
            for frame, tx in frames:
                self._log_writer.write(frame, tx)
        if frames and not self.pause_btn.isChecked():
            view = self.trace_view.verticalScrollBar()
            last_row = None
            if not self.trace.fixed and view.value() >= view.maximum() - 2:
                last_row = QPersistentModelIndex(
                    self.trace_filter.index(self.trace_filter.rowCount() - 1, 0))
            self.trace.add_frames(frames, self._trace_channel)
            visible_rows = self.trace_filter.rowCount()
            if visible_rows and last_row is not None and last_row.row() != visible_rows - 1:
                self.trace_view.scrollToBottom()
        if bus_off:
            self.discovery.stop("CAN bus-off")
        self.discovery.observe(frames, now)
        self.trace.refresh_highlights()
        self.lin.add_events(lin_events)
        if status:
            self._can_status = status
            self._update_can_status()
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
        focus = QApplication.focusWidget()
        if focus is not None and self.isAncestorOf(focus):
            focus.clearFocus()
        self._remember_connection()
        self._save_can_config()
        self.stop_log()
        self.disconnect_device()
        self.sender.stop()
        # A closed window can outlive closeEvent. Stop its periodic work on the GUI thread.
        for timer in self.findChildren(QTimer):
            timer.stop()
        super().closeEvent(event)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="buslink-gui")
    ap.add_argument("--port", help="serial port, sim:// or socketcan://can0 to select at start")
    ap.add_argument("--connect", action="store_true", help="connect immediately")
    args, qt_args = ap.parse_known_args(argv)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("BusLink")
    app.setDesktopFileName("buslink")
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
