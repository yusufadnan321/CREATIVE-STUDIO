import pytest

from creative_studio.core.commands import AddClips, MoveClip, RemoveClips, SetClipRange, UndoStack
from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.project import PROJECT_SCHEMA_VERSION, Project, ProjectFormatError
from creative_studio.core.timeline import (
    DEFAULT_IMAGE_DURATION,
    MAX_IMAGE_DURATION,
    MIN_CLIP_DURATION,
    Clip,
    Timeline,
    TimelineError,
    check_media_for_timeline,
    clamp_range,
    default_range,
)


def item(media_type=MediaType.VIDEO, duration=10.0, name="a.mp4"):
    return MediaItem(path=rf"C:\m\{name}", media_type=media_type, file_size=1, modified_time=0.0,
                     fingerprint="f", info=MediaInfo(duration=duration))


def timeline_of(*durations):
    return Timeline([Clip(media_id=f"m{i}", start=0.0, end=d, id=f"c{i}") for i, d in enumerate(durations)])


# ----------------------------------------------------------------- ranges
@pytest.mark.parametrize("media_type, duration, start, end, expected", [
    (MediaType.VIDEO, 10.0, 2.0, 5.0, (2.0, 5.0)),
    (MediaType.VIDEO, 10.0, -1.0, 20.0, (0.0, 10.0)),              # clamped into the file
    (MediaType.VIDEO, 10.0, 5.0, 5.0, (5.0, 5.0 + MIN_CLIP_DURATION)),   # minimum length
    (MediaType.VIDEO, 10.0, 10.0, 10.0, (10.0 - MIN_CLIP_DURATION, 10.0)),  # at the very end
    (MediaType.VIDEO, None, 3.0, 2.0, (3.0, 3.0 + MIN_CLIP_DURATION)),   # unknown duration
    (MediaType.VIDEO, 0.05, 0.0, 0.05, (0.0, 0.05)),                # shorter than the minimum: all of it
    (MediaType.IMAGE, None, 0.0, 4.0, (0.0, 4.0)),
    (MediaType.IMAGE, None, 2.0, 2.01, (0.0, MIN_CLIP_DURATION)),
    (MediaType.IMAGE, None, 0.0, 1e9, (0.0, MAX_IMAGE_DURATION)),
])
def test_clamp_range(media_type, duration, start, end, expected):
    assert clamp_range(media_type, duration, start, end) == pytest.approx(expected)


def test_default_range_and_media_check():
    assert default_range(item()) == (0.0, 10.0)
    assert default_range(item(MediaType.IMAGE, None)) == (0.0, DEFAULT_IMAGE_DURATION)
    with pytest.raises(TimelineError):
        default_range(item(duration=None))
    check_media_for_timeline(item())
    check_media_for_timeline(item(MediaType.IMAGE, None))
    with pytest.raises(TimelineError):
        check_media_for_timeline(item(MediaType.AUDIO))


# --------------------------------------------------------------- timeline
def test_positions_and_lookup():
    tl = timeline_of(2.0, 3.0, 1.5)
    assert tl.duration == pytest.approx(6.5)
    assert [tl.start_of(i) for i in range(3)] == pytest.approx([0.0, 2.0, 5.0])
    assert tl.clip_at(0.0) == (0, 0.0)
    assert tl.clip_at(2.0) == (1, 0.0)                     # a cut belongs to the next clip
    assert tl.clip_at(4.5) == (1, pytest.approx(2.5))
    assert tl.clip_at(-1) == (0, 0.0)
    assert tl.clip_at(100) == (2, 1.5)
    assert Timeline().clip_at(0) is None


def test_insert_remove_restore_move():
    tl = timeline_of(1, 2, 3)
    removed = tl.remove(["c0", "c2"])
    assert [c.id for c in tl.clips] == ["c1"]
    tl.restore(removed)
    assert [c.id for c in tl.clips] == ["c0", "c1", "c2"]
    assert tl.move("c0", 2) == 0
    assert [c.id for c in tl.clips] == ["c1", "c2", "c0"]
    with pytest.raises(TimelineError):
        tl.move("c0", 3)
    with pytest.raises(TimelineError):
        tl.remove(["nope"])
    with pytest.raises(TimelineError):
        tl.insert(9, [Clip("m", 0, 1)])
    with pytest.raises(TimelineError):
        tl.insert(0, [Clip("m", 0, 1, id="c1")])   # duplicate id
    with pytest.raises(TimelineError):
        tl.set_range("c1", 5, 5)


