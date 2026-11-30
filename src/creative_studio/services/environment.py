"""FFmpeg availability and encoder capabilities, as an application service.

``EnvironmentService.check()`` runs in a background job: it locates FFmpeg/FFprobe
using the current settings, then loads encoder capabilities from cache or detects
them. The latest outcome is available as :attr:`status`; listeners are notified on
every change (on a worker thread — the UI re-emits as Qt signals).
"""

from __future__ import annotations

import enum
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from creative_studio.errors import CreativeStudioError
from creative_studio.media.encoders import (
    EncoderCache,
    EncoderCapabilities,
    EncoderDetector,
    ffmpeg_fingerprint,
)
from creative_studio.media.ffmpeg_locator import FFmpegInfo, FFmpegLocator
from creative_studio.services.jobs import JobContext, JobManager, JobSnapshot

log = logging.getLogger(__name__)

JOB_TAG = "environment"


class FFmpegState(enum.Enum):
    NOT_CHECKED = "not_checked"
    CHECKING = "checking"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class EnvironmentStatus:
    state: FFmpegState = FFmpegState.NOT_CHECKED
    ffmpeg: FFmpegInfo | None = None
    encoders: EncoderCapabilities | None = None
    message: str = ""

    @property
    def available(self) -> bool:
        return self.state is FFmpegState.AVAILABLE


class EnvironmentService:
    def __init__(
        self,
        jobs: JobManager,
        *,
        locator: FFmpegLocator | None = None,
        detector_factory: Callable[..., EncoderDetector] = EncoderDetector,
    ) -> None:
        self._jobs = jobs
        self._locator = locator or FFmpegLocator()
        self._detector_factory = detector_factory
        self._status = EnvironmentStatus()
        self._listeners: list[Callable[[EnvironmentStatus], None]] = []
        self._lock = threading.Lock()
        self._current_job: int | None = None

    @property
    def status(self) -> EnvironmentStatus:
        return self._status

    def add_listener(self, listener: Callable[[EnvironmentStatus], None]) -> None:
        self._listeners.append(listener)

    def check(
        self,
        ffmpeg_path: str | None,
        ffprobe_path: str | None,
        cache_dir: Path,
        *,
        force_detect: bool = False,
    ) -> JobSnapshot:
        """Start a background check, cancelling any check already running."""
        with self._lock:
            if self._current_job is not None:
                self._jobs.cancel(self._current_job)
            self._set(EnvironmentStatus(FFmpegState.CHECKING, message="Checking FFmpeg…"))

            def work(ctx: JobContext) -> EnvironmentStatus:
                return self._check(ctx, ffmpeg_path, ffprobe_path, cache_dir, force_detect)

            snapshot = self._jobs.submit("Check FFmpeg", work, tag=JOB_TAG)
            self._current_job = snapshot.id
            return snapshot

    # ------------------------------------------------------------------ worker
    def _check(self, ctx: JobContext, ffmpeg_path: str | None, ffprobe_path: str | None,
               cache_dir: Path, force_detect: bool) -> EnvironmentStatus:
        try:
            ctx.report(0.05, "Locating FFmpeg…")
            info = self._locator.locate(ffmpeg_path, ffprobe_path)
            ctx.check_cancelled()

            cache = EncoderCache(cache_dir)
            caps = None if force_detect else cache.load(ffmpeg_fingerprint(info.ffmpeg))
            if caps is None:
                ctx.report(0.3, "Testing video encoders…")
                caps = self._detector_factory(info.ffmpeg).detect(lambda: ctx.is_cancelled)
                cache.save(caps)
            else:
                log.info("Encoder capabilities loaded from cache: %s", caps.summary())
            status = EnvironmentStatus(FFmpegState.AVAILABLE, info, caps,
                                       f"FFmpeg {info.ffmpeg.short_version}")
        except CreativeStudioError as exc:
            if ctx.is_cancelled:
                raise
            status = EnvironmentStatus(FFmpegState.UNAVAILABLE, message=exc.user_message)
            log.warning("FFmpeg unavailable: %s", exc)

        with self._lock:  # check() holds the lock until _current_job is assigned
            if ctx.job_id == self._current_job:  # otherwise a newer check supersedes this one
                self._set(status)
        return status

    def _set(self, status: EnvironmentStatus) -> None:
        self._status = status
        for listener in list(self._listeners):
            try:
                listener(status)
            except Exception:
                log.exception("Environment listener failed")
