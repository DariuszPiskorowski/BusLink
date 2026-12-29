"""Browse a DID library, edit descriptions and export it as text."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .did_library import entry_data, load_library, update_descriptions, write_library_text
from .theme import mono_font
from .trace import ASCII_TRANSLATION

COLUMNS = ("DID", "Description", "Length", "Response HEX", "ASCII")
DID, DESCRIPTION, LENGTH, HEX, ASCII = range(len(COLUMNS))
PREVIEW_BYTES = 64


class DidLibraryDialog(QDialog):
    def __init__(self, path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.path = path
        self.setWindowTitle(f"DID library · {path.name}")
        self.info = QLabel()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by DID, description or value")
        self.search.textChanged.connect(self._filter)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.itemChanged.connect(self._edited)
        self.save_button = QPushButton("Save descriptions")
        self.save_button.clicked.connect(self.save)
        export = QPushButton("Export TXT…")
        export.clicked.connect(self.export_text)
        reload_button = QPushButton("Reload")
        reload_button.clicked.connect(self.reload)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        buttons = QHBoxLayout()
        for button in (self.save_button, export, reload_button):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.info)
        layout.addWidget(self.search)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        self.resize(1000, 650)
        self.edited: dict[int, str] = {}
        self.reload()

    def reload(self) -> None:
        if self.edited and not self._confirm("Discard unsaved description changes?"):
            return
        self.data = load_library(self.path)
        self.edited = {}
        address = self.data["address"]
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.data["dids"]))
        mono = mono_font()
        for row, entry in enumerate(self.data["dids"]):
            value = entry_data(entry)
            hex_text = ascii_text = length = ""
            if value is not None:
                length = str(len(value))
                hex_text = value[:PREVIEW_BYTES].hex(" ").upper()
                ascii_text = value[:PREVIEW_BYTES].translate(ASCII_TRANSLATION).decode("ascii")
                if len(value) > PREVIEW_BYTES:
                    hex_text += " …"
                    ascii_text += " …"
            for column, text in ((DID, entry["did"]), (DESCRIPTION, entry.get("description", "")),
                                 (LENGTH, length), (HEX, hex_text), (ASCII, ascii_text)):
                item = QTableWidgetItem(text)
                if column != DESCRIPTION:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column in (DID, HEX, ASCII):
                    item.setFont(mono)
                if column == HEX and value is not None:
                    item.setToolTip(value.hex(" ").upper())
                self.table.setItem(row, column, item)
        self.table.blockSignals(False)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(DESCRIPTION, max(self.table.columnWidth(DESCRIPTION), 260))
        self.table.setColumnWidth(HEX, min(self.table.columnWidth(HEX), 420))
        missing = sum(1 for entry in self.data["dids"] if "response" not in entry)
        self.info.setText(f"{len(self.data['dids'])} DIDs · TX {address['tx_id']} → RX {address['rx_id']} · "
                          f"{address['channel']} · {self.path}"
                          + (f" · {missing} without stored value (re-read them with a sweep in "
                             "\"Only DIDs in library\" mode)" if missing else ""))
        self._filter(self.search.text())
        self._update_title()

    def _edited(self, item: QTableWidgetItem) -> None:
        if item.column() == DESCRIPTION:
            did = int(self.table.item(item.row(), DID).text(), 16)
            self.edited[did] = item.text().strip()
            self._update_title()

    def _update_title(self) -> None:
        self.save_button.setEnabled(bool(self.edited))
        self.setWindowTitle(f"DID library · {self.path.name}" + (" *" if self.edited else ""))

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for row in range(self.table.rowCount()):
            cells = (self.table.item(row, column) for column in (DID, DESCRIPTION, HEX, ASCII))
            visible = not needle or any(needle in cell.text().lower() for cell in cells)
            self.table.setRowHidden(row, not visible)

    def save(self) -> bool:
        if not self.edited:
            return True
        try:
            update_descriptions(self.path, self.edited)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "DID library", f"Could not save: {exc}")
            return False
        self.edited = {}
        self.reload()
        return True

    def export_text(self) -> None:
        if self.edited and not self.save():
            return
        default = str(self.path.with_suffix(".txt"))
        path, _ = QFileDialog.getSaveFileName(self, "Export DID library", default, "Text (*.txt)")
        if not path:
            return
        try:
            if Path(path).suffix.lower() != ".txt":
                path += ".txt"
            with open(path, "w", encoding="utf-8") as output:
                write_library_text(load_library(self.path), output)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "DID library", f"Could not export: {exc}")
            return
        self.info.setText(f"Exported {len(self.data['dids'])} DIDs to {path}")

    def _confirm(self, question: str) -> bool:
        answer = QMessageBox.question(self, "DID library", question)
        return answer == QMessageBox.StandardButton.Yes

    def _may_close(self) -> bool:
        if not self.edited:
            return True
        answer = QMessageBox.question(
            self, "DID library", "Save description changes?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    def reject(self) -> None:  # Close button and Esc
        if self._may_close():
            super().reject()

    def closeEvent(self, event) -> None:  # window manager close
        if self._may_close():
            event.accept()
        else:
            event.ignore()
