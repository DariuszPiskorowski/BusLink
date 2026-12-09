"""BusLink look: dark Fusion palette with a teal accent."""
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#2bb3a3"

STYLESHEET = f"""
QToolBar {{ spacing: 6px; padding: 4px; border: none; }}
QToolBar QLabel {{ color: #9aa4ad; }}
QPushButton {{ padding: 4px 12px; border-radius: 4px; background: #2d333b; border: 1px solid #3d444d; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:checked {{ background: {ACCENT}; color: #0d1117; border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #5c6370; }}
QPushButton#connect:checked {{ background: #2ea043; border-color: #2ea043; color: white; }}
QTableView, QTableWidget {{ gridline-color: #262c33; selection-background-color: #1f6f66; }}
QHeaderView::section {{ background: #1c2128; color: #9aa4ad; padding: 4px; border: none;
                        border-right: 1px solid #262c33; }}
QTabBar::tab {{ padding: 6px 18px; }}
QTabBar::tab:selected {{ color: {ACCENT}; border-bottom: 2px solid {ACCENT}; }}
QGroupBox {{ border: 1px solid #30363d; border-radius: 6px; margin-top: 14px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: #9aa4ad; }}
QStatusBar QLabel {{ padding: 0 8px; }}
QTableView::indicator, QCheckBox::indicator {{ width: 13px; height: 13px; border: 1px solid #57606a;
                                            border-radius: 3px; background: #0d1117; }}
QTableView::indicator:checked, QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    for family in ("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"):
        if family in QFontDatabase.families():
            app.setFont(QFont(family, 9))
            break
    pal = QPalette()
    base, window, text = QColor("#0d1117"), QColor("#161b22"), QColor("#d0d7de")
    pal.setColor(QPalette.ColorRole.Window, window)
    pal.setColor(QPalette.ColorRole.WindowText, text)
    pal.setColor(QPalette.ColorRole.Base, base)
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#12171e"))
    pal.setColor(QPalette.ColorRole.Text, text)
    pal.setColor(QPalette.ColorRole.Button, QColor("#21262d"))
    pal.setColor(QPalette.ColorRole.ButtonText, text)
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#1f6f66"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, window)
    pal.setColor(QPalette.ColorRole.ToolTipText, text)
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#6e7681"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#5c6370"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#5c6370"))
    app.setPalette(pal)
    app.setStyleSheet(STYLESHEET)


def mono_font() -> QFont:
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    for family in ("Cascadia Mono", "Consolas", "JetBrains Mono"):
        if family in QFontDatabase.families():
            font = QFont(family)
            break
    font.setPointSize(10)
    return font
