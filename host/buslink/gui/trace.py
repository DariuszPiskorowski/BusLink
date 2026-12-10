"""Trace table model: scrolling log or one fixed row per CAN ID."""
from __future__ import annotations

import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

from ..protocol import CanFrame
from ..socketcan import CanFdFrame

TX_COLOR = QColor("#7cc4ff")
CHANGED_BG = QColor("#5a4a1a")
HIGHLIGHT_S = 0.4


def _frame_key(frame: CanFrame, tx: bool) -> tuple:
    return frame.extended, frame.id, tx, isinstance(frame, CanFdFrame)


class _Row:
    __slots__ = ("ts_us", "tx", "frame", "count", "period_us", "changed_at")

    def __init__(self, ts_us: int, tx: bool, frame: CanFrame) -> None:
        self.ts_us = ts_us
        self.tx = tx
        self.frame = frame
        self.count = 1
        self.period_us: int | None = None
        self.changed_at = time.monotonic()


class TraceModel(QAbstractTableModel):
    SCROLL_COLUMNS = ("Time [s]", "Dir", "ID", "DLC", "Data")
    FIXED_COLUMNS = SCROLL_COLUMNS + ("Count", "Cycle [ms]")

    def __init__(self, max_rows: int = 50_000, parent=None) -> None:
        super().__init__(parent)
        self.max_rows = max_rows
        self.fixed = False
        self._rows: list[_Row] = []
        self._keys: dict[tuple, int] = {}
        self._t0: int | None = None

    # ------------------------------------------------------------ API

    def set_fixed(self, fixed: bool) -> None:
        self.beginResetModel()
        self.fixed = fixed
        self._rows.clear()
        self._keys.clear()
        self.endResetModel()

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self._keys.clear()
        self._t0 = None
        self.endResetModel()

    def add_frames(self, items: list[tuple[CanFrame, bool]]) -> None:
        if not items:
            return
        if self._t0 is None:
            self._t0 = items[0][0].timestamp_us
        if self.fixed:
            self._add_fixed(items)
        else:
            self._add_scroll(items)

    def refresh_highlights(self) -> None:
        if self.fixed and self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, 0),
                                  [Qt.ItemDataRole.BackgroundRole])
            self.dataChanged.emit(self.index(0, 4), self.index(len(self._rows) - 1, 4),
                                  [Qt.ItemDataRole.BackgroundRole])

    # ------------------------------------------------------------ internals

    def _add_scroll(self, items) -> None:
        overflow = len(self._rows) + len(items) - self.max_rows
        if overflow > 0:
            overflow = min(overflow, len(self._rows))
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self._rows[:overflow]
            self.endRemoveRows()
            items = items[-self.max_rows:]
        start = len(self._rows)
        self.beginInsertRows(QModelIndex(), start, start + len(items) - 1)
        self._rows.extend(_Row(f.timestamp_us, tx, f) for f, tx in items)
        self.endInsertRows()

    def _add_fixed(self, items) -> None:
        touched: set[int] = set()
        for frame, tx in items:
            key = _frame_key(frame, tx)
            idx = self._keys.get(key)
            if idx is None:
                row = _Row(frame.timestamp_us, tx, frame)
                pos = self._insert_pos(key)
                self.beginInsertRows(QModelIndex(), pos, pos)
                self._rows.insert(pos, row)
                self.endInsertRows()
                self._reindex()
                touched = {i + 1 if i >= pos else i for i in touched}
                continue
            row = self._rows[idx]
            if frame.data != row.frame.data or frame.dlc != row.frame.dlc:
                row.changed_at = time.monotonic()
            row.period_us = frame.timestamp_us - row.ts_us
            row.ts_us = frame.timestamp_us
            row.frame = frame
            row.count += 1
            touched.add(idx)
        if touched:
            self.dataChanged.emit(self.index(min(touched), 0),
                                  self.index(max(touched), self.columnCount() - 1))

    def _insert_pos(self, key) -> int:
        keys = [_frame_key(r.frame, r.tx) for r in self._rows]
        lo, hi = 0, len(keys)
        while lo < hi:
            mid = (lo + hi) // 2
            if keys[mid] < key:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def _reindex(self) -> None:
        self._keys = {_frame_key(r.frame, r.tx): i for i, r in enumerate(self._rows)}

    # ------------------------------------------------------------ Qt model

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.FIXED_COLUMNS if self.fixed else self.SCROLL_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            cols = self.FIXED_COLUMNS if self.fixed else self.SCROLL_COLUMNS
            return cols[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        col = index.column()
        f = row.frame
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return f"{(row.ts_us - (self._t0 or 0)) / 1e6:.6f}"
            if col == 1:
                direction = "TX" if row.tx else "RX"
                return f"{direction} FD" if isinstance(f, CanFdFrame) else direction
            if col == 2:
                return f"{f.id:08X}" if f.extended else f"{f.id:03X}"
            if col == 3:
                return str(f.dlc)
            if col == 4:
                return "remote" if f.remote else " ".join(f"{b:02X}" for b in f.data)
            if col == 5:
                return str(row.count)
            if col == 6:
                return "" if row.period_us is None else f"{row.period_us / 1000:.1f}"
        elif role == Qt.ItemDataRole.ForegroundRole and row.tx:
            return TX_COLOR
        elif role == Qt.ItemDataRole.BackgroundRole and self.fixed and col in (0, 4):
            if time.monotonic() - row.changed_at < HIGHLIGHT_S:
                return CHANGED_BG
        elif role == Qt.ItemDataRole.TextAlignmentRole and col in (0, 3, 5, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None
