"""Undo/redo: command objects and the undo stack (no Qt).

Every undoable timeline edit is a :class:`Command` with ``redo`` and ``undo``. The
:class:`UndoStack` executes commands, remembers them, and walks backwards/forwards.
Commands refer to clips by id, so they stay valid while other clips move around.
"""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod

from creative_studio.core.audio import AudioMix
from creative_studio.core.timeline import Clip, Timeline

DEFAULT_UNDO_LIMIT = 200


class Command(ABC):
    text: str = ""

    @abstractmethod
    def redo(self, timeline: Timeline) -> None: ...

    @abstractmethod
    def undo(self, timeline: Timeline) -> None: ...


class AddClips(Command):
    def __init__(self, clips: list[Clip], index: int) -> None:
        self.clips = [copy.copy(c) for c in clips]
        self.index = index
        self.text = "Add Clip" if len(clips) == 1 else f"Add {len(clips)} Clips"

    def redo(self, timeline: Timeline) -> None:
        timeline.insert(self.index, [copy.copy(c) for c in self.clips])

    def undo(self, timeline: Timeline) -> None:
        timeline.remove([c.id for c in self.clips])


class RemoveClips(Command):
    def __init__(self, clip_ids: list[str]) -> None:
        self.clip_ids = list(dict.fromkeys(clip_ids))
        self.removed: list[tuple[int, Clip]] = []
        self.text = "Remove Clip" if len(self.clip_ids) == 1 else f"Remove {len(self.clip_ids)} Clips"

    def redo(self, timeline: Timeline) -> None:
        self.removed = timeline.remove(self.clip_ids)

    def undo(self, timeline: Timeline) -> None:
        timeline.restore(self.removed)


class MoveClip(Command):
    text = "Move Clip"

    def __init__(self, clip_id: str, to_index: int) -> None:
        self.clip_id = clip_id
        self.to_index = to_index
        self.from_index: int | None = None

    def redo(self, timeline: Timeline) -> None:
        self.from_index = timeline.move(self.clip_id, self.to_index)

    def undo(self, timeline: Timeline) -> None:
        assert self.from_index is not None
        timeline.move(self.clip_id, self.from_index)


class SetClipRange(Command):
    def __init__(self, clip_id: str, start: float, end: float, text: str = "Trim Clip") -> None:
        self.clip_id = clip_id
        self.start, self.end = start, end
        self.old: tuple[float, float] | None = None
        self.text = text

    def redo(self, timeline: Timeline) -> None:
        self.old = timeline.set_range(self.clip_id, self.start, self.end)

    def undo(self, timeline: Timeline) -> None:
        assert self.old is not None
        timeline.set_range(self.clip_id, *self.old)


class SetTransition(Command):
    """Set the transition to the next clip for one or more clips."""

    def __init__(self, clip_ids: list[str], kind: str, duration: float) -> None:
        self.clip_ids = list(dict.fromkeys(clip_ids))
        self.kind, self.duration = kind, duration
        self.old: dict[str, tuple[str, float]] = {}
        self.text = "Set Crossfade" if kind == "crossfade" else "Set Cut"

    def redo(self, timeline: Timeline) -> None:
        self.old = {}
        for clip_id in self.clip_ids:
            self.old[clip_id] = timeline.set_transition(clip_id, self.kind, self.duration)

    def undo(self, timeline: Timeline) -> None:
        for clip_id, (kind, duration) in self.old.items():
            timeline.set_transition(clip_id, kind, duration)


class SetClipVolume(Command):
    def __init__(self, clip_ids: list[str], volume: float) -> None:
        self.clip_ids = list(dict.fromkeys(clip_ids))
        self.volume = volume
        self.old: dict[str, float] = {}
        self.text = "Mute Clip" if volume == 0 else "Change Clip Volume"

    def redo(self, timeline: Timeline) -> None:
        self.old = {clip_id: timeline.set_volume(clip_id, self.volume) for clip_id in self.clip_ids}

    def undo(self, timeline: Timeline) -> None:
        for clip_id, volume in self.old.items():
            timeline.set_volume(clip_id, volume)


