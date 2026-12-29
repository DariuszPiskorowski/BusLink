"""Create, edit, duplicate or delete a named classic CAN profile without opening the device."""
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton)

from ..fd_profile import CanProfile
from ..protocol import CAN_BITRATES

CREATE, CREATE_FROM_CURRENT, UPDATE, DUPLICATE, DELETE = ("create", "create-from-current", "update",
                                                         "duplicate", "delete")


def format_bitrate(rate: int) -> str:
    return f"{rate / 1e6:g} Mbit/s" if rate >= 1_000_000 else f"{rate / 1000:g} kbit/s"


class CanProfileDialog(QDialog):
    """Without a source profile the dialog creates one; otherwise it edits the selected profile.

    The caller applies ``action`` and ``result_profile``. Transmit rows belong to the profile:
    a rename keeps them, a duplicate copies them and a new profile starts empty (or with a copy
    of the current list). Cyclic rows are never started by switching profiles.
    """

    def __init__(self, source: CanProfile | None, profiles: dict, bitrate: int, parent):
        super().__init__(parent)
        self.setWindowTitle("CAN profile")
        self.profiles = profiles
        self.original = source.name if source is not None and profiles.get(source.name) == source else None
        self.action = None
        self.result_profile = None
        form = QFormLayout(self)
        self.name = QLineEdit(self.original or "")
        self.name.setPlaceholderText("Name for a new profile")
        self.name.setMaxLength(60)
        form.addRow("Name", self.name)
        self.rate = QComboBox()
        for rate in CAN_BITRATES:
            self.rate.addItem(format_bitrate(rate), rate)
        self.rate.setCurrentIndex(max(0, self.rate.findData(source.bitrate if self.original else bitrate)))
        form.addRow("Bit rate", self.rate)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        if self.original:
            form.addRow(QLabel("Save keeps this profile's TX frames. Duplicate copies them under a new name."))
            self.save_button = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
            self.save_button.clicked.connect(lambda: self.finish(UPDATE))
            self.duplicate_button = QPushButton("Duplicate")
            self.duplicate_button.clicked.connect(lambda: self.finish(DUPLICATE))
            buttons.addButton(self.duplicate_button, QDialogButtonBox.ButtonRole.ActionRole)
            self.delete_button = QPushButton("Delete")
            self.delete_button.clicked.connect(self.delete)
            buttons.addButton(self.delete_button, QDialogButtonBox.ButtonRole.DestructiveRole)
        else:
            form.addRow(QLabel("A new profile has its own bit rate and TX frames."))
            self.save_button = buttons.addButton("Create empty", QDialogButtonBox.ButtonRole.AcceptRole)
            self.save_button.clicked.connect(lambda: self.finish(CREATE))
            self.duplicate_button = QPushButton("Create from current TX frames")
            self.duplicate_button.clicked.connect(lambda: self.finish(CREATE_FROM_CURRENT))
            buttons.addButton(self.duplicate_button, QDialogButtonBox.ButtonRole.ActionRole)
        form.addRow(buttons)

    def delete(self) -> None:
        if QMessageBox.question(self, "CAN profile",
                                f"Delete {self.original} and its TX frames?") == QMessageBox.StandardButton.Yes:
            self.action = DELETE
            self.accept()

    def finish(self, action: str) -> None:
        name = self.name.text().strip()
        try:
            taken = name in self.profiles and (action != UPDATE or name != self.original)
            if taken:
                raise ValueError("This name is already in use" if action != DUPLICATE
                                 else "Enter a new name for the copy")
            profile = CanProfile(name, self.rate.currentData())
        except ValueError as exc:
            QMessageBox.warning(self, "CAN profile", str(exc))
            return
        self.action, self.result_profile = action, profile
        self.accept()
