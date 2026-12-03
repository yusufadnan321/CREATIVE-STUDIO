"""Audio on the timeline: background music clips and the overall mix.

A :class:`MusicClip` places part of an audio file (``source_in``–``source_out``) at a
timeline position (``start``), with its own volume and fades. The video's own sound
("original audio") comes from the video clips; each clip has a volume, and
:class:`AudioMix` holds the two master volumes. Volumes are linear gains
(1.0 = unchanged, 0 = silent, up to 2.0 = twice as loud).

The finished video is as long as the video track; music beyond the end is cut off,
with its fade-out applied at the new end. Pure data: no Qt, no I/O.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from creative_studio.core.overlays import clamp

MAX_VOLUME = 2.0
MIN_MUSIC_DURATION = 0.1
MAX_FADE = 30.0


def clamp_volume(value: Any) -> float:
    return round(clamp(value, 0.0, MAX_VOLUME, 1.0), 3)


@dataclass
class MusicClip:
    media_id: str
    start: float = 0.0            # timeline position
    source_in: float = 0.0        # seconds into the audio file
    source_out: float = 0.0
    volume: float = 1.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        self.start = clamp(self.start, 0.0, 86400.0, 0.0)
        self.source_in = clamp(self.source_in, 0.0, 86400.0, 0.0)
        self.source_out = clamp(self.source_out, self.source_in + MIN_MUSIC_DURATION, 86400.0,
                                self.source_in + MIN_MUSIC_DURATION)
        self.volume = clamp_volume(self.volume)
        self.fade_in = clamp(self.fade_in, 0.0, min(MAX_FADE, self.duration / 2), 0.0)
        self.fade_out = clamp(self.fade_out, 0.0, min(MAX_FADE, self.duration / 2), 0.0)

    @property
    def duration(self) -> float:
        return self.source_out - self.source_in

    @property
    def end(self) -> float:
        return self.start + self.duration

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "media_id": self.media_id, "start": round(self.start, 6),
                "source_in": round(self.source_in, 6), "source_out": round(self.source_out, 6),
                "volume": self.volume, "fade_in": round(self.fade_in, 3), "fade_out": round(self.fade_out, 3)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MusicClip:
        if not isinstance(data, dict):
            raise ValueError("music clip must be an object")
        return cls(media_id=str(data["media_id"]), start=data.get("start", 0.0),
                   source_in=data.get("source_in", 0.0), source_out=data.get("source_out", 0.0),
                   volume=data.get("volume", 1.0), fade_in=data.get("fade_in", 0.0),
                   fade_out=data.get("fade_out", 0.0), id=str(data.get("id") or uuid.uuid4().hex))


@dataclass
class AudioMix:
    original_volume: float = 1.0     # sound of the video clips
    music_volume: float = 1.0        # all music clips

    def __post_init__(self) -> None:
        self.original_volume = clamp_volume(self.original_volume)
        self.music_volume = clamp_volume(self.music_volume)

    def to_dict(self) -> dict[str, Any]:
        return {"original_volume": self.original_volume, "music_volume": self.music_volume}

    @classmethod
    def from_dict(cls, data: Any) -> AudioMix:
        if not isinstance(data, dict):
            return cls()
        return cls(data.get("original_volume", 1.0), data.get("music_volume", 1.0))
