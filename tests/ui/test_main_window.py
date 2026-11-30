import pytest

from creative_studio import APP_NAME, __version__
from creative_studio.ui.main_window import MainWindow

pytestmark = pytest.mark.ui


def test_main_window_shows_title_menus_and_status(qtbot, app_paths):
    window = MainWindow(log_dir=app_paths.log_dir)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    assert window.windowTitle() == f"{APP_NAME} {__version__}"
    menus = [a.text().replace("&", "") for a in window.menuBar().actions()]
    assert menus == ["File", "Help"]
    assert window.statusBar().currentMessage() == "Ready"
    assert "not yet implemented" in window.centralWidget().text()


def test_exit_action_closes_window(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    exit_action = window.menuBar().actions()[0].menu().actions()[0]
    exit_action.trigger()
    assert not window.isVisible()
