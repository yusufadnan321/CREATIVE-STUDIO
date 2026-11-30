import copy
import logging

from creative_studio.storage.settings import SettingsStore


def test_apply_settings_persists_and_sets_log_level(make_context):
    ctx = make_context()
    new = copy.deepcopy(ctx.settings)
    new.log_level = "WARNING"
    ctx.apply_settings(new)
    assert SettingsStore(ctx.base_paths.settings_file).load().log_level == "WARNING"
    assert logging.getLogger().level == logging.WARNING
    assert ctx.locator.calls == []  # FFmpeg-related fields unchanged -> no re-check


def test_changing_ffmpeg_path_triggers_recheck(make_context):
    ctx = make_context()
    new = copy.deepcopy(ctx.settings)
    new.ffmpeg_path = r"D:\tools\ffmpeg.exe"
    ctx.apply_settings(new)
    for job in ctx.jobs.active_jobs():
        ctx.jobs.wait(job.id, timeout=5)
    assert ctx.locator.calls == [(r"D:\tools\ffmpeg.exe", None)]


def test_custom_cache_dir_is_used(make_context, tmp_path):
    ctx = make_context()
    new = copy.deepcopy(ctx.settings)
    new.cache_dir = str(tmp_path / "my cache")
    ctx.apply_settings(new)
    assert ctx.paths.cache_dir == tmp_path / "my cache"
    assert ctx.paths.settings_dir == ctx.base_paths.settings_dir
