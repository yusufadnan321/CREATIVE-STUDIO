"""Media library: importing, inspecting, organising and relinking media references.

Rules enforced here:
* Original files are only ever *read* (stat, fingerprint, FFprobe, thumbnail decode).
  Nothing here writes to, moves, copies or deletes an original file.
* Generated data (thumbnails) goes into the project's ``cache`` folder.
* Long operations run as background jobs; the project is modified under
  ``ProjectService.lock`` and listeners are notified after every change.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from creative_studio.core.media import SUPPORTED_EXTENSIONS, MediaItem, MediaStatus
from creative_studio.core.project import CACHE_DIR_NAME, THUMBNAIL_DIR_NAME
from creative_studio.errors import CreativeStudioError, MediaError, OperationCancelled, ProjectError
from creative_studio.media.ffmpeg_locator import FFmpegInfo
from creative_studio.media.fingerprint import file_fingerprint
from creative_studio.media.probe import probe_file
from creative_studio.media.thumbnails import generate_thumbnail
from creative_studio.services.jobs import JobContext, JobManager, JobSnapshot
from creative_studio.services.project_service import ProjectService
from creative_studio.storage.disk_space import DiskSpace, check_disk_space

log = logging.getLogger(__name__)

MAX_FOLDER_SCAN_FILES = 20_000   # safety limit when scanning folders
JOB_TAG = "media"


def path_key(path: Path | str) -> str:
    """Normalised key for comparing paths on Windows (case-insensitive, absolute)."""
    return os.path.normcase(os.path.abspath(str(path)))


def relative_to_project(path: Path, folder: Path) -> str | None:
    try:
        return os.path.relpath(path, folder)
    except ValueError:  # different drive
        return None


def scan_folder(folder: Path, limit: int = MAX_FOLDER_SCAN_FILES) -> list[Path]:
    """Supported media files under ``folder`` (recursive, sorted, hidden files skipped)."""
    found: list[Path] = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if not name.startswith(".") and Path(name).suffix.lower() in SUPPORTED_EXTENSIONS:
                found.append(Path(root) / name)
                if len(found) >= limit:
                    log.warning("Folder scan stopped at %d files: %s", limit, folder)
                    return found
    return found


@dataclass
class ImportReport:
    imported: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)   # (file, user-safe reason)
    thumbnail_failures: list[str] = field(default_factory=list)
    cancelled: bool = False

    def summary(self) -> str:
        parts = [f"{len(self.imported)} imported"]
        if self.duplicates:
            parts.append(f"{len(self.duplicates)} already in project")
        if self.failed:
            parts.append(f"{len(self.failed)} failed")
        if self.cancelled:
            parts.append("cancelled")
        return ", ".join(parts)


@dataclass
class StatusReport:
    ok: int = 0
    missing: int = 0
    changed: int = 0
    relocated: int = 0          # found automatically via the project-relative path
    thumbnails_created: int = 0


@dataclass
class RelinkOutcome:
    item_id: str
    relinked: bool
    needs_confirmation: bool = False   # the chosen file's content differs from the original


@dataclass
class RelinkFolderReport:
    relinked: list[str] = field(default_factory=list)
    still_missing: list[str] = field(default_factory=list)


class MediaLibraryService:
    def __init__(
        self,
        projects: ProjectService,
        jobs: JobManager,
        tools: Callable[[], FFmpegInfo | None],
        *,
        probe: Callable = probe_file,
        thumbnailer: Callable = generate_thumbnail,
    ) -> None:
        self._projects = projects
        self._jobs = jobs
        self._tools = tools
        self._probe = probe
        self._thumbnailer = thumbnailer
        self._listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------ observers
    def add_listener(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def _changed(self, *, dirty: bool = True) -> None:
        if dirty:
            self._projects.mark_dirty()
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("Media listener failed")

    # -------------------------------------------------------------- queries
    def items(self) -> list[MediaItem]:
        with self._projects.lock:
            project = self._projects.project
            return list(project.media) if project else []

    def categories(self) -> list[str]:
        with self._projects.lock:
            project = self._projects.project
            return sorted(project.categories, key=str.casefold) if project else []

    def thumbnail_path(self, item: MediaItem) -> Path | None:
        folder = self._projects.folder
        return folder / item.thumbnail if folder and item.thumbnail else None

    def disk_space(self) -> DiskSpace | None:
        folder = self._projects.folder
        return check_disk_space(folder) if folder else None

    # ---------------------------------------------------------- preconditions
    def _require_project(self) -> Path:
        folder = self._projects.folder
        if folder is None:
            raise ProjectError("no project open", user_message="Create or open a project first.")
        return folder

    def _require_tools(self) -> FFmpegInfo:
        tools = self._tools()
        if tools is None:
            raise MediaError("FFmpeg unavailable",
                             user_message="FFmpeg is not available. Check Tools → Settings.")
        return tools

    # ---------------------------------------------------------------- import
    def import_paths(self, paths: Iterable[Path]) -> JobSnapshot:
        """Import files and/or folders (scanned recursively) in the background."""
        self._require_project()
        tools = self._require_tools()
        paths = [Path(p) for p in paths]
        return self._jobs.submit(f"Import {len(paths)} item(s)",
                                 lambda ctx: self._import(ctx, paths, tools), tag=JOB_TAG)

    def _import(self, ctx: JobContext, paths: list[Path], tools: FFmpegInfo) -> ImportReport:
        report = ImportReport()
        ctx.report(0.0, "Scanning…")
        files: list[Path] = []
        for p in paths:
            files.extend(scan_folder(p) if p.is_dir() else [p])

        project = self._projects.project
        seen = {path_key(m.path) for m in self.items()}
        try:
            for index, path in enumerate(files):
                ctx.check_cancelled()
                ctx.report(index / max(len(files), 1), f"Importing {path.name} ({index + 1}/{len(files)})")
                key = path_key(path)
                if key in seen:
                    report.duplicates.append(path.name)
                    continue
                seen.add(key)
                try:
                    item = self._inspect(ctx, path, tools)
                except OperationCancelled:
                    raise
                except CreativeStudioError as exc:
                    log.warning("Import failed for %s: %s", path, exc)
                    report.failed.append((path.name, exc.user_message))
                    continue
                if not self._make_thumbnail(ctx, item, tools):
                    report.thumbnail_failures.append(path.name)
                if not self._add(item, project):
                    log.info("Project closed or replaced during import; stopping")
                    break
                report.imported.append(path.name)
        except OperationCancelled:
            report.cancelled = True
        log.info("Import finished: %s", report.summary())
        return report

    def _inspect(self, ctx: JobContext, path: Path, tools: FFmpegInfo) -> MediaItem:
        try:
            resolved = path.resolve(strict=True)
            stat = resolved.stat()
            fingerprint = file_fingerprint(resolved)
        except FileNotFoundError as exc:
            raise MediaError(str(exc), user_message="The file does not exist.") from exc
        except OSError as exc:
            raise MediaError(str(exc), user_message="The file could not be read.") from exc
        if not resolved.is_file():
            raise MediaError(f"{resolved} is not a file", user_message="Not a file.")
        media_type, info = self._probe(tools.ffprobe.path, resolved, is_cancelled=lambda: ctx.is_cancelled)
        folder = self._require_project()
        return MediaItem(
            path=str(resolved), media_type=media_type, file_size=stat.st_size,
            modified_time=stat.st_mtime, fingerprint=fingerprint, info=info,
            relative_path=relative_to_project(resolved, folder), status=MediaStatus.OK,
        )

    def _make_thumbnail(self, ctx: JobContext, item: MediaItem, tools: FFmpegInfo) -> bool:
        """Thumbnail failures are not fatal: the item is kept with a generic icon."""
        thumb_dir = self._projects.thumbnail_dir
        if thumb_dir is None:
            return False
        target = thumb_dir / f"{item.id}.jpg"
        try:
            self._thumbnailer(tools.ffmpeg.path, Path(item.path), target, item.media_type, item.info,
                              is_cancelled=lambda: ctx.is_cancelled)
        except OperationCancelled:
            raise
        except CreativeStudioError as exc:
            log.warning("Thumbnail failed for %s: %s", item.path, exc)
            return False
        item.thumbnail = f"{CACHE_DIR_NAME}/{THUMBNAIL_DIR_NAME}/{target.name}"
        return True

    def _add(self, item: MediaItem, expected_project) -> bool:
        """Add to the project the import started in; refuse if it was closed/replaced."""
        with self._projects.lock:
            project = self._projects.project
            if project is None or project is not expected_project:
                return False
            project.media.append(item)
        self._changed()
        return True

    # ------------------------------------------------------------- organise
    def remove(self, item_ids: Iterable[str]) -> int:
        """Remove references from the project. Original files are NOT touched;
        only the items' generated thumbnails are deleted from the project cache."""
        ids = set(item_ids)
        with self._projects.lock:
            project = self._projects.project
            if project is None:
                return 0
            removed = [m for m in project.media if m.id in ids]
            project.media = [m for m in project.media if m.id not in ids]
        for item in removed:
            thumb = self.thumbnail_path(item)
            if thumb is not None:
                thumb.unlink(missing_ok=True)
        if removed:
            log.info("Removed %d media reference(s) from project (original files untouched)", len(removed))
            self._changed()
        return len(removed)

    def set_category(self, item_ids: Iterable[str], category: str) -> None:
        category = category.strip()
        ids = set(item_ids)
        with self._projects.lock:
            project = self._projects.project
            if project is None:
                return
            if category and category not in project.categories:
                project.categories.append(category)
            for item in project.media:
                if item.id in ids:
                    item.category = category
        self._changed()

    def add_category(self, name: str) -> bool:
        name = name.strip()
        with self._projects.lock:
            project = self._projects.project
            if project is None or not name or name.casefold() in {c.casefold() for c in project.categories}:
                return False
            project.categories.append(name)
        self._changed()
        return True

    def remove_category(self, name: str) -> None:
        """Delete a category; its items become uncategorised (media is kept)."""
        with self._projects.lock:
            project = self._projects.project
            if project is None or name not in project.categories:
                return
            project.categories.remove(name)
            for item in project.media:
                if item.category == name:
                    item.category = ""
        self._changed()

    # ------------------------------------------------------ status & relink
    def check_status(self) -> JobSnapshot:
        """Check every original file; auto-relocate via the relative path; recreate
        missing thumbnails for available files."""
        self._require_project()
        return self._jobs.submit("Check media files", self._check_status, tag=JOB_TAG)

    def _check_status(self, ctx: JobContext) -> StatusReport:
        report = StatusReport()
        folder = self._require_project()
        items = self.items()
        dirty = False
        for index, item in enumerate(items):
            ctx.check_cancelled()
            ctx.report(index / max(len(items), 1), f"Checking {item.filename}")
            status, new_path = self._evaluate(item, folder)
            with self._projects.lock:
                item.status = status
                if new_path is not None:
                    log.info("Media relocated via project-relative path: %s -> %s", item.path, new_path)
                    item.path = str(new_path)
                    item.modified_time = new_path.stat().st_mtime
                    report.relocated += 1
                    dirty = True
            report.ok += status is MediaStatus.OK
            report.missing += status is MediaStatus.MISSING
            report.changed += status is MediaStatus.CHANGED
        self._changed(dirty=dirty)

        tools = self._tools()
        if tools is not None:
            for item in items:
                ctx.check_cancelled()
                thumb = self.thumbnail_path(item)
                if item.status is MediaStatus.OK and (thumb is None or not thumb.is_file()):
                    ctx.report(None, f"Creating preview for {item.filename}")
                    if self._make_thumbnail(ctx, item, tools):
                        report.thumbnails_created += 1
            if report.thumbnails_created:
                self._changed()
        log.info("Media check: %s", report)
        return report

    @staticmethod
    def _evaluate(item: MediaItem, folder: Path) -> tuple[MediaStatus, Path | None]:
        path = Path(item.path)
        try:
            if path.is_file():
                stat = path.stat()
                if stat.st_size == item.file_size and stat.st_mtime == item.modified_time:
                    return MediaStatus.OK, None
                same = file_fingerprint(path) == item.fingerprint
                return (MediaStatus.OK if same else MediaStatus.CHANGED), None
            if item.relative_path:
                candidate = (folder / item.relative_path).resolve()
                if candidate.is_file() and file_fingerprint(candidate) == item.fingerprint:
                    return MediaStatus.OK, candidate
        except OSError as exc:
            log.warning("Cannot check %s: %s", path, exc)
        return MediaStatus.MISSING, None

    def relink(self, item_id: str, new_path: Path, *, accept_different: bool = False) -> JobSnapshot:
        self._require_project()
        tools = self._require_tools()
        return self._jobs.submit("Relink media",
                                 lambda ctx: self._relink(ctx, item_id, Path(new_path), tools, accept_different),
                                 tag=JOB_TAG)

    def _relink(self, ctx: JobContext, item_id: str, new_path: Path, tools: FFmpegInfo,
                accept_different: bool) -> RelinkOutcome:
        with self._projects.lock:
            project = self._projects.project
            item = project.find(item_id) if project else None
        if item is None:
            raise MediaError(f"unknown item {item_id}", user_message="The media item no longer exists.")
        try:
            fingerprint = file_fingerprint(new_path)
        except OSError as exc:
            raise MediaError(str(exc), user_message="The chosen file could not be read.") from exc
        same = fingerprint == item.fingerprint
        if not same and not accept_different:
            return RelinkOutcome(item_id, relinked=False, needs_confirmation=True)
        replacement = self._inspect(ctx, new_path, tools)
        if replacement.media_type is not item.media_type and not accept_different:
            return RelinkOutcome(item_id, relinked=False, needs_confirmation=True)
        self._apply_relink(item, replacement)
        thumb = self.thumbnail_path(item)
        if not same or thumb is None or not thumb.is_file():
            self._make_thumbnail(ctx, item, tools)
        self._changed()
        return RelinkOutcome(item_id, relinked=True)

    def _apply_relink(self, item: MediaItem, replacement: MediaItem) -> None:
        with self._projects.lock:
            item.path = replacement.path
            item.relative_path = replacement.relative_path
            item.file_size = replacement.file_size
            item.modified_time = replacement.modified_time
            item.fingerprint = replacement.fingerprint
            item.media_type = replacement.media_type
            item.info = replacement.info
            item.status = MediaStatus.OK
        log.info("Relinked media %s -> %s", item.id, item.path)

    def relink_from_folder(self, folder: Path) -> JobSnapshot:
        """Search ``folder`` for all missing items (same size + fingerprint; renamed
        files are found too) and relink every match."""
        self._require_project()
        tools = self._require_tools()
        return self._jobs.submit("Find missing media",
                                 lambda ctx: self._relink_folder(ctx, Path(folder), tools), tag=JOB_TAG)

    def _relink_folder(self, ctx: JobContext, folder: Path, tools: FFmpegInfo) -> RelinkFolderReport:
        report = RelinkFolderReport()
        missing = [m for m in self.items() if m.status is MediaStatus.MISSING]
        ctx.report(None, "Scanning folder…")
        by_size: dict[int, list[Path]] = {}
        for path in scan_folder(folder):
            ctx.check_cancelled()
            try:
                by_size.setdefault(path.stat().st_size, []).append(path)
            except OSError:
                continue
        for index, item in enumerate(missing):
            ctx.check_cancelled()
            ctx.report(index / max(len(missing), 1), f"Looking for {item.filename}")
            # Same-name candidates first, then renamed files of the same size.
            candidates = sorted(by_size.get(item.file_size, []),
                                key=lambda p: p.name.casefold() != item.filename.casefold())
            match = next((p for p in candidates if self._fingerprint_matches(p, item)), None)
            if match is None:
                report.still_missing.append(item.filename)
                continue
            original_name = item.filename   # report what was missing, not the new name
            self._apply_relink(item, self._inspect(ctx, match, tools))
            report.relinked.append(original_name)
        if report.relinked:
            self._changed()
        return report

    @staticmethod
    def _fingerprint_matches(path: Path, item: MediaItem) -> bool:
        try:
            return file_fingerprint(path) == item.fingerprint
        except OSError:
            return False

    # ----------------------------------------------------------------- cache
    def cache_usage(self) -> tuple[int, int]:
        """(bytes, file count) of the project cache."""
        cache = self._projects.cache_dir
        total = count = 0
        if cache and cache.is_dir():
            for root, _dirs, files in os.walk(cache):
                for name in files:
                    try:
                        total += (Path(root) / name).stat().st_size
                        count += 1
                    except OSError:
                        pass
        return total, count

    def clean_cache(self, *, everything: bool = False) -> int:
        """Delete generated files from the project cache; returns bytes freed.

        ``everything=False`` removes only files no media item refers to (left over
        from removed items or interrupted runs). ``everything=True`` removes all
        thumbnails; they are recreated by :meth:`check_status`.
        """
        cache = self._projects.cache_dir
        if cache is None or not cache.is_dir():
            return 0
        with self._projects.lock:
            in_use = set() if everything else {
                path_key(p) for m in self.items() if (p := self.thumbnail_path(m)) is not None
            }
        freed = 0
        for root, _dirs, files in os.walk(cache):
            for name in files:
                path = Path(root) / name
                if path_key(path) in in_use:
                    continue
                try:
                    size = path.stat().st_size
                    path.unlink()
                    freed += size
                except OSError as exc:
                    log.warning("Could not delete cache file %s: %s", path, exc)
        if everything:
            with self._projects.lock:
                for item in self.items():
                    item.thumbnail = None
            self._changed()
        log.info("Project cache cleaned (%s): %d bytes freed", "all" if everything else "unused", freed)
        return freed
