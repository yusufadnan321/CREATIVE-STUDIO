"""Project settings: output format (size, frame rate, fit) and editing defaults."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from creative_studio.core.output import (
    FRAME_RATES,
    MAX_FPS,
    MAX_SIZE,
    MIN_FPS,
    MIN_SIZE,
    PRESETS,
    FitMode,
    OutputProfile,
    ProjectSettings,
)
from creative_studio.core.timeline import MAX_IMAGE_DURATION, MIN_CLIP_DURATION

CUSTOM = "Custom size"


class ProjectSettingsDialog(QDialog):
    def __init__(self, settings: ProjectSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Project Settings")
        self.setMinimumWidth(520)
        out = settings.output

        self.preset = QComboBox(self)
        self.preset.setObjectName("presetCombo")
        for preset in PRESETS:
            self.preset.addItem(preset.name, (preset.width, preset.height))
        self.preset.addItem(CUSTOM, None)
        self.width_box = self._size_box(out.width, "widthBox")
        self.height_box = self._size_box(out.height, "heightBox")
        size_row = QHBoxLayout()
        size_row.addWidget(self.width_box)
        size_row.addWidget(QLabel("×", self))
        size_row.addWidget(self.height_box)
        size_row.addStretch(1)

        self.fps = QDoubleSpinBox(self)
        self.fps.setObjectName("fpsBox")
        self.fps.setRange(MIN_FPS, MAX_FPS)
        self.fps.setDecimals(3)
        self.fps.setValue(out.fps)
        self.fps.setSuffix(" fps")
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
        self.fit.setObjectName("fitCombo")
        for mode in FitMode:
            self.fit.addItem(mode.label, mode)
        self.fit.setCurrentIndex(self.fit.findData(out.fit))

        self.image_duration = QDoubleSpinBox(self)
        self.image_duration.setObjectName("imageDurationBox")
        self.image_duration.setRange(MIN_CLIP_DURATION, MAX_IMAGE_DURATION)
        self.image_duration.setDecimals(1)
        self.image_duration.setSuffix(" s")
        self.image_duration.setValue(settings.default_image_duration)

        self.summary = QLabel(self)
        self.summary.setObjectName("settingsSummary")
        self.summary.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Format:", self.preset)
        form.addRow("Frame size:", size_row)
        form.addRow("Frame rate:", fps_row)
        form.addRow("Fit footage:", self.fit)
        form.addRow("New image duration:", self.image_duration)
        note = QLabel("These settings apply to exports and preview renders. Footage of a different "
                      "shape is fitted with black bars or cropped. The image duration applies to "
                      "images added from now on.", self)
        note.setWordWrap(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
                                   self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.summary)
        layout.addWidget(note)
        layout.addWidget(buttons)

        self.preset.activated.connect(self._apply_preset)
        for box in (self.width_box, self.height_box):
            box.valueChanged.connect(self._sync)
        self.fps.valueChanged.connect(self._sync)
        self.fit.currentIndexChanged.connect(self._sync)
        self._sync()

    def _size_box(self, value: int, name: str) -> QSpinBox:
        box = QSpinBox(self)
        box.setObjectName(name)
        box.setRange(MIN_SIZE, MAX_SIZE)
        box.setSingleStep(2)
        box.setValue(value)
        box.setSuffix(" px")
        return box

    def _apply_preset(self, index: int) -> None:
        size = self.preset.itemData(index)
        if size is not None:
            self.width_box.setValue(size[0])
            self.height_box.setValue(size[1])

    def _pick_fps(self, index: int) -> None:
        rate = self.fps_preset.itemData(index)
        if rate is not None:
            self.fps.setValue(rate)
        self.fps_preset.setCurrentIndex(0)

    def _sync(self) -> None:
        profile = self.result_profile()
        index = next((i for i in range(self.preset.count())
                      if self.preset.itemData(i) == (profile.width, profile.height)), self.preset.count() - 1)
        self.preset.setCurrentIndex(index)
        self.summary.setText(f"Output: {profile.describe()}")

    def result_profile(self) -> OutputProfile:
        return OutputProfile(self.width_box.value(), self.height_box.value(), self.fps.value(),
                             self.fit.currentData())

    def result_settings(self) -> ProjectSettings:
        return ProjectSettings(self.result_profile(), self.image_duration.value())
