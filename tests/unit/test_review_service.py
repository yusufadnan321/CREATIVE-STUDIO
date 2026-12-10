"""ReviewService: presets, preview → approve → final export, change requests, history,
and storage safety — with a fake FFmpeg runner (no real processes)."""

import threading
import time
from pathlib import Path

import pytest
from conftest import write_media
from test_render_service import TOOLS, FakeRunner, finish

from creative_studio.core.export_presets import ExportPreset
from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.output import OutputProfile, ProjectSettings
from creative_studio.core.review import ReviewStatus
from creative_studio.core.timeline import Clip
from creative_studio.errors import EditError, OperationCancelled, RenderError, StorageError
from creative_studio.media.encoders import EncoderCapabilities
from creative_studio.services import render_service
from creative_studio.services.jobs import JobState
from creative_studio.services.project_service import ProjectService
from creative_studio.services.render_service import WATERMARK_TEXT, RenderRequest, RenderService
from creative_studio.services.review_service import PROJECT_FORMAT, ReviewService
from creative_studio.storage.disk_space import DiskSpace
from creative_studio.storage.export_history import STATUS_CANCELLED, STATUS_COMPLETED, STATUS_FAILED
from creative_studio.storage.library_files import PresetStore
from creative_studio.storage.settings import AppSettings


class Raster:
    png, x, y = b"\x89PNG fake", 0, 0


class SizedProber:
    """Reports the size the runner was asked to render (read from the filter graph)."""

    def __init__(self, runner):
        self.runner = runner

    def __call__(self, ffprobe, path, **_):
        import re
        size = tuple(int(n) for n in re.findall(r"scale=(\d+):(\d+)", self.runner.graphs[-1])[0])
        return MediaType.VIDEO, MediaInfo(duration=4.0, width=size[0], height=size[1])


@pytest.fixture
def studio(tmp_path, job_manager):
    projects = ProjectService()
    folder = projects.create(tmp_path / "projects", "Promo")
    video = write_media(tmp_path / "media", "beach.mp4")
    item = MediaItem(path=str(video), media_type=MediaType.VIDEO, file_size=1, modified_time=0,
                     fingerprint="v", info=MediaInfo(duration=10, has_audio=True, width=1920, height=1080))
    projects.project.media.append(item)
    projects.project.timeline.clips.append(Clip(media_id=item.id, start=0, end=4))
    projects.project.settings = ProjectSettings(OutputProfile(1920, 1080, 30))
    settings = AppSettings()
    rasters = []

    def rasterize(overlay, w, h):
        rasters.append((overlay, w, h))
        return Raster()

    runner = FakeRunner()
    render = RenderService(projects, job_manager, lambda: TOOLS,
                           lambda: EncoderCapabilities("x", cpu_h264_works=True), runner=runner,
                           prober=SizedProber(runner), rasterizer=rasterize)
    review = ReviewService(projects, render, lambda: settings, PresetStore(tmp_path / "presets.json"))

    class S:
        pass
    s = S()
    s.projects, s.folder, s.item, s.settings, s.runner, s.render, s.review, s.jobs, s.rasters = (
        projects, folder, item, settings, runner, render, review, job_manager, rasters)
    s.target = folder / "exports" / "Promo.mp4"
    return s


def preview(s, preset_id=PROJECT_FORMAT):
    snap = finish(s.jobs, s.review.make_preview(preset_id))
    assert snap.state is JobState.SUCCEEDED, snap.error_message
    return snap.result


def final(s, preset_id=PROJECT_FORMAT, output=None, **kw):
    return finish(s.jobs, s.review.render_final(RenderRequest(output or s.target, **kw), preset_id))


