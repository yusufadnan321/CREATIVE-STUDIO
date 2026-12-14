"""AI-assisted editing service: selected footage → consented request (structured
output) → validated proposal → user decisions → applied as one undo step. Fake provider
only; nothing is applied without an explicit apply call."""

import json

import pytest
from conftest import write_media
from fake_ai_server import FakeAIServer, openai_answer, sample_recipe

from creative_studio.ai.base import ProviderConfig, ProviderKind
from creative_studio.core.media import MediaInfo, MediaItem, MediaStatus, MediaType
from creative_studio.core.overlays import KIND_TEXT
from creative_studio.core.recipe import APPEND, RECIPE_SCHEMA
from creative_studio.core.timeline import Clip
from creative_studio.errors import AIError, EditError
from creative_studio.services.ai_edit_service import AIEditService, EditSession
from creative_studio.services.ai_service import AIService
from creative_studio.services.jobs import JobState
from creative_studio.services.media_library import MediaLibraryService
from creative_studio.services.project_service import ProjectService
from creative_studio.services.timeline_service import TimelineService
from creative_studio.storage.ai_config import AIConfigStore, UsageStore
from creative_studio.storage.credentials import CredentialStore, MemoryKeyring


@pytest.fixture
def server():
    s = FakeAIServer()
    s.route("POST", "/chat/completions", 200, openai_answer(json.dumps(sample_recipe())))
    yield s
    s.close()


@pytest.fixture
def env(tmp_path, job_manager, server):
    projects = ProjectService()
    projects.create(tmp_path / "projects", "Promo")

    def item(name, kind, **info):
        path = write_media(tmp_path / "media", name)
        return MediaItem(path=str(path), media_type=kind, file_size=1, modified_time=0, fingerprint=name,
                         info=MediaInfo(**info), status=MediaStatus.OK)
    video = item("beach_secret_name.mp4", MediaType.VIDEO, duration=2.0, width=320, height=240, has_audio=True)
    photo = item("shop.jpg", MediaType.IMAGE, width=640, height=480)
    song = item("song.mp3", MediaType.AUDIO, duration=10.0)
    other = item("unrelated.mp4", MediaType.VIDEO, duration=5.0)
    projects.project.media += [video, photo, song, other]
    timeline = TimelineService(projects)
    media = MediaLibraryService(projects, job_manager, lambda: None)
    ai = AIService(AIConfigStore(tmp_path / "ai.json"), UsageStore(tmp_path / "usage.json"),
                   CredentialStore(MemoryKeyring()), job_manager, projects, lambda: None)
    ai.save_provider(ProviderConfig("Cloud", ProviderKind.OPENAI, model="gpt-test", base_url=server.url), "sk-x")
    edit = AIEditService(ai, projects, timeline, media)

    class E:
        pass
    e = E()
    e.projects, e.timeline, e.media, e.ai, e.edit, e.jobs = projects, timeline, media, ai, edit, job_manager
    e.video, e.photo, e.song, e.other = video, photo, song, other
    e.session = EditSession([video.id, photo.id, song.id], goal="30 s promo for a beach café", stills=False)
    return e


def run(env, snap):
    done = env.jobs.wait(snap.id, timeout=15)
    assert done.state is JobState.SUCCEEDED, done.error_message
    return done.result


def propose(env, server, **kw):
    prepared = run(env, env.edit.prepare(env.session, **kw))
    response = run(env, env.edit.send(prepared, prepared.digest))
    return prepared, env.edit.parse(env.session, response.text, truncated=response.truncated)


def test_prepare_lists_only_selected_footage_and_sends_nothing(env, server):
    prepared = run(env, env.edit.prepare(env.session))
    assert server.requests == []
    text = prepared.request.text
    assert "F1: video, 2.0 s, 320×240, has sound, no image attached" in text
    assert "F2: photo" in text and "F3: audio (music), 10.0 s" in text
    assert "unrelated" not in text and "F4" not in text
    assert "beach_secret_name" not in text and str(env.projects.folder) not in text      # no names, no paths
    assert "30 s promo for a beach café" in text and "JSON schema" in text
    assert json.loads(prepared.request.schema_json) == RECIPE_SCHEMA
    assert prepared.task_id == "edit_recipe" and "no file names" in " ".join(prepared.included)
    assert [r.ref for r in env.session.refs] == ["F1", "F2", "F3"]
    env.session.file_names = True
    assert "“beach_secret_name.mp4”" in run(env, env.edit.prepare(env.session)).request.text


def test_structured_request_and_validated_proposal(env, server):
    prepared, result = propose(env, server)
    body = server.last()["body"]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == RECIPE_SCHEMA
    assert body["response_format"]["json_schema"]["strict"] is True
    assert result.ok and [s.ref for s in result.recipe.sequence] == ["F1", "F2"]
    assert env.session.result is result
    assert env.timeline.clips() == []                                # nothing applied by itself


