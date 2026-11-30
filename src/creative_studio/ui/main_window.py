"""Main application window (foundation shell).

Phase 0 provides only the window frame, menus and status bar. Editing panels are
added in later phases; nothing here pretends to be implemented.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import QLabel, QMainWindow, QMessageBox

from creative_studio import APP_NAME, __version__

log = logging.getLogger(__name__)

WELCOME_TEXT = (
    f"<h2>{APP_NAME}</h2>"
    "<p>Foundation build. Projects, media import, editing and export "
    "are <b>not yet implemented</b>.</p>"
)


class MainWindow(QMainWindow):
    def __init__(self, log_dir: Path | None = None) -> None:
        super().__init__()
        self._log_dir = log_dir
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1200, 750)
        self.setMinimumSize(800, 500)

        welcome = QLabel(WELCOME_TEXT)
        welcome.setObjectName("welcomeLabel")
        welcome.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome.setWordWrap(True)
        self.setCentralWidget(welcome)

        self._build_menus()
        self.statusBar().showMessage("Ready")

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        exit_action = QAction("E&xit", self)
        exit_action.setShortcut(QKeySequence.StandardKey.Quit)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        help_menu = self.menuBar().addMenu("&Help")
        logs_action = QAction("Open &Log Folder", self)
        logs_action.setEnabled(self._log_dir is not None)
        logs_action.triggered.connect(self.open_log_folder)
        help_menu.addAction(logs_action)

        about_action = QAction("&About", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

    def open_log_folder(self) -> None:
        if self._log_dir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._log_dir)))

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br>"
            "Local-first creative media studio.",
        )
