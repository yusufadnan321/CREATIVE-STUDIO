"""Brand/style libraries on disk, BrandService, and TimelineService overlay/music/volume edits."""

import json

import pytest

from creative_studio.core.audio import AudioMix
from creative_studio.core.brand import BrandProfile
from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.overlays import BUILTIN_STYLES, KIND_TEXT, Overlay, TextStyle, text_overlay
from creative_studio.errors import EditError, ProjectError, StorageError
from creative_studio.services.brand_service import BrandService
from creative_studio.services.project_service import ProjectService
from creative_studio.services.timeline_service import TimelineService
from creative_studio.storage.library_files import BrandStore, StyleStore


# ------------------------------------------------------------------ stores
def test_brand_store_round_trip_and_logo_copy(tmp_path):
    store = BrandStore(tmp_path / "brands")
    assert store.load() == []
    original = tmp_path / "my logo ✓.PNG"
    original.write_bytes(b"\x89PNG fake")
    brand = BrandProfile("Café ক")
    copied = store.import_logo(brand.id, original)
    assert copied == tmp_path / "brands" / brand.id / "logo.png" and copied.read_bytes() == b"\x89PNG fake"
    assert original.read_bytes() == b"\x89PNG fake"                    # original untouched
    brand.logo_path = str(copied)
    store.save([brand])
    assert store.load() == [brand]
    store.delete_files(brand.id)
    assert not copied.parent.exists() and original.exists()


def test_brand_store_refuses_non_image_logo(tmp_path):
    bad = tmp_path / "logo.exe"
    bad.write_bytes(b"MZ")
    with pytest.raises(StorageError):
        BrandStore(tmp_path / "brands").import_logo("b1", bad)


def test_damaged_library_file_is_set_aside(tmp_path):
    path = tmp_path / "text_styles.json"
    path.write_text("{ not json", encoding="utf-8")
    store = StyleStore(path)
    assert store.load() == []
    assert not path.exists() and list(tmp_path.glob("text_styles.json.corrupt-*"))
    store.save([TextStyle("Mine", font_size=70)])
    assert store.load() == [TextStyle("Mine", font_size=70)]
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1


# ----------------------------------------------------------- brand service
@pytest.fixture
def brands(tmp_path):
    projects = ProjectService()
    projects.create(tmp_path / "projects", "P")
    service = BrandService(projects, BrandStore(tmp_path / "brands"), StyleStore(tmp_path / "styles.json"))
    events = []
    service.add_listener(lambda: events.append(1))
    return projects, service, events


def test_no_brand_is_assumed(brands):
    projects, service, _ = brands
    assert service.brands() == [] and service.project_brand() is None and projects.project.brand_id is None
    assert [s.name for s in service.styles()] == [s.name for s in BUILTIN_STYLES]


def test_create_switch_and_delete_brands(brands, tmp_path):
    projects, service, events = brands
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"png")
    first = service.save_brand(BrandProfile("First", heading_font="Georgia"), logo_source=logo)
    second = service.save_brand(BrandProfile("Second", body_font="Nirmala UI"))
    assert [b.name for b in service.brands()] == ["First", "Second"]
    assert first.logo_path.endswith("logo.png") and str(tmp_path / "brands") in first.logo_path
    service.set_project_brand(first.id)
    assert projects.project.brand_id == first.id and projects.is_dirty
    assert service.style("Title").font_family == "Georgia"
    service.set_project_brand(second.id)
    assert service.style("Subtitle").font_family == "Nirmala UI"
    service.save_brand(BrandProfile("Second renamed", id=second.id))
    assert [b.name for b in service.brands()] == ["First", "Second renamed"]      # order kept
    service.delete_brand(second.id)
    assert projects.project.brand_id is None and [b.name for b in service.brands()] == ["First"]
    with pytest.raises(ProjectError):
        service.set_project_brand("gone")
    assert events
    # Stored on disk: a fresh service sees the same brands.
    fresh = BrandService(projects, BrandStore(tmp_path / "brands"), StyleStore(tmp_path / "styles.json"))
    assert [b.name for b in fresh.brands()] == ["First"]


def test_returned_brands_are_copies(brands):
    _, service, _ = brands
    saved = service.save_brand(BrandProfile("A"))
    service.get(saved.id).colors["primary"] = "#123456"
    assert service.get(saved.id).colors["primary"] != "#123456"


