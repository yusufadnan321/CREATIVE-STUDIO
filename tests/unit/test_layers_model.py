"""Phase 5 data model: overlays, text styles, music clips, audio mix, brand profiles,
timeline item lists, undo commands and the v3 → v4 project migration."""

import pytest

from creative_studio.core.audio import MAX_VOLUME, AudioMix, MusicClip, clamp_volume
from creative_studio.core.brand import COLOR_ROLES, DEFAULT_COLORS, BrandProfile
from creative_studio.core.commands import AddItem, RemoveItems, ReplaceItems, SetAudioMix, SetClipVolume, UndoStack
from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.overlays import (
    ANCHORS,
    BUILTIN_STYLES,
    KIND_IMAGE,
    KIND_SHAPE,
    KIND_TEXT,
    SAFE_MARGIN,
    Overlay,
    TextStyle,
    anchor_position,
    contains_bengali,
    text_overlay,
)
from creative_studio.core.project import PROJECT_SCHEMA_VERSION, Project, ProjectFormatError
from creative_studio.core.timeline import Clip, Timeline, TimelineError


# ---------------------------------------------------------------- overlays
def test_bengali_detection():
    assert contains_bengali("আমার সোনার বাংলা")
    assert contains_bengali("Sale ৫০% ছাড়")
    assert not contains_bengali("Hello, world 50%")


def test_anchor_positions_respect_safe_margin():
    assert anchor_position("top-left") == (SAFE_MARGIN, SAFE_MARGIN)
    assert anchor_position("center") == (0.5, 0.5)
    assert anchor_position("bottom-right") == (1 - SAFE_MARGIN, 1 - SAFE_MARGIN)
    assert set(ANCHORS) == {"top-left", "top", "top-right", "left", "center", "right",
                            "bottom-left", "bottom", "bottom-right"}


def test_text_style_validation_clamps_bad_values():
    style = TextStyle(font_size=99999, color="red", align="justify", background_opacity=5, anchor="nowhere", x=7)
    assert style.font_size == 600 and style.color == "#FFFFFF" and style.align == "center"
    assert style.background_opacity == 1.0 and style.anchor == "center" and style.x == 1.0
    assert TextStyle.from_dict({"font_size": 40, "unknown": 1}).font_size == 40
    assert TextStyle.from_dict(None) == TextStyle()


def test_builtin_styles_cover_title_subtitle_and_are_generic():
    names = [s.name for s in BUILTIN_STYLES]
    assert names[:2] == ["Title", "Subtitle"]
    assert all(s.font_family == "Segoe UI" for s in BUILTIN_STYLES)    # nothing brand-specific


def test_text_overlay_takes_style_and_placement():
    subtitle = BUILTIN_STYLES[1]
    overlay = text_overlay("নমস্কার", subtitle, start=2, duration=4)
    assert overlay.kind == KIND_TEXT and overlay.style == subtitle
    assert (overlay.anchor, overlay.x, overlay.y) == (subtitle.anchor, subtitle.x, subtitle.y)
    assert overlay.end == 6 and overlay.label == "নমস্কার"


def test_overlay_round_trip_keeps_unicode_and_validates():
    overlay = text_overlay("আমার সোনার বাংলা\nSecond line", BUILTIN_STYLES[0], start=1.5, duration=3)
    overlay.fade_in, overlay.fade_out = 0.5, 0.5
    data = overlay.to_dict()
    again = Overlay.from_dict(data)
    assert again == overlay and again.text.startswith("আমার")
    with pytest.raises(ValueError):
        Overlay("sticker")
    with pytest.raises(ValueError):
        Overlay.from_dict("nope")


def test_overlay_clamps_fades_and_sizes():
    overlay = Overlay(KIND_SHAPE, duration=2, fade_in=5, fade_out=5, width=99, height=-1, fill_color="blue",
                      opacity=3)
    assert overlay.fade_in == 1 and overlay.fade_out == 1
    assert overlay.width == 2.0 and overlay.height == 0.002
    assert overlay.fill_color == "#000000" and overlay.opacity == 1.0


def test_overlay_labels():
    assert Overlay(KIND_IMAGE, image_path=r"C:\brand\logo.png").label == "logo.png"
    assert Overlay(KIND_SHAPE, shape="ellipse").label == "Ellipse"
    assert Overlay(KIND_TEXT, text="   ").label == "(empty text)"


def test_place_moves_to_standard_position():
    overlay = Overlay(KIND_IMAGE)
    overlay.place("top-right")
    assert (overlay.anchor, overlay.x, overlay.y) == ("top-right", 1 - SAFE_MARGIN, SAFE_MARGIN)


# -------------------------------------------------------------------- audio
def test_volume_is_clamped():
    assert clamp_volume(5) == MAX_VOLUME and clamp_volume(-1) == 0 and clamp_volume("x") == 1.0


def test_music_clip_validation_and_round_trip():
    clip = MusicClip("m1", start=3, source_in=10, source_out=5, volume=0.8, fade_in=100, fade_out=0.5)
    assert clip.source_out == pytest.approx(10.1)          # never shorter than the minimum
    assert clip.fade_in == pytest.approx(0.05)              # at most half the clip
    clip = MusicClip("m1", start=3, source_in=10, source_out=40, volume=0.8, fade_in=2, fade_out=3)
    assert clip.duration == 30 and clip.end == 33
    assert MusicClip.from_dict(clip.to_dict()) == clip


def test_audio_mix_round_trip():
    mix = AudioMix(0.4, 1.5)
    assert AudioMix.from_dict(mix.to_dict()) == mix
    assert AudioMix.from_dict(None) == AudioMix()


