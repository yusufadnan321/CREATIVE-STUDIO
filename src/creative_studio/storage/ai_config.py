"""AI provider settings and the local usage counter (JSON next to the settings).

``ai_providers.json``: providers (no keys!), the default provider, and per-task
provider/model choices. ``ai_usage.json``: requests and tokens per provider per day,
used to enforce the user's limits. Both are written atomically.
"""

from __future__ import annotations

import datetime as _dt
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from creative_studio.ai.base import ProviderConfig
from creative_studio.storage.library_files import _read_raw, _write_raw

log = logging.getLogger(__name__)

AI_PROVIDERS_FILE = "ai_providers.json"
AI_USAGE_FILE = "ai_usage.json"
KEEP_USAGE_DAYS = 60


@dataclass
class TaskChoice:
    provider_id: str | None = None     # None = default provider
    model: str = ""                    # "" = the provider's model

    def to_dict(self) -> dict[str, Any]:
        return {"provider_id": self.provider_id, "model": self.model}


@dataclass
class AIConfig:
    providers: list[ProviderConfig] = field(default_factory=list)
    default_provider: str | None = None
    task_choices: dict[str, TaskChoice] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"version": 1, "providers": [p.to_dict() for p in self.providers],
                "default_provider": self.default_provider,
                "task_choices": {k: v.to_dict() for k, v in self.task_choices.items()}}

    @classmethod
    def from_dict(cls, data: Any) -> AIConfig:
        if not isinstance(data, dict):
            return cls()
        providers = []
        for item in data.get("providers") or []:
            try:
                providers.append(ProviderConfig.from_dict(item))
            except (ValueError, TypeError) as exc:
                log.warning("Skipping invalid AI provider: %s", exc)
        ids = {p.id for p in providers}
        default = data.get("default_provider")
        choices = {}
        raw = data.get("task_choices") if isinstance(data.get("task_choices"), dict) else {}
        for task_id, value in raw.items():
            if isinstance(value, dict):
                provider = value.get("provider_id")
                choices[str(task_id)] = TaskChoice(provider if provider in ids else None,
                                                   str(value.get("model") or "")[:200])
        return cls(providers, default if default in ids else None, choices)


class AIConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> AIConfig:
        return AIConfig.from_dict(_read_raw(self.path))

    def save(self, config: AIConfig) -> None:
        _write_raw(self.path, config.to_dict())


def today() -> str:
    return _dt.date.today().isoformat()


class UsageStore:
    """Requests and tokens per provider and day (thread-safe)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict[str, dict[str, int]]]:
        data = _read_raw(self.path)
        days = data.get("days") if isinstance(data, dict) else None
        return days if isinstance(days, dict) else {}

    def today(self, provider_id: str) -> tuple[int, int]:
        """(requests, tokens) used today."""
        with self._lock:
            entry = self._load().get(today(), {}).get(provider_id) or {}
        return int(entry.get("requests", 0)), int(entry.get("tokens", 0))

    def add(self, provider_id: str, tokens: int) -> None:
        with self._lock:
            days = self._load()
            day = days.setdefault(today(), {})
            entry = day.setdefault(provider_id, {"requests": 0, "tokens": 0})
            entry["requests"] = int(entry.get("requests", 0)) + 1
            entry["tokens"] = int(entry.get("tokens", 0)) + max(int(tokens), 0)
            for old in sorted(days)[:-KEEP_USAGE_DAYS]:
                days.pop(old, None)
            _write_raw(self.path, {"version": 1, "days": days})
