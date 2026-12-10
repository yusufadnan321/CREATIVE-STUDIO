"""Review and approval state of a project.

The idea: a final export is approved *for exactly what was previewed*. Each preview and
each approval stores a **content fingerprint** — a hash of everything that changes the
picture or sound of the result: the timeline (clips, trims, transitions, overlays,
music, mix), the media files used (path and content fingerprint) and the output format
(size, frame rate, fit). Quality and encoder are not part of it (same content, different
compression). Any edit changes the fingerprint, so an older preview is "outdated" and an
older approval no longer counts.

Change requests are the user's own notes ("logo smaller", "title later") kept with the
project as a checklist. Pure data: no Qt, no I/O.
"""

from __future__ import annotations

import enum
import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

MAX_CHANGE_REQUESTS = 200
MAX_REQUEST_TEXT = 2000


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def content_fingerprint(timeline: dict[str, Any], profile: dict[str, Any], media: list[dict[str, Any]]) -> str:
    """``timeline``: Timeline.to_dict(); ``profile``: OutputProfile.to_dict();
    ``media``: [{"id", "path", "fingerprint"}] of the media the timeline uses."""
    payload = _normalize({"timeline": timeline, "profile": profile,
                          "media": sorted(media, key=lambda m: str(m.get("id")))})
    data = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _normalize(value: Any) -> Any:
    """Make equal content hash equally: 4 and 4.0 are the same time, tuples are lists, and
    tiny float noise from saving/loading does not count."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 6)
    if isinstance(value, dict):
        return {str(k): _normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    return str(value)


class ReviewStatus(enum.Enum):
    NO_PREVIEW = "no_preview"                # nothing previewed yet
    PREVIEW_OUTDATED = "preview_outdated"    # the project changed after the last preview
    AWAITING_APPROVAL = "awaiting_approval"  # the preview shows the current project
    CHANGES_REQUESTED = "changes_requested"  # the user asked for changes to this version
    APPROVED = "approved"                    # approved for final export

    @property
    def label(self) -> str:
        return {
            "no_preview": "No preview yet",
            "preview_outdated": "Preview outdated — the project or the export format changed after it was made",
            "awaiting_approval": "Preview ready — watch it, then approve or request changes",
            "changes_requested": "Changes requested — edit the project, then make a new preview",
            "approved": "Approved for final export",
        }[self.value]


@dataclass
class ChangeRequest:
    text: str
    created_at: str = field(default_factory=now_iso)
    resolved: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        self.text = str(self.text).strip()[:MAX_REQUEST_TEXT]
        self.resolved = bool(self.resolved)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "text": self.text, "created_at": self.created_at, "resolved": self.resolved}

    @classmethod
    def from_dict(cls, data: Any) -> ChangeRequest:
        if not isinstance(data, dict):
            raise ValueError("change request must be an object")
        return cls(text=data.get("text", ""), created_at=str(data.get("created_at") or now_iso()),
                   resolved=data.get("resolved", False), id=str(data.get("id") or uuid.uuid4().hex))


@dataclass
class ReviewState:
    preview_fingerprint: str | None = None
    preview_file: str | None = None          # the preview MP4 in the project cache
    preview_at: str | None = None
    preview_format: str = ""                 # e.g. "1080×1920 · 30 fps · vertical · Fit"
    preview_duration: float = 0.0            # of the preview file (for the in-app player)
    preview_width: int = 0
    preview_height: int = 0
    preview_fps: float = 0.0
    approved_fingerprint: str | None = None
    approved_at: str | None = None
    changes_requested_fingerprint: str | None = None
    change_requests: list[ChangeRequest] = field(default_factory=list)

    def status(self, current: str) -> ReviewStatus:
        if self.approved_fingerprint == current:
            return ReviewStatus.APPROVED
        if self.preview_fingerprint == current:
            if self.changes_requested_fingerprint == current:
                return ReviewStatus.CHANGES_REQUESTED
            return ReviewStatus.AWAITING_APPROVAL
        if self.preview_fingerprint is None:
            return ReviewStatus.NO_PREVIEW
        return ReviewStatus.PREVIEW_OUTDATED

    @property
    def open_requests(self) -> list[ChangeRequest]:
        return [r for r in self.change_requests if not r.resolved]

    def to_dict(self) -> dict[str, Any]:
        return {"preview_fingerprint": self.preview_fingerprint, "preview_file": self.preview_file,
                "preview_at": self.preview_at, "preview_format": self.preview_format,
                "preview_duration": self.preview_duration, "preview_width": self.preview_width,
                "preview_height": self.preview_height, "preview_fps": self.preview_fps,
                "approved_fingerprint": self.approved_fingerprint, "approved_at": self.approved_at,
                "changes_requested_fingerprint": self.changes_requested_fingerprint,
                "change_requests": [r.to_dict() for r in self.change_requests]}

    @classmethod
    def from_dict(cls, data: Any) -> ReviewState:
        if not isinstance(data, dict):
            return cls()

        def text(key: str) -> str | None:
            value = data.get(key)
            return str(value) if value else None

        def number(key: str, kind=float):
            try:
                return max(kind(data.get(key) or 0), kind(0))
            except (TypeError, ValueError):
                return kind(0)

        requests = []
        for item in data.get("change_requests") or []:
            try:
                requests.append(ChangeRequest.from_dict(item))
            except ValueError:
                continue
        return cls(preview_fingerprint=text("preview_fingerprint"), preview_file=text("preview_file"),
                   preview_at=text("preview_at"), preview_format=str(data.get("preview_format") or ""),
                   preview_duration=number("preview_duration"), preview_width=number("preview_width", int),
                   preview_height=number("preview_height", int), preview_fps=number("preview_fps"),
                   approved_fingerprint=text("approved_fingerprint"), approved_at=text("approved_at"),
                   changes_requested_fingerprint=text("changes_requested_fingerprint"),
                   change_requests=requests[-MAX_CHANGE_REQUESTS:])