# ------------------------------------------------------------------ presets
def test_preset_management(studio, tmp_path):
    s = studio
    assert len(s.review.presets()) == 6 and s.review.preset("builtin-square-1080").size == (1080, 1080)
    mine = s.review.save_preset(ExportPreset("Story 720", "9:16", 720, 25))
    assert s.review.preset(mine.id).name == "Story 720"
    assert [p.name for p in PresetStore(tmp_path / "presets.json").load()] == ["Story 720"]
    s.review.save_preset(ExportPreset("Story 720 renamed", "9:16", 720, 25, id=mine.id))
    assert len(s.review.presets()) == 7 and s.review.preset(mine.id).name == "Story 720 renamed"
    with pytest.raises(StorageError):
        s.review.save_preset(s.review.preset("builtin-square-1080"))
    with pytest.raises(StorageError):
        s.review.delete_preset("builtin-square-1080")
    s.review.delete_preset(mine.id)
    assert s.review.preset(mine.id) is None and len(s.review.presets()) == 6
    assert s.review.profile_for(PROJECT_FORMAT) == OutputProfile(1920, 1080, 30)
    profile = s.review.profile_for("builtin-vertical-1080")
    assert (profile.width, profile.height) == (1080, 1920)
    assert s.review.format_name(PROJECT_FORMAT) == "Project format"


# ------------------------------------------------------------ the workflow
def test_preview_is_low_res_watermarked_and_recorded(studio):
    s = studio
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.NO_PREVIEW
    result = preview(s)
    assert result.preview and result.height <= 540 and result.width == 960
    assert result.output.parent == s.folder / "cache" / "previews"
    assert [o.text for o, *_ in s.rasters] == [WATERMARK_TEXT]          # watermark on every preview
    state = s.review.state()
    assert Path(state.preview_file) == result.output and state.preview_duration == pytest.approx(4.0)
    assert (state.preview_width, state.preview_height) == (960, 540)
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.AWAITING_APPROVAL
    assert s.review.preview_file() == result.output
    assert s.review.history().records() == []                           # previews are not "exports"
    second = preview(s)
    assert not result.output.exists() and second.output.exists()        # older previews cleaned up


def test_final_requires_approval_by_default(studio):
    s = studio
    assert s.review.approval_required
    with pytest.raises(RenderError) as info:
        s.review.render_final(RenderRequest(s.target), PROJECT_FORMAT)
    assert "preview" in info.value.user_message.lower() and not s.runner.calls
    with pytest.raises(EditError):
        s.review.approve(PROJECT_FORMAT)                                 # nothing to approve yet
    preview(s)
    with pytest.raises(RenderError):                                     # previewed but not approved
        s.review.render_final(RenderRequest(s.target), PROJECT_FORMAT)
    s.review.approve(PROJECT_FORMAT)
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.APPROVED and s.review.final_blocker(PROJECT_FORMAT) == ""
    snap = final(s)
    assert snap.state is JobState.SUCCEEDED and s.target.read_bytes() == b"rendered video"
    assert (snap.result.width, snap.result.height) == (1920, 1080) and not snap.result.preview
    assert len(s.rasters) == 1                                           # no watermark on the final video
    record = s.review.history().records()[-1]
    assert record.status == STATUS_COMPLETED and record.approved and record.preset == "Project format"
    assert (record.width, record.height, record.size_bytes) == (1920, 1080, 14)


def test_edit_after_approval_needs_new_preview(studio):
    s = studio
    preview(s)
    s.review.approve(PROJECT_FORMAT)
    with s.projects.lock:
        s.projects.project.timeline.clips[0].end = 3.0
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.PREVIEW_OUTDATED
    assert "changed" in s.review.final_blocker(PROJECT_FORMAT)
    with pytest.raises(EditError):
        s.review.approve(PROJECT_FORMAT)
    with s.projects.lock:
        s.projects.project.timeline.clips[0].end = 4.0                  # undo: same content again
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.APPROVED


def test_approval_is_per_format(studio):
    s = studio
    preview(s, "builtin-square-1080")
    s.review.approve("builtin-square-1080")
    assert s.review.status("builtin-square-1080") is ReviewStatus.APPROVED
    assert s.review.status("builtin-vertical-1080") is ReviewStatus.PREVIEW_OUTDATED
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.PREVIEW_OUTDATED
    snap = final(s, "builtin-square-1080")
    assert (snap.result.width, snap.result.height) == (1080, 1080)
    assert s.review.history().records()[-1].preset.startswith("Square 1:1")


def test_request_changes_withdraws_approval(studio):
    s = studio
    preview(s)
    s.review.approve(PROJECT_FORMAT)
    with pytest.raises(EditError):
        s.review.request_changes("   ")
    request = s.review.request_changes("Title should appear later")
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.CHANGES_REQUESTED
    assert s.projects.is_dirty and "Changes were requested" in s.review.final_blocker(PROJECT_FORMAT)
    s.review.set_resolved(request.id)
    assert s.review.state().open_requests == []
    s.review.approve(PROJECT_FORMAT)                                     # "fine after all"
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.APPROVED
    s.review.remove_request(request.id)
    assert s.review.state().change_requests == []


