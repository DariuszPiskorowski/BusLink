import csv
import os
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

from buslink.gui.app import MainWindow
from buslink.gui.theme import THEMES, apply_theme
from buslink.gui.trace import (ASCII_COLUMN, CHANGED_BYTES_ROLE, COUNT_COLUMN,
                               CYCLE_COLUMN, DATA_COLUMN, DECIMAL_COLUMN, DESCRIPTION_COLUMN,
                               TraceFilter, TraceModel)
from buslink.protocol import CanFrame, CanRx, CanTxDone
from buslink.socketcan import CanFdFrame


COLOR_TOLERANCE = 8  # per RGB channel


def _near(color, target, tolerance=COLOR_TOLERANCE):
    return all(abs(a - b) <= tolerance for a, b in zip(color.getRgb()[:3], target.getRgb()[:3]))


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("fixed", [False, True])
def test_filter_keeps_numeric_matches_and_hidden_rows(app, fixed):
    model = TraceModel()
    model.set_fixed(fixed)
    view = TraceFilter(model)
    view.set_can_id(0x7DF)
    model.add_frames([(CanFrame(0x7DF), False), (CanFrame(0x7DF, extended=True), False),
                      (CanFrame(0x1BFE2200, extended=True), False)])
    assert [view.index(i, 2).data() for i in range(view.rowCount())] == ["7DF", "000007DF"]
    view.set_can_id(0x1BFE2200)
    assert view.rowCount() == 1
    assert view.index(0, 2).data() == "1BFE2200"
    view.set_can_id(None)
    assert view.rowCount() == model.rowCount() == 3


