"""RenderService with a fake FFmpeg runner and prober (no real processes)."""

import threading
import time
from pathlib import Path

import pytest
from conftest import make_tool_info, write_media

from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.output import OutputProfile, ProjectSettings
from creative_studio.core.timeline import Clip
from creative_studio.errors import OperationCancelled, RenderError
from creative_studio.media.encoders import EncoderCapabilities
from creative_studio.media.ffmpeg_locator import FFmpegInfo
from creative_studio.services.jobs import JobState
from creative_studio.services.project_service import ProjectService
from creative_studio.services.render_service import (
    RENDER_TMP_DIR_NAME,
    RenderRequest,
    RenderResult,
    RenderService,
    safe_file_name,
)

TOOLS = FFmpegInfo(make_tool_info("ffmpeg"), make_tool_info("ffprobe"))


class FakeRunner:
    """Writes the output file named in the args, or simulates failure / a long render."""

    def __init__(self, mode="ok"):
        self.mode = mode
        self.calls = []
        self.started = threading.Event()
        self.graphs = []

    def __call__(self, args, total, log_file, *, on_progress=None, is_cancelled=None):
        self.calls.append(list(args))
        output = Path(args[-1].removeprefix("file:"))
        graph = Path(args[args.index("-/filter_complex") + 1])
        assert graph.is_file() and log_file.parent == graph.parent
        self.graphs.append(graph.read_text(encoding="utf-8"))
        output.write_bytes(b"partial")
        self.started.set()
        if self.mode == "fail":
            raise RenderError("boom", user_message="FFmpeg could not render the video:\nbad things")
        if self.mode == "slow":
            while not is_cancelled():
                time.sleep(0.01)
            raise OperationCancelled("cancelled")
        on_progress(0.5, total / 2)
        output.write_bytes(b"rendered video")
        on_progress(1.0, total)


def prober_for(plan_duration=None, size=(1080, 1920)):
    def probe(ffprobe, path, **_):
        return MediaType.VIDEO, MediaInfo(duration=plan_duration, width=size[0], height=size[1])
    return probe


@pytest.fixture
def setup(tmp_path, job_manager):
    projects = ProjectService()
    folder = projects.create(tmp_path / "projects", "My Video")
    video = write_media(tmp_path / "media", "beach.mp4")
    photo = write_media(tmp_path / "media", "photo.jpg")
    items = [MediaItem(path=str(video), media_type=MediaType.VIDEO, file_size=1, modified_time=0,
                       fingerprint="v", info=MediaInfo(duration=10, has_audio=True)),
             MediaItem(path=str(photo), media_type=MediaType.IMAGE, file_size=1, modified_time=0,
                       fingerprint="p", info=MediaInfo())]
    project = projects.project
    project.media.extend(items)
    project.timeline.clips.extend([Clip(media_id=items[0].id, start=1, end=3),
                                   Clip(media_id=items[1].id, start=0, end=2)])
    project.settings = ProjectSettings(OutputProfile(1080, 1920, 30))

    def make(runner=None, prober=None, caps=EncoderCapabilities("x", cpu_h264_works=True), tools=TOOLS):
        runner = runner or FakeRunner()
        service = RenderService(projects, job_manager, lambda: tools, lambda: caps, runner=runner,
                                prober=prober or prober_for(4.0))
        return service, runner
    return make, projects, folder, items, job_manager


def finish(jobs, snapshot):
    return jobs.wait(snapshot.id, timeout=10)


def test_export_renders_verifies_and_moves_into_place(setup):
    make, projects, folder, items, jobs = setup
    service, runner = make()
    target = service.default_output_path()
    assert target == folder / "exports" / "My Video.mp4"
    result = finish(jobs, service.export(RenderRequest(target)))
    assert result.state is JobState.SUCCEEDED, result.error_message
    assert isinstance(result.result, RenderResult) and result.result.output == target
    assert target.read_bytes() == b"rendered video" and result.result.size_bytes == 14
    assert result.result.duration == pytest.approx(4.0) and result.result.encoder == "libx264"
    assert not any((folder / "cache" / RENDER_TMP_DIR_NAME).iterdir())   # working files removed
    assert all(Path(i.path).read_bytes().startswith(b"media:") for i in items)   # originals untouched


def test_default_name_is_numbered_and_suffix_added(setup):
    make, projects, folder, *_ = setup
    service, _ = make()
    (folder / "exports" / "My Video.mp4").parent.mkdir(exist_ok=True)
    (folder / "exports" / "My Video.mp4").write_bytes(b"old")
    assert service.default_output_path().name == "My Video (2).mp4"
    assert safe_file_name('a<b>:c?.') == "a_b__c_"


def test_existing_file_is_never_overwritten_without_approval(setup, tmp_path):
    make, projects, folder, items, jobs = setup
    service, runner = make()
    target = tmp_path / "out" / "final.mp4"
    target.parent.mkdir()
    target.write_bytes(b"keep me")
    with pytest.raises(RenderError) as info:
        service.export(RenderRequest(target))
    assert "already exists" in info.value.user_message and not runner.calls
    assert target.read_bytes() == b"keep me"
    result = finish(jobs, service.export(RenderRequest(target, overwrite=True)))
    assert result.state is JobState.SUCCEEDED and target.read_bytes() == b"rendered video"


def test_output_can_never_replace_original_media(setup):
    make, projects, folder, items, jobs = setup
    service, runner = make()
    with pytest.raises(RenderError) as info:
        service.export(RenderRequest(Path(items[0].path), overwrite=True))
    assert "original media" in info.value.user_message and not runner.calls