def test_review_state_is_saved_with_the_project(studio):
    s = studio
    preview(s)
    s.review.approve(PROJECT_FORMAT)
    s.review.request_changes("Louder music")
    s.projects.save()
    folder = s.folder
    s.projects.close()
    s.projects.open(folder)
    state = s.review.state()
    assert state.preview_file and [r.text for r in state.change_requests] == ["Louder music"]
    assert s.review.status(PROJECT_FORMAT) is ReviewStatus.CHANGES_REQUESTED


def test_setting_off_allows_final_without_preview(studio):
    s = studio
    s.settings.require_approval = False
    assert s.review.final_blocker(PROJECT_FORMAT) == ""
    snap = final(s)
    assert snap.state is JobState.SUCCEEDED
    assert not s.review.history().records()[-1].approved


def test_failed_and_cancelled_finals_are_recorded(studio):
    s = studio
    s.settings.require_approval = False
    s.runner.mode = "fail"
    assert final(s).state is JobState.FAILED
    s.runner.mode = "slow"
    s.runner.started.clear()
    snap = s.review.render_final(RenderRequest(s.target), PROJECT_FORMAT)
    assert s.runner.started.wait(5)
    s.render.cancel()
    assert finish(s.jobs, snap).state is JobState.CANCELLED
    records = s.review.history().records()
    assert [r.status for r in records] == [STATUS_FAILED, STATUS_CANCELLED]
    assert "bad things" in records[0].message and not s.target.exists()


def test_existing_final_is_not_overwritten_without_permission(studio):
    s = studio
    s.settings.require_approval = False
    s.target.parent.mkdir(parents=True, exist_ok=True)
    s.target.write_bytes(b"old")
    with pytest.raises(RenderError):
        s.review.render_final(RenderRequest(s.target), PROJECT_FORMAT)
    assert s.target.read_bytes() == b"old"
    assert final(s, overwrite=True).state is JobState.SUCCEEDED and s.target.read_bytes() == b"rendered video"


# ---------------------------------------------------------- storage safety
def test_render_stops_when_disk_fills_up(studio, monkeypatch):
    s = studio
    s.settings.require_approval = False
    low = threading.Event()
    real_check = render_service.check_disk_space

    def check(path):
        return DiskSpace(Path(path), 10 * 1024 ** 2, 10 ** 12) if low.is_set() else real_check(path)
    monkeypatch.setattr(render_service, "check_disk_space", check)
    monkeypatch.setattr(render_service, "SPACE_CHECK_INTERVAL_S", 0.0)

    def filling_runner(args, total, log_file, *, on_progress=None, is_cancelled=None):
        Path(args[-1].removeprefix("file:")).write_bytes(b"partial")
        low.set()                                    # the drive fills up while FFmpeg runs
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if is_cancelled():
                raise OperationCancelled("stopped")
            time.sleep(0.01)
        raise AssertionError("render was not stopped")
    s.render._run = filling_runner
    snap = final(s)
    assert snap.state is JobState.FAILED and "ran out of space" in snap.error_message
    assert not s.target.exists()
    assert not any((s.folder / "cache" / "render_tmp").iterdir())       # partial files removed
    record = s.review.history().records()[-1]
    assert record.status == STATUS_FAILED and "space" in record.message


def test_ffmpeg_disk_full_error_is_explained(studio):
    s = studio
    s.settings.require_approval = False

    def full_runner(*_args, **_kw):
        raise RenderError("ffmpeg: No space left on device", user_message="FFmpeg failed")
    s.render._run = full_runner
    snap = final(s)
    assert snap.state is JobState.FAILED and "ran out of space" in snap.error_message
    assert "Free up space" in snap.error_message


def test_delivery_disk_full_is_explained(studio, monkeypatch, tmp_path):
    import errno
    s = studio
    s.settings.require_approval = False

    def no_space(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(render_service.os, "replace", no_space)
    snap = final(s)
    assert snap.state is JobState.FAILED and "ran out of space" in snap.error_message
    assert not s.target.exists()
