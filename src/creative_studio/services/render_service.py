"""Rendering use-cases: export the timeline to an MP4, or make a quick preview render.

* One render at a time, as a background job tagged ``"render"`` (the UI never waits).
* The plan is taken from a snapshot of the timeline, so editing during a render is safe.
  Overlays are drawn into PNGs at that moment by the injected ``rasterizer`` (Qt, GUI
  thread) and written into the job's working folder.
* Working files (filter graph, FFmpeg log, the video being written) live in
  ``<project>/cache/render_tmp/<job>/``; the finished, verified file is then moved to
  its destination. Cancelled or failed renders leave nothing behind.
* An existing file is only replaced when the request says ``overwrite=True`` (the UI
  asks the user first). Original media can never be an output target.
* Previews are clearly marked: low resolution, a visible "PREVIEW" watermark, saved
  under a new name in ``<project>/cache/previews/`` — never in the exports folder.
* Disk space is checked before a render is accepted, again in the job, and watched
  while FFmpeg writes; when space runs out the render stops with a clear message and
  its working files are removed.
* Completion listeners (``add_completion_listener``) are called inside the job, before
  it is reported finished, for every outcome (review state and export history use it).
"""

from __future__ import annotations

import copy
import errno
import logging
import os
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from creative_studio.core.media import MediaType
from creative_studio.core.output import OutputProfile
from creative_studio.core.overlays import TextStyle, text_overlay
from creative_studio.core.project import EXPORTS_DIR_NAME
from creative_studio.errors import CreativeStudioError, OperationCancelled, RenderError
from creative_studio.media.encoders import CPU_H264, EncoderCapabilities
from creative_studio.media.ffmpeg_locator import FFmpegInfo
from creative_studio.media.probe import probe_file
from creative_studio.media.render import (
    DEFAULT_QUALITY,
    PREVIEW_MAX_HEIGHT,
    PREVIEW_QUALITY,
    RenderPlan,
    build_args,
    build_filter_graph,
    build_plan,
    choose_encoder,
    quality_by_key,
    run_render,
)
from creative_studio.media.render_layers import RenderOverlay
from creative_studio.services.jobs import JobContext, JobManager, JobSnapshot
from creative_studio.services.project_service import ProjectService
from creative_studio.storage.disk_space import GB, check_disk_space, format_size

log = logging.getLogger(__name__)

JOB_TAG = "render"
RENDER_TMP_DIR_NAME = "render_tmp"
PREVIEW_DIR_NAME = "previews"
PREVIEW_FILE_PREFIX = "preview-"
OUTPUT_SUFFIX = ".mp4"
SAFETY_MARGIN_BYTES = 200 * 1024 ** 2
LOW_SPACE_STOP_BYTES = 64 * 1024 ** 2      # stop a running render below this much free space
SPACE_CHECK_INTERVAL_S = 2.0
WATERMARK_TEXT = "PREVIEW · low resolution · not the final video"
OUTCOME_COMPLETED, OUTCOME_FAILED, OUTCOME_CANCELLED = "completed", "failed", "cancelled"
_INVALID_NAME_CHARS = set('<>:"/\\|?*')


@dataclass(frozen=True)
class RenderRequest:
    output: Path
    quality: str = DEFAULT_QUALITY
    encoder: str | None = None     # None → libx264 (CPU)
    overwrite: bool = False        # the user approved replacing an existing file
    preview: bool = False
    profile: OutputProfile | None = None   # output format (None = the project's format)
    preset: str = ""               # name of the export preset, for the history
    fingerprint: str = ""          # content fingerprint of what is rendered (review state)
    approved: bool = False         # final export of an approved preview


@dataclass(frozen=True)
class RenderResult:
    output: Path
    duration: float
    size_bytes: int
    encoder: str
    width: int
    height: int
    fps: float
    elapsed: float
    preview: bool = False
    fingerprint: str = ""
    preset: str = ""


def estimate_size(plan: RenderPlan) -> int:
    """Rough upper estimate of the output size (bytes), for the free-space check."""
    p = plan.profile
    video_bps = p.width * p.height * p.fps * (0.25 if plan.quality.crf <= 21 else 0.15)
    audio_bps = plan.quality.audio_kbps * 1000
    return int(plan.duration * (video_bps + audio_bps) / 8)


