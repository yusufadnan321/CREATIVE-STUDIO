"""Timeline model: an ordered sequence of clips on one main video track.

A :class:`Clip` is a *range of a media item* — it never copies or changes the original
file. For video (and audio) the range is ``start``–``end`` in source seconds. For a
still image ``start`` is always 0 and ``end`` is how long the image is shown.

Clips play back-to-back in list order; there are no gaps. Each clip also says how it
goes over to the *next* clip: a cut, or a crossfade of a few seconds during which the
two clips overlap. Positions on the timeline are derived from the order, the clip
durations and the crossfades, never stored.

Besides the video track the timeline holds overlays (text, images, shapes — see
:mod:`core.overlays`), background music clips and the audio mix (see :mod:`core.audio`).
Each video clip has a volume for its own sound.

Pure data + logic: no Qt, no I/O. All edits that should be undoable go through
:mod:`creative_studio.core.commands`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from creative_studio.core.audio import AudioMix, MusicClip, clamp_volume
from creative_studio.core.media import MediaItem, MediaType
from creative_studio.core.overlays import Overlay

MIN_CLIP_DURATION = 0.1          # seconds; shorter clips are not useful and hard to see
DEFAULT_IMAGE_DURATION = 3.0     # seconds a still image is shown when first added
MAX_IMAGE_DURATION = 3600.0
TIMELINE_MEDIA_TYPES = frozenset({MediaType.VIDEO, MediaType.IMAGE})
TRANSITION_CUT = "cut"
TRANSITION_CROSSFADE = "crossfade"
TRANSITIONS = (TRANSITION_CUT, TRANSITION_CROSSFADE)
DEFAULT_TRANSITION_DURATION = 0.5
MAX_TRANSITION_DURATION = 5.0


class TimelineError(ValueError):
    """An edit that does not make sense (unknown clip, bad index, unsupported media)."""


@dataclass
class Clip:
    media_id: str
    start: float
    end: float
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    transition: str = TRANSITION_CUT                         # into the next clip
    transition_duration: float = DEFAULT_TRANSITION_DURATION  # used for crossfades
    volume: float = 1.0                                      # gain for the clip's own sound

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "media_id": self.media_id,
                "start": round(self.start, 6), "end": round(self.end, 6),
                "transition": self.transition, "transition_duration": round(self.transition_duration, 3),
                "volume": self.volume}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Clip:
        start, end = float(data["start"]), float(data["end"])
        if start < 0 or end - start < MIN_CLIP_DURATION / 2:
            raise ValueError(f"invalid clip range {start}–{end}")
        transition = str(data.get("transition", TRANSITION_CUT))
        if transition not in TRANSITIONS:
            raise ValueError(f"unknown transition {transition!r}")
        duration = clamp_transition(float(data.get("transition_duration", DEFAULT_TRANSITION_DURATION)))
        return cls(id=str(data["id"]), media_id=str(data["media_id"]), start=start, end=end,
                   transition=transition, transition_duration=duration,
                   volume=clamp_volume(data.get("volume", 1.0)))


def clamp_transition(seconds: float) -> float:
    return round(min(max(seconds, MIN_CLIP_DURATION), MAX_TRANSITION_DURATION), 3)


def clamp_range(media_type: MediaType, media_duration: float | None, start: float, end: float) -> tuple[float, float]:
    """Return the nearest valid (start, end) for a clip of this media.

    * Images: start 0, duration between MIN_CLIP_DURATION and MAX_IMAGE_DURATION.
    * Video/audio: inside [0, media duration], at least MIN_CLIP_DURATION long. When the
      duration is unknown only the lower bounds are enforced.
    """
    if media_type is MediaType.IMAGE:
        return 0.0, min(max(end - start, MIN_CLIP_DURATION), MAX_IMAGE_DURATION)
    start = max(0.0, start)
    if media_duration is not None and media_duration > 0:
        if media_duration < MIN_CLIP_DURATION:   # extremely short source: use all of it
            return 0.0, media_duration
        start = min(start, media_duration - MIN_CLIP_DURATION)
        end = min(end, media_duration)
    end = max(end, start + MIN_CLIP_DURATION)
    return round(start, 6), round(end, 6)


def default_range(item: MediaItem) -> tuple[float, float]:
    """The whole file for video/audio; the default display time for images."""
    if item.media_type is MediaType.IMAGE:
        return 0.0, DEFAULT_IMAGE_DURATION
    duration = item.info.duration
    if not duration or duration <= 0:
        raise TimelineError(f"{item.filename} has no known duration")
    return clamp_range(item.media_type, duration, 0.0, duration)


def check_media_for_timeline(item: MediaItem) -> None:
    if item.media_type not in TIMELINE_MEDIA_TYPES:
        raise TimelineError(f"{item.filename}: {item.media_type.label} cannot be placed on the video track")


ITEM_LISTS = ("overlays", "music")    # names of the secondary item lists


@dataclass
class Timeline:
    clips: list[Clip] = field(default_factory=list)
    overlays: list[Overlay] = field(default_factory=list)   # drawn in list order (last on top)
    music: list[MusicClip] = field(default_factory=list)
    mix: AudioMix = field(default_factory=AudioMix)

    # ------------------------------------------------------------ queries
    @property
    def duration(self) -> float:
        return sum(c.duration for c in self.clips) - sum(self.overlap(i) for i in range(len(self.clips)))

    def overlap(self, index: int) -> float:
        """Seconds clip ``index`` and the next clip overlap (0 for a cut or the last clip).

        A crossfade never takes more than half of either clip, so the two transitions at
        both ends of a short clip can never overlap each other.
        """
        if index >= len(self.clips) - 1 or self.clips[index].transition != TRANSITION_CROSSFADE:
            return 0.0
        a, b = self.clips[index], self.clips[index + 1]
        return round(min(a.transition_duration, a.duration / 2, b.duration / 2), 6)

    def positions(self) -> list[float]:
        """Timeline start of every clip."""
        starts, t = [], 0.0
        for index, clip in enumerate(self.clips):
            starts.append(t)
            t += clip.duration - self.overlap(index)
        return starts

    def __len__(self) -> int:
        return len(self.clips)

    def find(self, clip_id: str) -> Clip | None:
        return next((c for c in self.clips if c.id == clip_id), None)

    def index_of(self, clip_id: str) -> int:
        for index, clip in enumerate(self.clips):
            if clip.id == clip_id:
                return index
        raise TimelineError(f"no clip {clip_id}")

    def start_of(self, index: int) -> float:
        """Timeline position (seconds) where clip ``index`` begins."""
        return self.positions()[index]

    def clip_at(self, position: float) -> tuple[int, float] | None:
        """(clip index, offset into that clip) at a timeline position, or None if empty.

        During a crossfade the incoming clip is reported. Positions before 0 map to the
        first clip; at or after the end, to the end of the last clip.
        """
        if not self.clips:
            return None
        if position >= self.duration:
            return len(self.clips) - 1, self.clips[-1].duration
        index = 0
        for i, start in enumerate(self.positions()):
            if position >= start:
                index = i
        return index, max(0.0, position - self.positions()[index])

    def media_ids(self) -> set[str]:
        return {c.media_id for c in self.clips} | {m.media_id for m in self.music}

    # ---------------------------------------------------------- mutations
    # Low-level operations used by commands; they validate and raise TimelineError.
    def insert(self, index: int, clips: list[Clip]) -> None:
        if not 0 <= index <= len(self.clips):
            raise TimelineError(f"insert index {index} out of range")
        existing = {c.id for c in self.clips}
        if any(c.id in existing for c in clips):
            raise TimelineError("clip already on the timeline")
        self.clips[index:index] = clips

    def remove(self, clip_ids: list[str]) -> list[tuple[int, Clip]]:
        """Remove clips; returns (original index, clip) in ascending index order."""
        wanted = set(clip_ids)
        removed = [(i, c) for i, c in enumerate(self.clips) if c.id in wanted]
        if len(removed) != len(wanted):
            raise TimelineError("unknown clip id")
        self.clips = [c for c in self.clips if c.id not in wanted]
        return removed

    def restore(self, removed: list[tuple[int, Clip]]) -> None:
        """Undo :meth:`remove`: put clips back at their original indexes."""
        for index, clip in sorted(removed, key=lambda pair: pair[0]):
            self.clips.insert(index, clip)

    def move(self, clip_id: str, to_index: int) -> int:
        """Move a clip so it ends up at ``to_index``. Returns its previous index."""
        from_index = self.index_of(clip_id)
        if not 0 <= to_index < len(self.clips):
            raise TimelineError(f"move index {to_index} out of range")
        clip = self.clips.pop(from_index)
        self.clips.insert(to_index, clip)
        return from_index

    def set_range(self, clip_id: str, start: float, end: float) -> tuple[float, float]:
        """Change a clip's source range. Returns the previous (start, end)."""
        clip = self.find(clip_id)
        if clip is None:
            raise TimelineError(f"no clip {clip_id}")
        if start < 0 or end - start < MIN_CLIP_DURATION / 2:
            raise TimelineError(f"invalid range {start}–{end}")
        old = clip.start, clip.end
        clip.start, clip.end = start, end
        return old

    def set_transition(self, clip_id: str, kind: str, duration: float) -> tuple[str, float]:
        """Change how a clip goes over to the next one. Returns the previous setting."""
        clip = self.find(clip_id)
        if clip is None:
            raise TimelineError(f"no clip {clip_id}")
        if kind not in TRANSITIONS:
            raise TimelineError(f"unknown transition {kind}")
        old = clip.transition, clip.transition_duration
        clip.transition, clip.transition_duration = kind, clamp_transition(duration)
        return old

    def set_volume(self, clip_id: str, volume: float) -> float:
        """Change a clip's sound volume. Returns the previous volume."""
        clip = self.find(clip_id)
        if clip is None:
            raise TimelineError(f"no clip {clip_id}")
        old, clip.volume = clip.volume, clamp_volume(volume)
        return old

    # ------------------------------------------ overlays and music clips
    # ``kind`` is "overlays" or "music"; items are identified by id.
    def items(self, kind: str) -> list:
        if kind not in ITEM_LISTS:
            raise TimelineError(f"unknown item list {kind}")
        return getattr(self, kind)

    def find_item(self, kind: str, item_id: str):
        return next((i for i in self.items(kind) if i.id == item_id), None)

    def add_item(self, kind: str, item, index: int | None = None) -> None:
        items = self.items(kind)
        if any(i.id == item.id for i in items):
            raise TimelineError("item already on the timeline")
        items.insert(len(items) if index is None else max(0, min(index, len(items))), item)

    def remove_items(self, kind: str, item_ids: list[str]) -> list[tuple[int, Any]]:
        items = self.items(kind)
        wanted = set(item_ids)
        removed = [(i, item) for i, item in enumerate(items) if item.id in wanted]
        if len(removed) != len(wanted):
            raise TimelineError("unknown item id")
        items[:] = [item for item in items if item.id not in wanted]
        return removed

    def restore_items(self, kind: str, removed: list[tuple[int, Any]]) -> None:
        items = self.items(kind)
        for index, item in sorted(removed, key=lambda pair: pair[0]):
            items.insert(index, item)

    def replace_item(self, kind: str, item):
        """Swap in an edited copy (same id). Returns the previous version."""
        items = self.items(kind)
        for index, existing in enumerate(items):
            if existing.id == item.id:
                items[index] = item
                return existing
        raise TimelineError(f"no item {item.id}")

    # ------------------------------------------------------ serialization
    def to_dict(self) -> dict[str, Any]:
        return {"clips": [c.to_dict() for c in self.clips],
                "overlays": [o.to_dict() for o in self.overlays],
                "music": [m.to_dict() for m in self.music],
                "mix": self.mix.to_dict()}

    @classmethod
    def from_dict(cls, data: Any) -> Timeline:
        if not data:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("timeline must be an object")
        clips = [Clip.from_dict(c) for c in data.get("clips", [])]
        overlays = [Overlay.from_dict(o) for o in data.get("overlays", [])]
        music = [MusicClip.from_dict(m) for m in data.get("music", [])]
        ids = [c.id for c in clips] + [o.id for o in overlays] + [m.id for m in music]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate ids in timeline")
        return cls(clips=clips, overlays=overlays, music=music, mix=AudioMix.from_dict(data.get("mix")))
