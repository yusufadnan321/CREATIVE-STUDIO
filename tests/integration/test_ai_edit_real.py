"""The AI-assisted editing workflow on a real project with the real FFmpeg, ending in an
actual exported MP4: import footage → select it → request with real still images (sent
only to a local fake provider) → validated structured proposal → user modifies, accepts
and rejects → applied as one undo step → preview → approve → final MP4, checked with
FFprobe and by looking at its pixels. Originals stay unchanged."""

import base64
import hashlib
import json

import pytest
from conftest import wait_for_environment
from fake_ai_server import FakeAIServer, openai_answer, sample_recipe

from creative_studio.ai.base import ProviderConfig, ProviderKind
from creative_studio.app.context import AppContext
from creative_studio.core.overlays import KIND_TEXT
from creative_studio.core.recipe import REPLACE
from creative_studio.media.process import run_tool
from creative_studio.services.ai_edit_service import EditSession
from creative_studio.services.jobs import JobState
from creative_studio.services.render_service import RenderRequest
from creative_studio.services.review_service import PROJECT_FORMAT
from creative_studio.storage.settings import AppSettings, SettingsStore

pytestmark = pytest.mark.integration
FOOTAGE = ("clip.mp4", "photo.jpg", "song.mp3", "clip.mov")


def run(ctx, snap, timeout=180):
    done = ctx.jobs.wait(snap.id, timeout=timeout)
    assert done.state is JobState.SUCCEEDED, done.error_message
    return done.result


def probe(real_ffmpeg, path):
    result = run_tool([real_ffmpeg.ffprobe.path, "-v", "error", "-print_format", "json", "-show_format",
                       "-show_streams", path], timeout=30)
    assert result.ok, result.stderr
    return json.loads(result.stdout)


def frame(real_ffmpeg, video, time, target):
    from PySide6.QtGui import QImage
    result = run_tool([real_ffmpeg.ffmpeg.path, "-v", "error", "-y", "-ss", f"{time}", "-i", video,
                       "-frames:v", "1", target], timeout=30)
    assert result.ok, result.stderr
    return QImage(str(target))


def test_ai_edit_to_exported_video(real_ffmpeg, sample_media, app_paths, tmp_path, qapp):
    originals = {n: hashlib.sha256((sample_media / n).read_bytes()).hexdigest() for n in FOOTAGE}
    app_paths.ensure()
    ctx = AppContext.create(app_paths, SettingsStore(app_paths.settings_file), AppSettings())
    server = FakeAIServer()
    try:
        wait_for_environment(ctx, timeout=120)
        ctx.projects.create(tmp_path / "projects ✓", "AI Edit Real")
        run(ctx, ctx.media.import_paths([sample_media / n for n in FOOTAGE]), 120)
        by_name = {i.filename: i for i in ctx.media.items()}
        ctx.ai.save_provider(ProviderConfig("Fake provider", ProviderKind.OPENAI, model="gpt-test",
                                            base_url=server.url), "sk-test")

        # 1. select footage (not clip.mov) and build the request with real stills
        session = EditSession([by_name[n].id for n in ("clip.mp4", "photo.jpg", "song.mp3")],
                              goal="Short promo for a beach café", file_names=True, stills=True)
        prepared = run(ctx, ctx.ai_edit.prepare(session))
        refs = {r.filename: r.ref for r in session.refs}
        assert sorted(refs) == ["clip.mp4", "photo.jpg", "song.mp3"] and "clip.mov" not in prepared.request.text
        assert len(prepared.request.images) == 2 and all(i.data[:2] == b"\xff\xd8" for i in prepared.request.images)
        assert [r.seen for r in session.refs if r.filename != "song.mp3"] == [True, True]
        assert server.requests == []

        # 2. the (fake) provider answers with a recipe; one hostile extra clip must be dropped
        recipe = sample_recipe(refs["clip.mp4"], refs["photo.jpg"], refs["song.mp3"])
        recipe["sequence"].append({"ref": "F9", "source_start": 0, "source_end": 5, "role": "middle",
                                   "transition_to_next": "cut", "transition_seconds": 0,
                                   "reason": "-filter_complex [0:v]drawtext=text=pwned"})
        recipe["texts"][0]["style"] = "Title"
        server.route("POST", "/chat/completions", 200, openai_answer(json.dumps(recipe)))
        response = run(ctx, ctx.ai_edit.send(prepared, prepared.digest))
        sent = server.last()["body"]
        images = [p["image_url"]["url"] for p in sent["messages"][1]["content"] if p["type"] == "image_url"]
        assert [base64.b64decode(u.split(",", 1)[1]) for u in images] == [i.data for i in prepared.request.images]
        assert sent["response_format"]["json_schema"]["strict"] is True
        result = ctx.ai_edit.parse(session, response.text)
        assert result.ok and len(result.recipe.sequence) == 2 and any("F9" in w for w in result.warnings)

        # 3. user decisions: photo 2.5 s, reject the caption, keep title and music
        r = result.recipe
        r.sequence[1].source_end = 2.5
        r.texts[1].accepted = False
        _, changes = ctx.ai_edit.preview(session, r)
        assert ctx.timeline.clips() == []                                   # still nothing applied
        assert ctx.ai_edit.apply(session, r, REPLACE) == changes
        clips = ctx.timeline.clips()
        assert [ctx.timeline.media(c.media_id).filename for c in clips] == ["clip.mp4", "photo.jpg"]
        planned = 1.6 + 2.5 - 0.5
        assert ctx.timeline.duration() == pytest.approx(planned, abs=0.01)
        assert [o.text for o in ctx.timeline.overlays() if o.kind == KIND_TEXT] == ["Summer at the beach"]
        assert ctx.timeline.music()[0].media_id == by_name["song.mp3"].id

        # 4. Phase 6 path: preview → approve → final MP4
        review = ctx.review
        run(ctx, review.make_preview(PROJECT_FORMAT))
        review.approve(PROJECT_FORMAT)
        final = ctx.projects.folder / "exports" / "AI Edit Real.mp4"
        run(ctx, review.render_final(RenderRequest(final, quality="draft"), PROJECT_FORMAT))
        data = probe(real_ffmpeg, final)
        video = next(s for s in data["streams"] if s["codec_type"] == "video")
        assert video["codec_name"] == "h264" and float(data["format"]["duration"]) == pytest.approx(planned, abs=0.15)
        assert any(s["codec_type"] == "audio" for s in data["streams"])

        # 5. the title is really in the picture: compare with the same edit without texts
        ctx.timeline.undo()
        r.texts[0].accepted = False
        ctx.ai_edit.apply(session, r, REPLACE)
        plain = tmp_path / "no-text.mp4"
        run(ctx, ctx.render.export(RenderRequest(plain, quality="draft")))
        a = frame(real_ffmpeg, final, 0.5, tmp_path / "a.png")
        b = frame(real_ffmpeg, plain, 0.5, tmp_path / "b.png")
        assert (a.width(), a.height()) == (b.width(), b.height())
        changed = sum(abs(a.pixelColor(x, y).lightness() - b.pixelColor(x, y).lightness()) > 60
                      for y in range(0, a.height(), 4) for x in range(0, a.width(), 4))
        assert changed > 100, changed
        print(f"\nfinal video {final.name} ({final.stat().st_size} bytes, {data['format']['duration']} s); "
              f"title pixels changed: {changed}")
    finally:
        server.close()
        ctx.shutdown()
    for name, digest in originals.items():
        assert hashlib.sha256((sample_media / name).read_bytes()).hexdigest() == digest
