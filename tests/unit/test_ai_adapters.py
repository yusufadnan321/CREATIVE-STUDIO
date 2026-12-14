"""Provider adapters against a local fake server: request format, answers, errors."""

import base64

import pytest
from fake_ai_server import (
    ANTHROPIC_MESSAGE,
    ANTHROPIC_MODELS,
    GEMINI_ANSWER,
    GEMINI_MODELS,
    OPENAI_CHAT,
    OPENAI_MODELS,
    FakeAIServer,
)

from creative_studio.ai import registry
from creative_studio.ai.base import AIImage, AIRequest, ProviderConfig, ProviderKind, UsageLimits
from creative_studio.errors import AIError

KEY = "sk-test-SECRET-0123456789"
REQUEST = AIRequest("Be brief.", "Suggest titles", (AIImage(b"\xff\xd8jpeg", "clip 1"),), 500)


@pytest.fixture
def server():
    s = FakeAIServer()
    yield s
    s.close()


def adapter(server, kind, model="m1", base="", key=KEY, **kw):
    config = ProviderConfig("Test", kind, model=model, base_url=base or server.url, limits=UsageLimits(timeout_s=5),
                            **kw)
    return registry.create_provider(config, key)


def test_openai_request_format_and_answer(server):
    server.route("POST", "/chat/completions", 200, OPENAI_CHAT)
    a = adapter(server, ProviderKind.OPENAI, organization="org-1", project="proj-1")
    answer = a.complete(REQUEST)
    req = server.last()
    assert req["headers"]["authorization"] == f"Bearer {KEY}"
    assert req["headers"]["openai-organization"] == "org-1" and req["headers"]["openai-project"] == "proj-1"
    body = req["body"]
    assert body["model"] == "m1" and body["max_completion_tokens"] == 500 and "max_tokens" not in body
    assert body["messages"][0] == {"role": "system", "content": "Be brief."}
    parts = body["messages"][1]["content"]
    assert parts[0] == {"type": "text", "text": "Suggest titles"}
    assert parts[1]["image_url"]["url"] == "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8jpeg").decode()
    assert answer.text == "Idea one\nIdea two" and (answer.input_tokens, answer.output_tokens) == (120, 30)
    assert not answer.truncated and answer.model == "gpt-test"


def test_openai_compatible_uses_max_tokens_optional_key_and_needs_base_url(server):
    server.route("POST", "/v1/chat/completions", 200, OPENAI_CHAT)
    a = adapter(server, ProviderKind.OPENAI_COMPATIBLE, base=server.url + "/v1", key=None, organization="ignored")
    a.complete(AIRequest("s", "t", (), 100))
    req = server.last()
    assert "authorization" not in req["headers"] and "openai-organization" not in req["headers"]
    assert req["body"]["max_tokens"] == 100 and req["body"]["messages"][1]["content"] == "t"
    with pytest.raises(AIError) as info:
        registry.create_provider(ProviderConfig("Local", ProviderKind.OPENAI_COMPATIBLE), None)
    assert info.value.category == "config" and "base URL" in info.value.user_message


def test_anthropic_request_format_and_answer(server):
    server.route("POST", "/v1/messages", 200, ANTHROPIC_MESSAGE)
    a = adapter(server, ProviderKind.ANTHROPIC, model="claude-opus-5-5")
    answer = a.complete(REQUEST)
    req = server.last()
    assert req["headers"]["x-api-key"] == KEY and req["headers"]["anthropic-version"] == "2023-06-01"
    body = req["body"]
    assert body["system"] == "Be brief." and body["max_tokens"] == 500 and body["model"] == "claude-opus-5-5"
    content = body["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/jpeg"
    assert content[-1] == {"type": "text", "text": "Suggest titles"}
    assert answer.text == "Title A\nTitle B" and answer.total_tokens == 240


def test_gemini_request_format_and_answer(server):
    server.route("POST", "/models/gemini-test:generateContent", 200, GEMINI_ANSWER)
    a = adapter(server, ProviderKind.GEMINI, model="models/gemini-test")
    answer = a.complete(REQUEST)
    req = server.last()
    assert req["headers"]["x-goog-api-key"] == KEY and KEY not in req["path"]       # key never in the URL
    body = req["body"]
    assert body["systemInstruction"]["parts"][0]["text"] == "Be brief."
    assert body["generationConfig"]["maxOutputTokens"] == 500
    parts = body["contents"][0]["parts"]
    assert parts[0]["text"] == "Suggest titles" and parts[1]["inline_data"]["mime_type"] == "image/jpeg"
    assert answer.text == "Scene 1: a beach" and answer.input_tokens == 300


@pytest.mark.parametrize("kind, path, payload, expected", [
    (ProviderKind.OPENAI, "/models", OPENAI_MODELS, ["gpt-a", "gpt-b"]),
    (ProviderKind.ANTHROPIC, "/v1/models", ANTHROPIC_MODELS, ["claude-haiku-5-5", "claude-opus-5-5"]),
    (ProviderKind.GEMINI, "/models", GEMINI_MODELS, ["gemini-test"]),
])
def test_list_models(server, kind, path, payload, expected):
    server.route("GET", path, 200, payload)
    assert adapter(server, kind).list_models() == expected


@pytest.mark.parametrize("status, body, category", [
    (401, {"error": {"message": "Incorrect API key"}}, "auth"),
    (403, {"error": {"message": "not allowed"}}, "permission"),
    (404, {"error": {"message": "model not found"}}, "not_found"),
    (429, {"error": {"message": "Rate limit reached"}}, "rate_limit"),
    (429, {"error": {"message": "You exceeded your current quota, check billing"}}, "quota"),
    (402, {"error": {"message": "payment required"}}, "quota"),
    (400, {"error": {"message": "bad model param"}}, "bad_request"),
    (500, {"error": {"message": "boom"}}, "server"),
    (529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}, "server"),
])
def test_http_errors_are_categorised_and_shown(server, status, body, category):
    server.route("POST", "/chat/completions", status, body)
    with pytest.raises(AIError) as info:
        adapter(server, ProviderKind.OPENAI).complete(REQUEST)
    err = info.value
    assert err.category == category and err.status == status
    assert body["error"]["message"] in err.user_message and KEY not in err.user_message


