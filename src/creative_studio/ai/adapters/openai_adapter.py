"""OpenAI Chat Completions API, and any OpenAI-compatible endpoint
(local servers such as Ollama or LM Studio, or hosted services that offer the same API).

* Request: ``POST {base}/chat/completions`` with ``Authorization: Bearer <key>``,
  optional ``OpenAI-Organization`` / ``OpenAI-Project`` headers.
* Images: ``image_url`` content parts with ``data:`` URLs.
* Models / connection test: ``GET {base}/models``.
"""

from __future__ import annotations

import base64
from typing import Any

from creative_studio.ai.base import AIRequest, AIResponse, ProviderConfig, ProviderKind
from creative_studio.ai.http import Opener, request_json
from creative_studio.errors import AIError

OPENAI_BASE_URL = "https://api.openai.com/v1"


class OpenAIAdapter:
    def __init__(self, config: ProviderConfig, api_key: str | None, *, opener: Opener | None = None) -> None:
        self.config = config
        self.api_key = api_key
        self.compatible = config.kind is ProviderKind.OPENAI_COMPATIBLE
        self.base_url = config.base_url or ("" if self.compatible else OPENAI_BASE_URL)
        if not self.base_url:
            raise AIError("no base URL", category="config",
                          user_message="Enter the base URL of the OpenAI-compatible endpoint, "
                                       "e.g. http://localhost:11434/v1")
        self._extra = {"opener": opener} if opener else {}

    def _headers(self) -> dict[str, str]:
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if not self.compatible:
            if self.config.organization:
                headers["OpenAI-Organization"] = self.config.organization
            if self.config.project:
                headers["OpenAI-Project"] = self.config.project
        return headers

    def list_models(self) -> list[str]:
        data = request_json("GET", f"{self.base_url}/models", self._headers(), None,
                            timeout=self.config.limits.timeout_s, provider=self.config.name, **self._extra)
        return sorted(str(m.get("id")) for m in data.get("data") or [] if isinstance(m, dict) and m.get("id"))

    def body(self, request: AIRequest) -> dict[str, Any]:
        if request.images:
            content: Any = [{"type": "text", "text": request.text}]
            for image in request.images:
                url = f"data:{image.media_type};base64,{base64.b64encode(image.data).decode('ascii')}"
                content.append({"type": "image_url", "image_url": {"url": url}})
        else:
            content = request.text
        body: dict[str, Any] = {"model": self.config.model,
                                "messages": [{"role": "system", "content": request.system},
                                             {"role": "user", "content": content}]}
        # OpenAI's current parameter; most compatible servers only know the older name.
        body["max_tokens" if self.compatible else "max_completion_tokens"] = request.max_output_tokens
        if request.schema_json:
            # Structured Outputs (also understood by common compatible servers such as Ollama).
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": request.schema_name or "answer", "strict": True, "schema": request.schema}}
        return body

    def complete(self, request: AIRequest) -> AIResponse:
        data = request_json("POST", f"{self.base_url}/chat/completions", self._headers(), self.body(request),
                            timeout=self.config.limits.timeout_s, provider=self.config.name, **self._extra)
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise AIError("no choices", category="server", user_message=f"{self.config.name} sent no answer.")
        choice = choices[0]
        finish = choice.get("finish_reason")
        message = choice.get("message") or {}
        text = message.get("content") or ""
        if isinstance(text, list):          # some servers return content parts
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        if finish == "content_filter" or (not text and message.get("refusal")):
            raise AIError("blocked", category="blocked",
                          user_message=f"{self.config.name} declined to answer this request (content filter)."
                                       + (f"\n\n{message.get('refusal')}" if message.get("refusal") else ""))
        usage = data.get("usage") or {}
        return AIResponse(str(text).strip(), str(data.get("model") or self.config.model),
                          usage.get("prompt_tokens"), usage.get("completion_tokens"),
                          truncated=finish == "length", provider_name=self.config.name)
