"""Application context: the long-lived services shared by the UI.

Created once in ``app/main.py`` and passed to the main window. Keeps the UI free of
construction details and makes services easy to replace in tests.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from creative_studio.graphics.overlay_renderer import rasterize
from creative_studio.media.ffmpeg_locator import FFmpegInfo, FFmpegLocator
from creative_studio.media.preview import FFmpegPreviewBackend
from creative_studio.services.ai_edit_service import AIEditService
from creative_studio.services.ai_service import AIService
from creative_studio.services.brand_service import BrandService
from creative_studio.services.environment import EnvironmentService
from creative_studio.services.jobs import JobManager
from creative_studio.services.media_library import MediaLibraryService
from creative_studio.services.playback import PreviewBackend
from creative_studio.services.project_service import ProjectService
from creative_studio.services.render_service import RenderService
from creative_studio.services.review_service import ReviewService
from creative_studio.services.timeline_service import TimelineService
from creative_studio.storage.ai_config import AIConfigStore, UsageStore
from creative_studio.storage.credentials import CredentialStore
from creative_studio.storage.library_files import BrandStore, PresetStore, StyleStore
from creative_studio.storage.paths import AppPaths
from creative_studio.storage.settings import AppSettings, SettingsStore, push_recent

log = logging.getLogger(__name__)


def tools_from(environment: EnvironmentService):
    """FFmpeg/FFprobe paths for media operations, or None while FFmpeg is unavailable."""
    def tools() -> FFmpegInfo | None:
        status = environment.status
        return status.ffmpeg if status.available else None
    return tools


def preview_backend_from(tools: Callable[[], FFmpegInfo | None]) -> Callable[[], PreviewBackend | None]:
    """Preview decoding backend for the current FFmpeg (recreated if FFmpeg changes)."""
    cache: dict[str, FFmpegPreviewBackend] = {}

    def backend() -> PreviewBackend | None:
        info = tools()
        if info is None:
            return None
        key = str(info.ffmpeg.path)
        if key not in cache:
            cache.clear()
            cache[key] = FFmpegPreviewBackend(info.ffmpeg.path)
        return cache[key]
    return backend


@dataclass
class AppContext:
    base_paths: AppPaths            # defaults, before the user's cache override
    settings_store: SettingsStore
    settings: AppSettings
    jobs: JobManager
    locator: FFmpegLocator
    environment: EnvironmentService
    projects: ProjectService
    media: MediaLibraryService
    timeline: TimelineService = None              # type: ignore[assignment]  # set in __post_init__
    preview_backend: Callable[[], PreviewBackend | None] = None   # type: ignore[assignment]
    render: RenderService = None                  # type: ignore[assignment]
    brands: BrandService = None                   # type: ignore[assignment]
    review: ReviewService = None                  # type: ignore[assignment]
    ai: AIService = None                          # type: ignore[assignment]  # optional features
    ai_edit: AIEditService = None                 # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.timeline is None:
            self.timeline = TimelineService(self.projects)
        if self.preview_backend is None:
            self.preview_backend = preview_backend_from(tools_from(self.environment))
        if self.render is None:
            self.render = RenderService(self.projects, self.jobs, tools_from(self.environment),
                                        lambda: self.environment.status.encoders, rasterizer=rasterize)
        if self.brands is None:
            self.brands = BrandService(self.projects, BrandStore(self.base_paths.brands_dir),
                                       StyleStore(self.base_paths.styles_file))
        if self.review is None:
            self.review = ReviewService(self.projects, self.render, lambda: self.settings,
                                        PresetStore(self.base_paths.presets_file))
        if self.ai is None:
            self.ai = AIService(AIConfigStore(self.base_paths.ai_providers_file),
                                UsageStore(self.base_paths.ai_usage_file), CredentialStore(), self.jobs,
                                self.projects, tools_from(self.environment))
        if self.ai_edit is None:
            self.ai_edit = AIEditService(self.ai, self.projects, self.timeline, self.media, self.brands.styles)

    @classmethod
    def create(cls, base_paths: AppPaths, settings_store: SettingsStore, settings: AppSettings) -> AppContext:
        jobs = JobManager()
        locator = FFmpegLocator()
        environment = EnvironmentService(jobs, locator=locator)
        projects = ProjectService()
        media = MediaLibraryService(projects, jobs, tools_from(environment))
        return cls(base_paths, settings_store, settings, jobs, locator, environment, projects, media)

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

    # ------------------------------------------------------- recent projects
    def remember_project(self, folder: Path) -> None:
        self._save_recent(push_recent(self.settings.recent_projects, str(folder)))

    def forget_project(self, folder: str) -> None:
        self._save_recent([p for p in self.settings.recent_projects if p.casefold() != folder.casefold()])

    def _save_recent(self, recent: list[str]) -> None:
        self.save_preferences(recent_projects=recent)

    def save_preferences(self, **changes) -> None:
        """Quietly persist small UI preferences (recent projects, preview size, volume).

        These are conveniences: a failed save is logged and never interrupts the user.
        """
        new = copy.deepcopy(self.settings)
        for name, value in changes.items():
            setattr(new, name, value)
        try:
            self.settings_store.save(new)
        except Exception:
            log.exception("Could not save preferences: %s", ", ".join(changes))
        self.settings = new

    def shutdown(self) -> None:
        self.jobs.shutdown(wait=True)
