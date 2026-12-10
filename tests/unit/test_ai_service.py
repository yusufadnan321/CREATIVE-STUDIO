"""AIService: provider settings, missing keys, connection tests, the prepare → approve →
send flow (privacy consent), limits and usage — against a local fake server only."""

import json
import logging

import pytest
from conftest import write_media
from fake_ai_server import ANTHROPIC_MESSAGE, OPENAI_CHAT, OPENAI_MODELS, FakeAIServer

from creative_studio.ai.base import ProviderConfig, ProviderKind, UsageLimits
from creative_studio.ai.consent import PreparedRequest
from creative_studio.ai.tasks import INCLUDE_CLIPS, INCLUDE_FILE_NAMES, INCLUDE_NOTES, INCLUDE_PROJECT, INCLUDE_TEXT
from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.overlays import BUILTIN_STYLES, text_overlay
from creative_studio.core.review import ChangeRequest
from creative_studio.core.timeline import Clip
from creative_studio.errors import AIError
from creative_studio.services.ai_service import AIService
from creative_studio.services.jobs import JobState
from creative_studio.services.project_service import ProjectService
from creative_studio.storage.ai_config import AIConfigStore, UsageStore
from creative_studio.storage.credentials import CredentialStore, MemoryKeyring

KEY = "sk-live-TOPSECRET-987654321"


@pytest.fixture
def server():
    s = FakeAIServer()
    s.route("POST", "/chat/completions", 200, OPENAI_CHAT)
    s.route("GET", "/models", 200, OPENAI_MODELS)
    s.route("POST", "/v1/messages", 200, ANTHROPIC_MESSAGE)
    yield s
    s.close()


@pytest.fixture
def env(tmp_path, job_manager):
    projects = ProjectService()
    projects.create(tmp_path / "projects", "Holiday")
    video = write_media(tmp_path / "media", "secret_beach_name.mp4")
    item = MediaItem(path=str(video), media_type=MediaType.VIDEO, file_size=1, modified_time=0, fingerprint="v",
                     info=MediaInfo(duration=10, width=1920, height=1080))
    project = projects.project
    project.media.append(item)
    project.timeline.clips.append(Clip(media_id=item.id, start=0, end=4))
    style = next(s for s in BUILTIN_STYLES if s.name == "Title")
    project.timeline.overlays.append(text_overlay("Summer sale", style, 0, 3))
    project.review.change_requests.append(ChangeRequest("Make the ending shorter"))
    backend = MemoryKeyring()

    class E:
        pass
    e = E()
    e.backend, e.projects, e.jobs, e.tmp = backend, projects, job_manager, tmp_path
    e.config_path, e.usage_path = tmp_path / "ai_providers.json", tmp_path / "ai_usage.json"
    e.make = lambda: AIService(AIConfigStore(e.config_path), UsageStore(e.usage_path), CredentialStore(backend),
                               job_manager, projects, lambda: None)
    e.service = e.make()
    return e


def wait(env, snap):
    return env.jobs.wait(snap.id, timeout=15)


def add(env, server, kind=ProviderKind.OPENAI, key=KEY, **kw):
    kw.setdefault("model", "gpt-test")
    p = ProviderConfig(kw.pop("name", "Cloud"), kind, base_url=kw.pop("base_url", server.url), **kw)
    return env.service.save_provider(p, key)


def prepared(env, task="titles", includes=frozenset({INCLUDE_PROJECT, INCLUDE_CLIPS, INCLUDE_TEXT}), text="",
             **kw):
    snap = wait(env, env.service.prepare(task, text, set(includes), **kw))
    assert snap.state is JobState.SUCCEEDED, snap.error_message
    return snap.result


# ------------------------------------------------------------------ settings
def test_app_works_with_no_provider(env):
    s = env.service
    assert not s.any_enabled and s.default_provider() is None and s.provider_for("titles") == (None, "")
    with pytest.raises(AIError) as info:
        s.prepare("titles", "", {INCLUDE_PROJECT})
    assert info.value.category == "config" and "optional" in info.value.user_message


