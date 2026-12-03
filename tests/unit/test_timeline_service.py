import pytest

from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.timeline import DEFAULT_IMAGE_DURATION, MIN_CLIP_DURATION
from creative_studio.errors import EditError
from creative_studio.services.project_service import ProjectService
from creative_studio.services.timeline_service import TimelineService


def media(media_type=MediaType.VIDEO, duration=10.0, name="v.mp4"):
    return MediaItem(path=rf"C:\m\{name}", media_type=media_type, file_size=1, modified_time=0.0,
                     fingerprint=name, info=MediaInfo(duration=duration))


@pytest.fixture
def setup(tmp_path):
    projects = ProjectService()
    timeline = TimelineService(projects)
    projects.create(tmp_path, "P")
    video, image, audio = media(), media(MediaType.IMAGE, None, "p.jpg"), media(MediaType.AUDIO, 30.0, "s.mp3")
    projects.project.media.extend([video, image, audio])
    events = []
    timeline.add_listener(lambda: events.append(1))
    return projects, timeline, (video, image, audio), events


def ranges(timeline):
    return [(c.media_id, c.start, c.end) for c in timeline.clips()]


def test_add_media_video_and_image_audio_skipped(setup):
    projects, timeline, (video, image, audio), events = setup
    result = timeline.add_media([video.id, image.id, audio.id])
    assert len(result.clip_ids) == 2
    assert [name for name, _ in result.skipped] == ["s.mp3"]
    assert ranges(timeline) == [(video.id, 0.0, 10.0), (image.id, 0.0, DEFAULT_IMAGE_DURATION)]
    assert timeline.duration() == pytest.approx(10.0 + DEFAULT_IMAGE_DURATION)
    assert projects.is_dirty and events
    assert timeline.undo_text == "Add 2 Clips"


def test_add_range_is_clamped_and_inserted(setup):
    _, timeline, (video, image, audio), _ = setup
    first = timeline.add_range(video.id, 2.0, 50.0)
    second = timeline.add_range(image.id, 0.0, 1.5, index=0)
    assert [c.id for c in timeline.clips()] == [second, first]
    assert ranges(timeline) == [(image.id, 0.0, 1.5), (video.id, 2.0, 10.0)]
    with pytest.raises(EditError) as exc:
        timeline.add_range(audio.id, 0, 5)
    assert "later phase" in exc.value.user_message
    with pytest.raises(EditError):
        timeline.add_range("ghost", 0, 1)


def test_move_remove_trim_and_undo_redo(setup):
    _, timeline, (video, image, _), _ = setup
    a = timeline.add_range(video.id, 0, 4)
    b = timeline.add_range(image.id, 0, 2)
    c = timeline.add_range(video.id, 5, 8)
    timeline.move(c, 0)
    assert [x.id for x in timeline.clips()] == [c, a, b]
    timeline.move_by(c, 5)                        # clamped to the end
    assert [x.id for x in timeline.clips()] == [a, b, c]
    assert timeline.set_range(a, 1.0, 3.0) == (1.0, 3.0)
    assert timeline.undo_text == "Trim Clip"
    assert timeline.set_range(b, 0, 6.0) == (0.0, 6.0)
    assert timeline.undo_text == "Change Image Duration"
    timeline.remove([b])
    assert [x.id for x in timeline.clips()] == [a, c]

    assert timeline.undo() == "Remove Clip"
    assert [x.id for x in timeline.clips()] == [a, b, c]
    assert timeline.undo() == "Change Image Duration"
    assert timeline.clip(b).end == 2.0
    assert timeline.undo() == "Trim Clip"
    assert (timeline.clip(a).start, timeline.clip(a).end) == (0, 4)
    assert timeline.redo() == "Trim Clip"
    assert timeline.clip(a).start == 1.0
    assert timeline.start_of(c) == pytest.approx(2.0 + 2.0)


