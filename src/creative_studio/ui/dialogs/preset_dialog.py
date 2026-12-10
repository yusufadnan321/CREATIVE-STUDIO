"""Export presets: an editor for one preset and a manager for the list.

A preset is an aspect ratio (9:16, 16:9, 1:1, 4:5) + resolution (shorter side) +
frame rate + fit + default quality. Built-in presets are read-only; *Duplicate* makes
an editable copy. Modal prompts are small methods so tests can replace them.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from creative_studio.core.export_presets import (
    ASPECT_RATIOS,
    MAX_SHORT_SIDE,
    MIN_SHORT_SIDE,
    RESOLUTIONS,
    ExportPreset,
)
from creative_studio.core.output import FRAME_RATES, MAX_FPS, MIN_FPS, FitMode
from creative_studio.errors import CreativeStudioError
from creative_studio.media.render import QUALITIES


class PresetEditor(QDialog):
    def __init__(self, preset: ExportPreset, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export Preset")
        self.setMinimumWidth(480)
        self._preset = preset

        self.name = QLineEdit(preset.name, self)
        self.name.setObjectName("presetName")
        self.name.textChanged.connect(self._sync)

        self.aspect = QComboBox(self)
        self.aspect.setObjectName("aspectCombo")
        for key, (label, _, _) in ASPECT_RATIOS.items():
            self.aspect.addItem(label, key)
        self.aspect.setCurrentIndex(self.aspect.findData(preset.aspect))

        self.short_side = QSpinBox(self)
        self.short_side.setObjectName("shortSideBox")
        self.short_side.setRange(MIN_SHORT_SIDE, MAX_SHORT_SIDE)
        self.short_side.setSingleStep(2)
        self.short_side.setSuffix(" px")
        self.short_side.setValue(preset.short_side)
        self.short_side.setToolTip("Length of the shorter side of the frame, e.g. 1080 → 1080×1920 for 9:16.")
        self.resolution = QComboBox(self)
        self.resolution.setObjectName("resolutionCombo")
        self.resolution.addItem("Common sizes…", None)
        for value in RESOLUTIONS:
            self.resolution.addItem(f"{value}p", value)
        self.resolution.activated.connect(self._pick_resolution)
        res_row = QHBoxLayout()
        res_row.addWidget(self.short_side)
        res_row.addWidget(self.resolution)
        res_row.addStretch(1)

        self.fps = QDoubleSpinBox(self)
        self.fps.setObjectName("presetFps")
        self.fps.setRange(MIN_FPS, MAX_FPS)
        self.fps.setDecimals(3)
        self.fps.setSuffix(" fps")
        self.fps.setValue(preset.fps)
        self.fps_preset = QComboBox(self)
        self.fps_preset.addItem("Common rates…", None)
        for rate in (*FRAME_RATES, 29.97, 23.976):
            self.fps_preset.addItem(f"{rate:g} fps", rate)
        self.fps_preset.activated.connect(self._pick_fps)
        fps_row = QHBoxLayout()
        fps_row.addWidget(self.fps)
        fps_row.addWidget(self.fps_preset)
        fps_row.addStretch(1)

        self.fit = QComboBox(self)
        self.fit.setObjectName("presetFit")
        for mode in FitMode:
            self.fit.addItem(mode.label, mode)
        self.fit.setCurrentIndex(self.fit.findData(preset.fit))

        self.quality = QComboBox(self)
        self.quality.setObjectName("presetQuality")
        for q in QUALITIES:
            self.quality.addItem(q.label, q.key)
        self.quality.setCurrentIndex(self.quality.findData(preset.quality))

        self.summary = QLabel(self)
        self.summary.setObjectName("presetSummary")
        form = QFormLayout()
        form.addRow("Name:", self.name)
        form.addRow("Aspect ratio:", self.aspect)
        form.addRow("Resolution:", res_row)
        form.addRow("Frame rate:", fps_row)
        form.addRow("Fit footage:", self.fit)
        form.addRow("Default quality:", self.quality)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
                                        self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.summary)
        layout.addWidget(self.buttons)
        for signal in (self.aspect.currentIndexChanged, self.short_side.valueChanged, self.fps.valueChanged,
                       self.fit.currentIndexChanged):
            signal.connect(self._sync)
        self._sync()

    def _pick_resolution(self, index: int) -> None:
        value = self.resolution.itemData(index)
        if value is not None:
            self.short_side.setValue(value)
        self.resolution.setCurrentIndex(0)

    def _pick_fps(self, index: int) -> None:
        rate = self.fps_preset.itemData(index)
        if rate is not None:
            self.fps.setValue(rate)
        self.fps_preset.setCurrentIndex(0)

    def _sync(self) -> None:
        ok = bool(self.name.text().strip())
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)
        self.summary.setText(self.result_preset().describe() if ok else "Enter a name for the preset.")

    def result_preset(self) -> ExportPreset:
        return ExportPreset(self.name.text(), self.aspect.currentData(), self.short_side.value(),
                            self.fps.value(), self.fit.currentData(), self.quality.currentData(),
                            builtin=False, id=self._preset.id)


class PresetManagerDialog(QDialog):
    """List of presets: New, Duplicate, Edit, Delete (user presets only)."""

    def __init__(self, review, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.review = review
        self.setWindowTitle("Export Presets")
        self.setMinimumSize(560, 360)
        self.list = QListWidget(self)
        self.list.setObjectName("presetList")
        self.list.currentRowChanged.connect(self._update_buttons)
        self.list.itemDoubleClicked.connect(lambda _item: self.edit_selected())
        self.new_button = QPushButton("New…", self)
        self.duplicate_button = QPushButton("Duplicate…", self)
        self.edit_button = QPushButton("Edit…", self)
        self.delete_button = QPushButton("Delete", self)
        self.new_button.clicked.connect(self.new_preset)
        self.duplicate_button.clicked.connect(self.duplicate_selected)
        self.edit_button.clicked.connect(self.edit_selected)
        self.delete_button.clicked.connect(self.delete_selected)
        side = QVBoxLayout()
        for b in (self.new_button, self.duplicate_button, self.edit_button, self.delete_button):
            side.addWidget(b)
        side.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        row.addLayout(side)
        note = QLabel("Built-in presets cannot be changed — duplicate one to make your own version.", self)
        note.setWordWrap(True)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        close.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(row, 1)
        layout.addWidget(note)
        layout.addWidget(close)
        self.refresh()

    # ----------------------------------------------------------- list
    def refresh(self, select_id: str | None = None) -> None:
        current = select_id or (self.selected().id if self.selected() else None)
        self.list.clear()
        for preset in self.review.presets():
            label = preset.name + ("  (built-in)" if preset.builtin else "")
            item = QListWidgetItem(f"{label}\n    {preset.describe()}")
            item.setData(Qt.ItemDataRole.UserRole, preset.id)
            self.list.addItem(item)
            if preset.id == current:
                self.list.setCurrentItem(item)
        if self.list.currentRow() < 0 and self.list.count():
            self.list.setCurrentRow(0)
        self._update_buttons()

    def selected(self) -> ExportPreset | None:
        item = self.list.currentItem()
        return self.review.preset(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def select(self, preset_id: str) -> None:
        self.refresh(select_id=preset_id)

    def _update_buttons(self, *_args) -> None:
        preset = self.selected()
        self.duplicate_button.setEnabled(preset is not None)
        editable = preset is not None and not preset.builtin
        self.edit_button.setEnabled(editable)
        self.delete_button.setEnabled(editable)

    # ---------------------------------------------------------- actions
    def new_preset(self) -> ExportPreset | None:
        return self._edit_and_save(ExportPreset("My preset"))

    def duplicate_selected(self) -> ExportPreset | None:
        preset = self.selected()
        return self._edit_and_save(preset.copy_as(f"{preset.name} (copy)")) if preset else None

    def edit_selected(self) -> ExportPreset | None:
        preset = self.selected()
        if preset is None or preset.builtin:
            return None
        return self._edit_and_save(preset)

    def delete_selected(self) -> bool:
        preset = self.selected()
        if preset is None or preset.builtin or not self.confirm_delete(preset):
            return False
        try:
            self.review.delete_preset(preset.id)
        except CreativeStudioError as exc:
            self.show_error(exc.user_message)
            return False
        self.refresh()
        return True

    def _edit_and_save(self, preset: ExportPreset) -> ExportPreset | None:
        editor = PresetEditor(preset, self)
        if not self.exec_editor(editor):
            return None
        try:
            saved = self.review.save_preset(editor.result_preset())
        except CreativeStudioError as exc:
            self.show_error(exc.user_message)
            return None
        self.refresh(select_id=saved.id)
        return saved

    # ------------------------------------------- prompts (replaced in tests)
    def exec_editor(self, editor: PresetEditor) -> bool:
        return editor.exec() == QDialog.DialogCode.Accepted

    def confirm_delete(self, preset: ExportPreset) -> bool:
        answer = QMessageBox.question(self, "Delete preset?", f"Delete the preset “{preset.name}”?\n\n"
                                      "Videos exported with it are not affected.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def show_error(self, text: str) -> None:
        QMessageBox.warning(self, "Export Presets", text)