def test_add_edit_disable_default_and_remove(env, server):
    s = env.service
    first = add(env, server, name="One")
    second = add(env, server, kind=ProviderKind.ANTHROPIC, name="Two", model="claude-opus-5-5")
    assert s.default_provider().id == first.id                      # first added becomes default
    s.set_default(second.id)
    assert s.default_provider().id == second.id
    s.set_enabled(second.id, False)
    assert s.default_provider().id == first.id                      # disabled default falls back
    edited = s.provider(first.id)
    edited.model = "gpt-other"
    s.save_provider(edited)                                         # no new key: the old one stays
    assert s.provider(first.id).model == "gpt-other" and s.has_key(first.id)
    assert [p.name for p in s.providers()] == ["One", "Two"]        # order kept on edit
    s.set_task_choice("captions", second.id, "claude-haiku-5-5")
    s.remove_provider(second.id)
    assert s.provider(second.id) is None and not s.has_key(second.id)
    assert s.task_choice("captions").provider_id is None
    reloaded = env.make()                                           # persisted
    assert [p.model for p in reloaded.providers()] == ["gpt-other"]
    with pytest.raises(AIError):
        s.set_default("missing")


def test_task_choice_overrides_provider_and_model(env, server):
    s = env.service
    a = add(env, server, name="A", model="gpt-a")
    b = add(env, server, name="B", model="gpt-b")
    assert s.provider_for("titles")[1] == "gpt-a"
    s.set_task_choice("titles", b.id, "gpt-special")
    provider, model = s.provider_for("titles")
    assert provider.id == b.id and model == "gpt-special"
    s.set_task_choice("captions", None, "gpt-fast")                 # default provider, other model
    assert s.provider_for("captions") == (s.provider(a.id), "gpt-fast")
    s.set_enabled(b.id, False)
    assert s.provider_for("titles")[0].id == a.id                   # disabled choice falls back
    with pytest.raises(KeyError):
        s.set_task_choice("nope", None)


def test_key_is_never_in_settings_files_or_logs(env, server, caplog):
    caplog.set_level(logging.DEBUG)
    p = add(env, server)
    req = prepared(env)
    assert wait(env, env.service.send(req, req.digest)).state is JobState.SUCCEEDED
    assert wait(env, env.service.test_connection(p)).state is JobState.SUCCEEDED
    assert server.requests[0]["headers"]["authorization"] == f"Bearer {KEY}"   # it was used…
    for f in env.tmp.rglob("*"):                                    # …but never written to a file
        if f.is_file():
            assert KEY.encode() not in f.read_bytes(), f
    assert all(KEY not in r.getMessage() for r in caplog.records)
    assert env.backend.values[("CreativeStudio AI", p.id)] == KEY


def test_save_fails_cleanly_when_secure_storage_is_unavailable(env, server):
    class Plaintext(MemoryKeyring):
        priority = 0
    s = AIService(AIConfigStore(env.config_path), UsageStore(env.usage_path), CredentialStore(Plaintext()),
                  env.jobs, env.projects, lambda: None)
    assert not s.credentials_available and "plain files" in s.credential_status()
    from creative_studio.errors import CredentialError
    with pytest.raises(CredentialError):
        s.save_provider(ProviderConfig("X", ProviderKind.OPENAI, model="m"), KEY)
    assert s.providers() == [] and not env.config_path.exists()


# ------------------------------------------------------------------ keys and connections
def test_missing_key_is_reported_before_anything_is_sent(env, server):
    p = add(env, server, key=None)
    with pytest.raises(AIError) as info:
        env.service.prepare("titles", "", {INCLUDE_PROJECT})
    assert info.value.category == "missing_key" and "Cloud" in info.value.user_message
    with pytest.raises(AIError):
        env.service.test_connection(p)
    assert server.requests == []


def test_local_compatible_endpoint_needs_no_key(env, server):
    add(env, server, kind=ProviderKind.OPENAI_COMPATIBLE, key=None, name="Local")
    req = prepared(env)
    assert req.is_local and req.host == "127.0.0.1"
    assert wait(env, env.service.send(req, req.digest)).state is JobState.SUCCEEDED
    assert "authorization" not in server.last()["headers"]


def test_connection_test_lists_models_and_reports_failures(env, server):
    p = add(env, server)
    snap = wait(env, env.service.test_connection(p))
    assert snap.result == ["gpt-a", "gpt-b"]
    assert server.last()["method"] == "GET" and server.last()["body"] is None   # no project data
    server.route("GET", "/models", 401, {"error": {"message": "Incorrect API key provided"}})
    snap = wait(env, env.service.test_connection(p, api_key="sk-typed-but-unsaved"))
    assert snap.state is JobState.FAILED and "Incorrect API key" in snap.error_message
    assert server.last()["headers"]["authorization"] == "Bearer sk-typed-but-unsaved"
    down = ProviderConfig("Down", ProviderKind.OPENAI, model="m", base_url="http://127.0.0.1:9")
    snap = wait(env, env.service.test_connection(down, api_key="k"))
    assert snap.state is JobState.FAILED and "127.0.0.1" in snap.error_message


