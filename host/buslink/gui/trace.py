"""Trace table model: scrolling log or one fixed row per CAN ID."""
from __future__ import annotations

import time
from bisect import bisect_left
from collections import OrderedDict
from html import escape
from itertools import groupby

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QPalette, QTextCharFormat, QTextLayout
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..protocol import CanFrame
from ..socketcan import CanFdFrame
from .can_config import DEFAULT_THEME, DescriptionKey
from .theme import THEMES, Theme

HIGHLIGHT_S = 0.5
FRAME_ID_ROLE = Qt.ItemDataRole.UserRole + 1
CHANGED_BYTES_ROLE = Qt.ItemDataRole.UserRole + 2
DATA_COLUMN = 4
ASCII_COLUMN = 5
DECIMAL_COLUMN = 6
DESCRIPTION_COLUMN = 7
COUNT_COLUMN = 8
CYCLE_COLUMN = 9
ASCII_TRANSLATION = bytes(value if 0x20 <= value <= 0x7E else ord(".") for value in range(256))
DECIMAL_BYTES = tuple(str(value) for value in range(256))


def format_decimal(payload: bytes) -> str:
    return " ".join(DECIMAL_BYTES[value] for value in payload)


def _frame_key(frame: CanFrame, tx: bool, channel: str) -> tuple:
    return frame.extended, frame.id, tx, isinstance(frame, CanFdFrame), channel


def _changed_bytes(previous: bytes | None, current: bytes) -> tuple[int, ...]:
    if previous is None or previous == current:
        return ()
    return tuple(i for i, value in enumerate(current)
                 if i >= len(previous) or value != previous[i])


class _Row:
    __slots__ = ("ts_us", "tx", "frame", "count", "period_us", "changed_bytes", "highlight_until", "channel")

    def __init__(self, ts_us: int, tx: bool, frame: CanFrame, channel: str) -> None:
        self.ts_us = ts_us
        self.tx = tx
        self.frame = frame
        self.channel = channel
        self.count = 1
        self.period_us: int | None = None
        self.changed_bytes: tuple[int, ...] = ()
        self.highlight_until = 0.0

    @property
    def description_key(self) -> DescriptionKey:
        frame = self.frame
        return DescriptionKey(self.channel, frame.extended, frame.id,
                              isinstance(frame, CanFdFrame), frame.remote, frame.data, self.tx)


