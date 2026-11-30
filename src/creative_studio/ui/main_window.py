"""Main application window.

Layout (Phase 1): Preview in the centre, Media Library on the left, Properties on the
right, Timeline at the bottom. All four are placeholders that say they are not yet
implemented. The status bar shows FFmpeg availability.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QByteArray, Qt, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QKeySequence
from PySide6.QtWidgets import QDialog, QMainWindow, QMessageBox

from creative_studio import APP_NAME, __version__
from creative_studio.app.context import AppContext
from creative_studio.errors import CreativeStudioError
from creative_studio.services.environment import EnvironmentStatus, FFmpegState
from creative_studio.ui.dialogs.settings_dialog import SettingsDialog
from creative_studio.ui.panels.placeholder import PlaceholderPanel, placeholder_dock
from creative_studio.ui.signals import EnvironmentSignals
from creative_studio.ui.widgets.ffmpeg_status import FFmpegStatusLabel

log = logging.getLogger(__name__)

# (title, planned phase, object name, dock area)
DOCKS = (
    ("Media Library", 3, "mediaLibraryDock", Qt.DockWidgetArea.LeftDockWidgetArea),
    ("Properties", 7, "propertiesDock", Qt.DockWidgetArea.RightDockWidgetArea),
    ("Timeline", 5, "timelineDock", Qt.DockWidgetArea.BottomDockWidgetArea),
)


class MainWindow(QMainWindow):
    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1280, 800)
        self.setMinimumSize(900, 560)

        self.preview = PlaceholderPanel("Preview", 4, self)
        self.preview.setObjectName("previewPanel")
        self.setCentralWidget(self.preview)

        self.docks = {}
        for title, phase, name, area in DOCKS:
            dock = placeholder_dock(title, phase, name, self)
            self.addDockWidget(area, dock)
            self.docks[name] = dock
        self._default_state = QByteArray(self.saveState())

        self.ffmpeg_status = FFmpegStatusLabel(self)
        self.statusBar().addPermanentWidget(self.ffmpeg_status)
        self.statusBar().showMessage("Ready")

        self.env_signals = EnvironmentSignals(context.environment, self)
        self.env_signals.status_changed.connect(self.on_environment_status)

        self._build_menus()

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
        file_menu.addAction(self._action("E&xit", self.close, QKeySequence.StandardKey.Quit,
                                         name="exitAction"))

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

        help_menu = bar.addMenu("&Help")
        help_menu.addAction(self._action("Open &Log Folder", self.open_log_folder, name="logsAction"))
        help_menu.addAction(self._action("&About", self.show_about, name="aboutAction"))

    # ----------------------------------------------------------------- actions
    def start(self) -> None:
        """Called once after the window is shown: kick off background checks."""
        self.context.check_environment()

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
            QMessageBox.warning(self, "Settings", exc.user_message)
            return
        self.statusBar().showMessage("Settings saved", 5000)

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
        ffmpeg = (f"FFmpeg {status.ffmpeg.ffmpeg.version}" if status.ffmpeg
                  else "FFmpeg not available")
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br>Local-first creative media studio.<br><br>{ffmpeg}",
        )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt naming)
        log.info("Main window closing")
        super().closeEvent(event)
