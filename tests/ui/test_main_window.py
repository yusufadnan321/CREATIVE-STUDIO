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
    assert menu_titles(win) == ["File", "View", "Tools", "Help"]
    assert win.statusBar().currentMessage() == "Ready"
    assert win.ffmpeg_status.text() == "FFmpeg: not checked"


def test_placeholders_are_clearly_labelled(window):
    win = window()
    assert NOT_IMPLEMENTED in win.centralWidget().text()
    docks = win.findChildren(QDockWidget)
    assert {d.windowTitle() for d in docks} == {"Media Library", "Properties", "Timeline"}
    for dock in docks:
        assert NOT_IMPLEMENTED in dock.widget().text()


def test_dock_areas(window):
    win = window()
    assert win.dockWidgetArea(win.docks["mediaLibraryDock"]) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert win.dockWidgetArea(win.docks["timelineDock"]) == Qt.DockWidgetArea.BottomDockWidgetArea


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


def test_exit_action_closes_window(window):
    win = window()
    win.findChild(type(win.menuBar().actions()[0]), "exitAction").trigger()
    assert not win.isVisible()
