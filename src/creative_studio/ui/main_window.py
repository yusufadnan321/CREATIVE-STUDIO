"""Main application window.

Layout: Preview in the centre (source monitor + timeline playback), Media Library on
the left, Properties on the right, Timeline (with overlay and music lanes) at the bottom. The status bar
shows running jobs, low disk space and FFmpeg availability.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QKeySequence
from PySide6.QtWidgets import QDialog, QDockWidget, QFileDialog, QLabel, QMainWindow, QMessageBox

from creative_studio import APP_NAME, __version__
from creative_studio.app.context import AppContext
from creative_studio.core.project import PROJECT_FILE_NAME
from creative_studio.errors import CreativeStudioError
from creative_studio.services.environment import EnvironmentStatus, FFmpegState
from creative_studio.services.media_library import JOB_TAG as MEDIA_JOB_TAG
from creative_studio.storage.disk_space import format_size
from creative_studio.ui.ai_controller import AIController
from creative_studio.ui.dialogs.brand_dialog import BrandManagerDialog
from creative_studio.ui.dialogs.new_project_dialog import NewProjectDialog, default_projects_dir
from creative_studio.ui.dialogs.settings_dialog import SettingsDialog
from creative_studio.ui.panels.media_library_panel import MediaLibraryPanel
from creative_studio.ui.panels.placeholder import placeholder_dock
from creative_studio.ui.overlay_controller import OverlayController
from creative_studio.ui.panels.preview_panel import PreviewPanel
from creative_studio.ui.panels.properties_panel import PropertiesPanel
from creative_studio.ui.panels.timeline_panel import TimelinePanel
from creative_studio.ui.render_controller import RenderController
from creative_studio.ui.signals import EnvironmentSignals, ProjectSignals, TimelineSignals
from creative_studio.ui.widgets.ffmpeg_status import FFmpegStatusLabel
from creative_studio.ui.widgets.job_progress import JobProgressWidget

log = logging.getLogger(__name__)

# Placeholder docks for features planned in later phases: (title, phase, object name, dock area).
# Empty since Phase 5 (Properties became real).
PLACEHOLDER_DOCKS: tuple = ()


class MainWindow(QMainWindow):
    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.resize(1360, 820)
        self.setMinimumSize(900, 560)

        self.preview = PreviewPanel(context, self)
        self.preview.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.setCentralWidget(self.preview)

        # Undo/redo actions exist before the timeline panel, which shows them as buttons.
        self.undo_action = self._action("&Undo", self.undo, QKeySequence.StandardKey.Undo, name="undoAction")
        self.redo_action = self._action("&Redo", self.redo, QKeySequence.StandardKey.Redo, name="redoAction")
        self.redo_action.setShortcuts([QKeySequence(QKeySequence.StandardKey.Redo), QKeySequence("Ctrl+Y")])

        self.media_panel = MediaLibraryPanel(context, self)
        self.media_panel.new_project_requested.connect(self.new_project)
        self.media_panel.open_project_requested.connect(self.open_project)
        self.media_panel.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.media_panel.import_finished.connect(self.update_disk_warning)
        media_dock = QDockWidget("Media Library", self)
        media_dock.setObjectName("mediaLibraryDock")
        media_dock.setWidget(self.media_panel)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, media_dock)
        self.overlays = OverlayController(context, self, playhead=lambda: self.preview.timeline_position,
                                          frame=self.preview.timeline_frame)
        self.overlays.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.timeline_panel = TimelinePanel(context, self.undo_action, self.redo_action, self,
                                            controller=self.overlays)
        self.timeline_panel.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        timeline_dock = QDockWidget("Timeline", self)
        timeline_dock.setObjectName("timelineDock")
        timeline_dock.setWidget(self.timeline_panel)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, timeline_dock)
        self.properties = PropertiesPanel(context, self.overlays, self)
        self.properties.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.properties.manage_brands_requested.connect(self.manage_brands)
        properties_dock = QDockWidget("Properties", self)
        properties_dock.setObjectName("propertiesDock")
        properties_dock.setWidget(self.properties)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, properties_dock)
        self.docks = {"mediaLibraryDock": media_dock, "timelineDock": timeline_dock,
                      "propertiesDock": properties_dock}
        for title, phase, name, area in PLACEHOLDER_DOCKS:
            dock = placeholder_dock(title, phase, name, self)
            self.addDockWidget(area, dock)
            self.docks[name] = dock
        self.resizeDocks([media_dock], [520], Qt.Orientation.Horizontal)
        self._connect_editing()
        self.renderer = RenderController(context, self)
        self.renderer.status_message.connect(lambda text: self.statusBar().showMessage(text, 10000))
        self.renderer.busy_changed.connect(lambda _busy: self.on_project_changed())
        self.ai = AIController(context, self, overlays=self.overlays)
        self.ai.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.ai.library_selection = self.media_panel.selected_ids
        self.media_panel.ai_edit_requested.connect(self.ai.open_edit)
        self._default_state = QByteArray(self.saveState())

        self.job_progress = JobProgressWidget(context.jobs, self)
        self.disk_warning = QLabel(self)
        self.disk_warning.setObjectName("diskWarning")
        self.disk_warning.setStyleSheet("QLabel { color: #e57373; }")
        self.disk_warning.hide()
        self.ffmpeg_status = FFmpegStatusLabel(self)
        self.statusBar().addPermanentWidget(self.job_progress)
        self.statusBar().addPermanentWidget(self.disk_warning)
        self.statusBar().addPermanentWidget(self.ffmpeg_status)
        self.statusBar().showMessage("Ready")

        self.env_signals = EnvironmentSignals(context.environment, self)
        self.env_signals.status_changed.connect(self.on_environment_status)
        self.project_signals = ProjectSignals(context.projects, self)
        self.project_signals.changed.connect(self.on_project_changed)
        self.timeline_signals = TimelineSignals(context.timeline, self)
        self.timeline_signals.changed.connect(self.update_undo_actions)

        self._build_menus()
        self.on_project_changed()

    # ------------------------------------------------------------------- menus
    def _action(self, text: str, slot, shortcut=None, *, name: str = "") -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
        if name:
            action.setObjectName(name)
        action.triggered.connect(slot)
        return action

    def _build_menus(self) -> None:
        bar = self.menuBar()

        file_menu = bar.addMenu("&File")
        file_menu.addAction(self._action("&New Project…", self.new_project, QKeySequence.StandardKey.New,
                                         name="newProjectAction"))
        file_menu.addAction(self._action("&Open Project…", lambda: self.open_project(),
                                         QKeySequence.StandardKey.Open, name="openProjectAction"))
        self.recent_menu = file_menu.addMenu("Open &Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.save_action = self._action("&Save Project", self.save_project, QKeySequence.StandardKey.Save,
                                        name="saveProjectAction")
        file_menu.addAction(self.save_action)
        self.close_action = self._action("&Close Project", self.close_project, name="closeProjectAction")
        file_menu.addAction(self.close_action)
        file_menu.addSeparator()
        self.import_action = self._action("&Import Media…", self.media_panel.import_files_dialog,
                                          QKeySequence("Ctrl+I"), name="importAction")
        file_menu.addAction(self.import_action)
        file_menu.addSeparator()
        self.project_settings_action = self._action("Project &Settings…", self.renderer.edit_project_settings,
                                                    name="projectSettingsAction")
        file_menu.addAction(self.project_settings_action)
        self.export_action = self._action("&Review && Export…", self.renderer.export, QKeySequence("Ctrl+E"),
                                          name="exportAction")
        self.export_action.setToolTip("Make a low-resolution preview, approve it, then render the final video")
        file_menu.addAction(self.export_action)
        self.preview_render_action = self._action("Make &Preview (low resolution)",
                                                  self.renderer.preview_render, QKeySequence("Ctrl+Shift+E"),
                                                  name="previewRenderAction")
        file_menu.addAction(self.preview_render_action)
        self.cancel_render_action = self._action("&Cancel Render", self.renderer.cancel, name="cancelRenderAction")
        file_menu.addAction(self.cancel_render_action)
        self.export_history_action = self._action("Export &History…", self.renderer.show_history,
                                                  name="exportHistoryAction")
        file_menu.addAction(self.export_history_action)
        file_menu.addSeparator()
        file_menu.addAction(self._action("E&xit", self.close, QKeySequence.StandardKey.Quit, name="exitAction"))

        edit_menu = bar.addMenu("&Edit")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        self.add_to_timeline_action = self._action("&Add Selected Media to Timeline", self.add_selected_to_timeline,
                                                   QKeySequence("Ctrl+T"), name="addToTimelineAction")
        edit_menu.addAction(self.add_to_timeline_action)
        self.add_text_action = self._action("Add &Text", lambda: self.overlays.add_text(), QKeySequence("Ctrl+Shift+T"),
                                            name="addTextAction")
        self.add_logo_action = self._action("Add &Logo", lambda: self.overlays.add_logo(), name="addLogoAction")
        self.add_image_action = self._action("Add &Image…", lambda: self.overlays.add_image(), name="addImageAction")
        self.add_shape_action = self._action("Add S&hape", lambda: self.overlays.add_shape(), name="addShapeAction")
        self.add_music_action = self._action("Add Background &Music…", lambda: self.overlays.add_music(),
                                             QKeySequence("Ctrl+M"), name="addMusicAction")
        self.layer_actions = (self.add_text_action, self.add_logo_action, self.add_image_action,
                              self.add_shape_action, self.add_music_action)
        edit_menu.addSeparator()
        for action in self.layer_actions:
            edit_menu.addAction(action)
        edit_menu.addSeparator()
        edit_menu.addAction(self._action("&Play / Pause (Space)", self.preview.toggle_play, name="playPauseAction"))

        view_menu = bar.addMenu("&View")
        for dock in self.docks.values():
            view_menu.addAction(dock.toggleViewAction())
        view_menu.addSeparator()
        view_menu.addAction(self._action("&Reset Layout", self.reset_layout, name="resetLayoutAction"))

        tools_menu = bar.addMenu("&Tools")
        tools_menu.addAction(self._action("&Settings…", self.open_settings, QKeySequence("Ctrl+,"),
                                          name="settingsAction"))
        tools_menu.addAction(self._action("Re-check &FFmpeg and Encoders", self.recheck_ffmpeg,
                                          name="recheckAction"))
        tools_menu.addAction(self._action("&Brand Profiles…", self.manage_brands, name="brandProfilesAction"))
        tools_menu.addSeparator()
        self.recheck_media_action = self._action("Re-check &Media Files", self.media_panel.recheck,
                                                 name="recheckMediaAction")
        tools_menu.addAction(self.recheck_media_action)
        self.clean_cache_action = self._action("&Clean Project Cache…", self.clean_cache, name="cleanCacheAction")
        tools_menu.addAction(self.clean_cache_action)

        ai_menu = bar.addMenu("&AI")
        ai_menu.addAction(self._action("AI &Assistant…", self.ai.open_assistant, QKeySequence("Ctrl+Shift+A"),
                                       name="aiAssistantAction"))
        ai_menu.addAction(self._action("AI &Edit Assistant…", lambda: self.ai.open_edit(),
                                       QKeySequence("Ctrl+Alt+A"), name="aiEditAction"))
        ai_menu.addSeparator()
        ai_menu.addAction(self._action("AI &Providers…", self.ai.open_providers, name="aiProvidersAction"))

        help_menu = bar.addMenu("&Help")
        help_menu.addAction(self._action("Open &Log Folder", self.open_log_folder, name="logsAction"))
        help_menu.addAction(self._action("&About", self.show_about, name="aboutAction"))

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        recent = self.context.settings.recent_projects
        if not recent:
            self.recent_menu.addAction("(none)").setEnabled(False)
        for folder in recent:
            self.recent_menu.addAction(folder, lambda f=folder: self.open_project(Path(f)))

    # ------------------------------------------------------- project actions
    def start(self) -> None:
        """Called once after the window is shown: kick off background checks."""
        self.context.check_environment()

    def on_project_changed(self) -> None:
        projects = self.context.projects
        is_open = projects.is_open
        title = f"{APP_NAME} {__version__}"
        if is_open:
            title = f"{projects.project.name}{'*' if projects.is_dirty else ''} — {title}"
        self.setWindowTitle(title)
        for action in (self.save_action, self.close_action, self.import_action,
                       self.recheck_media_action, self.clean_cache_action, self.add_to_timeline_action,
                       self.project_settings_action, *self.layer_actions):
            action.setEnabled(is_open)
        rendering = self.renderer.busy
        self.export_action.setEnabled(is_open)            # the window also shows progress
        self.export_history_action.setEnabled(is_open)
        self.preview_render_action.setEnabled(is_open and not rendering)
        self.cancel_render_action.setEnabled(rendering)
        self.clean_cache_action.setEnabled(is_open and not rendering)   # would remove render working files
        self.update_undo_actions()

    def new_project(self) -> None:
        if not self.confirm_stop_render() or not self.maybe_save_changes():
            return
        dialog = NewProjectDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._replace_project(lambda: self.context.projects.create(dialog.location(), dialog.project_name()))

    def open_project(self, path: Path | None = None) -> None:
        if not self.confirm_stop_render() or not self.maybe_save_changes():
            return
        if path is None:
            start = self.context.settings.recent_projects[0] if self.context.settings.recent_projects \
                else str(default_projects_dir())
            chosen, _ = QFileDialog.getOpenFileName(self, "Open project", start,
                                                    f"Creative Studio project ({PROJECT_FILE_NAME})")
            if not chosen:
                return
            path = Path(chosen).parent
        self._replace_project(lambda: self.context.projects.open(path), recent_path=path)

    def _replace_project(self, action, recent_path: Path | None = None) -> None:
        self.context.jobs.cancel_tag(MEDIA_JOB_TAG)   # never let old jobs touch the new project
        self.renderer.cancel()
        try:
            action()
        except CreativeStudioError as exc:
            log.warning("Project open/create failed: %s", exc)
            if recent_path is not None and not (Path(recent_path) / PROJECT_FILE_NAME).exists():
                self.context.forget_project(str(recent_path))
            self.show_error("Project", exc.user_message)
            return
        folder = self.context.projects.folder
        self.context.remember_project(folder)
        self.statusBar().showMessage(f"Project: {folder}", 8000)
        if self.context.projects.project.media:
            self.media_panel.recheck()
        self.update_disk_warning()

    def save_project(self) -> bool:
        try:
            self.context.projects.save()
        except CreativeStudioError as exc:
            self.show_error("Save project", exc.user_message)
            return False
        self.statusBar().showMessage("Project saved", 5000)
        return True

    def close_project(self) -> None:
        if self.confirm_stop_render() and self.maybe_save_changes():
            self.context.jobs.cancel_tag(MEDIA_JOB_TAG)
            self.context.projects.close()
            self.update_disk_warning()

    def maybe_save_changes(self) -> bool:
        """True if it is OK to continue (saved, discarded, or nothing to save)."""
        projects = self.context.projects
        if not projects.is_open or not projects.is_dirty:
            return True
        answer = self.ask_save_changes(projects.project.name)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        return answer == QMessageBox.StandardButton.Discard

    def confirm_stop_render(self) -> bool:
        """True if no render is running, or the user agrees to cancel it."""
        if not self.renderer.busy:
            return True
        if not self.ask_stop_render():
            return False
        self.renderer.cancel()
        return True

    def ask_stop_render(self) -> bool:
        answer = QMessageBox.question(
            self, "Render running", "A render is still running. Cancel it?\n\n"
            "The unfinished video is deleted; your project and media are not affected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def ask_save_changes(self, name: str) -> QMessageBox.StandardButton:
        return QMessageBox.question(
            self, "Unsaved changes", f'Save changes to project "{name}"?',
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)

    def clean_cache(self) -> None:
        size, count = self.context.media.cache_usage()
        box = QMessageBox(self)
        box.setWindowTitle("Clean project cache")
        box.setText(f"The project cache holds {count} generated file(s), {format_size(size)}.\n\n"
                    "Cleaning never touches your original media.")
        unused = box.addButton("Remove unused files", QMessageBox.ButtonRole.AcceptRole)
        everything = box.addButton("Remove all (previews are recreated)", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (unused, everything):
            return
        freed = self.context.media.clean_cache(everything=clicked is everything)
        self.statusBar().showMessage(f"Cache cleaned: {format_size(freed)} freed", 8000)
        if clicked is everything:
            self.media_panel.model.clear_thumbnail_cache()
            self.timeline_panel.view.clear_thumbnail_cache()
            self.media_panel.recheck()   # recreates thumbnails in the background

    def update_disk_warning(self) -> None:
        space = self.context.media.disk_space()
        if space is not None and space.is_low(self.context.settings.low_disk_space_gb):
            self.disk_warning.setText(f"⚠ Low disk space: {space.describe()}")
            self.disk_warning.setToolTip("Free up space or move the project to another drive "
                                         "before importing more media or exporting.")
            self.disk_warning.show()
        else:
            self.disk_warning.hide()

    # ----------------------------------------------------------------- editing
    def _connect_editing(self) -> None:
        self.media_panel.current_media_changed.connect(self.preview.load_media)
        self.media_panel.add_to_timeline_requested.connect(self.timeline_panel.add_media)
        self.timeline_panel.add_selected_requested.connect(self.add_selected_to_timeline)
        self.timeline_panel.seek_requested.connect(self.preview.show_timeline)
        self.timeline_panel.edit_clip_requested.connect(self.preview.edit_clip)
        self.preview.timeline_position_changed.connect(self.timeline_panel.set_playhead)
        self.timeline_panel.selection_changed.connect(self.properties.set_selection)

    def add_selected_to_timeline(self) -> None:
        ids = self.media_panel.selected_ids()
        if not ids:
            self.statusBar().showMessage("Select media in the library first", 5000)
            return
        self.timeline_panel.add_media(ids)

    def undo(self) -> None:
        text = self.context.timeline.undo()
        if text:
            self.statusBar().showMessage(f"Undo: {text}", 4000)

    def redo(self) -> None:
        text = self.context.timeline.redo()
        if text:
            self.statusBar().showMessage(f"Redo: {text}", 4000)

    def update_undo_actions(self) -> None:
        timeline = self.context.timeline
        self.undo_action.setEnabled(timeline.can_undo)
        self.redo_action.setEnabled(timeline.can_redo)
        self.undo_action.setText(f"&Undo {timeline.undo_text}".rstrip())
        self.redo_action.setText(f"&Redo {timeline.redo_text}".rstrip())
        self.undo_action.setToolTip(f"Undo {timeline.undo_text} (Ctrl+Z)" if timeline.can_undo else "Nothing to undo")
        self.redo_action.setToolTip(f"Redo {timeline.redo_text} (Ctrl+Y)" if timeline.can_redo else "Nothing to redo")

    def manage_brands(self) -> None:
        BrandManagerDialog(self.context.brands, self).exec()

    # ----------------------------------------------------------- other actions
    def reset_layout(self) -> None:
        self.restoreState(self._default_state)
        for dock in self.docks.values():
            dock.show()

    def open_settings(self) -> None:
        dialog = SettingsDialog(
            self.context.settings,
            default_cache_dir=self.context.base_paths.cache_dir,
            jobs=self.context.jobs,
            locator=self.context.locator,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.context.apply_settings(dialog.result_settings())
        except CreativeStudioError as exc:
            log.error("Saving settings failed: %s", exc)
            self.show_error("Settings", exc.user_message)
            return
        self.statusBar().showMessage("Settings saved", 5000)
        self.update_disk_warning()

    def recheck_ffmpeg(self) -> None:
        self.context.check_environment(force_detect=True)

    def on_environment_status(self, status: EnvironmentStatus) -> None:
        self.ffmpeg_status.set_status(status)
        if status.state is FFmpegState.UNAVAILABLE:
            self.statusBar().showMessage(status.message, 15000)

    def open_log_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.context.paths.log_dir)))

    def show_about(self) -> None:
        status = self.context.environment.status
        ffmpeg = f"FFmpeg {status.ffmpeg.ffmpeg.version}" if status.ffmpeg else "FFmpeg not available"
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br>Local-first creative media studio.<br><br>{ffmpeg}",
        )

    def show_error(self, title: str, text: str) -> None:
        QMessageBox.warning(self, title, text)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt naming)
        if not self.confirm_stop_render() or not self.maybe_save_changes():
            event.ignore()
            return
        log.info("Main window closing")
        self.context.jobs.cancel_all()
        self.preview.shutdown()
        self.media_panel.detach()
        self.job_progress.detach()
        self.renderer.detach()
        self.ai.detach()
        super().closeEvent(event)