def test_user_styles(brands):
    _, service, _ = brands
    service.save_style(TextStyle("Price tag", font_size=90, color="#FFEE00"))
    assert service.user_style_names() == ["Price tag"]
    assert service.style("Price tag").font_size == 90
    service.save_style(TextStyle("Price tag", font_size=95))                      # replaces
    assert service.user_style_names() == ["Price tag"] and service.style("Price tag").font_size == 95
    with pytest.raises(StorageError):
        service.save_style(TextStyle("Title"))
    with pytest.raises(StorageError):
        service.save_style(TextStyle("   "))
    service.delete_style("Price tag")
    assert service.user_style_names() == []


# -------------------------------------------------------- timeline service
def media(media_type, duration, name):
    return MediaItem(path=rf"C:\m\{name}", media_type=media_type, file_size=1, modified_time=0.0,
                     fingerprint=name, info=MediaInfo(duration=duration))


@pytest.fixture
def setup(tmp_path):
    projects = ProjectService()
    timeline = TimelineService(projects)
    projects.create(tmp_path, "P")
    video, song, image = (media(MediaType.VIDEO, 10.0, "v.mp4"), media(MediaType.AUDIO, 60.0, "song.mp3"),
                          media(MediaType.IMAGE, None, "p.jpg"))
    projects.project.media.extend([video, song, image])
    timeline.add_media([video.id])
    return projects, timeline, video, song, image


def test_overlay_add_edit_remove_undo(setup):
    projects, timeline, *_ = setup
    overlay = text_overlay("আমার সোনার বাংলা", BUILTIN_STYLES[0], start=1, duration=3)
    timeline.add_overlay(overlay)
    assert timeline.undo_text == "Add Text" and timeline.overlay(overlay.id) == overlay
    edited = Overlay.from_dict({**overlay.to_dict(), "text": "Changed"})
    timeline.update_overlays([edited])
    timeline.update_overlays([edited])                         # no change → no extra undo step
    assert timeline.overlay(overlay.id).text == "Changed" and timeline.undo_text == "Edit Overlay"
    timeline.remove_any([overlay.id])
    assert timeline.overlays() == []
    timeline.undo()
    timeline.undo()
    assert timeline.overlay(overlay.id).text == "আমার সোনার বাংলা"
    timeline.overlays()[0].text = "tampered"                    # queries return copies
    assert timeline.overlay(overlay.id).text == "আমার সোনার বাংলা"


def test_add_music_defaults_to_video_length(setup):
    _, timeline, video, song, image = setup
    clip_id = timeline.add_music(song.id, start=2.0, fade_in=1, fade_out=2)
    clip = timeline.music_clip(clip_id)
    assert (clip.start, clip.source_in, clip.source_out) == (2.0, 0.0, 8.0)    # ends with the 10 s video
    assert (clip.fade_in, clip.fade_out) == (1, 2)
    other = timeline.music_clip(timeline.add_music(song.id, source_in=50, source_out=99))
    assert other.source_out == 60.0                                              # clamped to the file
    with pytest.raises(EditError):
        timeline.add_music(video.id)
    with pytest.raises(EditError):
        timeline.add_music(image.id)


def test_update_music_and_purge(setup):
    projects, timeline, video, song, _ = setup
    clip = timeline.music_clip(timeline.add_music(song.id))
    longer = type(clip)(clip.media_id, 0, 5, 500, 0.5, 0, 0, clip.id)
    timeline.update_music(longer)
    assert timeline.music_clip(clip.id).source_out == 60.0 and timeline.music_clip(clip.id).volume == 0.5
    assert timeline.clips_using([song.id]) == 1
    timeline.purge_media([song.id])
    assert timeline.music() == []


def test_clip_volume_and_mix(setup):
    _, timeline, *_ = setup
    clip_id = timeline.clips()[0].id
    timeline.set_volume([clip_id], 0)
    assert timeline.clip(clip_id).volume == 0 and timeline.undo_text == "Mute Clip"
    timeline.set_mix(AudioMix(0.4, 1.3))
    assert timeline.mix() == AudioMix(0.4, 1.3)
    timeline.undo()
    timeline.undo()
    assert timeline.clip(clip_id).volume == 1 and timeline.mix() == AudioMix()


def test_layers_are_saved_with_the_project(setup, tmp_path):
    projects, timeline, _, song, _ = setup
    timeline.add_overlay(Overlay(KIND_TEXT, text="বাংলা English"))
    timeline.add_music(song.id)
    projects.save()
    folder = projects.folder
    projects.close()
    projects.open(folder)
    assert projects.project.timeline.overlays[0].text == "বাংলা English"
    assert len(projects.project.timeline.music) == 1
