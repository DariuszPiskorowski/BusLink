"""Edit a named CAN FD profile without opening the CAN device."""
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout,
                               QGroupBox, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox)

from ..fd_profile import FDProfile, Timing
from ..protocol import CAN_BITRATES


class ProfileDialog(QDialog):
    def __init__(self, source: FDProfile, profiles: dict, parent):
        super().__init__(parent)
        self.setWindowTitle("CAN FD profile")
        self.profiles = profiles
        self.original = source.name if profiles.get(source.name) == source else None
        self.result_profile = None
        form = QFormLayout(self)
        self.name = QLineEdit(self.original or "")
        self.name.setPlaceholderText("Name for a new profile")
        self.name.setMaxLength(60)
        form.addRow("Name", self.name)
        self.rate = QComboBox()
        for rate in CAN_BITRATES:
            self.rate.addItem(str(rate), rate)
        self.rate.setCurrentIndex(self.rate.findData(source.bitrate))
        form.addRow("Nominal (bit/s)", self.rate)
        self.data_rate = QSpinBox()
        self.data_rate.setRange(10_000, 8_000_000)
        self.data_rate.setSingleStep(100_000)
        self.data_rate.setValue(source.data_bitrate)
        form.addRow("Data (bit/s)", self.data_rate)
        self.manual = QGroupBox("Manual timing")
        self.manual.setCheckable(True)
        grid = QGridLayout(self.manual)
        for col, title in enumerate(("Phase", "TQ (ns)", "Prop", "Phase 1", "Phase 2", "SJW", "Sample")):
            grid.addWidget(QLabel(title), 0, col)
        self.rows = []
        for i, (title, timing) in enumerate((("Nominal", source.nominal or Timing(125, 6, 6, 3, 3)),
                                              ("Data", source.data or Timing(50, 13, 14, 12, 12))), 1):
            grid.addWidget(QLabel(title), i, 0)
            fields = []
            for col, value in enumerate(timing.values(), 1):
                field = QSpinBox()
                field.setRange(1, 100_000 if col == 1 else 256)
                field.setValue(value)
                grid.addWidget(field, i, col)
                fields.append(field)
            sample = QLabel()
            grid.addWidget(sample, i, 6)
            self.rows.append((fields, sample))
            for field in fields:
                field.valueChanged.connect(self.update_samples)
        self.update_samples()
        self.manual.setChecked(source.nominal is not None)
        form.addRow(self.manual)
        form.addRow(QLabel("Clear Manual timing to let Linux choose the segments."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        if self.original:
            delete = QPushButton("Delete")
            delete.clicked.connect(self.delete)
            buttons.addButton(delete, QDialogButtonBox.ButtonRole.DestructiveRole)
            form.addRow(QLabel("Change the name to copy the profile and its TX frames."))
        form.addRow(buttons)

    def update_samples(self):
        for fields, label in self.rows:
            _, prop, phase1, phase2, _ = (f.value() for f in fields)
            label.setText(f"{100 * (1 + prop + phase1) / (1 + prop + phase1 + phase2):.2f}%")

    def delete(self):
        if QMessageBox.question(self, "CAN FD", f"Delete {self.original} and its TX frames?") == QMessageBox.StandardButton.Yes:
            self.accept()

    def save(self):
        name = self.name.text().strip()
        try:
            if name in self.profiles and name != self.original:
                raise ValueError("This name is already in use")
            timings = [Timing(*(f.value() for f in fields)) for fields, _ in self.rows]
            self.result_profile = FDProfile(name, self.rate.currentData(), self.data_rate.value(),
                                            *(timings if self.manual.isChecked() else ()))
        except ValueError as exc:
            QMessageBox.warning(self, "CAN FD", str(exc))
            return
        self.accept()
