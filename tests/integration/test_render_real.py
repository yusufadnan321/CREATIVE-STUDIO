"""End-to-end rendering with the real FFmpeg: a test project with mixed media becomes a
playable MP4, verified independently with FFprobe."""

import json
import threading
import time

import pytest

from creative_studio.core.media import MediaType
from creative_studio.core.output import FitMode, OutputProfile, ProjectSettings
from creative_studio.core.timeline import Clip
from creative_studio.media.encoders import EncoderCapabilities
from creative_studio.media.preview import grab_frame
from creative_studio.media.probe import probe_file
from creative_studio.media.process import run_tool
from creative_studio.services.jobs import JobManager, JobState
from creative_studio.services.project_service import ProjectService
from creative_studio.services.render_service import RENDER_TMP_DIR_NAME, RenderRequest, RenderService

pytestmark = pytest.mark.integration

CPU_ONLY = EncoderCapabilities("test", cpu_h264_works=True)


@pytest.fixture
def jobs():
    manager = JobManager()
    yield manager
    manager.shutdown(wait=True)


def import_item(real_ffmpeg, path):
    from creative_studio.core.media import MediaItem

    media_type, info = probe_file(real_ffmpeg.ffprobe.path, path)
    return MediaItem(path=str(path), media_type=media_type, file_size=path.stat().st_size,
                     modified_time=path.stat().st_mtime, fingerprint=path.name, info=info)


@pytest.fixture
def project(real_ffmpeg, sample_media, tmp_path):
    """clip.mp4 (2 s, audio) → crossfade → photo.jpg → cut → rotated.mp4 (portrait, no audio)
    → crossfade → photo.png."""
    projects = ProjectService()
    folder = projects.create(tmp_path / "projects ✓", "End to End")
    names = ("clip.mp4", "photo.jpg", "rotated.mp4", "photo.png")
    items = {n: import_item(real_ffmpeg, sample_media / n) for n in names}
    projects.project.media.extend(items.values())
    projects.project.timeline.clips.extend([
        Clip(media_id=items["clip.mp4"].id, start=0.25, end=1.75, transition="crossfade", transition_duration=0.5),
        Clip(media_id=items["photo.jpg"].id, start=0, end=1.5),
        Clip(media_id=items["rotated.mp4"].id, start=0.0, end=1.0, transition="crossfade", transition_duration=0.4),
        Clip(media_id=items["photo.png"].id, start=0, end=1.0),
    ])
    originals = {n: (sample_media / n).read_bytes() for n in names}
    yield projects, folder, items
    for name, data in originals.items():
        assert (sample_media / name).read_bytes() == data, f"original {name} changed"


def ffprobe_json(real_ffmpeg, path):
    result = run_tool([real_ffmpeg.ffprobe.path, "-v", "error", "-print_format", "json",
                       "-show_format", "-show_streams", path], timeout=30)
    assert result.ok, result.stderr
    return json.loads(result.stdout)


def decode_everything(real_ffmpeg, path):
    """Decode the whole file; any corrupt frame makes FFmpeg report an error."""
    result = run_tool([real_ffmpeg.ffmpeg.path, "-v", "error", "-xerror", "-i", path, "-f", "null", "-"],
                      timeout=120)
    assert result.ok and not result.stderr.strip(), result.stderr


@pytest.mark.parametrize("profile", [OutputProfile(360, 640, 30, FitMode.FIT),
                                     OutputProfile(640, 360, 25, FitMode.FILL)],
                         ids=["vertical-fit", "horizontal-fill"])
