"""Render actions for the main window: Project Settings, Export Video, Preview Render.

Starts renders through ``RenderService`` (background jobs; progress and Cancel appear in
the status bar) and reports the outcome. Asks before replacing an existing file. The
modal prompts are small methods so tests can replace them.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from creative_studio.app.context import AppContext
from creative_studio.errors import CreativeStudioError
from creative_studio.services.jobs import JobSnapshot, JobState
from creative_studio.services.render_service import RenderRequest, RenderResult
from creative_studio.storage.disk_space import format_size
from creative_studio.ui.dialogs.export_dialog import ExportDialog
from creative_studio.ui.dialogs.project_settings_dialog import ProjectSettingsDialog
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.signals import JobSignals

log = logging.getLogger(__name__)


class RenderController(QObject):
    status_message = Signal(str)
    busy_changed = Signal(bool)

    def __init__(self, context: AppContext, window: QWidget) -> None:
        super().__init__(window)
        self.context = context
        self.window = window
        self._job_id: int | None = None
        self.last_result: RenderResult | None = None
        self._signals = JobSignals(context.jobs, self)
        self._signals.job_changed.connect(self._on_job_changed)

    def detach(self) -> None:
        self._signals.detach()

    @property
    def busy(self) -> bool:
        return self.context.render.busy

    # ------------------------------------------------------------ settings
    def edit_project_settings(self) -> bool:
        project = self.context.projects.project
        if project is None:
            return False
        dialog = ProjectSettingsDialog(project.settings, self.window)
        if not self.exec_dialog(dialog):
            return False
        settings = dialog.result_settings()
        try:
            self.context.projects.update_settings(settings)
        except CreativeStudioError as exc:
            self.show_error("Project Settings", exc.user_message)
            return False
        self.status_message.emit(f"Output: {settings.output.describe()}")
        return True

    # -------------------------------------------------------------- export
    def export(self) -> bool:
        """Ask where/how to export, confirm overwriting, then start the render."""
        render = self.context.render
        if not self._ready():
            return False
        try:
            default = render.default_output_path()
        except CreativeStudioError as exc:
            self.show_error("Export Video", exc.user_message)
            return False
        settings = self.context.projects.project.settings
        dialog = ExportDialog(default, render.available_encoders(), settings.output.describe(),
                              self.context.timeline.duration(), self.window)
        if not self.exec_dialog(dialog):
            return False
        request = dialog.request()
        if request.output.exists():
            if not self.confirm_overwrite(request.output):
                self.status_message.emit("Export cancelled; the existing file was kept")
                return False
            request = dialog.request(overwrite=True)
        return self.start_export(request)

    def start_export(self, request: RenderRequest) -> bool:
        return self._start(lambda: self.context.render.export(request), "Export Video")

    def preview_render(self) -> bool:
        if not self._ready():
            return False
        return self._start(self.context.render.preview, "Preview Render")

    def cancel(self) -> None:
        self.context.render.cancel()

    def _ready(self) -> bool:
        if self.busy:
            self.show_error("Render", "A render is already running. Wait for it or cancel it "
                                      "(Cancel button in the status bar).")
            return False
        return True

    def _start(self, start, title: str) -> bool:
        try:
            snapshot = start()
        except CreativeStudioError as exc:
            log.warning("%s refused: %s", title, exc)
            self.show_error(title, exc.user_message)
            return False
        self._job_id = snapshot.id
        self.busy_changed.emit(True)
        self.status_message.emit(f"{snapshot.name} started — progress is shown in the status bar")
        return True

    # -------------------------------------------------------------- results
    def _on_job_changed(self, snapshot: JobSnapshot) -> None:
        if snapshot.id != self._job_id or not snapshot.state.finished:
            return
        self._job_id = None
        self.busy_changed.emit(False)
        if snapshot.state is JobState.SUCCEEDED and isinstance(snapshot.result, RenderResult):
            self.last_result = snapshot.result
            self._report_success(snapshot.result)
        elif snapshot.state is JobState.CANCELLED:
            self.status_message.emit("Render cancelled — no file was written")
        elif snapshot.state is JobState.FAILED:
            self.show_error("Render failed", f"{snapshot.error_message}\n\nDetails are in the log file "
                                             "(Help → Open Log Folder).")

    def _report_success(self, result: RenderResult) -> None:
        if result.preview:
            self.status_message.emit(f"Preview render ready ({result.elapsed:.0f} s) — opening it")
            self.open_file(result.output)
            return
        self.status_message.emit(f"Exported {result.output.name}")
        text = (f"Saved {result.output.name}\n\n{result.width}×{result.height} · {result.fps:g} fps · "
                f"{format_timecode(result.duration)} · {format_size(result.size_bytes)}\n"
                f"Encoder: {result.encoder} · rendered in {result.elapsed:.0f} s\n\n{result.output.parent}")
        choice = self.show_result(text)
        if choice == "play":
            self.open_file(result.output)
        elif choice == "folder":
            self.open_file(result.output.parent)

    # ------------------------------------------ prompts (replaced in tests)
    def exec_dialog(self, dialog: QDialog) -> bool:
        return dialog.exec() == QDialog.DialogCode.Accepted

    def confirm_overwrite(self, path: Path) -> bool:
        answer = QMessageBox.question(
            self.window, "Replace file?",
            f"{path.name} already exists in\n{path.parent}\n\nReplace it with the new export?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def show_result(self, text: str) -> str:
        box = QMessageBox(self.window)
        box.setWindowTitle("Export finished")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(text)
        play = box.addButton("Play", QMessageBox.ButtonRole.AcceptRole)
        folder = box.addButton("Show Folder", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        clicked = box.clickedButton()
        if clicked == play:
            return "play"
        return "folder" if clicked == folder else ""

    def show_error(self, title: str, text: str) -> None:
        QMessageBox.warning(self.window, title, text)

    def open_file(self, path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