class SetAudioMix(Command):
    text = "Change Audio Mix"

    def __init__(self, mix: AudioMix) -> None:
        self.mix = copy.copy(mix)
        self.old: AudioMix | None = None

    def redo(self, timeline: Timeline) -> None:
        self.old, timeline.mix = timeline.mix, copy.copy(self.mix)

    def undo(self, timeline: Timeline) -> None:
        assert self.old is not None
        timeline.mix = self.old


class AddItem(Command):
    """Add an overlay or a music clip (``kind`` = "overlays" / "music")."""

    def __init__(self, kind: str, item, text: str) -> None:
        self.kind, self.item, self.text = kind, copy.deepcopy(item), text

    def redo(self, timeline: Timeline) -> None:
        timeline.add_item(self.kind, copy.deepcopy(self.item))

    def undo(self, timeline: Timeline) -> None:
        timeline.remove_items(self.kind, [self.item.id])


class RemoveItems(Command):
    def __init__(self, kind: str, item_ids: list[str], text: str) -> None:
        self.kind, self.item_ids, self.text = kind, list(dict.fromkeys(item_ids)), text
        self.removed: list = []

    def redo(self, timeline: Timeline) -> None:
        self.removed = timeline.remove_items(self.kind, self.item_ids)

    def undo(self, timeline: Timeline) -> None:
        timeline.restore_items(self.kind, self.removed)


class ReplaceItems(Command):
    """Replace edited overlays/music clips (matched by id) — one undo step for all."""

    def __init__(self, kind: str, items: list, text: str) -> None:
        self.kind, self.items, self.text = kind, [copy.deepcopy(i) for i in items], text
        self.old: list = []

    def redo(self, timeline: Timeline) -> None:
        self.old = [timeline.replace_item(self.kind, copy.deepcopy(item)) for item in self.items]

    def undo(self, timeline: Timeline) -> None:
        for item in reversed(self.old):
            timeline.replace_item(self.kind, item)



class ReplaceTimeline(Command):
    """Swap the clips, overlays, music and mix for another version (e.g. an applied AI
    proposal) — one undo step that restores everything."""

    def __init__(self, new: Timeline, text: str) -> None:
        self.new, self.text = copy.deepcopy(new), text
        self.old: Timeline | None = None

    @staticmethod
    def _swap(timeline: Timeline, source: Timeline) -> None:
        source = copy.deepcopy(source)
        timeline.clips, timeline.overlays = source.clips, source.overlays
        timeline.music, timeline.mix = source.music, source.mix

    def redo(self, timeline: Timeline) -> None:
        self.old = copy.deepcopy(timeline)
        self._swap(timeline, self.new)

    def undo(self, timeline: Timeline) -> None:
        assert self.old is not None
        self._swap(timeline, self.old)

class UndoStack:
    """Linear history. Pushing after an undo discards the redo branch."""

    def __init__(self, limit: int = DEFAULT_UNDO_LIMIT) -> None:
        self.limit = limit
        self._done: list[Command] = []
        self._undone: list[Command] = []

    def push(self, command: Command, timeline: Timeline) -> None:
        """Execute ``command``; it is recorded only if it succeeds."""
        command.redo(timeline)
        self._done.append(command)
        self._undone.clear()
        if len(self._done) > self.limit:
            del self._done[0]

    def undo(self, timeline: Timeline) -> Command | None:
        if not self._done:
            return None
        command = self._done.pop()
        command.undo(timeline)
        self._undone.append(command)
        return command

    def redo(self, timeline: Timeline) -> Command | None:
        if not self._undone:
            return None
        command = self._undone.pop()
        command.redo(timeline)
        self._done.append(command)
        return command

    def clear(self) -> None:
        self._done.clear()
        self._undone.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._done)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    @property
    def undo_text(self) -> str:
        return self._done[-1].text if self._done else ""

    @property
    def redo_text(self) -> str:
        return self._undone[-1].text if self._undone else ""

    def __len__(self) -> int:
        return len(self._done)
