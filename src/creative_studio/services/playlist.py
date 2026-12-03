"""Playlists for the preview: what to play, from which file, for how long.

A :class:`Segment` is one stretch of playback (a whole media file in the source monitor,
or one timeline clip). Built from project data; no Qt, no I/O.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from creative_studio.core.media import MediaItem, MediaStatus, MediaType
from creative_studio.core.timeline import Clip, Timeline


@dataclass(frozen=True)
class Segment:
    media_id: str
    media_type: MediaType
    path: Path
    source_in: float          # seconds into the source file
    duration: float           # seconds this segment lasts
    start: float              # position in the playlist
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    has_audio: bool = False
    available: bool = True    # False when the original file is missing
    clip_id: str | None = None

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def has_video(self) -> bool:
        return self.media_type in (MediaType.VIDEO, MediaType.IMAGE)


def _segment(item: MediaItem, source_in: float, duration: float, start: float,
             clip_id: str | None = None) -> Segment:
    info = item.info
    return Segment(
        media_id=item.id, media_type=item.media_type, path=Path(item.path),
        source_in=source_in, duration=duration, start=start,
        width=info.width, height=info.height, fps=info.fps,
        has_audio=info.has_audio and item.media_type is not MediaType.IMAGE,
        available=item.status is not MediaStatus.MISSING, clip_id=clip_id,
    )


def segment_for_media(item: MediaItem, image_duration: float) -> Segment | None:
    """The whole file as one segment (source monitor). None if its length is unknown."""
    if item.media_type is MediaType.IMAGE:
        return _segment(item, 0.0, image_duration, 0.0)
    if not item.info.duration or item.info.duration <= 0:
        return None
    return _segment(item, 0.0, item.info.duration, 0.0)


def segments_for_timeline(clips: list[Clip], lookup: Callable[[str], MediaItem | None]) -> list[Segment]:
    """One segment per clip at its timeline position. With a crossfade the next segment
    starts before the previous one ends; the preview switches at that point (a cut)."""
    known = [c for c in clips if lookup(c.media_id) is not None]
    positions = Timeline(known).positions()
    return [_segment(lookup(clip.media_id), clip.start, clip.duration, start, clip.id)
            for clip, start in zip(known, positions, strict=True)]
