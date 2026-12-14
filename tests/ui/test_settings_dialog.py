import pytest
from conftest import FakeLocator

from creative_studio.errors import ExternalToolError
from creative_studio.storage.settings import AppSettings
from creative_studio.ui.dialogs.settings_dialog import SettingsDialog

pytestmark = pytest.mark.ui


@pytest.fixture
def dialog(qtbot, job_manager, tmp_path):
    created = []

    def build(settings=None, locator=None):
        dlg = SettingsDialog(settings or AppSettings(), default_cache_dir=tmp_path / "default cache",
                             jobs=job_manager, locator=locator or FakeLocator())
        qtbot.addWidget(dlg)
        created.append(dlg)
        return dlg

    yield build
    for dlg in created:
        dlg._job_signals.detach()


def test_fields_show_current_settings(dialog):
    dlg = dialog(AppSettings(ffmpeg_path=r"D:\ff\ffmpeg.exe", log_level="DEBUG"))
    assert dlg.ffmpeg_row.edit.text() == r"D:\ff\ffmpeg.exe"
    assert dlg.ffprobe_row.edit.text() == ""
    assert dlg.log_level.currentText() == "DEBUG"


def test_result_settings_empty_means_default_and_quotes_stripped(dialog):
    original = AppSettings(ffmpeg_path=r"D:\ff\ffmpeg.exe", recent_projects=["keep me"])
    dlg = dialog(original)
    dlg.ffmpeg_row.edit.setText("")
    dlg.ffprobe_row.edit.setText(r'"C:\Program Files\ff\ffprobe.exe"')
    dlg.log_level.setCurrentText("WARNING")
    result = dlg.result_settings()
    assert result.ffmpeg_path is None
    assert result.ffprobe_path == r"C:\Program Files\ff\ffprobe.exe"
    assert result.log_level == "WARNING"
    assert result.recent_projects == ["keep me"]       # untouched fields preserved
    assert original.ffmpeg_path == r"D:\ff\ffmpeg.exe"  # caller's object not mutated


def test_test_button_success(dialog, qtbot):
    locator = FakeLocator()
    dlg = dialog(locator=locator)
    dlg.ffmpeg_row.edit.setText(r"D:\custom\ffmpeg.exe")
    dlg.test_button.click()
    assert not dlg.test_button.isEnabled()
    qtbot.waitUntil(lambda: dlg.test_result.text().startswith("OK"), timeout=5000)
    assert dlg.test_button.isEnabled()
    assert locator.calls == [(r"D:\custom\ffmpeg.exe", None)]


def test_test_button_failure_shows_user_message(dialog, qtbot):
    dlg = dialog(locator=FakeLocator(ExternalToolError("x", user_message="Not a working ffmpeg.")))
    dlg.test_button.click()
    qtbot.waitUntil(lambda: dlg.test_result.text() == "Not a working ffmpeg.", timeout=5000)


def test_accept_creates_cache_folder(dialog, tmp_path):
    dlg = dialog()
    target = tmp_path / "new cache ✓"
    dlg.cache_row.edit.setText(str(target))
    dlg.accept()
    assert target.is_dir()
    assert dlg.result_settings().cache_dir == str(target)


def test_require_approval_checkbox(dialog):
    dlg = dialog(AppSettings())
    assert dlg.require_approval.isChecked()                 # on by default
    dlg.require_approval.setChecked(False)
    assert dlg.result_settings().require_approval is False
    assert dialog(AppSettings(require_approval=False)).require_approval.isChecked() is False


def test_confirm_ai_apply_checkbox(dialog):
    dlg = dialog(AppSettings())
    assert dlg.confirm_ai_apply.isChecked()                 # on by default
    dlg.confirm_ai_apply.setChecked(False)
    assert dlg.result_settings().confirm_ai_apply is False
