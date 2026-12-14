"""Editing recipes: schema, strict validation of AI data, and recipe → timeline."""

import json
import math

import pytest
from fake_ai_server import sample_recipe

from creative_studio.core.media import MediaType
from creative_studio.core.recipe import (
    APPEND,
    MAX_SEQUENCE,
    MAX_TEXT_CHARS,
    RECIPE_SCHEMA,
    REPLACE,
    FootageRef,
    build_timeline,
    clean_text,
    describe_changes,
    extract_json,
    parse_recipe,
    planned_duration,
    revalidate,
    validate_recipe,
)
from creative_studio.core.overlays import KIND_SHAPE, KIND_TEXT, Overlay
from creative_studio.core.timeline import Clip, Timeline

REFS = [FootageRef("F1", "m-video", "beach.mp4", MediaType.VIDEO, 2.0, 320, 240, True, seen=True),
        FootageRef("F2", "m-photo", "shop.jpg", MediaType.IMAGE, None, 640, 480, seen=True),
        FootageRef("F3", "m-song", "song.mp3", MediaType.AUDIO, 10.0)]


def ok(data, refs=REFS):
    result = validate_recipe(data, refs)
    assert result.ok, result.errors
    return result


def walk(schema):
    yield schema
    for key in ("properties",):
        for value in schema.get(key, {}).values():
            yield from walk(value)
    if "items" in schema:
        yield from walk(schema["items"])


def test_schema_is_strict_structured_output_compatible():
    objects = [s for s in walk(RECIPE_SCHEMA) if s.get("type") == "object"]
    assert len(objects) == 5
    for s in objects:
        assert s["additionalProperties"] is False and sorted(s["required"]) == sorted(s["properties"])
    json.dumps(RECIPE_SCHEMA)


def test_valid_recipe_round_trip_and_duration():
    r = ok(sample_recipe()).recipe
    assert [s.ref for s in r.sequence] == ["F1", "F2"] and r.sequence[0].transition == "crossfade"
    assert r.sequence[1].source_start == 0 and r.sequence[1].source_end == 2.0
    assert [t.style for t in r.texts] == ["Title", "Caption"] and r.music[0].volume == 0.7
    assert not any(n.accepted for n in r.footage)             # categories are opt-in
    assert all(s.accepted for s in r.sequence)
    assert planned_duration(r.sequence) == pytest.approx(1.6 + 2.0 - 0.5)
    again = validate_recipe(r.to_dict(), REFS)
    assert again.recipe.to_dict() == r.to_dict() and not again.warnings


def test_extract_json_tolerates_fences_but_rejects_garbage():
    data = sample_recipe()
    assert extract_json("```json\n" + json.dumps(data) + "\n```") == data
    assert extract_json("Here you go:\n" + json.dumps(data) + "\nEnjoy") == data
    for bad in ("", "no json here", "{broken", '{"a": NaN}', '{"a": Infinity}', "x" * 300_000):
        with pytest.raises(ValueError):
            extract_json(bad)
    result = parse_recipe("I cannot help with that.", REFS)
    assert result.recipe is None and "no JSON" in result.errors[0]
    assert parse_recipe("[1, 2]", REFS).recipe is None
    assert validate_recipe([1, 2], REFS).errors == ["The editing recipe is not a JSON object."]


def test_unknown_or_wrong_footage_is_dropped():
    data = sample_recipe()
    data["sequence"] += [
        {"ref": "F9", "source_start": 0, "source_end": 1, "role": "middle", "transition_to_next": "cut",
         "transition_seconds": 0, "reason": ""},
        {"ref": "F3", "source_start": 0, "source_end": 1, "role": "middle", "transition_to_next": "cut",
         "transition_seconds": 0, "reason": "audio as video"},
        {"ref": "../../windows/system32", "source_start": 0, "source_end": 1, "role": "middle",
         "transition_to_next": "cut", "transition_seconds": 0, "reason": ""},
        {"ref": "C:\\secret.mp4", "source_start": 0, "source_end": 1},
        "not an object"]
    data["music"][0]["ref"] = "F1"                                 # video as music
    result = ok(data)
    assert [s.ref for s in result.recipe.sequence] == ["F1", "F2"] and result.recipe.music == []
    text = " ".join(result.warnings)
    assert "F9" in text and "did not select" in text and "audio" in text and "not an object" in text


def test_times_are_clamped_to_the_real_footage():
    data = sample_recipe()
    data["sequence"][0].update(source_start=-5, source_end=99)          # 2 s video
    data["sequence"][1].update(source_start=3, source_end=500)          # photo
    data["sequence"][0]["transition_seconds"] = 9
    r = ok(data)
    s = r.recipe.sequence
    assert (s[0].source_start, s[0].source_end) == (0.0, 2.0) and s[0].transition_seconds == 2.0
    assert (s[1].source_start, s[1].source_end) == (0.0, 30.0)
    assert len(r.warnings) == 3


@pytest.mark.parametrize("value", [math.nan, "1.5", None, True, [1], {"x": 1}])
def test_non_numbers_drop_the_item(value):
    data = sample_recipe()
    data["sequence"][0]["source_end"] = value
    r = ok(json.loads(json.dumps(data, allow_nan=True)) if value is not math.nan else data)
    assert [s.ref for s in r.recipe.sequence] == ["F2"]