def test_scroll_changes_follow_frame_identity_and_payload_length(app):
    model = TraceModel(max_rows=8)
    model.set_color_changes(True)
    model.add_frames([(CanFrame(0x123, b"\x00\x01"), False)])
    model.add_frames([
        (CanFrame(0x123, b"\xff", extended=True), False),
        (CanFrame(0x123, b"\xff"), True),
        (CanFdFrame(0x123, b"\xff"), False),
        (CanFrame(0x123, b"\x00\x02\x03"), False),
        (CanFrame(0x123, b"\x00"), False),
        (CanFrame(0x123, b"\x01"), False),
        (CanFrame(0x123, remote=True, dlc=8), False),
        (CanFrame(0x123, b"\x01"), False),
    ])
    assert [model.index(i, DATA_COLUMN).data(CHANGED_BYTES_ROLE) for i in range(8)] == [
        (), (), (), (1, 2), (), (0,), None, (0,),
    ]
    model.set_color_changes(False)
    assert model.index(3, DATA_COLUMN).data(CHANGED_BYTES_ROLE) is None
    model.set_color_changes(True)
    assert model.index(3, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == (1, 2)
    model.clear()
    model.add_frames([(CanFrame(0x123, b"\xff"), False)])
    assert model.index(0, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == ()


def test_fixed_expiry_changes_only_affected_data_cell(app):
    model = TraceModel()
    model.set_fixed(True)
    model.set_color_changes(True)
    notifications = []
    model.dataChanged.connect(lambda first, last, roles:
                              notifications.append((first.row(), first.column(),
                                                    last.row(), last.column(), roles)))

    with patch("buslink.gui.trace.time.monotonic", return_value=10.0) as clock:
        model.add_frames([(CanFrame(0x123, b"\x00\x01", timestamp_us=100), False),
                          (CanFrame(0x700), False)])
        assert model.index(0, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == ()
        model.add_frames([(CanFrame(0x123, b"\x00\x02", timestamp_us=200), False),
                          (CanFrame(0x100), False), (CanFrame(0x125), False)])
        assert model.index(1, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == (1,)
        assert model.index(1, 0).data(Qt.ItemDataRole.BackgroundRole) is None
        clock.return_value = 10.49
        model.add_frames([(CanFrame(0x123, b"\x00\x02", timestamp_us=400), False)])
        assert model.index(1, COUNT_COLUMN).data() == "3"
        assert model.index(1, CYCLE_COLUMN).data() == "0.2"
        assert model.index(1, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == (1,)
        notifications.clear()
        model.refresh_highlights()
        assert notifications == []
        clock.return_value = 10.5
        model.refresh_highlights()
        assert not model.index(1, DATA_COLUMN).data(CHANGED_BYTES_ROLE)
        assert notifications == [(1, DATA_COLUMN, 1, DATA_COLUMN, [CHANGED_BYTES_ROLE])]
        model.refresh_highlights()
        assert len(notifications) == 1


@pytest.mark.parametrize("theme_name", ["dark", "light"])
def test_trace_controls_record_and_render_only_changed_byte(app, tmp_path, theme_name):
    apply_theme(app)
    with patch("buslink.gui.app.available_channels", return_value=[]):
        win = MainWindow(tmp_path / "can.json")
    try:
        win.show()
        if theme_name == "light":
            win.theme_button.click()
        win._ui_timer.stop()
        win.connect_btn.click()
        device = win.device
        assert device is not None
        win._inbox.clear()
        win.trace.clear()
        log_path = tmp_path / "trace.csv"
        win.start_log(str(log_path))
        win.filter_id.setText("0x1bfe2200")
        win.color_changes.click()
        win._inbox.extend([
            CanRx(CanFrame(0x1BFE2200, b"\x00\x11\x22", extended=True)),
            CanTxDone(CanFrame(0x7DF)),
            CanRx(CanFrame(0x1BFE2200, b"\x00\x99\x22", extended=True)),
        ])
        win._drain()
        win.stop_log()
        with log_path.open(newline="") as log:
            recorded = [(row["id"], row["dir"]) for row in csv.DictReader(log)
                        if row["id"] in {"1BFE2200", "7DF"}]
        assert recorded == [("1BFE2200", "RX"), ("7DF", "TX"), ("1BFE2200", "RX")]
        assert win.device is device
        proxy = win.trace_view.model()
        assert proxy.rowCount() == 2

        option = QStyleOptionViewItem()
        option.initFrom(win.trace_view)
        option.widget = win.trace_view
        option.font = win.trace_view.font()
        option.fontMetrics = QFontMetrics(option.font)
        image = QImage(180, 22, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.black)
        option.rect = image.rect()
        index = proxy.index(1, DATA_COLUMN)
        painter = QPainter(image)
        try:
            win.trace_view.itemDelegateForColumn(DATA_COLUMN).paint(painter, option, index)
        finally:
            painter.end()
        theme = THEMES[theme_name]
        # Font rasterisation (hinting, gamma) shifts glyph cores by a few levels per channel,
        # e.g. #fbce64 for #ffd166; a tight tolerance still rejects the unchanged text colour.
        assert not _near(QColor(theme.text), QColor(theme.changed))
        gold_pixels = [x for x in range(image.width()) for y in range(image.height())
                       if _near(image.pixelColor(x, y), QColor(theme.changed))]
        char_width = option.fontMetrics.horizontalAdvance("0")
        assert gold_pixels
        assert min(gold_pixels) >= 3 * char_width
        assert max(gold_pixels) < 6 * char_width

        win.filter_id.setText("20000000")
        assert proxy.rowCount() == 2
        win.filter_id.setText("7DF")
        assert [proxy.index(i, 2).data() for i in range(proxy.rowCount())] == ["7DF"]
        win.filter_id.clear()
        assert proxy.rowCount() == win.trace.rowCount()
        win.filter_id.setText("7DF")
        win.fixed_btn.click()
        assert proxy.columnCount() == 10
        win._inbox.extend([CanRx(CanFrame(0x7DF, b"\x01")),
                           CanRx(CanFrame(0x7DF, b"\x02"))])
        win._drain()
        assert proxy.rowCount() == 1
        assert proxy.index(0, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == (0,)
        assert proxy.index(0, COUNT_COLUMN).data() == "2"
    finally:
        win.close()


@pytest.mark.parametrize("fixed", [False, True])
def test_large_trace_batches(app, fixed):
    model = TraceModel()
    model.set_fixed(fixed)
    filtered = TraceFilter(model)
    filtered.set_can_id(0x123)
    model.set_color_changes(True)
    for batch in range(50):
        model.add_frames([(CanFrame(i % 1024, bytes([batch])), False) for i in range(2_000)])
    assert model.rowCount() == (1024 if fixed else 50_000)
    assert filtered.rowCount() == (1 if fixed else 50)
    assert filtered.index(0, 2).data() == "123"


@pytest.mark.parametrize("fixed", [False, True])
def test_last_byte_of_64_byte_fd_frame(app, fixed):
    model = TraceModel()
    model.set_fixed(fixed)
    model.set_color_changes(True)
    proxy = TraceFilter(model)
    model.add_frames([(CanFdFrame(0x123, bytes(64)), False),
                      (CanFdFrame(0x123, bytes(63) + b"\xff"), False)])
    assert proxy.index(proxy.rowCount() - 1, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == (63,)


@pytest.mark.parametrize(("frame", "expected"), [
    (CanFrame(0x123, bytes.fromhex("01 4B 4F 53 54 43 4C 5F")), ".KOSTCL_"),
    (CanFrame(0x123, b" <&>!~ "), " <&>!~ "),
    (CanFrame(0x123, bytes.fromhex("00 09 0A 1F 20 7E 7F FF")), ".... ~.."),
    (CanFrame(0x123), ""),
    (CanFrame(0x123, remote=True, dlc=8), ""),
    (CanFdFrame(0x123, bytes(range(32, 96))), "".join(map(chr, range(32, 96)))),
    (CanFdFrame(0x123, b"A\xff" * 32), "A." * 32),
    (CanFdFrame(0x123), ""),
])
def test_ascii_conversion(app, frame, expected):
    trace = TraceModel()
    trace.add_frames([(frame, False)])
    index = trace.index(0, ASCII_COLUMN)
    assert index.data() == expected
    assert len(index.data()) == len(frame.data)
    if frame.data == b" <&>!~ ":
        assert index.data(Qt.ItemDataRole.ToolTipRole) == "<pre> &lt;&amp;&gt;!~ </pre>"


@pytest.mark.parametrize("fixed", [False, True])
def test_ascii_updates_with_trace_payload_and_filter(app, fixed):
    trace = TraceModel()
    trace.set_fixed(fixed)
    trace.set_color_changes(True)
    proxy = TraceFilter(trace)
    proxy.set_can_id(0x123)
    headers = [proxy.headerData(col, Qt.Orientation.Horizontal)
               for col in range(proxy.columnCount())]
    assert headers[DATA_COLUMN:DESCRIPTION_COLUMN + 1] == ["Data", "ASCII", "Decimal", "Description"]

    trace.add_frames([(CanFrame(0x123, b" A"), False), (CanFrame(0x456, b"hidden"), False)])
    assert proxy.index(0, ASCII_COLUMN).data() == " A"
    assert proxy.setData(proxy.index(0, DESCRIPTION_COLUMN), "Pierwsza ramka")
    trace.add_frames([(CanFrame(0x123, b"B "), False)])
    assert [proxy.index(row, ASCII_COLUMN).data() for row in range(proxy.rowCount())] == (
        ["B "] if fixed else [" A", "B "])
    last = proxy.rowCount() - 1
    assert proxy.index(last, DATA_COLUMN).data(CHANGED_BYTES_ROLE) == (0, 1)
    assert proxy.index(last, DESCRIPTION_COLUMN).data() == ""


@pytest.mark.parametrize("fixed", [False, True])
def test_decimal_classic_fd_and_empty_payload(app, fixed):
    model = TraceModel()
    model.set_fixed(fixed)
    model.add_frames([(CanFrame(0x123, bytes([0, 9, 127, 128, 255])), False)])
    assert model.index(0, DECIMAL_COLUMN).data() == "0 9 127 128 255"
    model.add_frames([(CanFrame(0x123, remote=True, dlc=8), False)])
    assert model.index(model.rowCount() - 1, DECIMAL_COLUMN).data() == ""
    data = bytes(range(192, 256))
    model.add_frames([(CanFdFrame(0x123, data), False)])
    expected = " ".join(map(str, data))
    index = model.index(model.rowCount() - 1, DECIMAL_COLUMN)
    assert index.data() == expected
    assert index.data(Qt.ItemDataRole.ToolTipRole) == f"<pre>{expected}</pre>"
