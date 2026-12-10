import pytest
from conftest import FakeLocator
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget

from creative_studio import APP_NAME, __version__
from creative_studio.errors import ExternalToolError
from creative_studio.services.environment import FFmpegState
from creative_studio.ui.main_window import MainWindow
from creative_studio.ui.panels.placeholder import NOT_IMPLEMENTED

pytestmark = pytest.mark.ui


@pytest.fixture
def window(qtbot, make_context):
    def build(locator=None):
        win = MainWindow(make_context(locator))
        qtbot.addWidget(win)
        win.show()
        qtbot.waitExposed(win)
        return win
    return build


def menu_titles(win):
    return [a.text().replace("&", "") for a in win.menuBar().actions()]


def test_title_menus_and_status(window):
    win = window()
    assert win.windowTitle() == f"{APP_NAME} {__version__}"
    assert menu_titles(win) == ["File", "Edit", "View", "Tools", "AI", "Help"]
    assert win.statusBar().currentMessage() == "Ready"
    assert win.ffmpeg_status.text() == "FFmpeg: not checked"


def test_all_docks_are_real_panels(window):
    win = window()
    assert win.centralWidget().objectName() == "previewPanel"   # real since Phase 3
    docks = win.findChildren(QDockWidget)
    assert {d.windowTitle() for d in docks} == {"Media Library", "Properties", "Timeline"}
    assert win.docks["propertiesDock"].widget().objectName() == "propertiesPanel"   # real since Phase 5
    for dock in docks:
        assert NOT_IMPLEMENTED not in getattr(dock.widget(), "text", lambda: "")()


def test_dock_areas(window):
    win = window()
    assert win.dockWidgetArea(win.docks["mediaLibraryDock"]) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert win.dockWidgetArea(win.docks["timelineDock"]) == Qt.DockWidgetArea.BottomDockWidgetArea
    assert win.dockWidgetArea(win.docks["propertiesDock"]) == Qt.DockWidgetArea.RightDockWidgetArea


def test_reset_layout_shows_hidden_docks(window):
    win = window()
    win.docks["timelineDock"].hide()
    win.reset_layout()
    assert win.docks["timelineDock"].isVisible()


def test_startup_check_updates_status_label(window, qtbot):
    win = window()
    win.start()
    qtbot.waitUntil(lambda: win.context.environment.status.state is FFmpegState.AVAILABLE, timeout=5000)
    qtbot.waitUntil(lambda: "libx264" in win.ffmpeg_status.text(), timeout=5000)
    assert win.ffmpeg_status.text() == "FFmpeg 9.1 · Encoder: libx264 (CPU)"


def test_missing_ffmpeg_shown_without_blocking(window, qtbot):
    win = window(FakeLocator(ExternalToolError("x", user_message="ffmpeg was not found.")))
    win.start()
    qtbot.waitUntil(lambda: win.ffmpeg_status.text() == "FFmpeg: not available", timeout=5000)
    assert win.statusBar().currentMessage() == "ffmpeg was not found."
    assert win.ffmpeg_status.toolTip() == "ffmpeg was not found."


def test_project_lifecycle_updates_title_and_actions(window, tmp_path, monkeypatch):
    from creative_studio.ui.dialogs.new_project_dialog import NewProjectDialog
    from PySide6.QtWidgets import QDialog

    win = window()
    assert not win.save_action.isEnabled() and not win.import_action.isEnabled()

    monkeypatch.setattr(NewProjectDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(NewProjectDialog, "location", lambda self: tmp_path)
    monkeypatch.setattr(NewProjectDialog, "project_name", lambda self: "Launch Video")
    win.new_project()
    assert win.windowTitle().startswith("Launch Video — ")
    assert win.save_action.isEnabled() and win.import_action.isEnabled()
    assert win.context.settings.recent_projects == [str(tmp_path / "Launch Video")]

    win.context.projects.mark_dirty()
    assert win.windowTitle().startswith("Launch Video* — ")
    assert win.save_project()
    assert win.windowTitle().startswith("Launch Video — ")

    win.close_project()
    assert win.windowTitle() == f"{APP_NAME} {__version__}"
    win.open_project(tmp_path / "Launch Video")
    assert win.context.projects.project.name == "Launch Video"


def test_unsaved_changes_prompt(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = window()
    win.context.projects.create(tmp_path, "P")
    win.context.projects.mark_dirty()
    monkeypatch.setattr(win, "ask_save_changes", lambda name: QMessageBox.StandardButton.Cancel)
    win.close_project()
    assert win.context.projects.is_open                       # cancelled
    monkeypatch.setattr(win, "ask_save_changes", lambda name: QMessageBox.StandardButton.Discard)
    win.close_project()
    assert not win.context.projects.is_open


def test_open_missing_recent_project_is_forgotten(window, tmp_path, monkeypatch):
    win = window()
    errors = []
    monkeypatch.setattr(win, "show_error", lambda title, text: errors.append(text))
    win.context.remember_project(tmp_path / "gone")
    win.open_project(tmp_path / "gone")
    assert errors and "No project was found" in errors[0]
    assert win.context.settings.recent_projects == []


def test_low_disk_warning_indicator(window, tmp_path, monkeypatch):
    from creative_studio.storage.disk_space import GB, DiskSpace

    win = window()
    win.context.projects.create(tmp_path, "P")
    monkeypatch.setattr(win.context.media, "disk_space", lambda: DiskSpace(tmp_path, GB, 100 * GB))
    win.update_disk_warning()
    assert not win.disk_warning.isHidden() and "Low disk space" in win.disk_warning.text()
    monkeypatch.setattr(win.context.media, "disk_space", lambda: DiskSpace(tmp_path, 50 * GB, 100 * GB))
    win.update_disk_warning()
    assert win.disk_warning.isHidden()


def test_exit_action_closes_window(window):
    win = window()
    win.findChild(type(win.menuBar().actions()[0]), "exitAction").trigger()
    assert not win.isVisible()
