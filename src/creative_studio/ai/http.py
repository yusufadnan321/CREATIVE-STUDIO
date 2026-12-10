"""Minimal JSON-over-HTTPS client on the standard library (no SDK dependencies).

Errors become :class:`AIError` with a category and a short, key-free message taken
from the provider's error body. Nothing here logs request bodies or headers.
"""

from __future__ import annotations

import json
import logging
import socket
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from creative_studio.app.logging_setup import redact
from creative_studio.errors import AIError

log = logging.getLogger(__name__)

MAX_ERROR_TEXT = 400
QUOTA_WORDS = ("quota", "billing", "credit", "insufficient", "exceeded your", "payment")
USER_AGENT = "CreativeStudio"


def provider_message(body: bytes) -> str:
    """The human-readable error message inside a provider's JSON error body."""
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        text = body.decode("utf-8", errors="replace").strip()
        return text[:MAX_ERROR_TEXT]
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        message = error.get("message") or error.get("status") or error.get("type") or ""
    elif isinstance(error, str):
        message = error
    elif isinstance(data, dict):
        message = data.get("message") or data.get("detail") or ""
    else:
        message = ""
    return redact(str(message)).strip()[:MAX_ERROR_TEXT]


def error_for_status(status: int, message: str, provider: str) -> AIError:
    detail = f"\n\n{provider} said: {message}" if message else ""
    lowered = message.lower()
    if status == 401:
        return AIError(f"HTTP 401: {message}", category="auth", status=status,
                       user_message=f"{provider} rejected the API key. Check the key in AI Providers.{detail}")
    if status == 403:
        return AIError(f"HTTP 403: {message}", category="permission", status=status,
                       user_message=f"{provider} refused access (the key may not be allowed to use this model "
                                    f"or endpoint).{detail}")
    if status == 404:
        return AIError(f"HTTP 404: {message}", category="not_found", status=status,
                       user_message=f"{provider} did not find the model or endpoint. Check the model name and "
                                    f"base URL.{detail}")
    if status in (402, 429) and any(word in lowered for word in QUOTA_WORDS) or status == 402:
        return AIError(f"HTTP {status}: {message}", category="quota", status=status,
                       user_message=f"{provider} reports that the account's quota, credit or billing limit is "
                                    f"reached. Check your plan with the provider.{detail}")
    if status == 429:
        return AIError(f"HTTP 429: {message}", category="rate_limit", status=status,
                       user_message=f"{provider} is limiting requests right now (rate limit). Wait a moment "
                                    f"and try again.{detail}")
    if 400 <= status < 500:
        return AIError(f"HTTP {status}: {message}", category="bad_request", status=status,
                       user_message=f"{provider} could not accept the request.{detail}")
    return AIError(f"HTTP {status}: {message}", category="server", status=status,
                   user_message=f"{provider} had a problem or is overloaded (HTTP {status}). Try again later.{detail}")


Opener = Callable[..., Any]


def request_json(method: str, url: str, headers: dict[str, str], body: dict | None, *, timeout: float,
                 provider: str, opener: Opener = urllib.request.urlopen) -> dict[str, Any]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    all_headers = {"Accept": "application/json", "User-Agent": USER_AGENT, **headers}
    if data is not None:
        all_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=all_headers, method=method)
    host = urllib.request.urlparse(url).netloc
    log.info("AI request: %s %s (%s, %d bytes)", method, host, provider, len(data or b""))
    try:
        with opener(req, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        message = provider_message(exc.read() or b"")
        log.warning("AI request to %s failed: HTTP %s %s", host, exc.code, message)
        raise error_for_status(exc.code, message, provider) from None
    except (TimeoutError, socket.timeout) as exc:
        raise AIError(f"timeout after {timeout} s", category="timeout",
                      user_message=f"{provider} did not answer within {timeout:.0f} seconds. Try again, or raise "
                                   "the timeout in AI Providers.") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise AIError(f"timeout after {timeout} s", category="timeout",
                          user_message=f"{provider} did not answer within {timeout:.0f} seconds.") from exc
        log.warning("AI request to %s failed: %s", host, reason)
        raise AIError(f"network error: {reason}", category="network",
                      user_message=f"Could not reach {provider} at {host}. Check the internet connection and the "
                                   f"base URL.\n\n({redact(str(reason))[:200]})") from exc
    except (OSError, ValueError) as exc:
        raise AIError(f"request failed: {exc}", category="network",
                      user_message=f"Could not reach {provider} at {host}.") from exc
    try:
        result = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise AIError("invalid JSON response", category="server",
                      user_message=f"{provider} sent an answer that could not be read.") from exc
    if not isinstance(result, dict):
        raise AIError("unexpected response", category="server",
                      user_message=f"{provider} sent an unexpected answer.")
    return result