def same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (OSError, ValueError):
        return False


def safe_file_name(name: str) -> str:
    cleaned = "".join("_" if ch in _INVALID_NAME_CHARS or ord(ch) < 32 else ch for ch in name).strip(" .")
    return cleaned or "export"


class RenderService:
    def __init__(
        self,
        projects: ProjectService,
        jobs: JobManager,
        tools: Callable[[], FFmpegInfo | None],
        encoders: Callable[[], EncoderCapabilities | None],
        *,
        runner: Callable[..., None] = run_render,
        prober: Callable[..., tuple] = probe_file,
        rasterizer: Callable[..., object] | None = None,
    ) -> None:
        """``rasterizer(overlay, width, height)`` returns an object with ``png``, ``x``, ``y``
        (see ``graphics.overlay_renderer.rasterize``); needed only for overlays."""
        self._projects = projects
        self._jobs = jobs
        self._tools = tools
        self._encoders = encoders
        self._run = runner
        self._probe = prober
        self._rasterize = rasterizer
        self._current: int | None = None
        self._completion: list[Callable[[RenderRequest, RenderResult | None, str, str], None]] = []

    def add_completion_listener(self, listener: Callable[[RenderRequest, RenderResult | None, str, str], None]
                                ) -> None:
        """``listener(request, result_or_None, outcome, message)`` — called on the job's
        worker thread when a render completed, failed or was cancelled."""
        self._completion.append(listener)

    # -------------------------------------------------------------- queries
    @property
    def busy(self) -> bool:
        if self._current is None:
            return False
        snapshot = self._jobs.get(self._current)
        return snapshot is not None and not snapshot.state.finished

    def available_encoders(self) -> list[str]:
        """libx264 plus hardware encoders that passed the test encode on this PC."""
        caps = self._encoders()
        if caps is None:
            return [CPU_H264]
        found = [CPU_H264] if caps.cpu_h264_works else []
        return found + list(caps.working_hardware)

    def default_output_path(self) -> Path:
        """``<project>/exports/<project name>.mp4``, numbered if that file exists."""
        folder, project = self._projects.folder, self._projects.project
        if folder is None or project is None:
            raise RenderError("no project open", user_message="Open or create a project first.")
        base = safe_file_name(project.name)
        target = folder / EXPORTS_DIR_NAME / f"{base}{OUTPUT_SUFFIX}"
        number = 2
        while target.exists():
            target = folder / EXPORTS_DIR_NAME / f"{base} ({number}){OUTPUT_SUFFIX}"
            number += 1
        return target

    def preview_dir(self) -> Path | None:
        cache = self._projects.cache_dir
        return cache / PREVIEW_DIR_NAME if cache else None

    def new_preview_path(self) -> Path | None:
        """A new file name for each preview, so a preview being watched is never replaced."""
        folder = self.preview_dir()
        if folder is None:
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return folder / f"{PREVIEW_FILE_PREFIX}{stamp}-{uuid.uuid4().hex[:6]}{OUTPUT_SUFFIX}"

    def remove_previews(self, keep: Path | None = None) -> int:
        """Delete preview files except ``keep`` (files still open are skipped)."""
        folder, removed = self.preview_dir(), 0
        if folder is None or not folder.is_dir():
            return 0
        for path in folder.glob(f"*{OUTPUT_SUFFIX}"):
            if keep is not None and same_file(path, keep):
                continue
            try:
                path.unlink()
                removed += 1
            except OSError:
                log.debug("Preview %s is in use; kept for now", path.name)
        return removed

    # --------------------------------------------------------------- start
    def export(self, request: RenderRequest) -> JobSnapshot:
        """Validate now (raises RenderError with a user message), render in the background."""
        output = Path(request.output)
        if output.suffix.lower() != OUTPUT_SUFFIX:
            output = output.with_name(output.name + OUTPUT_SUFFIX)
        request = replace(request, output=output, preview=False)
        plan = self._plan(quality_by_key(request.quality), request.encoder, None, request.profile)
        self._check_output(plan, output, request.overwrite)
        self._check_space(plan, output.parent, self._projects.cache_dir)
        return self._submit(f"Export {output.name}", plan, request)

    def preview(self, profile: OutputProfile | None = None, fingerprint: str = "") -> JobSnapshot:
        """A quick, low-quality, watermarked render of the whole timeline (≤540p) into
        the project cache. ``profile``: the output format it previews (None = project's)."""
        target = self.new_preview_path()
        if target is None:
            raise RenderError("no project open", user_message="Open or create a project first.")
        plan = self._plan(PREVIEW_QUALITY, None, PREVIEW_MAX_HEIGHT, profile, watermark=True)
        self._check_space(plan, target.parent)
        request = RenderRequest(target, PREVIEW_QUALITY.key, plan.encoder, overwrite=True, preview=True,
                                profile=profile, fingerprint=fingerprint)
        return self._submit("Preview render", plan, request)

    def cancel(self) -> None:
        if self._current is not None:
            self._jobs.cancel(self._current)

    # ------------------------------------------------------------- helpers
    def _plan(self, quality, encoder: str | None, max_height: int | None,
              profile: OutputProfile | None = None, watermark: bool = False) -> RenderPlan:
        if self.busy:
            raise RenderError("render already running",
                              user_message="A render is already running. Wait for it or cancel it first.")
        if self._tools() is None:
            raise RenderError("FFmpeg unavailable", user_message="FFmpeg is not available. Check Tools → Settings.")
        caps = self._encoders()
        chosen = choose_encoder(encoder, caps.cpu_h264_works if caps else True,
                                caps.working_hardware if caps else [])
        if encoder and chosen != encoder:
            log.warning("Encoder %s is not available; using %s", encoder, chosen)
        with self._projects.lock:
            project = self._projects.project
            if project is None:
                raise RenderError("no project open", user_message="Open or create a project first.")
            profile = OutputProfile.from_dict((profile or project.settings.output).to_dict())
            if max_height is not None:
                profile = profile.scaled_to_height(max_height)
            timeline = copy.deepcopy(project.timeline)
            media = {m.id: copy.copy(m) for m in project.media}
        overlays = self._draw_overlays(timeline.overlays, profile)
        if watermark:
            overlays += self._watermark(profile, timeline.duration)
        return build_plan(timeline.clips, media.get, profile, quality, chosen, overlays=overlays,
                          music=timeline.music, mix=timeline.mix)

    def _draw_overlays(self, overlays, profile: OutputProfile) -> list[RenderOverlay]:
        if not overlays:
            return []
        if self._rasterize is None:
            raise RenderError("no overlay rasterizer", user_message="Overlays cannot be drawn in this setup.")
        result = []
        for overlay in overlays:
            raster = self._rasterize(overlay, profile.width, profile.height)
            result.append(RenderOverlay(raster.png, raster.x, raster.y, overlay.start, overlay.duration,
                                        overlay.fade_in, overlay.fade_out))
        return result

    def _watermark(self, profile: OutputProfile, duration: float) -> list[RenderOverlay]:
        """A "PREVIEW" label across the top of preview renders, for the whole video."""
        if self._rasterize is None or duration <= 0:
            return []
        label = text_overlay(WATERMARK_TEXT, TextStyle(font_size=34, bold=True, color="#FFD54F",
                                                       background=True, background_color="#000000",
                                                       background_opacity=0.6, padding=14,
                                                       anchor="top", x=0.5, y=0.02, max_width=0.95),
                             start=0.0, duration=duration)
        raster = self._rasterize(label, profile.width, profile.height)
        return [RenderOverlay(raster.png, raster.x, raster.y, 0.0, duration)]

    def _check_output(self, plan: RenderPlan, output: Path, overwrite: bool) -> None:
        if any(same_file(output, src) for src in plan.source_paths):
            raise RenderError("output is a source file",
                              user_message="The export cannot replace one of your original media files. "
                                           "Choose another file name.")
        if output.exists() and not overwrite:
            raise RenderError("output exists", user_message=f"{output.name} already exists.")
        if output.exists() and not output.is_file():
            raise RenderError("output is a folder", user_message=f"{output.name} is a folder, not a file.")

    def _submit(self, name: str, plan: RenderPlan, request: RenderRequest) -> JobSnapshot:
        cache = self._projects.cache_dir
        tools = self._tools()
        assert cache is not None and tools is not None

        def work(ctx: JobContext) -> RenderResult:
            try:
                result = self._render(ctx, plan, request, cache, tools)
            except OperationCancelled:
                self._completed(request, None, OUTCOME_CANCELLED, "Cancelled")
                raise
            except CreativeStudioError as exc:
                self._completed(request, None, OUTCOME_FAILED, exc.user_message)
                raise
            except Exception as exc:
                self._completed(request, None, OUTCOME_FAILED, str(exc) or type(exc).__name__)
                raise
            self._completed(request, result, OUTCOME_COMPLETED, "")
            return result

        snapshot = self._jobs.submit(name, work, tag=JOB_TAG)
        self._current = snapshot.id
        log.info("%s: %d clip(s), %.2f s, %s, %s, %s", name, len(plan.clips), plan.duration,
                 plan.profile.describe(), plan.quality.key, plan.encoder)
        return snapshot

    def _completed(self, request: RenderRequest, result: RenderResult | None, outcome: str, message: str) -> None:
        for listener in list(self._completion):
            try:
                listener(request, result, outcome, message)
            except Exception:
                log.exception("Render completion listener failed")

    def _render(self, ctx: JobContext, plan: RenderPlan, request: RenderRequest, cache: Path,
                tools: FFmpegInfo) -> RenderResult:
        started = time.monotonic()
        work_dir = cache / RENDER_TMP_DIR_NAME / f"job-{ctx.job_id}-{uuid.uuid4().hex[:8]}"
        try:
            try:
                work_dir.mkdir(parents=True, exist_ok=False)
                request.output.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise RenderError(f"cannot create folders: {exc}",
                                  user_message="The output or working folder could not be created.") from exc
            self._check_space(plan, work_dir, request.output)
            ctx.report(0.0, "Preparing render…")

            graph = work_dir / "filter_graph.txt"
            graph.write_text(build_filter_graph(plan), encoding="utf-8")
            overlay_files = []
            for index, overlay in enumerate(plan.overlays):
                path = work_dir / f"overlay_{index:03d}.png"
                path.write_bytes(overlay.image)
                overlay_files.append(path)
            temp_output = work_dir / f"render{OUTPUT_SUFFIX}"
            args = build_args(tools.ffmpeg.path, plan, graph, temp_output, tools.ffmpeg.version, overlay_files)

            total = plan.duration

            def progress(fraction: float, seconds: float) -> None:
                ctx.report(fraction * 0.97, f"Rendering… {seconds:.1f} of {total:.1f} s")

            watch = _SpaceWatch(work_dir, request.output.parent)
            try:
                self._run(args, total, work_dir / "ffmpeg.log", on_progress=progress,
                          is_cancelled=lambda: ctx.is_cancelled or watch.low())
            except OperationCancelled:
                if watch.tripped and not ctx.is_cancelled:
                    raise watch.error() from None
                raise
            except RenderError as exc:
                if _is_disk_full(str(exc)):
                    raise _disk_full_error(work_dir) from exc
                raise
            if watch.tripped:
                raise watch.error()
            ctx.check_cancelled()

            ctx.report(0.98, "Checking the rendered file…")
            self._verify(tools, temp_output, plan)
            ctx.check_cancelled()
            self._deliver(temp_output, request)
            size = request.output.stat().st_size
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
        result = RenderResult(request.output, plan.duration, size, plan.encoder, plan.profile.width,
                              plan.profile.height, plan.profile.fps, time.monotonic() - started,
                              request.preview, request.fingerprint, request.preset)
        log.info("Rendered %s (%.1f s of video in %.1f s, %d bytes)", result.output, result.duration,
                 result.elapsed, size)
        return result

    @staticmethod
    def _check_space(plan: RenderPlan, *folders: Path | None) -> None:
        """Refuse to start when a folder's drive has less than the estimated size plus a
        safety margin free. Folders that do not exist yet are checked at their nearest
        existing parent."""
        needed = estimate_size(plan) + SAFETY_MARGIN_BYTES
        for folder in folders:
            if folder is None:
                continue
            existing = Path(folder)
            while not existing.exists() and existing.parent != existing:
                existing = existing.parent
            space = check_disk_space(existing)
            if space is not None and space.free_bytes < needed:
                raise RenderError(
                    f"low disk space at {folder}: {space.free_bytes} < {needed}",
                    user_message=f"Not enough free disk space on {existing.anchor or existing} "
                                 f"({format_size(space.free_bytes)} free); about {needed / GB:.1f} GB is "
                                 "needed for this render.\n\nFree up space, choose a folder on another "
                                 "drive, or pick a smaller format/quality.")

    def _verify(self, tools: FFmpegInfo, path: Path, plan: RenderPlan) -> None:
        try:
            media_type, info = self._probe(tools.ffprobe.path, path)
        except CreativeStudioError as exc:
            raise RenderError(f"rendered file unreadable: {exc}",
                              user_message="The rendered file could not be verified.") from exc
        tolerance = max(0.5, 2 / plan.profile.fps)
        if media_type is not MediaType.VIDEO or info.duration is None \
                or abs(info.duration - plan.duration) > tolerance \
                or (info.width, info.height) != (plan.profile.width, plan.profile.height):
            raise RenderError(
                f"rendered file mismatch: {media_type} {info.duration} {info.width}x{info.height}",
                user_message="The rendered file is incomplete or does not match the settings.")

    @staticmethod
    def _deliver(temp_output: Path, request: RenderRequest) -> None:
        """Move the verified file to its destination without ever leaving a half-written
        file there. Replaces an existing file only if the user approved it."""
        target = request.output
        if target.exists() and not request.overwrite:
            raise RenderError("output appeared during render",
                              user_message=f"{target.name} was created by something else during "
                                           "rendering and was not replaced.")
        try:
            os.replace(temp_output, target)
            return
        except OSError:
            pass   # e.g. a different drive: copy next to the target, then swap in
        partial = target.with_name(f".{target.stem}.{uuid.uuid4().hex[:6]}.partial{OUTPUT_SUFFIX}")
        try:
            shutil.copy2(temp_output, partial)
            os.replace(partial, target)
        except OSError as exc:
            partial.unlink(missing_ok=True)
            if exc.errno == errno.ENOSPC or _is_disk_full(str(exc)):
                raise _disk_full_error(target.parent) from exc
            raise RenderError(f"cannot write {target}: {exc}",
                              user_message=f"The video could not be saved to:\n{target}") from exc


