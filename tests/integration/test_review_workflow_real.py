"""The complete Phase 6 workflow with the real FFmpeg, through the real AppContext:
import footage → timeline → low-resolution preview → approve → final MP4, verified
with FFprobe; plus every aspect-ratio preset producing the right frame size."""

import json
import time

import pytest
from conftest import wait_for_environment

from creative_studio.app.context import AppContext
from creative_studio.core.review import ReviewStatus
from creative_studio.errors import RenderError
from creative_studio.media.process import run_tool
from creative_studio.services.jobs import JobState
from creative_studio.services.render_service import RenderRequest
from creative_studio.services.review_service import PROJECT_FORMAT
from creative_studio.storage.export_history import STATUS_COMPLETED
from creative_studio.storage.settings import AppSettings, SettingsStore

pytestmark = pytest.mark.integration

FOOTAGE = ("clip.mp4", "photo.jpg", "rotated.mp4")


@pytest.fixture
def studio(real_ffmpeg, sample_media, app_paths, tmp_path, qapp):
    app_paths.ensure()
    ctx = AppContext.create(app_paths, SettingsStore(app_paths.settings_file), AppSettings())
    wait_for_environment(ctx, timeout=120)
    assert ctx.environment.status.ffmpeg is not None
    originals = {n: (sample_media / n).read_bytes() for n in FOOTAGE}
    ctx.projects.create(tmp_path / "projects ✓", "Review Flow")
    snap = ctx.jobs.wait(ctx.media.import_paths([sample_media / n for n in FOOTAGE]).id, timeout=120)
    assert snap.state is JobState.SUCCEEDED, snap.error_message
    by_name = {i.filename: i for i in ctx.media.items()}
    assert set(by_name) == set(FOOTAGE)
    ctx.timeline.add_media([by_name[n].id for n in FOOTAGE])
    yield ctx
    ctx.shutdown()
    for name, data in originals.items():
        assert (sample_media / name).read_bytes() == data, f"original {name} changed"


def probe(real_ffmpeg, path):
    result = run_tool([real_ffmpeg.ffprobe.path, "-v", "error", "-print_format", "json", "-show_format",
                       "-show_streams", path], timeout=30)
    assert result.ok, result.stderr
    data = json.loads(result.stdout)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    return data, video


def watermark_pixels(real_ffmpeg, video, tmp_path) -> int:
    """Count yellow watermark-coloured pixels (#FFD54F) in the top band of a frame."""
    from PySide6.QtGui import QImage

    png = tmp_path / "frame.png"
    result = run_tool([real_ffmpeg.ffmpeg.path, "-v", "error", "-y", "-ss", "0.5", "-i", video, "-frames:v", "1",
                       png], timeout=30)
    assert result.ok, result.stderr
    image = QImage(str(png))
    count = 0
    for y in range(0, image.height() // 6):
        for x in range(0, image.width(), 2):
            c = image.pixelColor(x, y)
            count += c.red() > 200 and c.green() > 170 and c.blue() < 140
    return count


def run(ctx, snapshot, timeout=180):
    done = ctx.jobs.wait(snapshot.id, timeout=timeout)
    assert done.state is JobState.SUCCEEDED, done.error_message
    return done.result


def test_imported_footage_to_approved_final_mp4(real_ffmpeg, studio, tmp_path):
    ctx = studio
    review, preset = ctx.review, "builtin-vertical-720"
    final_path = ctx.projects.folder / "exports" / "Review Flow.mp4"
    assert review.status(preset) is ReviewStatus.NO_PREVIEW
    with pytest.raises(RenderError):                       # approval is required by default
        review.render_final(RenderRequest(final_path), preset)

    started = time.monotonic()
    preview = run(ctx, review.make_preview(preset))
    preview_time = time.monotonic() - started
    _, pv = probe(real_ffmpeg, preview.output)
    assert (pv["width"], pv["height"]) == (304, 540) and pv["codec_name"] == "h264"
    assert preview.output.parent == ctx.projects.folder / "cache" / "previews"
    assert review.status(preset) is ReviewStatus.AWAITING_APPROVAL and review.preview_file() == preview.output

    review.request_changes("Shorten the photo")             # change requested → edit → new preview
    photo_clip = ctx.timeline.clips()[1]
    ctx.timeline.set_range(photo_clip.id, 0.0, 2.0)
    assert review.status(preset) is ReviewStatus.PREVIEW_OUTDATED
    second = run(ctx, review.make_preview(preset))
    assert not preview.output.exists() and second.output.exists()
    review.approve(preset)
    ctx.projects.save()

    started = time.monotonic()
    result = run(ctx, review.render_final(RenderRequest(final_path, quality="draft"), preset))
    final_time = time.monotonic() - started
    data, video = probe(real_ffmpeg, final_path)
    assert result.output == final_path and (video["width"], video["height"]) == (720, 1280)
    assert video["codec_name"] == "h264" and video["pix_fmt"] == "yuv420p"
    assert any(s["codec_type"] == "audio" and s["codec_name"] == "aac" for s in data["streams"])
    assert watermark_pixels(real_ffmpeg, second.output, tmp_path) > 50       # preview: watermarked
    assert watermark_pixels(real_ffmpeg, final_path, tmp_path) == 0          # final: clean
    assert float(data["format"]["duration"]) == pytest.approx(ctx.timeline.duration(), abs=0.15)
    assert float(data["format"]["duration"]) == pytest.approx(second.duration, abs=0.15)

    record = review.history().records()[-1]
    assert record.status == STATUS_COMPLETED and record.approved and record.output == str(final_path)
    assert (record.width, record.height) == (720, 1280) and record.size_bytes == final_path.stat().st_size

    # an existing export is never replaced without permission
    with pytest.raises(RenderError):
        review.render_final(RenderRequest(final_path), preset)
    print(f"\npreview {preview_time:.1f} s, final {final_time:.1f} s")


@pytest.mark.parametrize("preset, size", [
    ("builtin-vertical-1080", (1080, 1920)), ("builtin-landscape-1080", (1920, 1080)),
    ("builtin-square-1080", (1080, 1080)), ("builtin-portrait-1080", (1080, 1350)),
])
def test_every_aspect_preset_renders_its_size(real_ffmpeg, studio, preset, size):
    ctx = studio
    ctx.settings.require_approval = False
    target = ctx.projects.folder / "exports" / f"{preset}.mp4"
    run(ctx, ctx.review.render_final(RenderRequest(target, quality="draft"), preset))
    _, video = probe(real_ffmpeg, target)
    assert (video["width"], video["height"]) == size
    assert ctx.review.status(PROJECT_FORMAT) is ReviewStatus.NO_PREVIEW