def test_export_produces_playable_h264_mp4(real_ffmpeg, project, jobs, profile):
    projects, folder, items = project
    projects.project.settings = ProjectSettings(profile)
    service = RenderService(projects, jobs, lambda: real_ffmpeg, lambda: CPU_ONLY)
    target = service.default_output_path()
    progress = []
    jobs.add_listener(lambda s: progress.append(s.progress) if s.progress is not None else None)
    snapshot = jobs.wait(service.export(RenderRequest(target, quality="draft")).id, timeout=120)
    assert snapshot.state is JobState.SUCCEEDED, snapshot.error_message
    result = snapshot.result
    assert result.output == target and target.is_file() and result.size_bytes > 1000

    expected = 1.5 + 1.5 + 1.0 + 1.0 - 0.5 - 0.4                 # clip lengths minus crossfades
    assert result.duration == pytest.approx(expected, abs=1 / profile.fps)
    data = ffprobe_json(real_ffmpeg, target)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = next(s for s in data["streams"] if s["codec_type"] == "audio")
    assert video["codec_name"] == "h264" and video["pix_fmt"] == "yuv420p"
    assert (video["width"], video["height"]) == (profile.width, profile.height)
    assert video["r_frame_rate"] == f"{int(profile.fps)}/1"
    assert audio["codec_name"] == "aac" and int(audio["sample_rate"]) == 48000 and audio["channels"] == 2
    assert float(data["format"]["duration"]) == pytest.approx(expected, abs=0.1)
    assert "mp4" in data["format"]["format_name"]
    decode_everything(real_ffmpeg, target)
    assert any(0 < p < 0.97 for p in progress)                    # intermediate progress was reported
    assert not any((folder / "cache" / RENDER_TMP_DIR_NAME).iterdir())

    # A frame in the middle of the first crossfade blends both clips (not black, not a cut).
    frame = grab_frame(real_ffmpeg.ffmpeg.path, target, 1.25, (profile.width // 4, profile.height // 4))
    assert frame is not None and max(frame.data[::53]) > 40


def test_preview_render_is_low_resolution(real_ffmpeg, project, jobs):
    projects, folder, items = project
    projects.project.settings = ProjectSettings(OutputProfile(1080, 1920, 30))
    service = RenderService(projects, jobs, lambda: real_ffmpeg, lambda: CPU_ONLY)
    snapshot = jobs.wait(service.preview().id, timeout=120)
    assert snapshot.state is JobState.SUCCEEDED, snapshot.error_message
    path = snapshot.result.output
    assert path.parent == folder / "cache" / "previews" and path.name.startswith("preview-")
    media_type, info = probe_file(real_ffmpeg.ffprobe.path, path)
    assert media_type is MediaType.VIDEO and (info.width, info.height) == (304, 540)
    decode_everything(real_ffmpeg, path)


def test_cancel_real_render_removes_everything(real_ffmpeg, project, jobs, tmp_path):
    projects, folder, items = project
    # A long render: the 2 s clip repeated, at full HD with the slow "high" preset.
    clip = items["clip.mp4"]
    projects.project.timeline.clips[:] = [Clip(media_id=clip.id, start=0, end=2) for _ in range(30)]
    projects.project.settings = ProjectSettings(OutputProfile(1920, 1080, 60))
    service = RenderService(projects, jobs, lambda: real_ffmpeg, lambda: CPU_ONLY)
    target = tmp_path / "cancelled.mp4"
    started = threading.Event()
    jobs.add_listener(lambda s: started.set() if (s.progress or 0) > 0.01 else None)
    snapshot = service.export(RenderRequest(target, quality="high"))
    assert started.wait(60), "render never reported progress"
    service.cancel()
    t = time.monotonic()
    final = jobs.wait(snapshot.id, timeout=30)
    assert final.state is JobState.CANCELLED and time.monotonic() - t < 15
    assert not target.exists() and not any((folder / "cache" / RENDER_TMP_DIR_NAME).iterdir())


def test_unreadable_media_fails_with_message(real_ffmpeg, project, jobs, tmp_path):
    projects, folder, items = project
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"this is not a video" * 100)
    item = items["clip.mp4"]
    item.path = str(broken)          # the reference now points at a damaged file
    service = RenderService(projects, jobs, lambda: real_ffmpeg, lambda: CPU_ONLY)
    target = tmp_path / "never.mp4"
    snapshot = jobs.wait(service.export(RenderRequest(target)).id, timeout=60)
    assert snapshot.state is JobState.FAILED
    assert "FFmpeg could not render" in snapshot.error_message and not target.exists()
