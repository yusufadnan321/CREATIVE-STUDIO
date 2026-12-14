"""Google Gemini API (Generative Language REST API).

* Request: ``POST {base}/models/{model}:generateContent`` with ``x-goog-api-key``.
* Images: ``inline_data`` parts with base64 data.
* Models / connection test: ``GET {base}/models`` (only models that support
  ``generateContent`` are listed; the ``models/`` prefix is removed).
* Answers: text parts of the first candidate; blocked prompts or a "SAFETY" finish →
  blocked, "MAX_TOKENS" → truncated.
"""

from __future__ import annotations

import base64
import urllib.parse
from typing import Any

from creative_studio.ai.base import AIRequest, AIResponse, ProviderConfig
from creative_studio.ai.http import Opener, request_json
from creative_studio.errors import AIError

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
BLOCKED_FINISH = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}


def _model_id(name: str) -> str:
    return name.removeprefix("models/")


class GeminiAdapter:
    def __init__(self, config: ProviderConfig, api_key: str | None, *, opener: Opener | None = None) -> None:
        self.config = config
        self.api_key = api_key
        self.base_url = config.base_url or GEMINI_BASE_URL
        self._extra = {"opener": opener} if opener else {}

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key or ""}

    def list_models(self) -> list[str]:
        data = request_json("GET", f"{self.base_url}/models?pageSize=200", self._headers(), None,
                            timeout=self.config.limits.timeout_s, provider=self.config.name, **self._extra)
        models = []
        for m in data.get("models") or []:
            if not isinstance(m, dict) or not m.get("name"):
                continue
            methods = m.get("supportedGenerationMethods")
            if methods is None or "generateContent" in methods:
                models.append(_model_id(str(m["name"])))
        return sorted(models)

    def body(self, request: AIRequest) -> dict[str, Any]:
        parts: list[dict[str, Any]] = [{"text": request.text}]
        for image in request.images:
            parts.append({"inline_data": {"mime_type": image.media_type,
                                          "data": base64.b64encode(image.data).decode("ascii")}})
        config: dict[str, Any] = {"maxOutputTokens": request.max_output_tokens}
        if request.schema_json:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = request.schema
        return {"systemInstruction": {"parts": [{"text": request.system}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": config}

    def complete(self, request: AIRequest) -> AIResponse:
        model = urllib.parse.quote(_model_id(self.config.model), safe="-._")
        data = request_json("POST", f"{self.base_url}/models/{model}:generateContent", self._headers(),
                            self.body(request), timeout=self.config.limits.timeout_s, provider=self.config.name,
                            **self._extra)
        feedback = data.get("promptFeedback") or {}
        if feedback.get("blockReason"):
            raise AIError("prompt blocked", category="blocked",
                          user_message=f"{self.config.name} blocked this request ({feedback['blockReason']}).")
        candidates = data.get("candidates") or []
        if not candidates:
            raise AIError("no candidates", category="server", user_message=f"{self.config.name} sent no answer.")
        candidate = candidates[0]
        finish = candidate.get("finishReason")
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
        if finish in BLOCKED_FINISH and not text:
            raise AIError("answer blocked", category="blocked",
                          user_message=f"{self.config.name} stopped the answer ({finish}).")
        usage = data.get("usageMetadata") or {}
        return AIResponse(text, str(data.get("modelVersion") or self.config.model), usage.get("promptTokenCount"),
                          usage.get("candidatesTokenCount"), truncated=finish == "MAX_TOKENS",
                          provider_name=self.config.name)