def test_suffix_is_added_to_output_name(setup, tmp_path):
    make, *_rest, jobs = setup
    service, _ = make()
    result = finish(jobs, service.export(RenderRequest(tmp_path / "clip")))
    assert result.result.output == tmp_path / "clip.mp4"


def test_failed_render_leaves_nothing_behind(setup, tmp_path):
    make, projects, folder, items, jobs = setup
    service, _ = make(FakeRunner("fail"))
    target = tmp_path / "failed.mp4"
    result = finish(jobs, service.export(RenderRequest(target)))
    assert result.state is JobState.FAILED and "bad things" in result.error_message
    assert not target.exists() and not any((folder / "cache" / RENDER_TMP_DIR_NAME).iterdir())


def test_cancel_stops_render_and_removes_partial_file(setup, tmp_path):
    make, projects, folder, items, jobs = setup
    runner = FakeRunner("slow")
    service, _ = make(runner)
    target = tmp_path / "cancelled.mp4"
    snapshot = service.export(RenderRequest(target))
    assert runner.started.wait(5) and service.busy
    with pytest.raises(RenderError, match="already running"):
        service.preview()
    service.cancel()
    assert finish(jobs, snapshot).state is JobState.CANCELLED
    assert not service.busy and not target.exists()
    assert not any((folder / "cache" / RENDER_TMP_DIR_NAME).iterdir())


def test_verification_rejects_wrong_output(setup, tmp_path):
    make, *_rest, jobs = setup
    service, _ = make(prober=prober_for(1.0))           # file shorter than planned
    target = tmp_path / "short.mp4"
    result = finish(jobs, service.export(RenderRequest(target)))
    assert result.state is JobState.FAILED and "incomplete" in result.error_message and not target.exists()
    service, _ = make(prober=prober_for(4.0, (1920, 1080)))   # wrong frame size
    assert finish(jobs, service.export(RenderRequest(target))).state is JobState.FAILED


def test_preview_render_is_small_fast_and_goes_to_cache(setup):
    make, projects, folder, items, jobs = setup
    service, runner = make(prober=prober_for(4.0, (304, 540)))
    result = finish(jobs, service.preview())
    assert result.state is JobState.SUCCEEDED, result.error_message
    first = result.result.output
    assert first.parent == folder / "cache" / "previews" and first.name.startswith("preview-")
    assert result.result.preview and first.is_file()
    args = runner.calls[0]
    assert args[args.index("-preset") + 1] == "ultrafast" and args[args.index("-b:a") + 1] == "96k"
    assert "scale=304:540:" in runner.graphs[0]
    assert (result.result.width, result.result.height) == (304, 540)
    second = finish(jobs, service.preview())
    assert second.state is JobState.SUCCEEDED and second.result.output != first    # never replaces a preview
    assert service.remove_previews(keep=second.result.output) == 1 and not first.exists()
    assert second.result.output.is_file()


def test_requested_hardware_encoder_falls_back_when_not_detected(setup, tmp_path):
    make, *_rest, jobs = setup
    service, runner = make()
    assert service.available_encoders() == ["libx264"]
    result = finish(jobs, service.export(RenderRequest(tmp_path / "a.mp4", encoder="h264_nvenc")))
    assert result.result.encoder == "libx264" and "libx264" in runner.calls[0]
    hw = EncoderCapabilities("x", cpu_h264_works=True, working_hardware=["h264_qsv"])
    service, runner = make(caps=hw)
    assert service.available_encoders() == ["libx264", "h264_qsv"]
    result = finish(jobs, service.export(RenderRequest(tmp_path / "b.mp4", encoder="h264_qsv")))
    assert result.result.encoder == "h264_qsv" and "h264_qsv" in runner.calls[0]


def test_preconditions(setup, tmp_path):
    make, projects, folder, items, jobs = setup
    service, _ = make(tools=None)
    with pytest.raises(RenderError, match="FFmpeg"):
        service.export(RenderRequest(tmp_path / "x.mp4"))
    service, _ = make()
    projects.project.timeline.clips.clear()
    with pytest.raises(RenderError, match="empty"):
        service.export(RenderRequest(tmp_path / "x.mp4"))
    Path(items[0].path).unlink()
    projects.project.timeline.clips.append(Clip(media_id=items[0].id, start=0, end=1))
    with pytest.raises(RenderError) as info:
        service.export(RenderRequest(tmp_path / "x.mp4"))
    assert "beach.mp4" in info.value.user_message
    projects.close()
    with pytest.raises(RenderError, match="no project"):
        service.preview()


def test_low_disk_space_is_refused(setup, tmp_path, monkeypatch):
    from creative_studio.services import render_service
    from creative_studio.storage.disk_space import DiskSpace

    make, *_rest, jobs = setup
    monkeypatch.setattr(render_service, "check_disk_space", lambda p: DiskSpace(Path(p), 1000, 10 ** 12))
    service, runner = make()
    with pytest.raises(RenderError) as info:            # refused before any job starts
        service.export(RenderRequest(tmp_path / "x.mp4"))
    assert "Not enough free disk space" in info.value.user_message and not runner.calls
    with pytest.raises(RenderError):
        service.preview()
    assert not runner.calls and not service.busy


def test_editing_during_render_does_not_change_the_render(setup, tmp_path):
    make, projects, folder, items, jobs = setup
    runner = FakeRunner("ok")
    service, _ = make(runner)
    snapshot = service.export(RenderRequest(tmp_path / "snap.mp4"))
    projects.project.timeline.clips.clear()                  # edit right after starting
    assert finish(jobs, snapshot).state is JobState.SUCCEEDED
    assert sum(a == "-i" for a in runner.calls[0]) == 2
