"""Media reference model.

A :class:`MediaItem` is a *reference* to a user's original file — never a copy. It
records where the file was (absolute and project-relative path), a fingerprint to
recognise it if it moves, the FFprobe-derived :class:`MediaInfo`, and organisation
data (category). Runtime-only state (``status``) is not persisted.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

VIDEO_EXTENSIONS = frozenset({
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".wmv", ".flv", ".3gp", ".mpg", ".mpeg",
})
IMAGE_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif",
})
AUDIO_EXTENSIONS = frozenset({
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma",
})
SUPPORTED_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS | AUDIO_EXTENSIONS


class MediaType(enum.Enum):
    VIDEO = "video"
    IMAGE = "image"
    AUDIO = "audio"

    @property
    def label(self) -> str:
        return self.value.capitalize()


class MediaStatus(enum.Enum):
    """Runtime state of the original file. Not saved in the project."""

    UNKNOWN = "unknown"    # not checked yet
    OK = "ok"
    MISSING = "missing"    # file not found at the recorded location
    CHANGED = "changed"    # a file is there, but its content differs from when imported


@dataclass
class MediaInfo:
    """Technical properties reported by FFprobe."""

    format_name: str = ""
    duration: float | None = None     # seconds; None for still images
    width: int | None = None          # display width (rotation applied)
    height: int | None = None
    fps: float | None = None
    rotation: int = 0                 # degrees, as stored in the file
    video_codec: str | None = None
    audio_codec: str | None = None
    has_audio: bool = False
    sample_rate: int | None = None
    channels: int | None = None
    bit_rate: int | None = None

    @property
    def resolution(self) -> str:
        return f"{self.width}×{self.height}" if self.width and self.height else ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MediaInfo:
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class MediaItem:
    path: str                          # absolute path at last successful check
    media_type: MediaType
    file_size: int
    modified_time: float
    fingerprint: str
    info: MediaInfo = field(default_factory=MediaInfo)
    relative_path: str | None = None   # relative to the project folder, if on the same drive
    category: str = ""
    thumbnail: str | None = None       # path relative to the project folder
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    added_at: str = field(default_factory=_now)
    status: MediaStatus = field(default=MediaStatus.UNKNOWN, compare=False)

    @property
    def filename(self) -> str:
        return self.path.replace("\\", "/").rsplit("/", 1)[-1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "path": self.path,
            "relative_path": self.relative_path,
            "media_type": self.media_type.value,
            "file_size": self.file_size,
            "modified_time": self.modified_time,
            "fingerprint": self.fingerprint,
            "category": self.category,
            "thumbnail": self.thumbnail,
            "added_at": self.added_at,
            "info": self.info.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MediaItem:
        return cls(
            id=str(data["id"]),
            path=str(data["path"]),
            relative_path=data.get("relative_path"),
            media_type=MediaType(data["media_type"]),
            file_size=int(data["file_size"]),
            modified_time=float(data["modified_time"]),
            fingerprint=str(data["fingerprint"]),
            category=str(data.get("category") or ""),
            thumbnail=data.get("thumbnail"),
            added_at=str(data.get("added_at") or _now()),
            info=MediaInfo.from_dict(data.get("info") or {}),
        )
