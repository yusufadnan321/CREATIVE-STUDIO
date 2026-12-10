"""Review & Export window: preview → watch → approve / request changes → final export.

Left: the in-app player for the low-resolution, watermarked preview. Right, top to
bottom: (1) export format (preset), (2) preview and approval with the change-request
checklist and *Back to Editing*, (3) the final export (clearly separate, its own
button), then progress with Cancel and the export history.

The window is non-modal; the editor stays usable. Actions go through the
``RenderController`` (which owns the prompts that tests replace).
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from creative_studio.app.context import AppContext
from creative_studio.core.review import ReviewStatus
from creative_studio.errors import CreativeStudioError
from creative_studio.media.render import DEFAULT_QUALITY, QUALITIES
from creative_studio.services.jobs import JobSnapshot
from creative_studio.services.render_service import OUTPUT_SUFFIX
from creative_studio.services.review_service import PROJECT_FORMAT, PROJECT_FORMAT_NAME
from creative_studio.ui.formatting import format_timecode, local_time
from creative_studio.ui.render_controller import KIND_FINAL, KIND_PREVIEW, encoder_label, output_path_problem
from creative_studio.ui.signals import ProjectSignals, ReviewSignals, TimelineSignals
from creative_studio.ui.widgets.review_player import ReviewPlayer

log = logging.getLogger(__name__)

STATUS_COLORS = {
    ReviewStatus.NO_PREVIEW: "#9e9e9e",
    ReviewStatus.PREVIEW_OUTDATED: "#ffb74d",
    ReviewStatus.AWAITING_APPROVAL: "#64b5f6",
    ReviewStatus.CHANGES_REQUESTED: "#e57373",
    ReviewStatus.APPROVED: "#81c784",
}


class ReviewWindow(QDialog):
    def __init__(self, context: AppContext, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewWindow")
        self.setWindowTitle("Review & Export")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setModal(False)
        self.resize(1180, 720)
        self.context = context
        self.controller = controller
        self._shown_preview: tuple | None = None
        self._output_edited = False
        self._project_folder = None

        self.player = ReviewPlayer(context.preview_backend, context.settings.preview_volume, self)
        self._build_side()
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.player)
        splitter.addWidget(self.side)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout = QVBoxLayout(self)
        layout.addWidget(splitter)

        self._review_signals = ReviewSignals(context.review, self)
        self._review_signals.changed.connect(self.refresh)
        self._timeline_signals = TimelineSignals(context.timeline, self)
        self._timeline_signals.changed.connect(self.refresh)
        self._project_signals = ProjectSignals(context.projects, self)
        self._project_signals.changed.connect(self._on_project_changed)
        controller.job_progress.connect(self._on_job)
        controller.busy_changed.connect(lambda _busy: self.refresh())
        self._fill_presets(context.settings.last_preset_id)
        self.refresh()

    # ================================================================ layout
    def _build_side(self) -> None:
        self.side = QWidget(self)
        # --- 1. format
        self.preset_combo = QComboBox(self)
        self.preset_combo.setObjectName("reviewPresetCombo")
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        self.manage_presets_button = QPushButton("Manage Presets…", self)
        self.manage_presets_button.clicked.connect(self._manage_presets)
        row = QHBoxLayout()
        row.addWidget(self.preset_combo, 1)
        row.addWidget(self.manage_presets_button)
        self.format_label = QLabel(self)
        self.format_label.setObjectName("formatLabel")
        self.format_label.setWordWrap(True)
        format_box = QGroupBox("1. Export format", self)
        f = QVBoxLayout(format_box)
        f.addLayout(row)
        f.addWidget(self.format_label)

        # --- 2. preview and approval
        self.make_preview_button = QPushButton("Make Preview", self)
        self.make_preview_button.setObjectName("makePreviewButton")
        self.make_preview_button.setToolTip("Render a quick low-resolution, watermarked preview to watch here.")
        self.make_preview_button.clicked.connect(lambda: self.controller.make_preview(self.preset_id))
        self.status_label = QLabel(self)
        self.status_label.setObjectName("reviewStatus")
        self.status_label.setWordWrap(True)
        self.preview_info = QLabel(self)
        self.preview_info.setObjectName("previewInfo")
        self.preview_info.setWordWrap(True)
        self.approve_button = QPushButton("Approve Preview", self)
        self.approve_button.setObjectName("approveButton")
        self.approve_button.clicked.connect(lambda: self.controller.approve(self.preset_id))
        self.request_button = QPushButton("Request Changes…", self)
        self.request_button.setObjectName("requestChangesButton")
        self.request_button.clicked.connect(self.controller.request_changes)
        self.back_button = QPushButton("Back to Editing", self)
        self.back_button.setObjectName("backToEditingButton")
        self.back_button.clicked.connect(self.controller.back_to_editing)
        buttons = QHBoxLayout()
        for b in (self.approve_button, self.request_button, self.back_button):
            buttons.addWidget(b)
        self.requests = QListWidget(self)
        self.requests.setObjectName("changeRequestList")
        self.requests.setToolTip("Your change requests. Tick an item when it is done.")
        self.requests.itemChanged.connect(self._on_request_toggled)
        self.requests.currentRowChanged.connect(lambda _row: self._update_request_buttons())
        self.remove_request_button = QPushButton("Remove", self)
        self.remove_request_button.clicked.connect(self.remove_selected_request)
        req_row = QHBoxLayout()
        req_row.addWidget(QLabel("Change requests (tick when done):", self), 1)
        req_row.addWidget(self.remove_request_button)
        preview_box = QGroupBox("2. Preview and approval", self)
        p = QVBoxLayout(preview_box)
        p.addWidget(self.make_preview_button)
        p.addWidget(self.status_label)
        p.addWidget(self.preview_info)
        p.addLayout(buttons)
        p.addLayout(req_row)
        p.addWidget(self.requests, 1)

        # --- 3. final export
        self.path_edit = QLineEdit(self)
        self.path_edit.setObjectName("exportPath")
        self.path_edit.textEdited.connect(self._on_path_edited)
        self.path_edit.textChanged.connect(lambda _t: self._update_final())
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
        form = QFormLayout()
        form.addRow("Save as:", path_row)
        form.addRow("Quality:", self.quality)
        form.addRow("Encoder:", self.encoder)
        self.final_note = QLabel(self)
        self.final_note.setObjectName("finalNote")
        self.final_note.setWordWrap(True)
        self.render_button = QPushButton("Render Final Video", self)
        self.render_button.setObjectName("renderFinalButton")
        self.render_button.setStyleSheet("#renderFinalButton { font-weight: bold; padding: 6px; }")
        self.render_button.clicked.connect(self.render_final)
        final_box = QGroupBox("3. Final export (full quality MP4)", self)
        e = QVBoxLayout(final_box)
        e.addLayout(form)
        e.addWidget(self.final_note)
        e.addWidget(self.render_button)

        # --- progress + history
        self.progress_label = QLabel(self)
        self.progress_label.setObjectName("renderProgressLabel")
        self.progress = QProgressBar(self)
        self.progress.setObjectName("renderProgress")
        self.progress.setRange(0, 1000)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.setObjectName("cancelRenderButton")
        self.cancel_button.clicked.connect(self.controller.cancel)
        prog_row = QHBoxLayout()
        prog_row.addWidget(self.progress, 1)
        prog_row.addWidget(self.cancel_button)
        self.history_button = QPushButton("Export History…", self)
        self.history_button.clicked.connect(self.controller.show_history)
        note = QLabel("Nothing is uploaded or published — videos are only saved on this computer.", self)
        note.setWordWrap(True)
        note.setStyleSheet("color: #9e9e9e;")

        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(format_box)
        side.addWidget(preview_box, 1)
        side.addWidget(final_box)
        side.addWidget(self.progress_label)
        side.addLayout(prog_row)
        bottom = QHBoxLayout()
        bottom.addWidget(note, 1)
        bottom.addWidget(self.history_button)
        side.addLayout(bottom)
        self._show_progress(None)

    # ================================================================ state
    @property
    def preset_id(self) -> str | None:
        return self.preset_combo.currentData()

    def set_preset(self, preset_id: str | None) -> None:
        index = self.preset_combo.findData(preset_id)
        self.preset_combo.setCurrentIndex(max(index, 0))

    def open_window(self) -> None:
        self._sync_project()
        self.show()
        self.refresh()
        self.raise_()
        self.activateWindow()

    def hide_window(self) -> None:
        self.player.pause()
        self.hide()

    def shutdown(self) -> None:
        self.player.close_player()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.player.pause()
        super().closeEvent(event)

    def _fill_presets(self, select: str | None) -> None:
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem(PROJECT_FORMAT_NAME, PROJECT_FORMAT)
        for preset in self.context.review.presets():
            self.preset_combo.addItem(preset.name, preset.id)
        index = self.preset_combo.findData(select)
        self.preset_combo.setCurrentIndex(index if index >= 0 else 0)
        self.preset_combo.blockSignals(False)

    def _on_preset_changed(self, _index: int) -> None:
        preset = self.context.review.preset(self.preset_id)
        if preset is not None:
            self.quality.setCurrentIndex(self.quality.findData(preset.quality))
        self.context.save_preferences(last_preset_id=self.preset_id)
        self.refresh()

    def _manage_presets(self) -> None:
        current = self.preset_id
        self.controller.manage_presets()
        self._fill_presets(current)
        self.refresh()

    def _on_project_changed(self) -> None:
        self._sync_project()
        self.refresh()

    def _sync_project(self) -> bool:
        """Reset per-project fields when another project was opened. True if it changed."""
        folder = self.context.projects.folder
        if folder == self._project_folder:
            return False
        self._project_folder = folder
        self._output_edited = False
        self._shown_preview = None
        self.player.load(None)
        default = self.controller.default_output_path()
        self.path_edit.setText(str(default) if default else "")
        encoders = self.controller.available_encoders() or ["libx264"]
        self.encoder.clear()
        for name in encoders:
            self.encoder.addItem(encoder_label(name), name)
        self.encoder.setToolTip("" if len(encoders) > 1 else "No working hardware encoder was detected on this "
                                                             "PC (Tools → Re-check FFmpeg and Encoders).")
        if not self.context.projects.is_open and self.isVisible():
            self.hide_window()
        return True

    def _on_path_edited(self, _text: str) -> None:
        self._output_edited = True

    def _browse(self) -> None:
        chosen, _ = QFileDialog.getSaveFileName(self, "Save final video as", self.path_edit.text(),
                                                f"MP4 video (*{OUTPUT_SUFFIX})",
                                                options=QFileDialog.Option.DontConfirmOverwrite)
        if chosen:
            self._output_edited = True
            self.path_edit.setText(chosen)   # overwriting is confirmed when the render starts

    # ============================================================ actions
    def render_final(self) -> bool:
        return self.controller.render_final(self.path_edit.text(), self.quality.currentData(),
                                            self.encoder.currentData(), self.preset_id)

    def selected_request_id(self) -> str | None:
        item = self.requests.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def remove_selected_request(self) -> None:
        request_id = self.selected_request_id()
        if request_id:
            self.context.review.remove_request(request_id)

    def _on_request_toggled(self, item: QListWidgetItem) -> None:
        request_id = item.data(Qt.ItemDataRole.UserRole)
        resolved = item.checkState() == Qt.CheckState.Checked
        try:
            self.context.review.set_resolved(request_id, resolved)
        except CreativeStudioError as exc:
            log.warning("Could not update change request: %s", exc)

    def show_new_preview(self) -> None:
        """Called when a preview render finished: load it and start playing."""
        self.refresh()
        if self.player.path is not None:
            self.player.seek(0.0)
            self.player.toggle_play()

    # ============================================================ refresh
    def refresh(self) -> None:
        if not self.isVisible():
            return                     # refreshed again when shown (fingerprints cost a little)
        if not self.context.projects.is_open:
            self._set_enabled(False)
            self.status_label.setText("No project is open.")
            return
        review = self.context.review
        try:
            state = review.state()
            status = review.status(self.preset_id)
            profile = review.profile_for(self.preset_id)
        except CreativeStudioError:
            return
        self._set_enabled(True)
        duration = self.context.timeline.duration()
        self.format_label.setText(f"{profile.describe()} · length {format_timecode(duration)}")
        color = STATUS_COLORS[status]
        self.status_label.setText(f"<b style='color:{color}'>● {status.label}</b>")
        self._load_preview(state)
        if state.preview_file:
            size = f"{state.preview_width}×{state.preview_height} preview of " if state.preview_width else ""
            self.preview_info.setText(f"Last preview: {size}{state.preview_format or '—'} · made "
                                      f"{local_time(state.preview_at)}")
        else:
            self.preview_info.setText("")
        busy = self.controller.busy
        can_approve = status in (ReviewStatus.AWAITING_APPROVAL, ReviewStatus.CHANGES_REQUESTED)
        self.approve_button.setEnabled(can_approve and not busy)
        self.request_button.setEnabled(status in (ReviewStatus.AWAITING_APPROVAL, ReviewStatus.CHANGES_REQUESTED,
                                                  ReviewStatus.APPROVED))
        self.make_preview_button.setEnabled(not busy and duration > 0)
        self.manage_presets_button.setEnabled(not busy)
        self.preset_combo.setEnabled(not busy)
        self._fill_requests(state)
        if not self._output_edited:
            default = self.controller.default_output_path()
            if default is not None and self.path_edit.text() != str(default):
                self.path_edit.setText(str(default))
        self._update_final()

    def _set_enabled(self, enabled: bool) -> None:
        for w in (self.make_preview_button, self.approve_button, self.request_button, self.render_button,
                  self.preset_combo, self.manage_presets_button, self.history_button):
            w.setEnabled(enabled)

    def _load_preview(self, state) -> None:
        path = Path(state.preview_file) if state.preview_file else None
        key = (state.preview_file, state.preview_at)
        if key == self._shown_preview:
            return
        self._shown_preview = key
        if path is not None and not path.is_file():
            self.player.load(None, message="The preview file is no longer there. Make a new preview.")
            return
        self.player.load(path, state.preview_duration, state.preview_width, state.preview_height,
                         state.preview_fps)

    def _fill_requests(self, state) -> None:
        current = self.selected_request_id()
        self.requests.blockSignals(True)
        self.requests.clear()
        for r in state.change_requests:
            item = QListWidgetItem(r.text)
            item.setData(Qt.ItemDataRole.UserRole, r.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if r.resolved else Qt.CheckState.Unchecked)
            item.setToolTip(f"{r.text}\n\nAdded {local_time(r.created_at)}")
            if r.resolved:
                font = item.font()
                font.setStrikeOut(True)
                item.setFont(font)
            self.requests.addItem(item)
            if r.id == current:
                self.requests.setCurrentItem(item)
        self.requests.blockSignals(False)
        self._update_request_buttons()

    def _update_request_buttons(self) -> None:
        self.remove_request_button.setEnabled(self.requests.currentItem() is not None)

    def _update_final(self) -> None:
        if not self.context.projects.is_open:
            return
        try:
            blocker = self.context.review.final_blocker(self.preset_id)
        except CreativeStudioError:
            return
        problem = output_path_problem(self.path_edit.text())
        busy = self.controller.busy
        self.render_button.setEnabled(not blocker and not problem and not busy)
        if blocker:
            self.final_note.setText(f"<span style='color:#ffb74d'>{blocker}</span>")
        elif problem:
            self.final_note.setText(f"<span style='color:#e57373'>{problem}</span>")
        elif not self.context.review.approval_required:
            self.final_note.setText("Approval is turned off (Tools → Settings) — the final video can be rendered "
                                    "without a preview.")
        else:
            self.final_note.setText("Approved — renders the full-quality video (no watermark).")

    # ============================================================ progress
    def _on_job(self, snapshot: JobSnapshot) -> None:
        self._show_progress(snapshot)

    def _show_progress(self, snapshot: JobSnapshot | None) -> None:
        running = snapshot is not None and not snapshot.state.finished
        kind = self.controller.job_kind
        for w in (self.progress, self.cancel_button, self.progress_label):
            w.setVisible(running)
        if not running:
            return
        what = "Making preview" if kind == KIND_PREVIEW else "Rendering FINAL video" if kind == KIND_FINAL \
            else "Rendering"
        self.progress_label.setText(f"{what}… {snapshot.message}")
        if snapshot.progress is None:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(snapshot.progress * 1000))
