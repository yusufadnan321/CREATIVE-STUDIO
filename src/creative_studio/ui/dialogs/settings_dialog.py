"""Application settings dialog.

Edits a *copy* of the settings; the caller persists them only when the dialog is
accepted. The "Test" button validates the FFmpeg/FFprobe choice in a background job
so the dialog never freezes.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from creative_studio.media.ffmpeg_locator import EXE_SUFFIX, FFmpegInfo, FFmpegLocator
from creative_studio.services.jobs import JobManager, JobSnapshot, JobState
from creative_studio.storage.settings import VALID_LOG_LEVELS, AppSettings
from creative_studio.ui.signals import JobSignals

log = logging.getLogger(__name__)

AUTO_DETECT = "Auto-detect"


class _PathRow(QWidget):
    """Line edit + Browse button. Empty text means 'use the default'."""

    def __init__(self, placeholder: str, browse, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        button = QPushButton("Browse…", self)
        button.clicked.connect(lambda: browse(self.edit))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit, 1)
        layout.addWidget(button)

    def value(self) -> str | None:
        text = self.edit.text().strip().strip('"')
        return text or None


class SettingsDialog(QDialog):
    def __init__(
        self,
        settings: AppSettings,
        *,
        default_cache_dir: Path,
        jobs: JobManager,
        locator: FFmpegLocator,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(620)
        self._settings = copy.deepcopy(settings)
        self._jobs = jobs
        self._locator = locator
        self._test_job: int | None = None
        self._job_signals = JobSignals(jobs, self)
        self._job_signals.job_changed.connect(self._on_job_changed)

        self.ffmpeg_row = _PathRow(AUTO_DETECT, self._browse_exe, self)
        self.ffprobe_row = _PathRow(f"{AUTO_DETECT} (next to FFmpeg first)", self._browse_exe, self)
        self.ffmpeg_row.edit.setText(settings.ffmpeg_path or "")
        self.ffprobe_row.edit.setText(settings.ffprobe_path or "")

        self.test_button = QPushButton("Test FFmpeg", self)
        self.test_button.clicked.connect(self.start_test)
        self.test_result = QLabel("", self)
        self.test_result.setWordWrap(True)
        self.test_result.setObjectName("testResult")
        test_row = QHBoxLayout()
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.test_result, 1)

        self.cache_row = _PathRow(str(default_cache_dir), self._browse_dir, self)
        self.cache_row.edit.setText(settings.cache_dir or "")

        self.log_level = QComboBox(self)
        self.log_level.addItems(VALID_LOG_LEVELS)
        self.log_level.setCurrentText(settings.log_level)

        self.require_approval = QCheckBox("Require approval of a preview before the final export", self)
        self.require_approval.setObjectName("requireApproval")
        self.require_approval.setChecked(settings.require_approval)
        self.require_approval.setToolTip("When on, Render Final Video is only possible after you watched a "
                                         "preview of exactly the current project and approved it.")

        self.confirm_ai_apply = QCheckBox("Ask for confirmation before applying an AI edit proposal", self)
        self.confirm_ai_apply.setObjectName("confirmAiApply")
        self.confirm_ai_apply.setChecked(settings.confirm_ai_apply)
        self.confirm_ai_apply.setToolTip("AI proposals are never applied automatically. When on, a summary of the "
                                         "changes is shown once more before your accepted suggestions are applied.")

        form = QFormLayout()
        form.addRow("FFmpeg executable:", self.ffmpeg_row)
        form.addRow("FFprobe executable:", self.ffprobe_row)
        form.addRow("", test_row)
        form.addRow("Cache folder:", self.cache_row)
        form.addRow("Log level:", self.log_level)
        form.addRow("Export:", self.require_approval)
        form.addRow("AI:", self.confirm_ai_apply)

        note = QLabel("Leave a path empty to use the default. Original media is never "
                      "written to the cache folder.", self)
        note.setWordWrap(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    # ----------------------------------------------------------------- results
    def result_settings(self) -> AppSettings:
        """The edited settings (call after the dialog was accepted)."""
        s = copy.deepcopy(self._settings)
        s.ffmpeg_path = self.ffmpeg_row.value()
        s.ffprobe_path = self.ffprobe_row.value()
        s.cache_dir = self.cache_row.value()
        s.log_level = self.log_level.currentText()
        s.require_approval = self.require_approval.isChecked()
        s.confirm_ai_apply = self.confirm_ai_apply.isChecked()
        return s

    def accept(self) -> None:
        cache = self.cache_row.value()
        if cache:
            try:
                Path(cache).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.warning(self, "Cache folder", f"The cache folder cannot be created:\n{cache}\n\n{exc}")
                return
        self._cleanup()
        super().accept()

    def reject(self) -> None:
        self._cleanup()
        super().reject()

    def _cleanup(self) -> None:
        if self._test_job is not None:
            self._jobs.cancel(self._test_job)
        self._job_signals.detach()

    # -------------------------------------------------------------------- test
    def start_test(self) -> None:
        ffmpeg, ffprobe = self.ffmpeg_row.value(), self.ffprobe_row.value()
        self.test_button.setEnabled(False)
        self.test_result.setStyleSheet("")
        self.test_result.setText("Testing…")
        snapshot = self._jobs.submit("Test FFmpeg", lambda ctx: self._locator.locate(ffmpeg, ffprobe))
        self._test_job = snapshot.id

    def _on_job_changed(self, snapshot: JobSnapshot) -> None:
        if snapshot.id != self._test_job or not snapshot.state.finished:
            return
        self._test_job = None
        self.test_button.setEnabled(True)
        if snapshot.state is JobState.SUCCEEDED:
            info: FFmpegInfo = snapshot.result
            self.test_result.setStyleSheet("color: #2e7d32;")
            self.test_result.setText(
                f"OK — FFmpeg {info.ffmpeg.version}\n{info.ffmpeg.path}\n{info.ffprobe.path}"
            )
        elif snapshot.state is JobState.FAILED:
            self.test_result.setStyleSheet("color: #c62828;")
            self.test_result.setText(snapshot.error_message)
        else:
            self.test_result.setText("Test cancelled.")

    # ------------------------------------------------------------------ browse
    def _browse_exe(self, edit: QLineEdit) -> None:
        pattern = f"Programs (*{EXE_SUFFIX})" if EXE_SUFFIX else "All files (*)"
        path, _ = QFileDialog.getOpenFileName(self, "Select executable", edit.text(), pattern)
        if path:
            edit.setText(str(Path(path)))

    def _browse_dir(self, edit: QLineEdit) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select folder", edit.text())
        if path:
            edit.setText(str(Path(path)))
