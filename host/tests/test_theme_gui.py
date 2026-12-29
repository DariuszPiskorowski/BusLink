import json
import os
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabWidget

from buslink.gui.app import MainWindow
from buslink.gui.can_config import CanConfig, SCHEMA_VERSION
from buslink.gui.theme import THEMES


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_dark_light_dark_updates_palette_and_corner_icon(app, tmp_path):
    with patch("buslink.gui.app.available_channels", return_value=[]):
        win = MainWindow(tmp_path / "can.json")
    try:
        win.show()
        app.processEvents()
        tabs = win.findChild(QTabWidget)
        assert tabs.cornerWidget(Qt.Corner.TopRightCorner) is win.theme_button
        assert win.theme_button.isVisible()
        tab_geometry = tabs.tabBar().geometry()
        dark_icon = win.theme_button.icon().pixmap(18, 18).toImage()
        assert win.theme_button.accessibleName() == "Switch to Light theme"

        win.filter_id.setText("invalid")
        for name, next_name in (("light", "Dark"), ("dark", "Light")):
            QTest.mouseClick(win.theme_button, Qt.MouseButton.LeftButton)
            app.processEvents()
            theme = THEMES[name]
            assert win.theme_button.accessibleName() == f"Switch to {next_name} theme"
            assert app.palette().color(QPalette.ColorRole.Base) == QColor(theme.base)
            assert win.trace_view.palette().color(QPalette.ColorRole.Base) == QColor(theme.base)
            assert win.transmit.table.palette().color(QPalette.ColorRole.Text) == QColor(theme.text)
            assert win.port.palette().color(QPalette.ColorRole.Text) == QColor(theme.text)
            assert theme.error in win.filter_id.styleSheet()
            icon = win.theme_button.icon().pixmap(18, 18).toImage()
            assert (icon == dark_icon) == (name == "dark")
            assert tabs.tabBar().geometry() == tab_geometry
        assert win.filter_id.text() == "invalid"
    finally:
        win.close()


@pytest.mark.parametrize("version", [1, SCHEMA_VERSION])
def test_defaults_and_restores_theme_in_existing_can_json(app, tmp_path, version):
    path = tmp_path / "can.json"
    old = {"version": version, "tx_frames": [], "trace_descriptions": []}
    if version == SCHEMA_VERSION:
        old["legacy_trace_descriptions"] = []
    path.write_text(json.dumps(old), encoding="utf-8")
    with patch("buslink.gui.app.available_channels", return_value=[]):
        first = MainWindow(path)
        try:
            assert first._can_config.theme == "dark"
            assert app.palette().color(QPalette.ColorRole.Window) == QColor(THEMES["dark"].window)
            first.theme_button.click()
            QTest.qWait(400)
            assert CanConfig(path).theme == "light"
        finally:
            first.close()
        restarted = MainWindow(path)
        try:
            assert restarted._can_config.theme == "light"
            assert restarted.theme_button.accessibleName() == "Switch to Dark theme"
            assert app.palette().color(QPalette.ColorRole.Window) == QColor(THEMES["light"].window)
            assert json.loads(path.read_text(encoding="utf-8"))["version"] == SCHEMA_VERSION
        finally:
            restarted.close()
