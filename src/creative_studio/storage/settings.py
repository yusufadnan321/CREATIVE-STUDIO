"""Application-wide settings persisted as JSON.

Rules:

* Settings never contain secrets (API keys live in the OS credential store).
* Writes are atomic (temp file + replace) so a crash cannot leave a half-written file.
* A corrupt or unreadable file never prevents start-up: it is preserved under a
  ``.corrupt-<timestamp>`` name and defaults are used.
* Unknown keys from newer versions are ignored on load; invalid values fall back to
  their defaults individually.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from creative_studio.errors import StorageError

log = logging.getLogger(__name__)

SETTINGS_SCHEMA_VERSION = 1
VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
MAX_RECENT_PROJECTS = 10
PREVIEW_HEIGHTS = (360, 540, 720)   # preview decode sizes offered in the UI


@dataclass
class AppSettings:
    """User-level preferences. Project-specific values do NOT belong here."""

    schema_version: int = SETTINGS_SCHEMA_VERSION
    log_level: str = "INFO"
    ui_language: str = "en"
    ffmpeg_path: str | None = None   # None = auto-detect (Phase 1)
    ffprobe_path: str | None = None
    cache_dir: str | None = None     # None = default cache location
    recent_projects: list[str] = field(default_factory=list)
    low_disk_space_gb: float = 2.0   # warn when the project drive has less free space
    preview_height: int = 540        # preview decode height; lower = lighter on the CPU
    preview_volume: int = 80         # 0–100
    require_approval: bool = True    # final export only after a preview was approved
    last_preset_id: str | None = None  # export preset chosen last time (None = project format)
    confirm_ai_apply: bool = True    # ask once more (with a summary) before an AI proposal changes the timeline

    def validate(self) -> list[str]:
        """Reset invalid fields to defaults; return the names of fields that were reset."""
        defaults = AppSettings()
        reset: list[str] = []

        if self.log_level not in VALID_LOG_LEVELS:
            self.log_level, _ = defaults.log_level, reset.append("log_level")
        if not isinstance(self.ui_language, str) or not self.ui_language:
            self.ui_language, _ = defaults.ui_language, reset.append("ui_language")
        for name in ("ffmpeg_path", "ffprobe_path", "cache_dir"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                setattr(self, name, None)
                reset.append(name)
        if not isinstance(self.recent_projects, list) or not all(
            isinstance(p, str) for p in self.recent_projects
        ):
            self.recent_projects = []
            reset.append("recent_projects")
        self.recent_projects = self.recent_projects[:MAX_RECENT_PROJECTS]
        gb = self.low_disk_space_gb
        if isinstance(gb, bool) or not isinstance(gb, (int, float)) or not 0 <= gb <= 10_000:
            self.low_disk_space_gb = defaults.low_disk_space_gb
            reset.append("low_disk_space_gb")
        if self.preview_height not in PREVIEW_HEIGHTS or isinstance(self.preview_height, bool):
            self.preview_height = defaults.preview_height
            reset.append("preview_height")
        volume = self.preview_volume
        if isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 100:
            self.preview_volume = defaults.preview_volume
            reset.append("preview_volume")
        if not isinstance(self.require_approval, bool):
            self.require_approval = defaults.require_approval
            reset.append("require_approval")
        if not isinstance(self.confirm_ai_apply, bool):
            self.confirm_ai_apply = defaults.confirm_ai_apply
            reset.append("confirm_ai_apply")
        if self.last_preset_id is not None and not isinstance(self.last_preset_id, str):
            self.last_preset_id = None
            reset.append("last_preset_id")
        self.schema_version = SETTINGS_SCHEMA_VERSION
        return reset

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppSettings:
        known = {f.name for f in fields(cls)}
        ignored = sorted(set(data) - known)
        if ignored:
            log.info("Ignoring unknown settings keys: %s", ", ".join(ignored))
        settings = cls(**{k: v for k, v in data.items() if k in known})
        reset = settings.validate()
        if reset:
            log.warning("Invalid settings values reset to defaults: %s", ", ".join(reset))
        return settings


class SettingsStore:
    """Loads and saves :class:`AppSettings` at a fixed path."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> AppSettings:
        if not self.path.exists():
            log.info("No settings file at %s; using defaults", self.path)
            return AppSettings()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("settings root is not a JSON object")
        except (OSError, ValueError) as exc:
            backup = self._preserve_corrupt_file()
            log.warning("Settings file unreadable (%s); using defaults. Preserved as %s", exc, backup)
            return AppSettings()
        return AppSettings.from_dict(data)

    def save(self, settings: AppSettings) -> None:
        settings.validate()
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(settings.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            raise StorageError(
                f"Cannot write settings to {self.path}: {exc}",
                user_message="Your settings could not be saved.",
            ) from exc

    def _preserve_corrupt_file(self) -> Path | None:
        backup = self.path.with_name(f"{self.path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
        try:
            os.replace(self.path, backup)
            return backup
        except OSError:
            return None


def push_recent(recent: list[str], path: str) -> list[str]:
    """Return a new recent list with ``path`` first, without duplicates (case-insensitive)."""
    key = path.casefold()
    return [path, *[p for p in recent if p.casefold() != key]][:MAX_RECENT_PROJECTS]
