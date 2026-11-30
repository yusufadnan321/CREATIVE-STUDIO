from pathlib import Path

import pytest

from creative_studio.errors import StorageError
from creative_studio.storage.paths import HOME_ENV_VAR, AppPaths


def test_default_uses_appdata_and_localappdata():
    env = {"APPDATA": r"C:\Users\x\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\x\AppData\Local"}
    paths = AppPaths.default(env)
    assert paths.settings_dir == Path(env["APPDATA"]) / "CreativeStudio"
    assert paths.log_dir == Path(env["LOCALAPPDATA"]) / "CreativeStudio" / "logs"
    assert paths.cache_dir == Path(env["LOCALAPPDATA"]) / "CreativeStudio" / "cache"
    assert paths.settings_file.name == "settings.json"


def test_home_override_places_everything_under_one_root(tmp_path):
    paths = AppPaths.default({HOME_ENV_VAR: str(tmp_path)})
    for d in (paths.settings_dir, paths.log_dir, paths.cache_dir):
        assert d.is_relative_to(tmp_path)


def test_ensure_creates_dirs_with_spaces_and_unicode(app_paths):
    app_paths.ensure()
    assert app_paths.settings_dir.is_dir()
    assert app_paths.log_dir.is_dir()
    assert app_paths.cache_dir.is_dir()


def test_with_cache_dir_overrides_only_cache(app_paths, tmp_path):
    custom = tmp_path / "my cache"
    updated = app_paths.with_cache_dir(custom)
    assert updated.cache_dir == custom
    assert updated.settings_dir == app_paths.settings_dir
    assert app_paths.with_cache_dir(None) is app_paths


def test_ensure_raises_storage_error_when_blocked(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    paths = AppPaths.under(blocker)  # cannot create directories inside a file
    with pytest.raises(StorageError) as info:
        paths.ensure()
    assert "Could not create the folder" in info.value.user_message
