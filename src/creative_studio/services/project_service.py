"""Project lifecycle: create, open, save, close; dirty tracking.

Thread safety: the open project may be read by background jobs (e.g. media import)
while the GUI edits it. All access to ``project`` that might race goes through
``lock`` (re-entrant). Listeners are called on whichever thread caused the change.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from creative_studio.core.project import (
    CACHE_DIR_NAME,
    EXPORTS_DIR_NAME,
    PROJECT_FILE_NAME,
    THUMBNAIL_DIR_NAME,
    Project,
    ProjectFormatError,
)
from creative_studio.errors import ProjectError

log = logging.getLogger(__name__)

_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def validate_project_name(name: str) -> str:
    """Return the cleaned name or raise ProjectError explaining what is wrong."""
    name = name.strip().rstrip(".")
    if not name:
        raise ProjectError("empty name", user_message="Please enter a project name.")
    if _INVALID_NAME_CHARS.search(name):
        raise ProjectError("invalid characters",
                           user_message='A project name cannot contain  < > : " / \\ | ? *')
    if name.upper() in _RESERVED:
        raise ProjectError("reserved name", user_message=f'"{name}" is reserved by Windows.')
    if len(name) > 120:
        raise ProjectError("too long", user_message="The project name is too long.")
    return name


def resolve_project_file(path: Path) -> Path:
    """Accept either the project folder or its project.json."""
    path = Path(path)
    return path / PROJECT_FILE_NAME if path.is_dir() else path


class ProjectService:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self._project: Project | None = None
        self._folder: Path | None = None
        self._dirty = False
        self._listeners: list[Callable[[], None]] = []

    # --------------------------------------------------------------- state
    @property
    def project(self) -> Project | None:
        return self._project

    @property
    def folder(self) -> Path | None:
        return self._folder

    @property
    def is_open(self) -> bool:
        return self._project is not None

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    @property
    def project_file(self) -> Path | None:
        return self._folder / PROJECT_FILE_NAME if self._folder else None

    @property
    def cache_dir(self) -> Path | None:
        return self._folder / CACHE_DIR_NAME if self._folder else None

    @property
    def thumbnail_dir(self) -> Path | None:
        return self.cache_dir / THUMBNAIL_DIR_NAME if self._folder else None

    def add_listener(self, listener: Callable[[], None]) -> None:
        """Called after open/close/save and whenever the dirty flag changes."""
        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("Project listener failed")

    def update_settings(self, settings) -> None:
        """Replace the project settings (output profile, defaults). Marks the project changed."""
        with self.lock:
            if self._project is None:
                raise ProjectError("no project open", user_message="Open or create a project first.")
            self._project.settings = settings
            self._dirty = True
        log.info("Project settings: %s", settings.output.describe())
        self._notify()

    def set_brand(self, brand_id: str | None) -> None:
        """Choose the project's brand profile (None = no brand). Marks the project changed."""
        with self.lock:
            if self._project is None:
                raise ProjectError("no project open", user_message="Open or create a project first.")
            if self._project.brand_id == brand_id:
                return
            self._project.brand_id = brand_id
            self._dirty = True
        self._notify()

    def update_review(self, change) -> object:
        """Apply ``change(review_state)`` under the project lock (any thread), mark the
        project changed and notify. Returns what ``change`` returns."""
        with self.lock:
            if self._project is None:
                raise ProjectError("no project open", user_message="Open or create a project first.")
            result = change(self._project.review)
            self._dirty = True
        self._notify()
        return result

    def mark_dirty(self) -> None:
        if not self._dirty:
            self._dirty = True
            self._notify()

    # ----------------------------------------------------------- lifecycle
    def create(self, parent_dir: Path, name: str) -> Path:
        """Create ``parent_dir/name`` as a new project and open it. Returns the folder."""
        name = validate_project_name(name)
        folder = Path(parent_dir) / name
        if (folder / PROJECT_FILE_NAME).exists():
            raise ProjectError(f"{folder} already contains a project",
                               user_message=f"A project already exists in:\n{folder}")
        if folder.exists() and any(folder.iterdir()):
            raise ProjectError(f"{folder} is not empty",
                               user_message=f"The folder already exists and is not empty:\n{folder}")
        try:
            for sub in (CACHE_DIR_NAME, EXPORTS_DIR_NAME):
                (folder / sub).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ProjectError(f"cannot create {folder}: {exc}",
                               user_message=f"The project folder could not be created:\n{folder}") from exc
        with self.lock:
            self._project = Project(name=name)
            self._folder = folder
            self._write()
            self._dirty = False
        log.info("Created project %r at %s", name, folder)
        self._notify()
        return folder

    def open(self, path: Path) -> Project:
        file = resolve_project_file(path)
        try:
            text = file.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise ProjectError(f"{file} not found",
                               user_message=f"No project was found at:\n{file}") from exc
        except OSError as exc:
            raise ProjectError(f"cannot read {file}: {exc}",
                               user_message=f"The project file could not be read:\n{file}") from exc
        try:
            project = Project.from_dict(json.loads(text))
        except (ValueError, ProjectFormatError) as exc:
            backup = file.with_name(file.name + ".bak")
            hint = f"\n\nA backup of the previous save exists:\n{backup}" if backup.exists() else ""
            message = str(exc) if isinstance(exc, ProjectFormatError) else "The project file is damaged."
            raise ProjectError(f"invalid project {file}: {exc}", user_message=message + hint) from exc
        with self.lock:
            self._project = project
            self._folder = file.parent
            self._dirty = False
        (file.parent / CACHE_DIR_NAME).mkdir(exist_ok=True)
        log.info("Opened project %r (%d media items) from %s", project.name, len(project.media), file)
        self._notify()
        return project

    def save(self) -> None:
        if self._project is None:
            return
        with self.lock:
            self._project.modified_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._write()
            self._dirty = False
        log.info("Saved project %r", self._project.name)
        self._notify()

    def close(self) -> None:
        with self.lock:
            self._project = None
            self._folder = None
            self._dirty = False
        self._notify()

    def _write(self) -> None:
        """Atomic save; the previous file is kept as project.json.bak."""
        assert self._project is not None and self._folder is not None
        target = self._folder / PROJECT_FILE_NAME
        tmp = target.with_name(target.name + ".tmp")
        try:
            tmp.write_text(json.dumps(self._project.to_dict(), indent=2, ensure_ascii=False),
                           encoding="utf-8")
            if target.exists():  # copy (not move) so project.json exists at every instant
                shutil.copy2(target, target.with_name(target.name + ".bak"))
            os.replace(tmp, target)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise ProjectError(f"cannot write {target}: {exc}",
                               user_message=f"The project could not be saved:\n{target}\n\n{exc.strerror or exc}") from exc
