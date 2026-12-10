"""Render actions for the main window: Project Settings, the Review & Export window,
previews, approval, final export, presets and export history.

All renders run as background jobs through ``RenderService`` (via ``ReviewService`` for
the review workflow); progress and Cancel appear in the Review & Export window and the
status bar. The final render asks before replacing an existing file and is refused
without approval when the "require approval" setting is on. Nothing is ever published
or uploaded. The modal prompts are small methods so tests can replace them.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox, QWidget

from creative_studio.app.context import AppContext
from creative_studio.errors import CreativeStudioError
from creative_studio.media.encoders import CPU_H264, HARDWARE_H264
from creative_studio.services.jobs import JobSnapshot, JobState
from creative_studio.services.render_service import OUTPUT_SUFFIX, RenderRequest, RenderResult
from creative_studio.storage.disk_space import format_size
from creative_studio.ui.dialogs.export_history_dialog import ExportHistoryDialog
from creative_studio.ui.dialogs.preset_dialog import PresetManagerDialog
from creative_studio.ui.dialogs.project_settings_dialog import ProjectSettingsDialog
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.signals import JobSignals

log = logging.getLogger(__name__)

KIND_PREVIEW, KIND_FINAL = "preview", "final"


def encoder_label(encoder: str) -> str:
    if encoder == CPU_H264:
        return "CPU — libx264 (recommended, always works)"
    return f"{HARDWARE_H264.get(encoder, encoder)} — {encoder} (faster, larger files)"


def output_path_problem(text: str) -> str:
    """Why ``text`` is not a usable output path ("" = fine)."""
    text = text.strip()
    if not text:
        return "Choose where to save the video."
    path = Path(text)
    if not path.is_absolute():
        return "Enter a full path, e.g. D:\\Videos\\my video.mp4"
    if normalize_output(path).is_dir():
        return "That is a folder; add a file name."
    return ""


def normalize_output(path: Path) -> Path:
    return path if path.suffix.lower() == OUTPUT_SUFFIX else path.with_name(path.name + OUTPUT_SUFFIX)


class RenderController(QObject):
    status_message = Signal(str)
    busy_changed = Signal(bool)
    job_progress = Signal(object)           # JobSnapshot of the running render (for the review window)

    def __init__(self, context: AppContext, window: QWidget) -> None:
        super().__init__(window)
        self.context = context
        self.window = window
        self._job_id: int | None = None
        self._job_kind: str | None = None
        self.last_result: RenderResult | None = None
        self.review_window = None
        self._signals = JobSignals(context.jobs, self)
        self._signals.job_changed.connect(self._on_job_changed)

    def detach(self) -> None:
        self._signals.detach()
        if self.review_window is not None:
            self.review_window.shutdown()

    @property
    def busy(self) -> bool:
        return self.context.render.busy

    @property
    def job_kind(self) -> str | None:
        """KIND_PREVIEW / KIND_FINAL while this controller's render runs."""
        return self._job_kind if self._job_id is not None else None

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

    # ------------------------------------------------------ review window
    def open_review(self) -> bool:
        """Show the Review & Export window (preview → approve → final export)."""
        if not self.context.projects.is_open:
            self.show_error("Review & Export", "Open or create a project first.")
            return False
        if self.review_window is None:
            from creative_studio.ui.dialogs.review_window import ReviewWindow
            self.review_window = ReviewWindow(self.context, self, self.window)
        self.review_window.open_window()
        return True

    def export(self) -> bool:                    # File → Review & Export…
        return self.open_review()

    def preview_render(self) -> bool:            # File → Make Preview
        if not self.open_review():
            return False
        return self.make_preview(self.review_window.preset_id)

    def back_to_editing(self) -> None:
        if self.review_window is not None:
            self.review_window.hide_window()
        self.window.raise_()
        self.window.activateWindow()
        self.status_message.emit("Back to editing — make a new preview when your changes are done")

    def default_output_path(self) -> Path | None:
        try:
            return self.context.render.default_output_path()
        except CreativeStudioError:
            return None

    def available_encoders(self) -> list[str]:
        return self.context.render.available_encoders()

    # ------------------------------------------------------------ preview
    def make_preview(self, preset_id: str | None) -> bool:
        if not self._ready():
            return False
        return self._start(lambda: self.context.review.make_preview(preset_id), "Make Preview", KIND_PREVIEW)

    def approve(self, preset_id: str | None) -> bool:
        try:
            self.context.review.approve(preset_id)
        except CreativeStudioError as exc:
            self.show_error("Approve Preview", exc.user_message)
            return False
        self.status_message.emit("Preview approved — you can now render the final video")
        return True

    def request_changes(self) -> bool:
        text = self.ask_change_text()
        if not text or not text.strip():
            return False
        try:
            self.context.review.request_changes(text)
        except CreativeStudioError as exc:
            self.show_error("Request Changes", exc.user_message)
            return False
        self.status_message.emit("Change request noted — click “Back to Editing” to make the changes")
        return True

    # ---------------------------------------------------------- final export
    def render_final(self, output_text: str, quality: str, encoder: str | None, preset_id: str | None) -> bool:
        """Start the final export (approval and overwrite are checked first)."""
        if not self._ready():
            return False
        problem = output_path_problem(output_text)
        if problem:
            self.show_error("Render Final Video", problem)
            return False
        try:
            blocker = self.context.review.final_blocker(preset_id)
        except CreativeStudioError as exc:
            self.show_error("Render Final Video", exc.user_message)
            return False
        if blocker:
            self.show_error("Approval needed", blocker)
            return False
        output = normalize_output(Path(output_text.strip()))
        overwrite = False
        if output.exists():
            if not self.confirm_overwrite(output):
                self.status_message.emit("Final render cancelled; the existing file was kept")
                return False
            overwrite = True
        request = RenderRequest(output, quality, encoder, overwrite=overwrite)
        return self._start(lambda: self.context.review.render_final(request, preset_id), "Render Final Video",
                           KIND_FINAL)

    def cancel(self) -> None:
        self.context.render.cancel()

    # ------------------------------------------------- presets and history
    def manage_presets(self) -> PresetManagerDialog:
        dialog = PresetManagerDialog(self.context.review, self.review_window or self.window)
        self.exec_dialog(dialog)
        return dialog

    def show_history(self) -> ExportHistoryDialog | None:
        history = self.context.review.history()
        if history is None:
            self.show_error("Export History", "Open or create a project first.")
            return None
        dialog = ExportHistoryDialog(history, self.review_window or self.window)
        dialog.open_file = self.open_file
        self.exec_dialog(dialog)
        return dialog

    # ------------------------------------------------------------ jobs
    def _ready(self) -> bool:
        if self.busy:
            self.show_error("Render", "A render is already running. Wait for it or cancel it.")
            return False
        return True

    def _start(self, start, title: str, kind: str) -> bool:
        try:
            snapshot = start()
        except CreativeStudioError as exc:
            log.warning("%s refused: %s", title, exc)
            self.show_error(title, exc.user_message)
            return False
        self._job_id, self._job_kind = snapshot.id, kind
        self.busy_changed.emit(True)
        self.job_progress.emit(snapshot)
        self.status_message.emit(f"{snapshot.name} started")
        return True

    def _on_job_changed(self, snapshot: JobSnapshot) -> None:
        if snapshot.id != self._job_id:
            return
        self.job_progress.emit(snapshot)
        if not snapshot.state.finished:
            return
        kind = self._job_kind
        self._job_id = self._job_kind = None
        self.busy_changed.emit(False)
        if snapshot.state is JobState.SUCCEEDED and isinstance(snapshot.result, RenderResult):
            self.last_result = snapshot.result
            self._report_success(snapshot.result)
        elif snapshot.state is JobState.CANCELLED:
            what = "Preview" if kind == KIND_PREVIEW else "Render"
            self.status_message.emit(f"{what} cancelled — no file was written")
        elif snapshot.state is JobState.FAILED:
            self.show_error("Render failed", f"{snapshot.error_message}\n\nDetails are in the log file "
                                             "(Help → Open Log Folder).")

    def _report_success(self, result: RenderResult) -> None:
        if result.preview:
            self.status_message.emit(f"Preview ready ({result.elapsed:.0f} s) — watch it in the Review & Export "
                                     "window, then approve it or request changes")
            if self.review_window is not None:
                self.review_window.show_new_preview()
            return
        self.status_message.emit(f"Exported {result.output.name}")
        text = (f"Saved {result.output.name}\n\n{result.width}×{result.height} · {result.fps:g} fps · "
                f"{format_timecode(result.duration)} · {format_size(result.size_bytes)}\n"
                f"Encoder: {result.encoder} · rendered in {result.elapsed:.0f} s\n\n{result.output.parent}\n\n"
                "The video was saved on this computer only — nothing was uploaded or published.")
        choice = self.show_result(text)
        if choice == "play":
            self.open_file(result.output)
        elif choice == "folder":
            self.open_file(result.output.parent)

    # ------------------------------------------ prompts (replaced in tests)
    def exec_dialog(self, dialog: QDialog) -> bool:
        return dialog.exec() == QDialog.DialogCode.Accepted

    def ask_change_text(self) -> str:
        text, ok = QInputDialog.getMultiLineText(
            self.review_window or self.window, "Request Changes",
            "What should change? (a note for yourself — it is kept with the project as a checklist)", "")
        return text if ok else ""

    def confirm_overwrite(self, path: Path) -> bool:
        answer = QMessageBox.question(
            self.review_window or self.window, "Replace file?",
            f"{path.name} already exists in\n{path.parent}\n\nReplace it with the new export?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def show_result(self, text: str) -> str:
        box = QMessageBox(self.review_window or self.window)
        box.setWindowTitle("Final video saved")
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
        QMessageBox.warning(self.review_window if self.review_window and self.review_window.isVisible()
                            else self.window, title, text)

    def open_file(self, path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


__all__ = ["KIND_FINAL", "KIND_PREVIEW", "RenderController", "encoder_label", "normalize_output",
           "output_path_problem"]