def test_no_op_edits_are_not_recorded(setup):
    _, timeline, (video, _, _), _ = setup
    a = timeline.add_range(video.id, 0, 4)
    depth = timeline.undo_text
    timeline.move(a, 0)
    timeline.set_range(a, 0, 4)
    assert timeline.undo_text == depth and timeline.undo() == "Add Clip" and not timeline.can_undo


def test_trim_below_minimum_is_clamped(setup):
    _, timeline, (video, _, _), _ = setup
    a = timeline.add_range(video.id, 0, 4)
    start, end = timeline.set_range(a, 3.0, 3.0)
    assert end - start == pytest.approx(MIN_CLIP_DURATION)


def test_returned_clips_are_copies(setup):
    _, timeline, (video, _, _), _ = setup
    a = timeline.add_range(video.id, 0, 4)
    timeline.clips()[0].end = 99
    timeline.clip(a).end = 99
    assert timeline.clip(a).end == 4


def test_history_cleared_when_project_changes(setup, tmp_path):
    projects, timeline, (video, _, _), _ = setup
    timeline.add_range(video.id, 0, 4)
    projects.save()                       # saving keeps the history
    assert timeline.can_undo
    projects.create(tmp_path, "Other")
    assert not timeline.can_undo and timeline.clips() == []
    projects.close()
    assert timeline.clips() == [] and timeline.duration() == 0
    with pytest.raises(EditError):
        timeline.add_media([video.id])


def test_purge_media_removes_clips_and_clears_history(setup):
    _, timeline, (video, image, _), _ = setup
    timeline.add_media([video.id, image.id, video.id])
    assert timeline.clips_using([video.id]) == 2
    assert timeline.purge_media([video.id]) == 2
    assert [c.media_id for c in timeline.clips()] == [image.id]
    assert not timeline.can_undo
    assert timeline.purge_media([video.id]) == 0


def test_timeline_saved_and_restored(setup, tmp_path):
    projects, timeline, (video, image, _), _ = setup
    a = timeline.add_range(video.id, 1.5, 6.25)
    b = timeline.add_range(image.id, 0, 4)
    timeline.move(b, 0)
    projects.save()
    folder = projects.folder

    other_projects = ProjectService()
    other = TimelineService(other_projects)
    other_projects.open(folder)
    assert [(c.id, c.media_id, c.start, c.end) for c in other.clips()] == [
        (b, image.id, 0.0, 4.0), (a, video.id, 1.5, 6.25)]
    assert not other.can_undo   # history is per session, not saved


def test_set_transition_one_undo_step_and_positions(setup):
    projects, timeline, (video, image, _), _ = setup
    a = timeline.add_range(video.id, 0, 4)
    b = timeline.add_range(image.id, 0, 2)
    timeline.set_transition([a, b], "crossfade", 1.0)
    assert [c.transition for c in timeline.clips()] == ["crossfade", "crossfade"]
    assert timeline.undo_text == "Set Crossfade"
    assert timeline.positions() == [0.0, 3.0] and timeline.duration() == pytest.approx(5.0)
    depth = timeline.can_undo
    timeline.set_transition([a], "crossfade", 1.0)            # no change → no undo step
    assert timeline.undo_text == "Set Crossfade" and depth
    timeline.undo()
    assert [c.transition for c in timeline.clips()] == ["cut", "cut"]
    with pytest.raises(EditError):
        timeline.set_transition([a], "spin", 1.0)
    timeline.set_transition(["ghost"], "crossfade", 1.0)      # unknown ids are ignored
    assert timeline.timeline_copy().clips[0].id == a


def test_new_images_use_project_default_duration(setup):
    from creative_studio.core.output import ProjectSettings

    projects, timeline, (video, image, _), _ = setup
    projects.update_settings(ProjectSettings(default_image_duration=5.5))
    timeline.add_media([image.id])
    assert ranges(timeline) == [(image.id, 0.0, 5.5)]
