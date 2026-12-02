"""MediaLibraryService with fake probe/thumbnailer (no FFmpeg needed)."""

import hashlib
import shutil
import threading
from pathlib import Path

import pytest
from conftest import wait_for_environment, write_media

from creative_studio.core.media import MediaStatus, MediaType
from creative_studio.errors import MediaError, ProjectError
from creative_studio.services.jobs import JobState
from creative_studio.services.media_library import ImportReport, scan_folder
from creative_studio.services.project_service import ProjectService


@pytest.fixture
def ctx(make_context, tmp_path):
    context = make_context()
    wait_for_environment(context)
    context.projects.create(tmp_path / "projects", "Demo")
    return context


def run(ctx, snapshot, timeout=10):
    final = ctx.jobs.wait(snapshot.id, timeout=timeout)
    assert final.state.finished, final
    return final


def import_(ctx, paths):
    final = run(ctx, ctx.media.import_paths(paths))
    assert final.state is JobState.SUCCEEDED, final.error_message
    return final.result


def snapshot_files(folder: Path) -> dict[str, tuple[str, int]]:
    """Content hash + mtime of every file, to prove originals are untouched."""
    return {str(p): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture
def library(tmp_path):
    src = tmp_path / "My Media"
    for name in ("beach.mp4", "menu.png", "song.mp3", "clip.MOV"):
        write_media(src, name)
    write_media(src / "sub folder", "deep.mkv")
    write_media(src, "notes.txt")
    write_media(src, ".hidden.mp4")
    return src


# ------------------------------------------------------------------- import
def test_scan_folder_recursive_supported_only(library):
    names = [p.name for p in scan_folder(library)]
    assert names == ["beach.mp4", "clip.MOV", "menu.png", "song.mp3", "deep.mkv"]


def test_import_files_and_folder(ctx, library):
    report = import_(ctx, [library])
    assert sorted(report.imported) == ["beach.mp4", "clip.MOV", "deep.mkv", "menu.png", "song.mp3"]
    items = {i.filename: i for i in ctx.media.items()}
    assert items["beach.mp4"].media_type is MediaType.VIDEO
    assert items["menu.png"].media_type is MediaType.IMAGE
    assert items["song.mp3"].media_type is MediaType.AUDIO
    beach = items["beach.mp4"]
    assert beach.info.duration == 12.5 and beach.info.resolution == "1920×1080" and beach.info.fps == 30.0
    assert beach.status is MediaStatus.OK
    assert Path(beach.path).is_absolute()
    assert ctx.projects.is_dirty


def test_originals_are_never_modified_copied_or_moved(ctx, library):
    before = snapshot_files(library)
    import_(ctx, [library])
    ids = [i.id for i in ctx.media.items()]
    ctx.media.set_category(ids[:2], "Food")
    ctx.media.remove(ids[:3])
    run(ctx, ctx.media.check_status())
    ctx.media.clean_cache(everything=True)
    assert snapshot_files(library) == before
    project_files = [p for p in ctx.projects.folder.rglob("*") if p.is_file()]
    assert all(p.suffix in (".json", ".jpg") for p in project_files)  # no media copied into the project


def test_thumbnails_go_to_project_cache(ctx, library):
    import_(ctx, [library / "beach.mp4"])
    item = ctx.media.items()[0]
    assert item.thumbnail == f"cache/thumbnails/{item.id}.jpg"
    assert ctx.media.thumbnail_path(item) == ctx.projects.folder / "cache" / "thumbnails" / f"{item.id}.jpg"
    assert ctx.media.thumbnail_path(item).is_file()


def test_duplicates_skipped_including_different_case(ctx, library):
    import_(ctx, [library / "beach.mp4"])
    report = import_(ctx, [library / "beach.mp4", Path(str(library / "BEACH.MP4")), library / "beach.mp4"])
    assert report.imported == [] and len(report.duplicates) == 3
    assert len(ctx.media.items()) == 1


def test_failures_are_reported_and_do_not_stop_import(ctx, library):
    broken = write_media(library, "broken.mp4", b"BROKEN data")
    report = import_(ctx, [library / "beach.mp4", broken, library / "missing.mp4"])
    assert report.imported == ["beach.mp4"]
    reasons = dict(report.failed)
    assert "not a supported or readable" in reasons["broken.mp4"]
    assert "does not exist" in reasons["missing.mp4"]
    assert "1 imported" in report.summary() and "2 failed" in report.summary()


def test_thumbnail_failure_keeps_item(make_context, tmp_path, library):
    def failing_thumbnailer(*args, **kwargs):
        raise MediaError("boom", user_message="no preview")
    ctx = make_context(thumbnailer=failing_thumbnailer)
    wait_for_environment(ctx)
    ctx.projects.create(tmp_path / "p", "P")
    report = import_(ctx, [library / "menu.png"])
    assert report.imported == ["menu.png"] and report.thumbnail_failures == ["menu.png"]
    assert ctx.media.items()[0].thumbnail is None


def test_import_requires_project_and_ffmpeg(make_context, library):
    ctx = make_context()
    with pytest.raises(ProjectError):
        ctx.media.import_paths([library])
    ctx2 = make_context(tools=lambda: None)
    ctx2.projects.create(library.parent / "p", "P")
    with pytest.raises(MediaError, match="FFmpeg"):
        ctx2.media.import_paths([library])


def test_cancel_import_keeps_partial_result(make_context, tmp_path, library):
    gate, started = threading.Event(), threading.Event()

    def slow_probe(ffprobe, path, *, is_cancelled=None):
        from conftest import fake_probe
        started.set()
        gate.wait(5)
        return fake_probe(ffprobe, path)

    ctx = make_context(probe=slow_probe)
    wait_for_environment(ctx)
    ctx.projects.create(tmp_path / "p", "P")
    snapshot = ctx.media.import_paths([library])
    started.wait(5)
    ctx.jobs.cancel(snapshot.id)
    gate.set()
    final = run(ctx, snapshot)
    assert final.state is JobState.CANCELLED
    assert isinstance(final.result, ImportReport) and final.result.cancelled
    assert len(ctx.media.items()) <= 1


def test_import_never_adds_to_a_different_project(make_context, tmp_path, library):
    gate, started = threading.Event(), threading.Event()

    def slow_probe(ffprobe, path, *, is_cancelled=None):
        from conftest import fake_probe
        started.set()
        gate.wait(5)
        return fake_probe(ffprobe, path)

    ctx = make_context(probe=slow_probe)
    wait_for_environment(ctx)
    ctx.projects.create(tmp_path / "p", "First")
    snapshot = ctx.media.import_paths([library / "beach.mp4"])
    started.wait(5)
    ctx.projects.create(tmp_path / "p", "Second")   # user switched project mid-import
    gate.set()
    run(ctx, snapshot)
    assert ctx.projects.project.name == "Second" and ctx.media.items() == []


# ------------------------------------------------------------------ organise
def test_remove_deletes_reference_and_thumbnail_only(ctx, library):
    import_(ctx, [library / "beach.mp4", library / "menu.png"])
    beach = next(i for i in ctx.media.items() if i.filename == "beach.mp4")
    thumb = ctx.media.thumbnail_path(beach)
    assert ctx.media.remove([beach.id, "unknown-id"]) == 1
    assert [i.filename for i in ctx.media.items()] == ["menu.png"]
    assert not thumb.exists()
    assert (library / "beach.mp4").is_file()


def test_categories(ctx, library):
    import_(ctx, [library / "beach.mp4", library / "menu.png"])
    ids = [i.id for i in ctx.media.items()]
    ctx.media.set_category(ids, "Promo")
    assert ctx.media.categories() == ["Promo"]
    assert ctx.media.add_category("food") and not ctx.media.add_category("FOOD")
    assert ctx.media.categories() == ["food", "Promo"]
    ctx.media.remove_category("Promo")
    assert all(i.category == "" for i in ctx.media.items())
    assert ctx.media.categories() == ["food"]


def test_media_references_survive_save_and_reopen(ctx, library):
    import_(ctx, [library])
    ctx.media.set_category([ctx.media.items()[0].id], "Food")
    ctx.projects.save()
    reopened = ProjectService()
    reopened.open(ctx.projects.folder)
    assert [m.to_dict() for m in reopened.project.media] == [m.to_dict() for m in ctx.media.items()]


# ---------------------------------------------------------- status & relink
def test_missing_and_changed_detection(ctx, library):
    import_(ctx, [library / "beach.mp4", library / "menu.png", library / "song.mp3"])
    (library / "beach.mp4").rename(library / "elsewhere.mp4")
    (library / "menu.png").write_bytes(b"completely different content")
    report = run(ctx, ctx.media.check_status()).result
    status = {i.filename: i.status for i in ctx.media.items()}
    assert status == {"beach.mp4": MediaStatus.MISSING, "menu.png": MediaStatus.CHANGED,
                      "song.mp3": MediaStatus.OK}
    assert (report.ok, report.missing, report.changed) == (1, 1, 1)


def test_project_and_media_moved_together_are_found_automatically(make_context, tmp_path):
    root = tmp_path / "drive"
    ctx = make_context()
    wait_for_environment(ctx)
    ctx.projects.create(root / "work", "P")
    media = write_media(root / "work" / "P" / "footage", "a.mp4")
    import_(ctx, [media])
    assert ctx.media.items()[0].relative_path == str(Path("footage") / "a.mp4")
    ctx.projects.save()
    ctx.projects.close()

    shutil.move(str(root / "work"), str(root / "moved"))       # whole folder moved
    ctx.projects.open(root / "moved" / "P")
    report = run(ctx, ctx.media.check_status()).result
    item = ctx.media.items()[0]
    assert report.relocated == 1 and item.status is MediaStatus.OK
    assert Path(item.path) == (root / "moved" / "P" / "footage" / "a.mp4").resolve()
    assert ctx.projects.is_dirty


def test_relink_same_file_and_different_file_confirmation(ctx, library, tmp_path):
    import_(ctx, [library / "beach.mp4"])
    item = ctx.media.items()[0]
    moved = tmp_path / "new place" / "beach renamed.mp4"
    moved.parent.mkdir()
    (library / "beach.mp4").rename(moved)
    run(ctx, ctx.media.check_status())

    other = write_media(tmp_path, "other.mp4")
    outcome = run(ctx, ctx.media.relink(item.id, other)).result
    assert not outcome.relinked and outcome.needs_confirmation
    assert ctx.media.items()[0].status is MediaStatus.MISSING   # nothing changed yet

    outcome = run(ctx, ctx.media.relink(item.id, moved)).result
    assert outcome.relinked and Path(ctx.media.items()[0].path) == moved.resolve()
    assert ctx.media.items()[0].status is MediaStatus.OK

    original_fingerprint = ctx.media.items()[0].fingerprint
    outcome = run(ctx, ctx.media.relink(item.id, other, accept_different=True)).result
    assert outcome.relinked
    assert Path(ctx.media.items()[0].path) == other.resolve()
    assert ctx.media.items()[0].fingerprint != original_fingerprint   # now tracks the new file


def test_find_missing_in_folder_matches_renamed_files(ctx, library, tmp_path):
    import_(ctx, [library / "beach.mp4", library / "menu.png", library / "song.mp3"])
    backup = tmp_path / "Backup Drive"
    backup.mkdir()
    (library / "beach.mp4").rename(backup / "beach.mp4")
    (library / "menu.png").rename(backup / "MENU-final.png")       # renamed too
    (library / "song.mp3").unlink()
    write_media(backup, "decoy.png")                                 # different content
    run(ctx, ctx.media.check_status())
    report = run(ctx, ctx.media.relink_from_folder(backup)).result
    assert sorted(report.relinked) == ["beach.mp4", "menu.png"]
    assert report.still_missing == ["song.mp3"]
    paths = {Path(i.path).name for i in ctx.media.items() if i.status is MediaStatus.OK}
    assert paths == {"beach.mp4", "MENU-final.png"}


# --------------------------------------------------------------------- cache
def test_clean_cache_unused_and_all(ctx, library):
    import_(ctx, [library / "beach.mp4", library / "menu.png"])
    thumbs = ctx.projects.thumbnail_dir
    (thumbs / "orphan.jpg").write_bytes(b"x" * 100)
    size_before, count_before = ctx.media.cache_usage()
    assert count_before == 3

    freed = ctx.media.clean_cache()
    assert freed == 100 and not (thumbs / "orphan.jpg").exists()
    assert all(ctx.media.thumbnail_path(i).is_file() for i in ctx.media.items())

    ctx.media.clean_cache(everything=True)
    assert ctx.media.cache_usage() == (0, 0)
    assert all(i.thumbnail is None for i in ctx.media.items())
    report = run(ctx, ctx.media.check_status()).result        # previews recreated
    assert report.thumbnails_created == 2
    assert all(ctx.media.thumbnail_path(i).is_file() for i in ctx.media.items())


def test_disk_space_reported_for_project_drive(ctx):
    space = ctx.media.disk_space()
    assert space is not None and space.free_bytes > 0
