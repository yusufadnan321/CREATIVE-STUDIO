"""Export dialog: where to save, quality, and (if detected) a hardware encoder."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from creative_studio.media.encoders import CPU_H264, HARDWARE_H264
from creative_studio.media.render import DEFAULT_QUALITY, QUALITIES
from creative_studio.services.render_service import OUTPUT_SUFFIX, RenderRequest
from creative_studio.ui.formatting import format_timecode


def encoder_label(encoder: str) -> str:
    if encoder == CPU_H264:
        return "CPU — libx264 (recommended, always works)"
    return f"{HARDWARE_H264.get(encoder, encoder)} — {encoder} (faster, larger files)"


class ExportDialog(QDialog):
    def __init__(self, default_path: Path, encoders: list[str], summary: str, duration: float,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export Video")
        self.setMinimumWidth(580)

        self.path_edit = QLineEdit(str(default_path), self)
        self.path_edit.setObjectName("exportPath")
        self.path_edit.textChanged.connect(self._validate)
        browse = QPushButton("Browse…", self)
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)

        self.quality = QComboBox(self)
        self.quality.setObjectName("qualityCombo")
        for q in QUALITIES:
            self.quality.addItem(q.label, q.key)
        self.quality.setCurrentIndex(self.quality.findData(DEFAULT_QUALITY))

        self.encoder = QComboBox(self)
        self.encoder.setObjectName("encoderCombo")
        for name in encoders or [CPU_H264]:
            self.encoder.addItem(encoder_label(name), name)
        if len(encoders) <= 1:
            self.encoder.setToolTip("No working hardware encoder was detected on this PC "
                                    "(Tools → Re-check FFmpeg and Encoders).")

        form = QFormLayout()
        form.addRow("Save as:", path_row)
        form.addRow("Quality:", self.quality)
        form.addRow("Encoder:", self.encoder)
        info = QLabel(f"H.264 MP4 with AAC audio · {summary} · length {format_timecode(duration)}\n"
                      "Your original media files are never changed.", self)
        info.setWordWrap(True)
        self.error = QLabel(self)
        self.error.setStyleSheet("color: #e57373;")

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.export_button = self.buttons.addButton("Export", QDialogButtonBox.ButtonRole.AcceptRole)
        self.export_button.setObjectName("exportButton")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(info)
        layout.addWidget(self.error)
        layout.addWidget(self.buttons)
        self._validate()

    def _browse(self) -> None:
        chosen, _ = QFileDialog.getSaveFileName(self, "Export video", self.path_edit.text(),
                                                f"MP4 video (*{OUTPUT_SUFFIX})",
                                                options=QFileDialog.Option.DontConfirmOverwrite)
        if chosen:
            self.path_edit.setText(chosen)   # overwriting is confirmed once, after Export

    def output_path(self) -> Path:
        path = Path(self.path_edit.text().strip())
        return path if path.suffix.lower() == OUTPUT_SUFFIX else path.with_name(path.name + OUTPUT_SUFFIX)

    def _validate(self) -> None:
        text = self.path_edit.text().strip()
        problem = ""
        if not text:
            problem = "Choose where to save the video."
        elif not Path(text).is_absolute():
            problem = "Enter a full path, e.g. D:\\Videos\\my video.mp4"
        elif self.output_path().is_dir():
            problem = "That is a folder; add a file name."
        self.error.setText(problem)
        self.export_button.setEnabled(not problem)

    def request(self, overwrite: bool = False) -> RenderRequest:
        return RenderRequest(self.output_path(), self.quality.currentData(), self.encoder.currentData(),
                             overwrite=overwrite)
