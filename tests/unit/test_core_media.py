import json

import pytest

from creative_studio.core.media import MediaInfo, MediaItem, MediaStatus, MediaType
from creative_studio.core.media_query import UNCATEGORIZED, MediaFilter, SortKey, query
from creative_studio.core.project import PROJECT_SCHEMA_VERSION, Project, ProjectFormatError


def item(name, media_type=MediaType.VIDEO, *, size=100, duration=None, category="", added="2026-01-01",
         status=MediaStatus.OK, width=None, height=None):
    return MediaItem(path=rf"D:\media\{name}", media_type=media_type, file_size=size, modified_time=1.0,
                     fingerprint=f"fp-{name}", category=category, added_at=added, status=status,
                     info=MediaInfo(duration=duration, width=width, height=height))


def test_media_item_round_trip_excludes_runtime_status():
    original = item("a.mp4", duration=3.5, category="Food", status=MediaStatus.MISSING, width=1080, height=1920)
    original.relative_path = r"..\media\a.mp4"
    original.thumbnail = "cache/thumbnails/x.jpg"
    data = json.loads(json.dumps(original.to_dict()))
    assert "status" not in data
    restored = MediaItem.from_dict(data)
    assert restored == original                     # status excluded from comparison
    assert restored.status is MediaStatus.UNKNOWN   # re-checked after loading
    assert restored.info.resolution == "1080×1920"


def test_filename_from_windows_and_posix_paths():
    assert item("clip one.mp4").filename == "clip one.mp4"
    other = item("x")
    other.path = "/home/u/video.mov"
    assert other.filename == "video.mov"


def test_project_round_trip():
    project = Project(name="Demo", categories=["Food"], media=[item("a.mp4", category="Food")])
    restored = Project.from_dict(json.loads(json.dumps(project.to_dict())))
    assert restored == project
    assert restored.find(project.media[0].id) is restored.media[0]
    assert restored.find("nope") is None


@pytest.mark.parametrize("data,message", [
    ({"hello": 1}, "not a Creative Studio project"),
    ([], "not a Creative Studio project"),
    ({"format": "creative-studio-project"}, "no valid version"),
    ({"format": "creative-studio-project", "schema_version": PROJECT_SCHEMA_VERSION + 1}, "newer version"),
    ({"format": "creative-studio-project", "schema_version": 1, "name": "x"}, "damaged"),
    ({"format": "creative-studio-project", "schema_version": 1, "id": "i", "name": "x",
      "media": [{"id": "m", "path": "p", "media_type": "hologram"}]}, "damaged"),
])
def test_invalid_project_data_is_rejected_clearly(data, message):
    with pytest.raises(ProjectFormatError, match=message):
        Project.from_dict(data)


ITEMS = [
    item("beach.mp4", size=500, duration=30, category="Promo", added="2026-01-03", width=1920, height=1080),
    item("Menu.png", MediaType.IMAGE, size=50, category="Food", added="2026-01-01", width=800, height=600),
    item("voice.wav", MediaType.AUDIO, size=200, duration=95, added="2026-01-02"),
    item("lost.mov", size=10, duration=5, status=MediaStatus.MISSING, added="2026-01-04"),
]


def names(items):
    return [i.filename for i in items]


def test_default_sort_is_case_insensitive_name():
    assert names(query(ITEMS)) == ["beach.mp4", "lost.mov", "Menu.png", "voice.wav"]


@pytest.mark.parametrize("key,expected", [
    (SortKey.SIZE, ["lost.mov", "Menu.png", "voice.wav", "beach.mp4"]),
    (SortKey.DURATION, ["Menu.png", "lost.mov", "beach.mp4", "voice.wav"]),
    (SortKey.DATE_ADDED, ["Menu.png", "voice.wav", "beach.mp4", "lost.mov"]),
    (SortKey.TYPE, ["voice.wav", "Menu.png", "beach.mp4", "lost.mov"]),
    (SortKey.RESOLUTION, ["lost.mov", "voice.wav", "Menu.png", "beach.mp4"]),
])
def test_sort_keys(key, expected):
    assert names(query(ITEMS, sort_key=key)) == expected
    assert names(query(ITEMS, sort_key=key, descending=True)) == list(reversed(expected))


def test_filters_combine():
    assert names(query(ITEMS, MediaFilter(media_type=MediaType.VIDEO))) == ["beach.mp4", "lost.mov"]
    assert names(query(ITEMS, MediaFilter(category="Food"))) == ["Menu.png"]
    assert names(query(ITEMS, MediaFilter(category=UNCATEGORIZED))) == ["lost.mov", "voice.wav"]
    assert names(query(ITEMS, MediaFilter(problems_only=True))) == ["lost.mov"]
    assert names(query(ITEMS, MediaFilter(text="promo"))) == ["beach.mp4"]       # matches category
    assert names(query(ITEMS, MediaFilter(text="MENU png"))) == ["Menu.png"]     # all words, any case
    assert names(query(ITEMS, MediaFilter(text="audio"))) == ["voice.wav"]       # matches type
    assert query(ITEMS, MediaFilter(text="beach", media_type=MediaType.IMAGE)) == []