def test_apply_accepted_suggestions_is_one_undo_step(env, server):
    env.timeline.add_media([env.other.id])
    before = env.timeline.timeline_copy()
    _, result = propose(env, server)
    recipe = result.recipe
    recipe.texts[1].accepted = False                                  # reject a caption
    recipe.sequence[1].source_end = 3.0                               # change the photo duration
    recipe.footage[0].accepted = True                                 # accept a category
    after, changes = env.edit.preview(env.session, recipe)
    assert env.timeline.clips()[0].media_id == env.other.id           # preview changes nothing
    lines = env.edit.apply(env.session, recipe)
    assert lines == changes
    clips = env.timeline.clips()
    assert [(c.media_id, c.start, c.end) for c in clips] == [(env.video.id, 0.2, 1.8), (env.photo.id, 0.0, 3.0)]
    texts = [o for o in env.timeline.overlays() if o.kind == KIND_TEXT]
    assert [t.text for t in texts] == ["Summer at the beach"]
    assert env.timeline.music()[0].media_id == env.song.id
    assert env.projects.project.find(env.video.id).category == "place / scenery"
    assert env.projects.project.find(env.photo.id).category == ""      # not accepted
    assert env.timeline.undo_text == "Apply AI Edit" and env.projects.is_dirty
    env.timeline.undo()
    assert env.timeline.timeline_copy().to_dict() == before.to_dict()
    env.timeline.redo()
    assert len(env.timeline.clips()) == 2


def test_append_mode_keeps_existing_clips(env, server):
    env.timeline.add_media([env.other.id])
    _, result = propose(env, server)
    env.edit.apply(env.session, result.recipe, APPEND)
    assert [c.media_id for c in env.timeline.clips()] == [env.other.id, env.video.id, env.photo.id]


def test_invalid_edits_are_refused_before_anything_changes(env, server):
    _, result = propose(env, server)
    for s in result.recipe.sequence:
        s.accepted = False
    with pytest.raises(EditError) as info:
        env.edit.apply(env.session, result.recipe)
    assert "No clip is accepted" in info.value.user_message and env.timeline.clips() == []


def test_bad_answers_give_clear_errors(env, server):
    server.route("POST", "/chat/completions", 200, openai_answer("Sorry, I can't do that."))
    _, result = propose(env, server)
    assert result.recipe is None and "no JSON" in result.errors[0]
    data = sample_recipe()
    data["sequence"] = [{"ref": "F4", "source_start": 0, "source_end": 1}]
    server.route("POST", "/chat/completions", 200, openai_answer(json.dumps(data)))
    _, result = propose(env, server)
    assert not result.ok and "did not select" in " ".join(result.warnings)
    truncated = openai_answer(json.dumps(sample_recipe())[:200])
    truncated["choices"][0]["finish_reason"] = "length"
    server.route("POST", "/chat/completions", 200, truncated)
    _, result = propose(env, server)
    assert "cut off" in result.errors[0]


def test_revision_request_contains_decisions_and_feedback(env, server):
    _, result = propose(env, server)
    result.recipe.texts[0].accepted = False
    result.recipe.texts[1].text = "Open every day"
    prepared = run(env, env.edit.prepare(env.session, previous=result.recipe, feedback="Make it shorter"))
    text = prepared.request.text
    assert "Make it shorter" in text and "Open every day" in text and '"accepted": false' in text
    assert "previous proposal" in " ".join(prepared.included)
    assert len(server.requests) == 1                                  # revision not sent yet


def test_stills_are_labelled_with_references(env, server, monkeypatch):
    calls = []

    def fake_extract(ffmpeg, source, time, work_dir, **_):
        calls.append((source.name, time))
        return b"\xff\xd8jpeg"
    monkeypatch.setattr("creative_studio.services.ai_service.extract_jpeg", fake_extract)

    class Tools:
        class ffmpeg:
            path = "ffmpeg"
    env.ai._tools = lambda: Tools
    env.session.stills = True
    prepared = run(env, env.edit.prepare(env.session))
    assert calls == [("beach_secret_name.mp4", 1.0), ("shop.jpg", 0.0)]         # no audio, middle frame
    assert [i.label for i in prepared.request.images] == ["F1 (video, frame at 1.0 s)", "F2 (photo)"]
    assert "F1: video, 2.0 s, 320×240, has sound, image attached" in prepared.request.text
    assert [r.seen for r in env.session.refs] == [True, True, False]


def test_needs_visual_footage_and_a_provider(env, server):
    with pytest.raises(EditError):
        env.edit.prepare(EditSession([env.song.id]))
    env.ai.set_enabled(env.ai.providers()[0].id, False)
    with pytest.raises(AIError) as info:
        env.edit.prepare(env.session)
    assert "optional" in info.value.user_message


def test_missing_footage_is_not_offered(env, server):
    env.photo.status = MediaStatus.MISSING
    refs = env.edit.footage_refs([env.video.id, env.photo.id])
    assert [r.filename for r in refs] == ["beach_secret_name.mp4"]


def test_replace_timeline_refuses_unknown_media(env):
    from creative_studio.core.timeline import Timeline
    with pytest.raises(EditError):
        env.timeline.replace_timeline(Timeline(clips=[Clip("ghost", 0, 1)]), "x")
