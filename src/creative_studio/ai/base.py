"""Provider-neutral AI types (no Qt, no network).

* :class:`ProviderConfig` — what the user configured for one provider (no API key:
  keys live only in the OS credential store, see ``storage.credentials``).
* :class:`AIRequest` / :class:`AIResponse` — one text request (optionally with still
  images) and its answer.
* :class:`AIProvider` — what every adapter implements.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field, fields
from typing import Any, Protocol

MAX_NAME = 80


class ProviderKind(enum.Enum):
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GEMINI = "gemini"
    OPENAI_COMPATIBLE = "openai_compatible"


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(number, low), high)


@dataclass
class UsageLimits:
    """Limits the app enforces *before* sending (0 = no limit where noted)."""

    max_output_tokens: int = 4000      # per request (reasoning models count thinking tokens too)
    max_input_chars: int = 20000       # per request, text only
    max_images: int = 6                # per request
    requests_per_day: int = 20         # 0 = no limit
    tokens_per_day: int = 100000       # input + output, 0 = no limit
    timeout_s: int = 90

    def __post_init__(self) -> None:
        self.max_output_tokens = _int(self.max_output_tokens, 4000, 16, 128000)
        self.max_input_chars = _int(self.max_input_chars, 20000, 200, 1000000)
        self.max_images = _int(self.max_images, 6, 0, 20)
        self.requests_per_day = _int(self.requests_per_day, 20, 0, 100000)
        self.tokens_per_day = _int(self.tokens_per_day, 100000, 0, 100000000)
        self.timeout_s = _int(self.timeout_s, 90, 5, 600)

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: Any) -> UsageLimits:
        if not isinstance(data, dict):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class ProviderConfig:
    name: str
    kind: ProviderKind
    model: str = ""
    base_url: str = ""                 # "" = the provider's standard endpoint
    organization: str = ""             # optional (OpenAI)
    project: str = ""                  # optional (OpenAI)
    enabled: bool = True
    limits: UsageLimits = field(default_factory=UsageLimits)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ProviderKind):
            self.kind = ProviderKind(self.kind)
        self.name = (str(self.name).strip() or "AI provider")[:MAX_NAME]
        self.model = str(self.model or "").strip()[:200]
        self.base_url = str(self.base_url or "").strip().rstrip("/")[:500]
        self.organization = str(self.organization or "").strip()[:200]
        self.project = str(self.project or "").strip()[:200]
        self.enabled = bool(self.enabled)
        if not isinstance(self.limits, UsageLimits):
            self.limits = UsageLimits.from_dict(self.limits)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "kind": self.kind.value, "model": self.model,
                "base_url": self.base_url, "organization": self.organization, "project": self.project,
                "enabled": self.enabled, "limits": self.limits.to_dict()}

    @classmethod
    def from_dict(cls, data: Any) -> ProviderConfig:
        if not isinstance(data, dict) or not data.get("id"):
            raise ValueError("provider must be an object with an id")
        try:
            kind = ProviderKind(data.get("kind"))
        except ValueError as exc:
            raise ValueError(f"unknown provider kind {data.get('kind')!r}") from exc
        return cls(name=data.get("name", ""), kind=kind, model=data.get("model", ""),
                   base_url=data.get("base_url", ""), organization=data.get("organization", ""),
                   project=data.get("project", ""), enabled=data.get("enabled", True),
                   limits=UsageLimits.from_dict(data.get("limits")), id=str(data["id"]))


@dataclass(frozen=True)
class AIImage:
    """A still image sent with a request (JPEG bytes) and what it shows."""

    data: bytes
    label: str
    media_type: str = "image/jpeg"


@dataclass(frozen=True)
class AIRequest:
    system: str
    text: str
    images: tuple[AIImage, ...] = ()
    max_output_tokens: int = 4000
    # Structured output: a JSON Schema (as JSON text) the answer must follow, and its name.
    # Adapters pass it to the provider's native structured-output option; the answer is
    # still validated locally (core.recipe), because no provider guarantee is trusted.
    schema_json: str = ""
    schema_name: str = ""

    @property
    def schema(self) -> dict | None:
        import json
        return json.loads(self.schema_json) if self.schema_json else None


@dataclass(frozen=True)
class AIResponse:
    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    truncated: bool = False            # stopped at the output-token limit
    provider_name: str = ""

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return (self.input_tokens or 0) + (self.output_tokens or 0)


class AIProvider(Protocol):
    """Implemented by every adapter. Calls block; the service runs them in background jobs."""

    def list_models(self) -> list[str]:
        """Models the account can use (also serves as the connection test)."""

    def complete(self, request: AIRequest) -> AIResponse:
        """Send one request and return the answer."""