def test_enums_and_text_are_sanitised_never_executed():
    data = sample_recipe()
    data["sequence"][0]["transition_to_next"] = "xfade=wipeleft;[0:v]drawtext"
    data["sequence"][1]["role"] = "system"
    data["texts"][0].update(text="Hi\x00\x1b[31m there\u202e!" + "x" * 500, style="<script>")
    data["texts"][1]["text"] = "'; rm -rf / ; -vf drawtext=text=x"
    data["footage"][0]["category"] = "secret"
    data["extra_command"] = "ffmpeg -i x"
    r = ok(data)
    seq, texts = r.recipe.sequence, r.recipe.texts
    assert seq[0].transition == "cut" and seq[1].role == "middle"
    assert texts[0].text.startswith("Hi[31m there!") and len(texts[0].text) == MAX_TEXT_CHARS
    assert texts[0].style == "Caption"
    assert texts[1].text == "'; rm -rf / ; -vf drawtext=text=x"            # just words on screen
    assert r.recipe.footage[0].category == "other"
    assert any("extra_command" in w for w in r.warnings)


def test_ai_cannot_pre_accept_or_fake_having_seen_footage():
    refs = [FootageRef(r.ref, r.media_id, r.filename, r.media_type, r.duration, seen=False) for r in REFS]
    data = sample_recipe()
    data["footage"][0]["accepted"] = True
    data["texts"][0]["accepted"] = False
    r = ok(data, refs)
    assert not r.recipe.footage[0].accepted and r.recipe.texts[0].accepted
    assert r.recipe.footage[0].seen is False                            # the app decides, not the AI
    assert any("guess" in w for w in r.warnings)


def test_texts_outside_the_video_and_limits():
    data = sample_recipe()
    data["texts"].append({"text": "too late", "start": 50, "duration": 2, "style": "Title", "reason": ""})
    data["texts"].append({"text": "   ", "start": 0, "duration": 2, "style": "Title", "reason": ""})
    data["texts"][1]["duration"] = 100
    r = ok(data)
    assert [t.text for t in r.recipe.texts] == ["Summer at the beach", "Visit us today"]
    total = planned_duration(r.recipe.sequence)
    assert r.recipe.texts[1].start + r.recipe.texts[1].duration == pytest.approx(total, abs=0.01)
    assert r.recipe.sequence[-1].transition == "cut"
    data["sequence"] = data["sequence"] * 40
    assert len(ok(data).recipe.sequence) == MAX_SEQUENCE


def test_empty_sequence_is_an_error():
    data = sample_recipe()
    data["sequence"] = []
    r = validate_recipe(data, REFS)
    assert not r.ok and "no usable clips" in r.errors[0]


def test_revalidate_keeps_decisions_and_requires_an_accepted_clip():
    r = ok(sample_recipe()).recipe
    r.texts[1].accepted = False
    r.footage[0].accepted = True
    r.sequence[0].source_end = 50                                     # user typed too much
    again = revalidate(r, REFS)
    assert again.ok and again.recipe.sequence[0].source_end == 2.0
    assert not again.recipe.texts[1].accepted and again.recipe.footage[0].accepted
    for s in r.sequence:
        s.accepted = False
    assert "No clip is accepted" in revalidate(r, REFS).errors[0]


def test_build_timeline_replace_keeps_logos_and_only_accepted_items():
    r = ok(sample_recipe()).recipe
    r.texts[1].accepted = False
    current = Timeline(clips=[Clip("old", 0, 1)],
                       overlays=[Overlay(KIND_TEXT, text="old"), Overlay(KIND_SHAPE)])
    new = build_timeline(r, REFS, current, mode=REPLACE)
    assert current.clips[0].media_id == "old"                         # input untouched
    assert [(c.media_id, c.start, c.end) for c in new.clips] == [("m-video", 0.2, 1.8), ("m-photo", 0.0, 2.0)]
    assert new.clips[0].transition == "crossfade" and new.clips[-1].transition == "cut"
    assert [o.kind for o in new.overlays] == [KIND_SHAPE, KIND_TEXT] and new.overlays[1].text == "Summer at the beach"
    assert new.overlays[1].style.name == "Title"
    m = new.music[0]
    assert m.media_id == "m-song" and m.end == pytest.approx(new.duration) and m.volume == 0.7
    lines = describe_changes(current, new)
    assert "Clips: 1 → 2" in lines[1] and "Text overlays: 1 → 1" in lines[2]


def test_build_timeline_append_shifts_texts_and_music():
    r = ok(sample_recipe()).recipe
    current = Timeline(clips=[Clip("old", 0, 4, transition="crossfade")])
    new = build_timeline(r, REFS, current, mode=APPEND)
    assert [c.media_id for c in new.clips] == ["old", "m-video", "m-photo"]
    assert new.clips[0].transition == "cut"
    assert new.overlays[0].start == pytest.approx(4.0) and new.music[0].start == pytest.approx(4.0)


def test_clean_text():
    assert clean_text("a\nb", 10) == "a b" and clean_text("a\n\n\n\nb", 10, multiline=True) == "a\n\nb"
    assert clean_text(5, 10) == "" and clean_text("x" * 20, 5) == "xxxxx"
    assert clean_text("বাংলা লেখা", 50) == "বাংলা লেখা"
