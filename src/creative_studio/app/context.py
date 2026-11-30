"""Application context: the long-lived services shared by the UI.

Created once in ``app/main.py`` and passed to the main window. Keeps the UI free of
construction details and makes services easy to replace in tests.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass

from creative_studio.media.ffmpeg_locator import FFmpegLocator
from creative_studio.services.environment import EnvironmentService
from creative_studio.services.jobs import JobManager
from creative_studio.storage.paths import AppPaths
from creative_studio.storage.settings import AppSettings, SettingsStore

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    base_paths: AppPaths            # defaults, before the user's cache override
    settings_store: SettingsStore
    settings: AppSettings
    jobs: JobManager
    locator: FFmpegLocator
    environment: EnvironmentService

    @classmethod
    def create(cls, base_paths: AppPaths, settings_store: SettingsStore, settings: AppSettings) -> AppContext:
        jobs = JobManager()
        locator = FFmpegLocator()
        return cls(base_paths, settings_store, settings, jobs, locator,
                   EnvironmentService(jobs, locator=locator))

    @property
    def paths(self) -> AppPaths:
        return self.base_paths.with_cache_dir(self.settings.cache_dir)

    def check_environment(self, *, force_detect: bool = False) -> None:
        self.environment.check(self.settings.ffmpeg_path, self.settings.ffprobe_path,
                               self.paths.cache_dir, force_detect=force_detect)

    def apply_settings(self, new: AppSettings) -> None:
        """Persist new settings and apply what can change at runtime."""
        old = self.settings
        self.settings_store.save(new)   # raises StorageError; caller shows the message
        self.settings = copy.deepcopy(new)
        logging.getLogger().setLevel(new.log_level)
        log.info("Settings saved")
        if (old.ffmpeg_path, old.ffprobe_path, old.cache_dir) != (
            new.ffmpeg_path, new.ffprobe_path, new.cache_dir
        ):
            self.check_environment()

    def shutdown(self) -> None:
        self.jobs.shutdown(wait=True)
