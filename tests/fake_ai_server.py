"""A local HTTP server that imitates AI provider APIs for tests (127.0.0.1 only).

Records every request (method, path, headers, JSON body) and answers with
configurable status codes and JSON bodies. Nothing leaves this computer.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeAIServer:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.routes: dict[tuple[str, str], tuple[int, object]] = {}
        self.delay = 0.0
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):        # keep test output quiet
                pass

            def _handle(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                path = self.path.split("?")[0]
                server.requests.append({"method": method, "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                                        "body": body})
                if server.delay:
                    time.sleep(server.delay)
                status, payload = server.routes.get((method, path), (404, {"error": {"message": "no route"}}))
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                self._handle("GET")

            def do_POST(self):  # noqa: N802
                self._handle("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def route(self, method: str, path: str, status: int, payload) -> None:
        self.routes[(method, path)] = (status, payload)

    def last(self) -> dict:
        return self.requests[-1]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


# Typical successful answers of each API
OPENAI_CHAT = {"model": "gpt-test", "choices": [{"finish_reason": "stop",
                                                 "message": {"role": "assistant", "content": "Idea one\nIdea two"}}],
               "usage": {"prompt_tokens": 120, "completion_tokens": 30}}
OPENAI_MODELS = {"data": [{"id": "gpt-b"}, {"id": "gpt-a"}]}
ANTHROPIC_MESSAGE = {"model": "claude-opus-5-5", "stop_reason": "end_turn",
                     "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "Title A\nTitle B"}],
                     "usage": {"input_tokens": 200, "output_tokens": 40}}
ANTHROPIC_MODELS = {"data": [{"id": "claude-opus-5-5"}, {"id": "claude-haiku-5-5"}]}
GEMINI_ANSWER = {"modelVersion": "gemini-test", "candidates": [{"finishReason": "STOP", "content": {
    "parts": [{"text": "Scene 1: a beach"}]}}], "usageMetadata": {"promptTokenCount": 300, "candidatesTokenCount": 20}}
GEMINI_MODELS = {"models": [{"name": "models/gemini-test", "supportedGenerationMethods": ["generateContent"]},
                            {"name": "models/embed-only", "supportedGenerationMethods": ["embedContent"]}]}


def sample_recipe(video="F1", photo="F2", music="F3") -> dict:
    """A typical, valid editing recipe for footage F1 (video ≥ 2 s), F2 (photo), F3 (audio)."""
    return {
        "summary": "Short promo: beach clip, then the photo with a title.",
        "footage": [
            {"ref": video, "description": "Waves on a beach", "category": "place / scenery", "seen": True,
             "suggested_use": "opening"},
            {"ref": photo, "description": "A shop front", "category": "place / scenery", "seen": True,
             "suggested_use": "closing"},
            {"ref": music, "description": "", "category": "other", "seen": False, "suggested_use": "background"}],
        "sequence": [
            {"ref": video, "source_start": 0.2, "source_end": 1.8, "role": "opening",
             "transition_to_next": "crossfade", "transition_seconds": 0.5, "reason": "strong start"},
            {"ref": photo, "source_start": 0, "source_end": 2.0, "role": "closing",
             "transition_to_next": "cut", "transition_seconds": 0, "reason": "ends on the shop"}],
        "texts": [
            {"text": "Summer at the beach", "start": 0.0, "duration": 1.5, "style": "Title", "reason": "hook"},
            {"text": "Visit us today", "start": 1.5, "duration": 1.4, "style": "Caption", "reason": "call to action"}],
        "music": [{"ref": music, "start": 0.0, "source_start": 0.0, "volume": 0.7, "fade_in": 0.5, "fade_out": 0.8,
                   "reason": "calm mood"}],
        "notes": "Check that the title is readable.",
    }


def openai_answer(text: str) -> dict:
    return {"model": "gpt-test", "choices": [{"finish_reason": "stop", "message": {"content": text}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 300}}
