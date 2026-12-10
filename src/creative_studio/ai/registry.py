"""Provider kinds: label, standard endpoint, which fields apply and the adapter factory.

A new provider is added by writing an adapter (``list_models`` + ``complete``) and
calling :func:`register_kind`; nothing in the editing engine changes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from creative_studio.ai.adapters.anthropic_adapter import ANTHROPIC_BASE_URL, AnthropicAdapter
from creative_studio.ai.adapters.gemini_adapter import GEMINI_BASE_URL, GeminiAdapter
from creative_studio.ai.adapters.openai_adapter import OPENAI_BASE_URL, OpenAIAdapter
from creative_studio.ai.base import AIProvider, ProviderConfig, ProviderKind


@dataclass(frozen=True)
class KindInfo:
    kind: ProviderKind
    label: str
    factory: Callable[..., AIProvider]
    default_base_url: str          # "" = must be entered
    key_required: bool
    org_and_project: bool
    suggested_model: str = ""
    hint: str = ""


_KINDS: dict[ProviderKind, KindInfo] = {}


def register_kind(info: KindInfo) -> None:
    _KINDS[info.kind] = info


def kinds() -> list[KindInfo]:
    return list(_KINDS.values())


def kind_info(kind: ProviderKind) -> KindInfo:
    return _KINDS[kind]


def create_provider(config: ProviderConfig, api_key: str | None, **kwargs) -> AIProvider:
    return kind_info(config.kind).factory(config, api_key, **kwargs)


register_kind(KindInfo(ProviderKind.OPENAI, "OpenAI", OpenAIAdapter, OPENAI_BASE_URL, True, True,
                       hint="Enter a model your account can use, or press Test Connection to list them."))
register_kind(KindInfo(ProviderKind.ANTHROPIC, "Anthropic (Claude)", AnthropicAdapter, ANTHROPIC_BASE_URL, True,
                       False, suggested_model="claude-opus-5-5",
                       hint="Test Connection lists the models your key can use."))
register_kind(KindInfo(ProviderKind.GEMINI, "Google Gemini", GeminiAdapter, GEMINI_BASE_URL, True, False,
                       hint="Enter a Gemini model name, or press Test Connection to list them."))
register_kind(KindInfo(ProviderKind.OPENAI_COMPATIBLE, "OpenAI-compatible endpoint", OpenAIAdapter, "", False,
                       False, hint="A server with the OpenAI Chat Completions API, e.g. a local model server "
                                   "(http://localhost:11434/v1). The API key is optional."))