def _is_disk_full(text: str) -> bool:
    lowered = text.lower()
    return "no space left" in lowered or "not enough space" in lowered or "disk full" in lowered


def _disk_full_error(folder: Path) -> RenderError:
    return RenderError(f"disk full at {folder}",
                       user_message=f"The disk ran out of space while rendering ({Path(folder).anchor or folder}). "
                                    "The unfinished video was removed; nothing else was changed.\n\n"
                                    "Free up space or export to another drive, then try again.")


class _SpaceWatch:
    """Checks free space on the render drives every few seconds while FFmpeg runs."""

    def __init__(self, *folders: Path) -> None:
        self.folders = folders
        self.tripped: Path | None = None
        self._next = 0.0

    def low(self) -> bool:
        if self.tripped is not None:
            return True
        now = time.monotonic()
        if now < self._next:
            return False
        self._next = now + SPACE_CHECK_INTERVAL_S
        for folder in self.folders:
            space = check_disk_space(folder)
            if space is not None and space.free_bytes < LOW_SPACE_STOP_BYTES:
                log.warning("Free space at %s fell to %d bytes; stopping the render", folder, space.free_bytes)
                self.tripped = folder
                return True
        return False

    def error(self) -> RenderError:
        return _disk_full_error(self.tripped or self.folders[0])
