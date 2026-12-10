"""Export presets: aspect ratios, sizes, validation and the preset file."""

import json

import pytest

from creative_studio.core.export_presets import (
    ASPECT_RATIOS,
    BUILTIN_PRESETS,
    ExportPreset,
    aspect_of,
    size_for,
)
from creative_studio.core.output import FitMode, OutputProfile
from creative_studio.storage.library_files import PresetStore


@pytest.mark.parametrize("aspect, short, size", [
    ("9:16", 1080, (1080, 1920)), ("16:9", 1080, (1920, 1080)), ("1:1", 1080, (1080, 1080)),
    ("4:5", 1080, (1080, 1350)), ("16:9", 720, (1280, 720)), ("9:16", 720, (720, 1280)),
    ("4:5", 720, (720, 900)), ("16:9", 2160, (3840, 2160)), ("9:16", 480, (480, 854)),
])
def test_sizes_for_the_four_aspect_ratios(aspect, short, size):
    assert size_for(aspect, short) == size
    assert aspect_of(*size) == aspect
    assert all(n % 2 == 0 for n in size)                       # H.264 needs even sizes


def test_all_four_ratios_are_supported():
    assert set(ASPECT_RATIOS) == {"9:16", "16:9", "1:1", "4:5"}
    assert aspect_of(1000, 700) is None


def test_values_are_validated_and_clamped():
    p = ExportPreset("  ", aspect="21:9", short_side=99999, fps=500, fit="bogus", quality="ultra")
    assert p.name == "Untitled preset" and p.aspect == "9:16" and p.short_side == 2160
    assert p.fps == 120.0 and p.fit is FitMode.FIT and p.quality == "standard"
    assert ExportPreset("x", short_side=301).short_side % 2 == 0
    assert ExportPreset("x", short_side=10).short_side == 240
    assert ExportPreset("x", fps="nonsense").fps == 30.0


def test_profile_and_description():
    p = ExportPreset("Feed", "4:5", 1080, 25, FitMode.FILL)
    assert p.profile() == OutputProfile(1080, 1350, 25, FitMode.FILL)
    assert "Portrait 4:5" in p.describe() and "1080×1350" in p.describe() and "25 fps" in p.describe()


def test_builtins_cover_every_ratio_and_copy_is_editable():
    assert {p.aspect for p in BUILTIN_PRESETS} == set(ASPECT_RATIOS)
    assert all(p.builtin and p.id.startswith("builtin-") for p in BUILTIN_PRESETS)
    copy = BUILTIN_PRESETS[0].copy_as("Mine")
    assert not copy.builtin and copy.id != BUILTIN_PRESETS[0].id and copy.size == BUILTIN_PRESETS[0].size


def test_round_trip_and_store(tmp_path):
    p = ExportPreset("Story", "9:16", 720, 24, FitMode.FILL, "high")
    assert ExportPreset.from_dict(p.to_dict()) == p
    store = PresetStore(tmp_path / "presets.json")
    assert store.load() == []
    store.save([p, BUILTIN_PRESETS[0]])                        # built-ins are never written
    assert store.load() == [p]
    data = json.loads((tmp_path / "presets.json").read_text(encoding="utf-8"))
    assert len(data["presets"]) == 1


def test_store_skips_damaged_entries(tmp_path):
    path = tmp_path / "presets.json"
    good = ExportPreset("Good").to_dict()
    path.write_text(json.dumps({"version": 1, "presets": [good, {"name": "no id"}, "junk"]}), encoding="utf-8")
    assert [p.name for p in PresetStore(path).load()] == ["Good"]
