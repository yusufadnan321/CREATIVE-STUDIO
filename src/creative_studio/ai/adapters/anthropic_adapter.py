"""Anthropic Messages API.

* Request: ``POST {base}/v1/messages`` with ``x-api-key`` and ``anthropic-version``.
* Images: ``image`` content blocks with base64 data, before the text.
* Models / connection test: ``GET {base}/v1/models``.
* Answers: text blocks are joined (other block types, e.g. thinking, are ignored);
  ``stop_reason`` "refusal" → blocked, "max_tokens" → truncated.
"""

from __future__ import annotations

import base64
from typing import Any

from creative_studio.ai.base import AIRequest, AIResponse, ProviderConfig
from creative_studio.ai.http import Opener, request_json
from creative_studio.errors import AIError

ANTHROPIC_BASE_URL = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"


class AnthropicAdapter:
    def __init__(self, config: ProviderConfig, api_key: str | None, *, opener: Opener | None = None) -> None:
        self.config = config
        self.api_key = api_key
        self.base_url = config.base_url or ANTHROPIC_BASE_URL
        self._extra = {"opener": opener} if opener else {}

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key or "", "anthropic-version": ANTHROPIC_VERSION}

    def list_models(self) -> list[str]:
        data = request_json("GET", f"{self.base_url}/v1/models?limit=100", self._headers(), None,
                            timeout=self.config.limits.timeout_s, provider=self.config.name, **self._extra)
        return sorted(str(m.get("id")) for m in data.get("data") or [] if isinstance(m, dict) and m.get("id"))

    def body(self, request: AIRequest) -> dict[str, Any]:
        content: list[dict[str, Any]] = [
            {"type": "image", "source": {"type": "base64", "media_type": image.media_type,
                                         "data": base64.b64encode(image.data).decode("ascii")}}
            for image in request.images]
        content.append({"type": "text", "text": request.text})
        body: dict[str, Any] = {"model": self.config.model, "max_tokens": request.max_output_tokens,
                                "system": request.system, "messages": [{"role": "user", "content": content}]}
        if request.schema_json:
            body["output_config"] = {"format": {"type": "json_schema", "schema": request.schema}}
        return body

    def complete(self, request: AIRequest) -> AIResponse:
        data = request_json("POST", f"{self.base_url}/v1/messages", self._headers(), self.body(request),
                            timeout=self.config.limits.timeout_s, provider=self.config.name, **self._extra)
        stop = data.get("stop_reason")
        text = "".join(b.get("text", "") for b in data.get("content") or []
                       if isinstance(b, dict) and b.get("type") == "text").strip()
        if stop == "refusal":
            details = data.get("stop_details") or {}
            extra = f"\n\n{details.get('explanation')}" if isinstance(details, dict) and details.get("explanation") \
                else ""
            raise AIError("refusal", category="blocked",
                          user_message=f"{self.config.name} declined to answer this request.{extra}")
        usage = data.get("usage") or {}
        return AIResponse(text, str(data.get("model") or self.config.model), usage.get("input_tokens"),
                          usage.get("output_tokens"), truncated=stop == "max_tokens",
                          provider_name=self.config.name)
