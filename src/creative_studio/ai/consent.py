"""What exactly will be sent, to whom — shown to the user before any request.

:class:`PreparedRequest` is built without any network access. The service only sends
a prepared request whose :attr:`digest` the user approved, so what is sent is exactly
what was shown.
"""

from __future__ import annotations

import hashlib
import urllib.parse
import uuid
from dataclasses import dataclass, field

from creative_studio.ai.base import AIRequest, ProviderConfig

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def endpoint_host(url: str) -> str:
    return urllib.parse.urlparse(url).hostname or url


@dataclass(frozen=True)
class PreparedRequest:
    provider: ProviderConfig
    task_id: str
    task_name: str
    endpoint: str                          # base URL actually used
    request: AIRequest
    included: tuple[str, ...]              # human-readable list of what is included
    id: str = field(default_factory=lambda: uuid.uuid4().hex)   # one approval = one send

    @property
    def host(self) -> str:
        return endpoint_host(self.endpoint)

    @property
    def is_local(self) -> bool:
        return self.host.lower() in LOCAL_HOSTS

    @property
    def model(self) -> str:
        return self.provider.model

    @property
    def digest(self) -> str:
        h = hashlib.sha256()
        for part in (self.id, self.provider.id, self.provider.kind.value, self.model, self.endpoint, self.request.system,
                     self.request.text, str(self.request.max_output_tokens), self.request.schema_json):
            h.update(part.encode("utf-8"))
            h.update(b"\0")
        for image in self.request.images:
            h.update(hashlib.sha256(image.data).digest())
        return h.hexdigest()

    @property
    def text_chars(self) -> int:
        return len(self.request.system) + len(self.request.text)

    @property
    def estimated_input_tokens(self) -> int:
        """Rough: ~4 characters per token for text, ~1,000 tokens per small image."""
        return self.text_chars // 4 + 1000 * len(self.request.images)

    @property
    def image_bytes(self) -> int:
        return sum(len(i.data) for i in self.request.images)