# ------------------------------------------------------------------ consent
def test_prepare_sends_nothing_and_contains_only_ticked_information(env, server):
    add(env, server)
    req = prepared(env, includes={INCLUDE_CLIPS}, text="for a travel shop")
    assert server.requests == []                                     # nothing sent yet
    assert isinstance(req, PreparedRequest) and req.model == "gpt-test" and req.endpoint == server.url
    text = req.request.text
    assert "for a travel shop" in text and "Clips in order" in text
    assert "Holiday" not in text and "Summer sale" not in text and "secret_beach_name" not in text
    assert "Make the ending shorter" not in text and req.request.images == ()
    assert req.included[0] == "Your notes"
    full = prepared(env, includes={INCLUDE_PROJECT, INCLUDE_CLIPS, INCLUDE_FILE_NAMES, INCLUDE_TEXT, INCLUDE_NOTES})
    for word in ("Holiday", "secret_beach_name.mp4", "Summer sale", "Make the ending shorter"):
        assert word in full.request.text
    assert str(env.tmp) not in full.request.text                     # never full paths


def test_send_requires_the_approved_digest_and_sends_exactly_that_request_once(env, server):
    add(env, server)
    req = prepared(env, text="hello")
    for bad in ("", "0" * 64, prepared(env, text="hello").digest):   # a re-prepared request is a new one
        with pytest.raises(AIError) as info:
            env.service.send(req, bad)
        assert info.value.category == "consent"
    assert server.requests == []
    snap = wait(env, env.service.send(req, req.digest))
    assert snap.state is JobState.SUCCEEDED and snap.result.text == "Idea one\nIdea two"
    body = server.last()["body"]
    assert body["messages"][0]["content"] == req.request.system
    assert body["messages"][1]["content"] == req.request.text
    assert body["max_completion_tokens"] == req.request.max_output_tokens
    with pytest.raises(AIError) as info:
        env.service.send(req, req.digest)
    assert info.value.category == "consent" and len(server.requests) == 1


def test_provider_disabled_or_removed_after_approval_sends_nothing(env, server):
    p = add(env, server)
    req = prepared(env)
    env.service.set_enabled(p.id, False)
    with pytest.raises(AIError):
        env.service.send(req, req.digest)
    env.service.set_enabled(p.id, True)
    env.service.remove_provider(p.id)
    with pytest.raises(AIError):
        env.service.send(req, req.digest)
    assert server.requests == []


# ------------------------------------------------------------------ limits and usage
def test_usage_is_recorded_and_daily_limits_enforced(env, server):
    add(env, server, limits=UsageLimits(requests_per_day=1, tokens_per_day=0))
    req = prepared(env)
    wait(env, env.service.send(req, req.digest))
    pid = req.provider.id
    assert env.service.usage_today(pid) == (1, 150)
    second = prepared(env)
    with pytest.raises(AIError) as info:
        env.service.send(second, second.digest)
    assert info.value.category == "limit" and "daily limit" in info.value.user_message
    assert len(server.requests) == 1


def test_token_and_size_limits(env, server):
    add(env, server, limits=UsageLimits(tokens_per_day=1000, max_output_tokens=4000))
    req = prepared(env)
    with pytest.raises(AIError) as info:
        env.service.send(req, req.digest)
    assert info.value.category == "limit" and "tokens" in info.value.user_message
    p = env.service.providers()[0]
    p.limits = UsageLimits(max_input_chars=200)
    env.service.save_provider(p)
    snap = wait(env, env.service.prepare("titles", "x" * 500, {INCLUDE_PROJECT}))
    assert snap.state is JobState.FAILED and "limit" in snap.error_message
    assert server.requests == []


def test_provider_errors_reach_the_user_and_failed_calls_are_not_counted(env, server):
    add(env, server)
    server.route("POST", "/chat/completions", 429, {"error": {"message": "You exceeded your current quota"}})
    req = prepared(env)
    snap = wait(env, env.service.send(req, req.digest))
    assert snap.state is JobState.FAILED and "quota" in snap.error_message.lower()
    assert "Cloud" in snap.error_message
    assert env.service.usage_today(req.provider.id) == (0, 0)


def test_frames_need_ffmpeg(env, server):
    add(env, server)
    with pytest.raises(AIError) as info:
        env.service.prepare("scenes", "", {INCLUDE_CLIPS, "frames"})
    assert "FFmpeg" in info.value.user_message


def test_settings_file_lists_providers_without_secrets(env, server):
    add(env, server, organization="org-9")
    data = json.loads(env.config_path.read_text(encoding="utf-8"))
    assert data["providers"][0]["organization"] == "org-9"
    assert KEY not in env.config_path.read_text(encoding="utf-8")