def test_serialization_round_trip():
    tl = timeline_of(1.25, 2.5)
    tl.clips[1].start = 0.75
    restored = Timeline.from_dict(tl.to_dict())
    assert restored == tl
    assert Timeline.from_dict(None) == Timeline()
    with pytest.raises(ValueError):
        Timeline.from_dict({"clips": [{"id": "x", "media_id": "m", "start": 2, "end": 1}]})
    with pytest.raises(ValueError):
        Timeline.from_dict({"clips": [tl.clips[0].to_dict(), tl.clips[0].to_dict()]})


# --------------------------------------------------------------- commands
def test_undo_redo_full_sequence():
    tl = Timeline()
    stack = UndoStack()
    a, b, c = (Clip(f"m{i}", 0, i + 1, id=f"c{i}") for i in range(3))
    stack.push(AddClips([a, b], 0), tl)
    stack.push(AddClips([c], 1), tl)
    assert [x.id for x in tl.clips] == ["c0", "c2", "c1"]
    stack.push(MoveClip("c0", 2), tl)
    assert [x.id for x in tl.clips] == ["c2", "c1", "c0"]
    stack.push(SetClipRange("c1", 0.5, 1.5), tl)
    stack.push(RemoveClips(["c2", "c0"]), tl)
    assert [x.id for x in tl.clips] == ["c1"] and stack.undo_text == "Remove 2 Clips"

    snapshots = []
    while stack.can_undo:
        stack.undo(tl)
        snapshots.append([(x.id, x.start, x.end) for x in tl.clips])
    assert snapshots == [
        [("c2", 0, 3), ("c1", 0.5, 1.5), ("c0", 0, 1)],
        [("c2", 0, 3), ("c1", 0, 2), ("c0", 0, 1)],
        [("c0", 0, 1), ("c2", 0, 3), ("c1", 0, 2)],
        [("c0", 0, 1), ("c1", 0, 2)],
        [],
    ]
    while stack.can_redo:
        stack.redo(tl)
    assert [(x.id, x.start, x.end) for x in tl.clips] == [("c1", 0.5, 1.5)]


def test_push_after_undo_discards_redo_and_failed_commands_are_not_recorded():
    tl = timeline_of(1, 2)
    stack = UndoStack()
    stack.push(MoveClip("c0", 1), tl)
    stack.undo(tl)
    assert stack.can_redo and stack.redo_text == "Move Clip"
    stack.push(RemoveClips(["c1"]), tl)
    assert not stack.can_redo
    with pytest.raises(TimelineError):
        stack.push(MoveClip("missing", 0), tl)
    assert len(stack) == 1 and stack.undo_text == "Remove Clip"


def test_undo_limit_drops_oldest():
    tl = timeline_of(1, 1)
    stack = UndoStack(limit=3)
    for _ in range(5):
        stack.push(MoveClip("c0", 1 - tl.index_of("c0")), tl)
    assert len(stack) == 3
    for _ in range(3):
        assert stack.undo(tl) is not None
    assert not stack.can_undo
    assert [c.id for c in tl.clips] == ["c0", "c1"]   # 5 swaps, 3 undone → 2 swaps applied


def test_empty_stack():
    stack = UndoStack()
    assert stack.undo(Timeline()) is None and stack.redo(Timeline()) is None
    assert stack.undo_text == stack.redo_text == ""


# ---------------------------------------------------------------- project
def test_project_saves_and_restores_timeline():
    media = item()
    project = Project(name="P", media=[media])
    project.timeline.clips.append(Clip(media.id, 1.0, 4.0, id="clip1"))
    restored = Project.from_dict(project.to_dict())
    assert restored.timeline.clips == [Clip(media.id, 1.0, 4.0, id="clip1")]
    assert project.to_dict()["schema_version"] == PROJECT_SCHEMA_VERSION == 3


def test_version_1_project_is_migrated():
    v1 = {"format": "creative-studio-project", "schema_version": 1, "id": "i", "name": "Old",
          "categories": [], "media": [item().to_dict()]}
    project = Project.from_dict(v1)
    assert project.name == "Old" and len(project.media) == 1 and project.timeline.clips == []


def test_timeline_with_unknown_media_is_rejected():
    project = Project(name="P")
    data = project.to_dict()
    data["timeline"] = {"clips": [{"id": "c", "media_id": "ghost", "start": 0, "end": 1}]}
    with pytest.raises(ProjectFormatError, match="unknown media"):
        Project.from_dict(data)
