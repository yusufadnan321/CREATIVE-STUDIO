"""Shared test fixtures.

Every test runs with ``CREATIVE_STUDIO_HOME`` pointing at a temporary directory, so
tests never touch the real user settings, logs or caches.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from creative_studio.storage.paths import HOME_ENV_VAR, AppPaths


@pytest.fixture(autouse=True)
def isolated_app_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # A space and non-ASCII characters mirror real Windows paths (the repo itself has a space).
    home = tmp_path / "app home ✓"
    monkeypatch.setenv(HOME_ENV_VAR, str(home))
    return home


@pytest.fixture
def app_paths(isolated_app_home: Path) -> AppPaths:
    return AppPaths.under(isolated_app_home)


def make_tool_info(name: str = "ffmpeg", path: str | Path | None = None, version: str = "9.1-test"):
    from creative_studio.media.ffmpeg_locator import ToolInfo

    return ToolInfo(name, Path(path or rf"C:\fake\{name}.exe"), version)


class FakeLocator:
    """Stands in for FFmpegLocator: returns fixed info or raises a fixed error."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str | None, str | None]] = []

    def locate(self, ffmpeg_path=None, ffprobe_path=None):
        from creative_studio.media.ffmpeg_locator import FFmpegInfo

        self.calls.append((ffmpeg_path, ffprobe_path))
        if self.error:
            raise self.error
        return FFmpegInfo(make_tool_info("ffmpeg"), make_tool_info("ffprobe"))


class FakeDetector:
    """Stands in for EncoderDetector: CPU works, no hardware."""

    instances = 0

    def __init__(self, ffmpeg) -> None:
        FakeDetector.instances += 1
        self.ffmpeg = ffmpeg

    def detect(self, is_cancelled=None):
        from creative_studio.media.encoders import EncoderCapabilities, ffmpeg_fingerprint

        return EncoderCapabilities(fingerprint=ffmpeg_fingerprint(self.ffmpeg),
                                   listed=["libx264"], cpu_h264_works=True)


@pytest.fixture
def job_manager():
    from creative_studio.services.jobs import JobManager

    manager = JobManager()
    yield manager
    manager.shutdown(wait=True)


@pytest.fixture
def make_context(app_paths, job_manager):
    """Build an AppContext with fake FFmpeg tools (no real processes)."""
    from creative_studio.app.context import AppContext
    from creative_studio.services.environment import EnvironmentService
    from creative_studio.storage.settings import AppSettings, SettingsStore

    def factory(locator=None):
        locator = locator or FakeLocator()
        env = EnvironmentService(job_manager, locator=locator, detector_factory=FakeDetector)
        app_paths.ensure()
        return AppContext(app_paths, SettingsStore(app_paths.settings_file), AppSettings(),
                          job_manager, locator, env)

    return factory


@pytest.fixture(autouse=True)
def _restore_root_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)
