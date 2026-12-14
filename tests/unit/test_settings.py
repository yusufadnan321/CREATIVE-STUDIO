import json

from creative_studio.storage.settings import (
    MAX_RECENT_PROJECTS,
    SETTINGS_SCHEMA_VERSION,
    AppSettings,
    SettingsStore,
)


def test_missing_file_gives_defaults(app_paths):
    settings = SettingsStore(app_paths.settings_file).load()
    assert settings == AppSettings()


def test_round_trip(app_paths):
    store = SettingsStore(app_paths.settings_file)
    original = AppSettings(log_level="DEBUG", ffmpeg_path=r"D:\tools\ffmpeg.exe",
                           cache_dir=r"D:\cache dir", recent_projects=["a", "b"])
    store.save(original)
    assert store.load() == original
    assert not app_paths.settings_file.with_name("settings.json.tmp").exists()


def test_corrupt_file_is_preserved_and_defaults_used(app_paths):
    app_paths.settings_dir.mkdir(parents=True)
    app_paths.settings_file.write_text("{ not json", encoding="utf-8")
    settings = SettingsStore(app_paths.settings_file).load()
    assert settings == AppSettings()
    backups = list(app_paths.settings_dir.glob("settings.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ not json"


def test_non_object_root_treated_as_corrupt(app_paths):
    app_paths.settings_dir.mkdir(parents=True)
    app_paths.settings_file.write_text("[1, 2]", encoding="utf-8")
    assert SettingsStore(app_paths.settings_file).load() == AppSettings()


def test_unknown_keys_ignored_and_invalid_values_reset(app_paths):
    app_paths.settings_dir.mkdir(parents=True)
    data = {
        "log_level": "LOUD",
        "ffmpeg_path": 42,
        "recent_projects": [f"p{i}" for i in range(MAX_RECENT_PROJECTS + 5)],
        "from_the_future": True,
        "require_approval": "nope",
        "last_preset_id": 7,
    }
    app_paths.settings_file.write_text(json.dumps(data), encoding="utf-8")
    settings = SettingsStore(app_paths.settings_file).load()
    assert settings.log_level == "INFO"
    assert settings.ffmpeg_path is None
    assert len(settings.recent_projects) == MAX_RECENT_PROJECTS
    assert settings.require_approval is True and settings.last_preset_id is None
    assert settings.schema_version == SETTINGS_SCHEMA_VERSION


def test_settings_file_contains_no_secret_fields():
    keys = set(AppSettings().to_dict())
    assert not any(word in k for k in keys for word in ("key", "token", "secret", "password"))


def test_confirm_ai_apply_defaults_on_and_is_validated():
    from creative_studio.storage.settings import AppSettings
    assert AppSettings().confirm_ai_apply is True
    assert AppSettings.from_dict({"confirm_ai_apply": "no"}).confirm_ai_apply is True
    assert AppSettings.from_dict({"confirm_ai_apply": False}).confirm_ai_apply is False