# -------------------------------------------------------------------- brand
def test_brand_profile_defaults_and_validation():
    brand = BrandProfile("  ", colors={"primary": "#ff0000", "accent": "nope"})
    assert brand.name == "Untitled brand"
    assert brand.colors["primary"] == "#FF0000" and brand.colors["accent"] == DEFAULT_COLORS["accent"]
    assert set(brand.colors) == set(COLOR_ROLES)
    assert BrandProfile.from_dict(brand.to_dict()) == brand
    with pytest.raises(ValueError):
        BrandProfile.from_dict({"name": "no id"})


def test_brand_adapts_builtin_styles():
    brand = BrandProfile("Shop", heading_font="Georgia", body_font="Nirmala UI",
                         colors={"primary": "#FFCC00", "secondary": "#112233", "text": "#EEEEEE",
                                 "background": "#000011"})
    title, subtitle = brand.style(BUILTIN_STYLES[0]), brand.style(BUILTIN_STYLES[1])
    assert (title.font_family, title.color, title.outline_color) == ("Georgia", "#FFCC00", "#000011")
    assert (subtitle.font_family, subtitle.color, subtitle.background_color) == ("Nirmala UI", "#EEEEEE",
                                                                                  "#112233")
    assert title.font_size == BUILTIN_STYLES[0].font_size        # size and placement kept
    assert [s.name for s in brand.styles()] == [s.name for s in BUILTIN_STYLES]


# ------------------------------------------------------- timeline + commands
@pytest.fixture
def timeline():
    return Timeline([Clip(media_id="v", start=0, end=5, id="c1"), Clip(media_id="v", start=0, end=5, id="c2")])


def test_item_lists_and_media_ids(timeline):
    overlay = Overlay(KIND_TEXT, text="Hi", id="o1")
    music = MusicClip("song", source_out=10, id="m1")
    timeline.add_item("overlays", overlay)
    timeline.add_item("music", music)
    assert timeline.find_item("overlays", "o1") is overlay
    assert timeline.media_ids() == {"v", "song"}
    with pytest.raises(TimelineError):
        timeline.add_item("overlays", overlay)
    with pytest.raises(TimelineError):
        timeline.items("stickers")
    with pytest.raises(TimelineError):
        timeline.remove_items("music", ["nope"])


def test_timeline_round_trip_with_layers(timeline):
    timeline.overlays.append(text_overlay("বাংলা", BUILTIN_STYLES[0]))
    timeline.music.append(MusicClip("song", source_out=10))
    timeline.mix = AudioMix(0.5, 0.8)
    timeline.clips[0].volume = 0.3
    again = Timeline.from_dict(timeline.to_dict())
    assert again.overlays == timeline.overlays and again.music == timeline.music
    assert again.mix == timeline.mix and again.clips[0].volume == 0.3
    data = timeline.to_dict()
    data["overlays"].append(dict(data["overlays"][0]))
    with pytest.raises(ValueError):
        Timeline.from_dict(data)                                  # duplicate ids are refused


def test_layer_commands_undo_and_redo(timeline):
    stack = UndoStack()
    overlay = Overlay(KIND_TEXT, text="A", id="o1")
    stack.push(AddItem("overlays", overlay, "Add Text"), timeline)
    edited = Overlay.from_dict({**overlay.to_dict(), "text": "B"})
    stack.push(ReplaceItems("overlays", [edited], "Edit Overlay"), timeline)
    assert timeline.overlays[0].text == "B"
    stack.push(RemoveItems("overlays", ["o1"], "Remove Overlay"), timeline)
    assert timeline.overlays == []
    stack.undo(timeline)
    assert timeline.overlays[0].text == "B"
    stack.undo(timeline)
    assert timeline.overlays[0].text == "A"
    stack.undo(timeline)
    assert timeline.overlays == []
    stack.redo(timeline)
    assert timeline.overlays[0].text == "A"


def test_volume_and_mix_commands(timeline):
    stack = UndoStack()
    stack.push(SetClipVolume(["c1", "c2"], 0), timeline)
    assert [c.volume for c in timeline.clips] == [0, 0]
    stack.push(SetAudioMix(AudioMix(0.5, 1.2)), timeline)
    assert timeline.mix == AudioMix(0.5, 1.2)
    stack.undo(timeline)
    stack.undo(timeline)
    assert [c.volume for c in timeline.clips] == [1, 1] and timeline.mix == AudioMix()


# ---------------------------------------------------------------- migration
def _v3_project_data():
    item = MediaItem(path="C:/v.mp4", media_type=MediaType.VIDEO, file_size=1, modified_time=0,
                     fingerprint="f", info=MediaInfo(duration=10))
    data = Project(name="Old", media=[item]).to_dict()
    data["schema_version"] = 3
    del data["brand_id"]
    data["timeline"] = {"clips": [{"id": "c1", "media_id": item.id, "start": 0, "end": 2}]}
    return data


def test_v3_project_migrates_to_v4_without_layers():
    project = Project.from_dict(_v3_project_data())
    assert project.timeline.overlays == [] and project.timeline.music == []
    assert project.timeline.mix == AudioMix() and project.timeline.clips[0].volume == 1.0
    assert project.brand_id is None
    assert project.to_dict()["schema_version"] == PROJECT_SCHEMA_VERSION == 4


def test_project_keeps_brand_and_refuses_music_with_unknown_media():
    project = Project(name="P", brand_id="b1")
    assert Project.from_dict(project.to_dict()).brand_id == "b1"
    data = project.to_dict()
    data["timeline"]["music"] = [MusicClip("ghost", source_out=5).to_dict()]
    with pytest.raises(ProjectFormatError):
        Project.from_dict(data)