class TraceModel(QAbstractTableModel):
    descriptions_changed = Signal()

    SCROLL_COLUMNS = ("Time [s]", "Dir", "ID", "DLC", "Data", "ASCII", "Decimal", "Description")
    FIXED_COLUMNS = SCROLL_COLUMNS + ("Count", "Cycle [ms]")

    def __init__(self, max_rows: int = 50_000, parent=None, *,
                 descriptions: dict[DescriptionKey, str] | None = None) -> None:
        super().__init__(parent)
        self.max_rows = max_rows
        self._descriptions = descriptions if descriptions is not None else {}
        self.fixed = False
        self._rows: list[_Row] = []
        self._keys: dict[tuple, int] = {}
        self._order: list[tuple] = []
        self._previous: dict[tuple, bytes] = {}
        self._highlights: OrderedDict[tuple, _Row] = OrderedDict()
        self._color_changes = False
        self._tx_color = QColor(THEMES[DEFAULT_THEME].tx)
        self._t0: int | None = None

    # ------------------------------------------------------------ API

    def set_fixed(self, fixed: bool) -> None:
        self.beginResetModel()
        self.fixed = fixed
        self._rows.clear()
        self._keys.clear()
        self._order.clear()
        self._previous.clear()
        self._highlights.clear()
        self.endResetModel()

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self._keys.clear()
        self._order.clear()
        self._previous.clear()
        self._highlights.clear()
        self._t0 = None
        self.endResetModel()

    def add_frames(self, items: list[tuple[CanFrame, bool]], channel: str = "") -> None:
        if not items:
            return
        if self._t0 is None:
            self._t0 = items[0][0].timestamp_us
        if self.fixed:
            self._add_fixed(items, channel)
        else:
            self._add_scroll(items, channel)

    def set_theme(self, theme: Theme) -> None:
        self._tx_color = QColor(theme.tx)

    def set_color_changes(self, enabled: bool) -> None:
        if enabled == self._color_changes:
            return
        self._color_changes = enabled
        if self._rows:
            self.dataChanged.emit(self.index(0, DATA_COLUMN),
                                  self.index(len(self._rows) - 1, DATA_COLUMN),
                                  [CHANGED_BYTES_ROLE])

    def refresh_highlights(self) -> None:
        if not self._highlights:
            return
        now = time.monotonic()
        expired = []
        # Entries are ordered by deadline, including rows highlighted again.
        while self._highlights:
            key = next(iter(self._highlights))
            row = self._highlights[key]
            if row.highlight_until > now:
                break
            del self._highlights[key]
            row.changed_bytes = ()
            expired.append(self._keys[key])
        if self._color_changes:
            self._notify_rows(expired, DATA_COLUMN, DATA_COLUMN, [CHANGED_BYTES_ROLE])

    # ------------------------------------------------------------ internals

    def _add_scroll(self, items, channel: str) -> None:
        rows = []
        keep_from = max(0, len(items) - self.max_rows)
        for i, (frame, tx) in enumerate(items):
            key = _frame_key(frame, tx, channel)
            if i >= keep_from:
                row = _Row(frame.timestamp_us, tx, frame, channel)
                row.changed_bytes = _changed_bytes(self._previous.get(key), frame.data)
                rows.append(row)
            self._previous[key] = frame.data
        if not rows:
            return

        overflow = len(self._rows) + len(rows) - self.max_rows
        if overflow > 0:
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self._rows[:overflow]
            self.endRemoveRows()
        start = len(self._rows)
        self.beginInsertRows(QModelIndex(), start, start + len(rows) - 1)
        self._rows.extend(rows)
        self.endInsertRows()

    def _add_fixed(self, items, channel: str) -> None:
        touched = set()
        added = {}
        deadline = time.monotonic() + HIGHLIGHT_S
        for frame, tx in items:
            key = _frame_key(frame, tx, channel)
            idx = self._keys.get(key)
            row = added.get(key) if idx is None else self._rows[idx]
            if row is None:
                added[key] = _Row(frame.timestamp_us, tx, frame, channel)
                continue
            if frame.data != row.frame.data or frame.dlc != row.frame.dlc:
                row.changed_bytes = _changed_bytes(row.frame.data, frame.data)
                self._highlights.pop(key, None)
                if row.changed_bytes:
                    row.highlight_until = deadline
                    self._highlights[key] = row
            row.period_us = frame.timestamp_us - row.ts_us
            row.ts_us = frame.timestamp_us
            row.frame = frame
            row.count += 1
            if idx is not None:
                touched.add(key)

        if added:
            self._insert_fixed(added)
        self._notify_rows((self._keys[key] for key in touched), 0, self.columnCount() - 1)

    def _insert_fixed(self, added: dict[tuple, _Row]) -> None:
        # Group new rows that fall in the same gap in the existing sorted rows.
        offset = 0
        for gap, keys in groupby(sorted(added), lambda key: bisect_left(self._order, key)):
            keys = list(keys)
            pos = gap + offset
            self.beginInsertRows(QModelIndex(), pos, pos + len(keys) - 1)
            self._rows[pos:pos] = [added[key] for key in keys]
            self.endInsertRows()
            offset += len(keys)
        self._order = sorted(self._order + list(added))
        self._keys = {key: i for i, key in enumerate(self._order)}

    def _notify_rows(self, indexes, first_col: int, last_col: int, roles=None) -> None:
        for _, group in groupby(enumerate(sorted(indexes)), lambda pair: pair[1] - pair[0]):
            rows = [row for _, row in group]
            self.dataChanged.emit(self.index(rows[0], first_col),
                                  self.index(rows[-1], last_col), roles or [])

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

    @property
    def description_column(self) -> int:
        return DESCRIPTION_COLUMN

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == self.description_column:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if (role != Qt.ItemDataRole.EditRole or not index.isValid()
                or index.column() != self.description_column or not isinstance(value, str)):
            return False
        return self.set_description(self.description_key(index), value)

    def description_key(self, index) -> DescriptionKey:
        return self._rows[index.row()].description_key

    def set_description(self, key: DescriptionKey, value: str) -> bool:
        if value == self._descriptions.get(key, ""):
            return True
        if value:
            self._descriptions[key] = value
        else:
            del self._descriptions[key]
        matching = (i for i, row in enumerate(self._rows) if row.description_key == key)
        self._notify_rows(matching, self.description_column, self.description_column,
                          [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole])
        self.descriptions_changed.emit()
        return True

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        col = index.column()
        f = row.frame
        if col == self.description_column:
            if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
                return self._descriptions.get(row.description_key, "")
            if role == Qt.ItemDataRole.ToolTipRole:
                return row.channel or None
        if col in (ASCII_COLUMN, DECIMAL_COLUMN) and role in (Qt.ItemDataRole.DisplayRole,
                                                              Qt.ItemDataRole.ToolTipRole):
            text = (f.data.translate(ASCII_TRANSLATION).decode("ascii") if col == ASCII_COLUMN
                    else format_decimal(f.data))
            return text if role == Qt.ItemDataRole.DisplayRole else (
                f"<pre>{escape(text)}</pre>" if text else None)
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
            if col == DATA_COLUMN:
                return "remote" if f.remote else " ".join(f"{b:02X}" for b in f.data)
            if col == COUNT_COLUMN:
                return str(row.count)
            if col == CYCLE_COLUMN:
                return "" if row.period_us is None else f"{row.period_us / 1000:.1f}"
        elif role == Qt.ItemDataRole.ForegroundRole and row.tx:
            return self._tx_color
        elif role == FRAME_ID_ROLE and col == 2:
            return f.id
        elif role == CHANGED_BYTES_ROLE and col == DATA_COLUMN and self._color_changes:
            if not f.remote:
                if self.fixed and row.changed_bytes and time.monotonic() >= row.highlight_until:
                    return ()
                return row.changed_bytes
        elif role == Qt.ItemDataRole.TextAlignmentRole and col == 3:
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        elif role == Qt.ItemDataRole.TextAlignmentRole and col in (0, COUNT_COLUMN, CYCLE_COLUMN):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class TraceFilter(QSortFilterProxyModel):
    def __init__(self, source: TraceModel, parent=None) -> None:
        super().__init__(parent)
        self.setFilterKeyColumn(2)
        self.setFilterRole(FRAME_ID_ROLE)
        # A row's ID is immutable. Qt still filters newly inserted rows.
        self.setDynamicSortFilter(False)
        self.setSourceModel(source)

    def set_can_id(self, can_id: int | None) -> None:
        self.setFilterRegularExpression("" if can_id is None else rf"\A{can_id}\z")


class TraceDescriptionDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if editor is not None:
            proxy = index.model()
            editor.trace_model = proxy.sourceModel()
            editor.trace_key = editor.trace_model.description_key(proxy.mapToSource(index))
            editor.trace_initialized = False
        return editor

    def setEditorData(self, editor, index) -> None:
        # Fixed view can receive a different payload while the editor has focus.
        if not editor.trace_initialized:
            super().setEditorData(editor, index)
            editor.trace_initialized = True

    def setModelData(self, editor, model, index) -> None:
        editor.trace_model.set_description(editor.trace_key, editor.text())


class TraceDataDelegate(QStyledItemDelegate):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.set_theme(THEMES[DEFAULT_THEME])

    def set_theme(self, theme: Theme) -> None:
        self._changed_color = QColor(theme.changed)
        self._changed_selected = QColor(theme.changed_selected)

    def paint(self, painter, option, index) -> None:
        changed = index.data(CHANGED_BYTES_ROLE)
        if not changed:
            super().paint(painter, option, index)
            return

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget else QApplication.style()
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, opt, opt.widget) + 1
        text_rect.adjust(margin, 0, -margin, 0)
        text = opt.fontMetrics.elidedText(opt.text, opt.textElideMode, text_rect.width())
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if text_rect.isEmpty() or not text:
            return

        # The default right elision preserves the positions of all visible bytes.
        selected = opt.state & QStyle.StateFlag.State_Selected
        highlight = QTextCharFormat()
        highlight.setForeground(self._changed_selected if selected else self._changed_color)
        formats = []
        visible_length = len(text.rstrip("…"))
        for byte_index in changed:
            pos = 3 * byte_index
            if pos >= visible_length:
                break
            span = QTextLayout.FormatRange()
            span.start = pos
            span.length = min(2, visible_length - pos)
            span.format = highlight
            formats.append(span)
        layout = QTextLayout(text, opt.font)
        layout.setFormats(formats)
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(text_rect.width())
        layout.endLayout()

        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        painter.save()
        painter.setClipRect(text_rect, Qt.ClipOperation.IntersectClip)
        painter.setPen(opt.palette.color(role))
        layout.draw(painter, QPointF(text_rect.x(), text_rect.y() +
                                     (text_rect.height() - line.height()) / 2))
        painter.restore()
