"""Project model and its JSON representation.

A project is a folder::

    <Project Folder>\\
        project.json        all project data: media references, categories, timeline,
                            output settings (no secrets, no media copies)
        project.json.bak    previous version, written on every save
        cache\\              generated data (thumbnails, preview renders, render
                            working files) — safe to delete
        exports\\            default export location

``schema_version`` is checked on load: older versions are migrated, newer ones are
refused with a clear message instead of being misread.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from creative_studio.core.media import MediaItem
from creative_studio.core.output import ProjectSettings
from creative_studio.core.review import ReviewState
from creative_studio.core.timeline import Timeline

PROJECT_FILE_NAME = "project.json"
CACHE_DIR_NAME = "cache"
THUMBNAIL_DIR_NAME = "thumbnails"
EXPORTS_DIR_NAME = "exports"
PROJECT_SCHEMA_VERSION = 5   # 1: media + categories; 2: + timeline; 3: + settings, transitions;
#                              4: + overlays, music, audio mix, clip volume, brand; 5: + review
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
    timeline: Timeline = field(default_factory=Timeline)
    settings: ProjectSettings = field(default_factory=ProjectSettings)
    brand_id: str | None = None       # brand profile used for new overlays (none = no brand)
    review: ReviewState = field(default_factory=ReviewState)   # previews, approval, change requests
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
            "settings": self.settings.to_dict(),
            "brand_id": self.brand_id,
            "review": self.review.to_dict(),
            "timeline": self.timeline.to_dict(),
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
            timeline = Timeline.from_dict(data.get("timeline"))
            known = {m.id for m in media}
            unknown = [c for c in [*timeline.clips, *timeline.music] if c.media_id not in known]
            if unknown:
                raise ValueError(f"{len(unknown)} timeline clip(s) refer to unknown media")
            brand_id = data.get("brand_id")
            return cls(
                id=str(data["id"]),
                name=str(data["name"]),
                created_at=str(data.get("created_at") or _now()),
                modified_at=str(data.get("modified_at") or _now()),
                categories=[str(c) for c in data.get("categories", [])],
                media=media,
                timeline=timeline,
                settings=ProjectSettings.from_dict(data.get("settings")),
                brand_id=str(brand_id) if brand_id else None,
                review=ReviewState.from_dict(data.get("review")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProjectFormatError(f"The project file is damaged ({exc}).") from exc


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Upgrade older project data to the current schema. One step per version."""
    if data["schema_version"] == 1:
        data = _v1_to_v2(data)
    if data["schema_version"] == 2:
        data = _v2_to_v3(data)
    if data["schema_version"] == 3:
        data = _v3_to_v4(data)
    if data["schema_version"] == 4:
        data = _v4_to_v5(data)
    return data


def _v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """Version 2 added the timeline; version 1 projects start with an empty one."""
    return {**data, "schema_version": 2, "timeline": {"clips": []}}


def _v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
    """Version 3 added project settings (output profile) and clip transitions.

    v2 projects get the default settings; their clips have no transition field and
    therefore keep plain cuts."""
    return {**data, "schema_version": 3, "settings": ProjectSettings().to_dict()}


def _v3_to_v4(data: dict[str, Any]) -> dict[str, Any]:
    """Version 4 added overlays, music, the audio mix, clip volume and the brand choice.

    v3 projects get none of them (no overlays, no music, full volume, no brand)."""
    timeline = dict(data.get("timeline") or {"clips": []})
    timeline.setdefault("overlays", [])
    timeline.setdefault("music", [])
    return {**data, "schema_version": 4, "timeline": timeline, "brand_id": None}


def _v4_to_v5(data: dict[str, Any]) -> dict[str, Any]:
    """Version 5 added the review state (previews, approval, change requests); v4 projects
    start with nothing previewed or approved."""
    return {**data, "schema_version": 5, "review": ReviewState().to_dict()}