def test_error_message_never_contains_the_key(server):
    from creative_studio.app.logging_setup import register_secret
    register_secret(KEY)
    server.route("POST", "/v1/messages", 401, {"error": {"type": "authentication_error",
                                                         "message": f"invalid x-api-key {KEY}"}})
    with pytest.raises(AIError) as info:
        adapter(server, ProviderKind.ANTHROPIC).complete(REQUEST)
    assert KEY not in info.value.user_message and "[REDACTED]" in info.value.user_message


def test_network_failure_and_timeout(server):
    a = adapter(server, ProviderKind.OPENAI, base="http://127.0.0.1:9")          # nothing listens there
    with pytest.raises(AIError) as info:
        a.complete(REQUEST)
    assert info.value.category == "network" and "127.0.0.1" in info.value.user_message
    server.delay = 1.5
    server.route("POST", "/chat/completions", 200, OPENAI_CHAT)
    slow = registry.create_provider(ProviderConfig("Slow", ProviderKind.OPENAI, model="m", base_url=server.url,
                                                   limits=UsageLimits(timeout_s=5)), KEY)
    slow.config.limits.timeout_s = 1
    with pytest.raises(AIError) as info:
        slow.complete(REQUEST)
    assert info.value.category == "timeout"


def test_refusals_blocks_and_truncation(server):
    server.route("POST", "/v1/messages", 200, {"stop_reason": "refusal", "content": [],
                                               "stop_details": {"explanation": "policy"}})
    with pytest.raises(AIError) as info:
        adapter(server, ProviderKind.ANTHROPIC).complete(REQUEST)
    assert info.value.category == "blocked" and "policy" in info.value.user_message
    server.route("POST", "/v1/messages", 200, {**ANTHROPIC_MESSAGE, "stop_reason": "max_tokens"})
    assert adapter(server, ProviderKind.ANTHROPIC).complete(REQUEST).truncated
    server.route("POST", "/models/m1:generateContent", 200, {"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(AIError) as info:
        adapter(server, ProviderKind.GEMINI).complete(REQUEST)
    assert info.value.category == "blocked"
    server.route("POST", "/chat/completions", 200, {"choices": [{"finish_reason": "content_filter",
                                                                 "message": {"content": ""}}]})
    with pytest.raises(AIError) as info:
        adapter(server, ProviderKind.OPENAI).complete(REQUEST)
    assert info.value.category == "blocked"
    server.route("POST", "/chat/completions", 200, {"choices": []})
    with pytest.raises(AIError):
        adapter(server, ProviderKind.OPENAI).complete(REQUEST)
    server.route("POST", "/chat/completions", 200, b"not json")
    with pytest.raises(AIError) as info:
        adapter(server, ProviderKind.OPENAI).complete(REQUEST)
    assert info.value.category == "server"


def test_registry_lists_all_four_kinds_and_accepts_new_ones():
    from creative_studio.ai.registry import KindInfo, kind_info, kinds, register_kind
    assert {k.kind for k in kinds()} == set(ProviderKind)
    assert kind_info(ProviderKind.OPENAI_COMPATIBLE).key_required is False
    assert kind_info(ProviderKind.OPENAI).org_and_project
    original = kind_info(ProviderKind.GEMINI)
    try:
        register_kind(KindInfo(ProviderKind.GEMINI, "Replaced", lambda c, k, **_: "custom", "", False, False))
        assert registry.create_provider(ProviderConfig("x", ProviderKind.GEMINI), None) == "custom"
    finally:
        register_kind(original)


SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"],
          "additionalProperties": False}
STRUCTURED = AIRequest("s", "t", (), 300, __import__("json").dumps(SCHEMA), "thing")


def test_structured_output_parameters_per_provider(server):
    server.route("POST", "/chat/completions", 200, OPENAI_CHAT)
    adapter(server, ProviderKind.OPENAI).complete(STRUCTURED)
    assert server.last()["body"]["response_format"] == {
        "type": "json_schema", "json_schema": {"name": "thing", "strict": True, "schema": SCHEMA}}
    server.route("POST", "/v1/chat/completions", 200, OPENAI_CHAT)
    adapter(server, ProviderKind.OPENAI_COMPATIBLE, base=server.url + "/v1").complete(STRUCTURED)
    assert server.last()["body"]["response_format"]["json_schema"]["schema"] == SCHEMA
    server.route("POST", "/v1/messages", 200, ANTHROPIC_MESSAGE)
    adapter(server, ProviderKind.ANTHROPIC).complete(STRUCTURED)
    assert server.last()["body"]["output_config"] == {"format": {"type": "json_schema", "schema": SCHEMA}}
    server.route("POST", "/models/m1:generateContent", 200, GEMINI_ANSWER)
    adapter(server, ProviderKind.GEMINI).complete(STRUCTURED)
    config = server.last()["body"]["generationConfig"]
    assert config["responseMimeType"] == "application/json" and config["responseJsonSchema"] == SCHEMA
    adapter(server, ProviderKind.GEMINI).complete(REQUEST)                       # plain requests unchanged
    assert "responseMimeType" not in server.last()["body"]["generationConfig"]
