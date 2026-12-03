"""Timeline editing use-cases with undo/redo.

All edits go through command objects on an :class:`UndoStack`, under
``ProjectService.lock``; each edit marks the project as changed and notifies
listeners. The undo history belongs to the open project and is cleared when another
project is opened, created or closed.

Called from the GUI thread.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from creative_studio.core.commands import (
    AddClips,
    Command,
    MoveClip,
    RemoveClips,
    SetClipRange,
    SetTransition,
    UndoStack,
)
from creative_studio.core.media import MediaItem, MediaType
from creative_studio.core.project import Project
from creative_studio.core.timeline import (
    TRANSITIONS,
    Clip,
    Timeline,
    TimelineError,
    check_media_for_timeline,
    clamp_range,
    default_range,
)
from creative_studio.errors import EditError
from creative_studio.services.project_service import ProjectService

log = logging.getLogger(__name__)


@dataclass
class AddResult:
    clip_ids: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)   # (file name, user-safe reason)


class TimelineService:
    def __init__(self, projects: ProjectService) -> None:
        self._projects = projects
        self._stack = UndoStack()
        self._listeners: list[Callable[[], None]] = []
        self._project: Project | None = projects.project
        projects.add_listener(self._on_project_changed)

    # ------------------------------------------------------------ observers
    def add_listener(self, listener: Callable[[], None]) -> None:
        """Called after every timeline change, undo/redo, or project switch."""
        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("Timeline listener failed")

    def _on_project_changed(self) -> None:
        if self._projects.project is not self._project:
            self._project = self._projects.project
            self._stack.clear()
            self._notify()

    # -------------------------------------------------------------- queries
    def clips(self) -> list[Clip]:
        """Copies of the clips in order (edit only through this service)."""
        with self._projects.lock:
            project = self._projects.project
            return [copy.copy(c) for c in project.timeline.clips] if project else []

    def clip(self, clip_id: str) -> Clip | None:
        with self._projects.lock:
            project = self._projects.project
            found = project.timeline.find(clip_id) if project else None
            return copy.copy(found) if found else None

    def index_of(self, clip_id: str) -> int:
        with self._projects.lock:
            return self._require_project().timeline.index_of(clip_id)

    def duration(self) -> float:
        with self._projects.lock:
            project = self._projects.project
            return project.timeline.duration if project else 0.0

    def start_of(self, clip_id: str) -> float:
        with self._projects.lock:
            timeline = self._require_project().timeline
            return timeline.start_of(timeline.index_of(clip_id))

    def media(self, media_id: str) -> MediaItem | None:
        with self._projects.lock:
            project = self._projects.project
            return project.find(media_id) if project else None

    def timeline_copy(self) -> Timeline:
        """A snapshot of the whole timeline (clips copied), e.g. for positions or rendering."""
        return Timeline(self.clips())

    def positions(self) -> list[float]:
        return self.timeline_copy().positions()

    def clips_using(self, media_ids: list[str]) -> int:
        wanted = set(media_ids)
        return sum(c.media_id in wanted for c in self.clips())

    # --------------------------------------------------------------- edits
    def add_media(self, media_ids: list[str], index: int | None = None) -> AddResult:
        """Add whole media items (full video length / default image duration)."""
        result = AddResult()
        new: list[Clip] = []
        with self._projects.lock:
            project = self._require_project()
            for media_id in media_ids:
                item = project.find(media_id)
                if item is None:
                    continue
                try:
                    check_media_for_timeline(item)
                    start, end = default_range(item)
                    if item.media_type is MediaType.IMAGE:
                        end = project.settings.default_image_duration
                except TimelineError:
                    reason = ("Audio files go on audio tracks (coming in a later phase)."
                              if item.media_type.value == "audio" else "Its length is unknown.")
                    result.skipped.append((item.filename, reason))
                    continue
                new.append(Clip(media_id=item.id, start=start, end=end))
            if new:
                self._push(AddClips(new, self._insert_index(project, index)))
        result.clip_ids = [c.id for c in new]
        return result

    def add_range(self, media_id: str, start: float, end: float, index: int | None = None) -> str:
        """Add one clip for a chosen source range (from the preview's in/out points)."""
        with self._projects.lock:
            project = self._require_project()
            item = project.find(media_id)
            if item is None:
                raise EditError(f"unknown media {media_id}", user_message="That media item is no longer in the project.")
            try:
                check_media_for_timeline(item)
            except TimelineError as exc:
                raise EditError(str(exc), user_message="Audio files cannot be placed on the video track yet "
                                                       "(audio tracks come in a later phase).") from exc
            start, end = clamp_range(item.media_type, item.info.duration, start, end)
            clip = Clip(media_id=item.id, start=start, end=end)
            self._push(AddClips([clip], self._insert_index(project, index)))
            return clip.id

    def remove(self, clip_ids: list[str]) -> None:
        if clip_ids:
            with self._projects.lock:
                self._push(RemoveClips(clip_ids))

    def move(self, clip_id: str, to_index: int) -> None:
        with self._projects.lock:
            timeline = self._require_project().timeline
            to_index = max(0, min(to_index, len(timeline) - 1))
            if timeline.index_of(clip_id) != to_index:
                self._push(MoveClip(clip_id, to_index))

    def move_by(self, clip_id: str, delta: int) -> None:
        with self._projects.lock:
            self.move(clip_id, self.index_of(clip_id) + delta)

    def set_range(self, clip_id: str, start: float, end: float) -> tuple[float, float]:
        """Trim a clip (or set an image's duration). Returns the range actually applied."""
        with self._projects.lock:
            project = self._require_project()
            clip = project.timeline.find(clip_id)
            item = project.find(clip.media_id) if clip else None
            if clip is None or item is None:
                raise EditError(f"unknown clip {clip_id}", user_message="That clip is no longer on the timeline.")
            start, end = clamp_range(item.media_type, item.info.duration, start, end)
            if (start, end) != (clip.start, clip.end):
                label = "Change Image Duration" if item.media_type.value == "image" else "Trim Clip"
                self._push(SetClipRange(clip_id, start, end, label))
            return start, end

    def set_transition(self, clip_ids: list[str], kind: str, duration: float) -> None:
        """Set the transition *to the next clip* for the given clips (one undo step)."""
        if kind not in TRANSITIONS:
            raise EditError(f"unknown transition {kind}", user_message="Unknown transition.")
        with self._projects.lock:
            timeline = self._require_project().timeline
            ids = [c for c in clip_ids if timeline.find(c) is not None]
            changed = [c for c in ids if (timeline.find(c).transition, timeline.find(c).transition_duration)
                       != (kind, duration)]
            if changed:
                self._push(SetTransition(changed, kind, duration))

    def purge_media(self, media_ids: list[str]) -> int:
        """Remove every clip that uses these media items (they are leaving the project).

        Not undoable — the media references themselves are gone — so the undo history
        is cleared to keep it consistent.
        """
        wanted = set(media_ids)
        with self._projects.lock:
            project = self._projects.project
            if project is None:
                return 0
            ids = [c.id for c in project.timeline.clips if c.media_id in wanted]
            if not ids:
                return 0
            project.timeline.remove(ids)
            self._stack.clear()
        log.info("Removed %d timeline clip(s) whose media left the project", len(ids))
        self._projects.mark_dirty()
        self._notify()
        return len(ids)

    # ----------------------------------------------------------- undo/redo
    @property
    def can_undo(self) -> bool:
        return self._stack.can_undo

    @property
    def can_redo(self) -> bool:
        return self._stack.can_redo

    @property
    def undo_text(self) -> str:
        return self._stack.undo_text

    @property
    def redo_text(self) -> str:
        return self._stack.redo_text

    def undo(self) -> str | None:
        return self._step(self._stack.undo)

    def redo(self) -> str | None:
        return self._step(self._stack.redo)

    def _step(self, action: Callable) -> str | None:
        with self._projects.lock:
            project = self._projects.project
            if project is None:
                return None
            command = action(project.timeline)
        if command is None:
            return None
        self._projects.mark_dirty()
        self._notify()
        return command.text

    # ------------------------------------------------------------- helpers
    def _require_project(self) -> Project:
        project = self._projects.project
        if project is None:
            raise EditError("no project open", user_message="Open or create a project first.")
        return project

    @staticmethod
    def _insert_index(project: Project, index: int | None) -> int:
        count = len(project.timeline)
        return count if index is None else max(0, min(index, count))

    def _push(self, command: Command) -> None:
        project = self._require_project()
        try:
            self._stack.push(command, project.timeline)
        except TimelineError as exc:
            raise EditError(str(exc), user_message="This edit could not be applied.") from exc
        log.debug("Timeline: %s", command.text)
        self._projects.mark_dirty()
        self._notify()
