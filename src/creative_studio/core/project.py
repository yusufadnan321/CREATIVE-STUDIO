"""Project model and its JSON representation.

A project is a folder::

    <Project Folder>\\
        project.json        all project data (no secrets, no media copies)
        project.json.bak    previous version, written on every save
        cache\\              generated data (thumbnails, …) — safe to delete
        exports\\            default export location (later phases)

``schema_version`` is checked on load: older versions are migrated, newer ones are
refused with a clear message instead of being misread.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from creative_studio.core.media import MediaItem

PROJECT_FILE_NAME = "project.json"
CACHE_DIR_NAME = "cache"
THUMBNAIL_DIR_NAME = "thumbnails"
EXPORTS_DIR_NAME = "exports"
PROJECT_SCHEMA_VERSION = 1
FORMAT_MARKER = "creative-studio-project"


class ProjectFormatError(ValueError):
    """project.json content is invalid or from an unsupported version."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Project:
    name: str
    media: list[MediaItem] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: str = field(default_factory=_now)
    modified_at: str = field(default_factory=_now)

    def find(self, media_id: str) -> MediaItem | None:
        return next((m for m in self.media if m.id == media_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT_MARKER,
            "schema_version": PROJECT_SCHEMA_VERSION,
            "id": self.id,
            "name": self.name,
            "created_at": self.created_at,
            "modified_at": self.modified_at,
            "categories": list(self.categories),
            "media": [m.to_dict() for m in self.media],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Project:
        if not isinstance(data, dict) or data.get("format") != FORMAT_MARKER:
            raise ProjectFormatError("This file is not a Creative Studio project.")
        version = data.get("schema_version")
        if not isinstance(version, int) or version < 1:
            raise ProjectFormatError("The project file has no valid version number.")
        if version > PROJECT_SCHEMA_VERSION:
            raise ProjectFormatError(
                f"This project was saved by a newer version of Creative Studio "
                f"(format {version}; this version supports up to {PROJECT_SCHEMA_VERSION})."
            )
        data = migrate(data)
        try:
            media = [MediaItem.from_dict(m) for m in data.get("media", [])]
            return cls(
                id=str(data["id"]),
                name=str(data["name"]),
                created_at=str(data.get("created_at") or _now()),
                modified_at=str(data.get("modified_at") or _now()),
                categories=[str(c) for c in data.get("categories", [])],
                media=media,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProjectFormatError(f"The project file is damaged ({exc}).") from exc


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Upgrade older project data to the current schema. One step per version."""
    # No older versions exist yet. Future example:
    # if data["schema_version"] == 1: data = _v1_to_v2(data)
    return data
