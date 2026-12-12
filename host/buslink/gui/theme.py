"""Fusion palette and shared colors for the BusLink interface."""
from dataclasses import dataclass

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from ..protocol import CanState
from .can_config import DEFAULT_THEME


@dataclass(frozen=True)
class Theme:
    base: str
    window: str
    alternate: str
    text: str
    muted: str
    disabled: str
    button: str
    header: str
    border: str
    grid: str
    indicator: str
    accent: str
    on_accent: str
    selection: str
    on_selection: str
    connected: str
    on_connected: str
    warning: str
    passive: str
    error: str
    tx: str
    changed: str
    changed_selected: str

    def state_color(self, state: CanState) -> str:
        return {
            CanState.ERROR_ACTIVE: self.connected,
            CanState.ERROR_WARNING: self.warning,
            CanState.ERROR_PASSIVE: self.passive,
            CanState.BUS_OFF: self.error,
        }[state]


THEMES = {
    "dark": Theme(
        base="#0d1117", window="#161b22", alternate="#12171e", text="#d0d7de",
        muted="#9aa4ad", disabled="#717b86", button="#2d333b", header="#1c2128",
        border="#3d444d", grid="#262c33", indicator="#737e8b", accent="#2bb3a3",
        on_accent="#0d1117", selection="#1f6f66", on_selection="#ffffff",
        connected="#2ea043", on_connected="#0d1117", warning="#d29922",
        passive="#db6d28", error="#f85149", tx="#7cc4ff",
        changed="#ffd166", changed_selected="#ffd166",
    ),
    "light": Theme(
        base="#ffffff", window="#f3f6f8", alternate="#f5f8fa", text="#18232d",
        muted="#465969", disabled="#677785", button="#e8eef2", header="#e6edf2",
        border="#aebbc5", grid="#d8e1e8", indicator="#667b8a", accent="#11665c",
        on_accent="#ffffff", selection="#14665e", on_selection="#ffffff",
        connected="#1b7136", on_connected="#ffffff", warning="#775000",
        passive="#913b13", error="#ac2425", tx="#17569b",
        changed="#795000", changed_selected="#ffe08a",
    ),
}


def _stylesheet(theme: Theme) -> str:
    return f"""
QToolBar {{ spacing: 6px; padding: 4px; border: none; }}
QToolBar QLabel {{ color: {theme.muted}; }}
QPushButton, QToolButton#theme-toggle {{
    border-radius: 4px; background: {theme.button}; border: 1px solid {theme.border};
}}
QPushButton {{ padding: 4px 12px; }}
QPushButton:hover, QToolButton#theme-toggle:hover {{ border-color: {theme.accent}; }}
QPushButton:checked {{ background: {theme.accent}; color: {theme.on_accent}; border-color: {theme.accent}; }}
QPushButton:disabled {{ color: {theme.disabled}; }}
QPushButton#connect:checked {{
    background: {theme.connected}; border-color: {theme.connected}; color: {theme.on_connected};
}}
QTableView, QTableWidget {{
    gridline-color: {theme.grid}; selection-background-color: {theme.selection};
    selection-color: {theme.on_selection};
}}
QHeaderView::section {{ background: {theme.header}; color: {theme.muted}; padding: 4px; border: none;
                        border-right: 1px solid {theme.grid}; }}
QTabBar::tab {{ padding: 6px 18px; }}
QTabBar::tab:selected {{ color: {theme.accent}; border-bottom: 2px solid {theme.accent}; }}
QGroupBox {{ border: 1px solid {theme.border}; border-radius: 6px; margin-top: 14px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {theme.muted}; }}
QStatusBar QLabel {{ padding: 0 8px; }}
QLabel#problem {{ color: {theme.error}; }}
QTableView::indicator, QCheckBox::indicator {{ width: 13px; height: 13px;
    border: 1px solid {theme.indicator}; border-radius: 3px; background: {theme.base}; }}
QTableView::indicator:checked, QCheckBox::indicator:checked {{
    background: {theme.accent}; border-color: {theme.accent};
}}
"""


def apply_theme(app: QApplication, name: str = DEFAULT_THEME) -> None:
    previous = app.property("buslinkTheme")
    if previous == name:
        return
    if previous is None:
        app.setStyle("Fusion")
        for family in ("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"):
            if family in QFontDatabase.families():
                app.setFont(QFont(family, 9))
                break
    theme = THEMES[name]
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, color in {
        roles.Window: theme.window, roles.WindowText: theme.text, roles.Base: theme.base,
        roles.AlternateBase: theme.alternate, roles.Text: theme.text, roles.Button: theme.button,
        roles.ButtonText: theme.text, roles.Highlight: theme.selection,
        roles.HighlightedText: theme.on_selection, roles.ToolTipBase: theme.window,
        roles.ToolTipText: theme.text, roles.PlaceholderText: theme.muted, roles.Light: theme.header,
        roles.Midlight: theme.grid, roles.Mid: theme.border, roles.Dark: theme.indicator,
        roles.Shadow: theme.border, roles.Link: theme.tx,
    }.items():
        palette.setColor(role, QColor(color))
    for role in (roles.Text, roles.ButtonText, roles.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(theme.disabled))
    app.setPalette(palette)
    app.setStyleSheet(_stylesheet(theme))
    app.setProperty("buslinkTheme", name)


def toggle_icon(name: str) -> QIcon:
    theme = THEMES[name]
    if name == "dark":
        figure = '<circle cx="12" cy="12" r="4"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3' \
                 'M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/>'
    else:
        figure = '<path d="M20.9 15.1A9 9 0 0 1 8.9 3.1a9 9 0 1 0 12 12Z"/>'
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
           f'<g fill="none" stroke="{theme.text}" stroke-width="1.8" stroke-linecap="round"'
           f' stroke-linejoin="round">{figure}</g></svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("ascii")))
    pixmap = QPixmap(36, 36)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def mono_font() -> QFont:
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    for family in ("Cascadia Mono", "Consolas", "JetBrains Mono"):
        if family in QFontDatabase.families():
            font = QFont(family)
            break
    font.setPointSize(10)
    return font
