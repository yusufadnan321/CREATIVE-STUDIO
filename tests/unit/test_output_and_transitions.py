"""Output profile, project settings, crossfade timing, transitions undo, schema v3 migration."""

import pytest

from creative_studio.core.commands import SetTransition, UndoStack
from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.output import PRESETS, FitMode, OutputProfile, ProjectSettings, even
from creative_studio.core.project import Project
from creative_studio.core.timeline import (
    MAX_TRANSITION_DURATION,
    TRANSITION_CROSSFADE,
    TRANSITION_CUT,
    Clip,
    Timeline,
)
from creative_studio.services.playlist import segments_for_timeline


# ------------------------------------------------------------- output profile
def test_profile_dimensions_are_even_and_clamped():
    p = OutputProfile(1081, 1919, 500, FitMode.FILL)
    assert (p.width, p.height, p.fps) == (1080, 1918, 120.0)
    assert OutputProfile(3, 99999, 0).to_dict() == {"width": 16, "height": 7680, "fps": 1.0, "fit": "fit"}
    assert even(721) == 720


@pytest.mark.parametrize("w,h,orientation", [(1080, 1920, "vertical"), (1920, 1080, "horizontal"),
                                             (1080, 1080, "square")])
def test_orientation(w, h, orientation):
    assert OutputProfile(w, h).orientation == orientation
    assert orientation in OutputProfile(w, h).describe()


def test_presets_cover_vertical_and_horizontal_and_are_recognised():
    shapes = {OutputProfile(p.width, p.height).orientation for p in PRESETS}
    assert {"vertical", "horizontal", "square"} <= shapes
    assert OutputProfile(1080, 1920).preset_name().startswith("Vertical")
    assert OutputProfile(1000, 1000).preset_name() is None


def test_scaled_to_height_keeps_shape_and_never_upscales():
    small = OutputProfile(1080, 1920, 30, FitMode.FILL).scaled_to_height(540)
    assert (small.width, small.height, small.fps, small.fit) == (304, 540, 30.0, FitMode.FILL)
    assert OutputProfile(1280, 720).scaled_to_height(1080).height == 720


def test_profile_and_settings_round_trip_and_tolerate_damage():
    s = ProjectSettings(OutputProfile(720, 1280, 25, FitMode.FILL), 4.5)
    assert ProjectSettings.from_dict(s.to_dict()) == s
    assert OutputProfile.from_dict({"fit": "stretch", "width": 640}) == OutputProfile(640, 1080, 30, FitMode.FIT)
    assert ProjectSettings.from_dict(None) == ProjectSettings()
    assert ProjectSettings(default_image_duration=-1).default_image_duration == pytest.approx(0.1)


# --------------------------------------------------------------- crossfades
def clip(d, transition=TRANSITION_CUT, length=0.5):
    return Clip(media_id="m", start=0.0, end=d, transition=transition, transition_duration=length)


def test_cut_positions_are_back_to_back():
    t = Timeline([clip(2), clip(3), clip(1)])
    assert t.positions() == [0, 2, 5] and t.duration == 6 and t.overlap(0) == 0


def test_crossfade_overlaps_clips_and_shortens_timeline():
    t = Timeline([clip(4, TRANSITION_CROSSFADE, 1.0), clip(3), clip(2)])
    assert t.overlap(0) == 1.0
    assert t.positions() == [0, 3, 6] and t.duration == pytest.approx(8.0)
    assert t.clip_at(3.5) == (1, 0.5)          # incoming clip reported during the crossfade


def test_crossfade_never_takes_more_than_half_a_clip_and_last_clip_is_ignored():
    t = Timeline([clip(1, TRANSITION_CROSSFADE, 5.0), clip(4, TRANSITION_CROSSFADE, 5.0)])
    assert t.overlap(0) == 0.5                 # half of the 1 s clip
    assert t.overlap(1) == 0.0                 # last clip: no next clip
    assert t.duration == pytest.approx(4.5)


def test_transition_serialisation_and_validation():
    c = clip(2, TRANSITION_CROSSFADE, 9.0)
    data = c.to_dict()
    restored = Clip.from_dict(data)
    assert restored.transition == TRANSITION_CROSSFADE
    assert restored.transition_duration == MAX_TRANSITION_DURATION
    with pytest.raises(ValueError):
        Clip.from_dict({**data, "transition": "wipe"})
    old = {k: v for k, v in data.items() if not k.startswith("transition")}
    assert Clip.from_dict(old).transition == TRANSITION_CUT


def test_set_transition_command_is_undoable():
    t = Timeline([clip(2), clip(2), clip(2)])
    stack = UndoStack()
    stack.push(SetTransition([t.clips[0].id, t.clips[1].id], TRANSITION_CROSSFADE, 0.8), t)
    assert [c.transition for c in t.clips] == [TRANSITION_CROSSFADE, TRANSITION_CROSSFADE, TRANSITION_CUT]
    assert stack.undo_text == "Set Crossfade" and t.duration == pytest.approx(4.4)
    stack.undo(t)
    assert all(c.transition == TRANSITION_CUT and c.transition_duration == 0.5 for c in t.clips)
    stack.redo(t)
    assert t.clips[1].transition_duration == 0.8


def test_preview_segments_follow_crossfade_positions():
    item = MediaItem(path="C:/v.mp4", media_type=MediaType.VIDEO, file_size=1, modified_time=0,
                     fingerprint="f", info=MediaInfo(duration=10))
    clips = [Clip(media_id=item.id, start=0, end=4, transition=TRANSITION_CROSSFADE, transition_duration=1),
             Clip(media_id=item.id, start=5, end=8)]
    segments = segments_for_timeline(clips, {item.id: item}.get)
    assert [s.start for s in segments] == [0, 3]


# ----------------------------------------------------------------- migration
def test_v2_project_migrates_to_v3_with_default_settings():
    item = MediaItem(path="C:/v.mp4", media_type=MediaType.VIDEO, file_size=1, modified_time=0,
                     fingerprint="f", info=MediaInfo(duration=10))
    data = Project(name="Old", media=[item]).to_dict()
    data["schema_version"] = 2
    del data["settings"]
    data["timeline"] = {"clips": [{"id": "c1", "media_id": item.id, "start": 0, "end": 2}]}
    project = Project.from_dict(data)
    assert project.settings == ProjectSettings()
    assert project.timeline.clips[0].transition == TRANSITION_CUT
    assert project.to_dict()["schema_version"] == 3


def test_settings_survive_save_and_load():
    project = Project(name="P", settings=ProjectSettings(OutputProfile(1080, 1350, 24, FitMode.FILL), 2.0))
    assert Project.from_dict(project.to_dict()).settings == project.settings
