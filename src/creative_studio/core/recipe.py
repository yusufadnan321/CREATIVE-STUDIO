"""AI editing recipes: a structured, validated proposal for an edit.

An AI provider answers an "AI Edit" request with JSON that must match
:data:`RECIPE_SCHEMA`. The answer is **data, never code**: it can only name footage
the user selected (by reference ``F1``, ``F2``…), give numbers (seconds, volumes) and
choose from fixed lists (roles, transitions, text styles, categories), plus plain text
for captions and notes. :func:`parse_recipe` / :func:`validate_recipe` check every
value — unknown references, wrong types, impossible times, non-finite numbers,
over-long text, control characters — and either fix it (with a warning) or drop it
(with a warning). Nothing in a recipe is ever passed to FFmpeg: :func:`build_timeline`
turns the *accepted* items into ordinary timeline objects (clips, text overlays, a
music clip), which the existing render engine translates into its own safe FFmpeg
arguments like any manual edit.

The AI cannot add visual content: a recipe can only arrange and trim the user's own
footage and add text the user reviews. Footage descriptions are marked as *not seen*
when no still image of that footage was sent.

Pure data + logic: no Qt, no I/O.
"""

from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from creative_studio.core.audio import MAX_FADE, MusicClip
from creative_studio.core.media import MediaType
from creative_studio.core.overlays import BUILTIN_STYLES, TextStyle, text_overlay
from creative_studio.core.timeline import (
    MIN_CLIP_DURATION,
    TRANSITION_CROSSFADE,
    TRANSITION_CUT,
    Clip,
    Timeline,
    clamp_range,
)

RECIPE_VERSION = 1
ROLES = ("opening", "middle", "closing")
TEXT_STYLES = ("Title", "Subtitle", "Caption", "Lower third")
CATEGORIES = ("people", "place / scenery", "product", "food", "activity", "event", "detail / close-up",
              "text / graphic", "other")
RECIPE_TRANSITIONS = (TRANSITION_CUT, TRANSITION_CROSSFADE)
MAX_RECIPE_CHARS = 200_000          # longer answers are refused
MAX_SEQUENCE = 60
MAX_TEXTS = 40
MAX_TEXT_CHARS = 200
MAX_NOTE_CHARS = 600
MAX_CROSSFADE = 2.0
MAX_IMAGE_SECONDS = 30.0
MAX_MUSIC_VOLUME = 1.5
MAX_VIDEO_SECONDS = 3600.0
REPLACE, APPEND = "replace", "append"
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")
_REF = re.compile(r"^F([1-9][0-9]{0,2})$")


# ----------------------------------------------------------------- schema
def _obj(properties: dict[str, Any]) -> dict[str, Any]:
    """An object schema in the strict form the providers' structured outputs accept:
    every property required, nothing else allowed."""
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


_STR = {"type": "string"}
_NUM = {"type": "number"}
RECIPE_SCHEMA: dict[str, Any] = _obj({
    "summary": {"type": "string", "description": "One or two sentences: the idea of the edit."},
    "footage": {"type": "array", "description": "One entry per selected footage reference.", "items": _obj({
        "ref": {"type": "string", "description": "Footage reference such as F1."},
        "description": {"type": "string", "description": "What the still image shows; empty if no image."},
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "seen": {"type": "boolean", "description": "true only if an image of this footage was provided."},
        "suggested_use": _STR})},
    "sequence": {"type": "array", "description": "Clips in playback order.", "items": _obj({
        "ref": _STR,
        "source_start": {"type": "number", "description": "Seconds into the footage (0 for photos)."},
        "source_end": {"type": "number", "description": "Seconds into the footage; for photos the display time."},
        "role": {"type": "string", "enum": list(ROLES)},
        "transition_to_next": {"type": "string", "enum": list(RECIPE_TRANSITIONS)},
        "transition_seconds": {"type": "number", "description": "Crossfade length (0.2–2), ignored for cuts."},
        "reason": _STR})},
    "texts": {"type": "array", "description": "Text overlays and captions.", "items": _obj({
        "text": _STR,
        "start": {"type": "number", "description": "Seconds from the start of the finished video."},
        "duration": _NUM,
        "style": {"type": "string", "enum": list(TEXT_STYLES)},
        "reason": _STR})},
    "music": {"type": "array", "description": "At most one background music suggestion (empty for none).",
              "items": _obj({
                  "ref": _STR,
                  "start": {"type": "number", "description": "Seconds from the start of the finished video."},
                  "source_start": {"type": "number", "description": "Seconds into the music file."},
                  "volume": {"type": "number", "description": "0.1–1.5 (1 = unchanged)."},
                  "fade_in": _NUM, "fade_out": _NUM, "reason": _STR})},
    "notes": {"type": "string", "description": "Anything the person should know or check."},
})
RECIPE_SCHEMA_NAME = "editing_recipe"


# ------------------------------------------------------------------ data
@dataclass(frozen=True)
class FootageRef:
    """A piece of footage the user selected, as the AI sees it."""

    ref: str                    # "F1", "F2", …
    media_id: str
    filename: str
    media_type: MediaType
    duration: float | None      # None for photos
    width: int | None = None
    height: int | None = None
    has_audio: bool = False
    seen: bool = False          # a still image of it was sent with the request

    @property
    def visual(self) -> bool:
        return self.media_type in (MediaType.VIDEO, MediaType.IMAGE)


@dataclass
class FootageNote:
    ref: str
    description: str = ""
    category: str = "other"
    seen: bool = False
    suggested_use: str = ""
    accepted: bool = False          # apply the category to the media library


@dataclass
class SequenceItem:
    ref: str
    source_start: float
    source_end: float
    role: str = "middle"
    transition: str = TRANSITION_CUT
    transition_seconds: float = 0.5
    reason: str = ""
    accepted: bool = True

    @property
    def duration(self) -> float:
        return self.source_end - self.source_start


@dataclass
class TextSuggestion:
    text: str
    start: float
    duration: float
    style: str = "Caption"
    reason: str = ""
    accepted: bool = True


@dataclass
class MusicSuggestion:
    ref: str
    start: float = 0.0
    source_start: float = 0.0
    volume: float = 0.8
    fade_in: float = 1.0
    fade_out: float = 2.0
    reason: str = ""
    accepted: bool = True


@dataclass
class EditRecipe:
    summary: str = ""
    footage: list[FootageNote] = field(default_factory=list)
    sequence: list[SequenceItem] = field(default_factory=list)
    texts: list[TextSuggestion] = field(default_factory=list)
    music: list[MusicSuggestion] = field(default_factory=list)
    notes: str = ""

    def to_dict(self, *, decisions: bool = False) -> dict[str, Any]:
        """The recipe as JSON data (``decisions`` adds the user's accept/reject marks)."""
        data = {"version": RECIPE_VERSION, "summary": self.summary, "notes": self.notes}
        for name in ("footage", "sequence", "texts", "music"):
            items = []
            for item in getattr(self, name):
                d = asdict(item)
                if not decisions:
                    d.pop("accepted")
                if name == "sequence":
                    d["transition_to_next"] = d.pop("transition")
                items.append(d)
            data[name] = items
        return data

    def accepted_sequence(self) -> list[SequenceItem]:
        return [s for s in self.sequence if s.accepted]


@dataclass
class RecipeResult:
    recipe: EditRecipe | None
    errors: list[str] = field(default_factory=list)      # the recipe cannot be used
    warnings: list[str] = field(default_factory=list)    # something was fixed or dropped

    @property
    def ok(self) -> bool:
        return self.recipe is not None and not self.errors


# ---------------------------------------------------------------- helpers
def clean_text(value: Any, limit: int, *, multiline: bool = False) -> str:
    """Plain text only: control and direction-override characters removed, length capped."""
    text = value if isinstance(value, str) else ""
    if multiline:
        text = "\n".join(_CONTROL.sub("", line).strip() for line in text.replace("\r", "").split("\n"))
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    else:
        text = _CONTROL.sub("", text.replace("\n", " ").replace("\r", " ")).strip()
    return text[:limit]


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def extract_json(text: str) -> Any:
    """The JSON object in a model answer (tolerates ```json fences or a short preamble).
    Raises ValueError with a user-safe message."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("The answer was empty.")
    if len(text) > MAX_RECIPE_CHARS:
        raise ValueError("The answer is too long to be a valid editing recipe.")
    body = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", body, re.S)
    if fence:
        body = fence.group(1)
    elif not body.startswith("{"):
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("The answer does not contain an editing recipe (no JSON object found).")
        body = body[start:end + 1]

    def no_constants(name: str) -> Any:
        raise ValueError(f"invalid number {name}")
    try:
        return json.loads(body, parse_constant=no_constants)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"The editing recipe is not valid JSON ({str(exc)[:120]}).") from None


# ---------------------------------------------------------------- validation
class _Checker:
    def __init__(self, refs: list[FootageRef]) -> None:
        self.refs = {r.ref: r for r in refs}
        self.warnings: list[str] = []

    def warn(self, text: str) -> None:
        if text not in self.warnings and len(self.warnings) < 200:
            self.warnings.append(text)

    def ref(self, value: Any, where: str, *, kinds: tuple[MediaType, ...]) -> FootageRef | None:
        name = value.strip().upper() if isinstance(value, str) else ""
        if not _REF.match(name) or name not in self.refs:
            self.warn(f"{where}: refers to footage “{clean_text(value, 20)}” that you did not select — dropped.")
            return None
        footage = self.refs[name]
        if footage.media_type not in kinds:
            kind = "audio" if footage.media_type is MediaType.AUDIO else footage.media_type.value
            self.warn(f"{where}: {name} ({footage.filename}) is {kind} and cannot be used there — dropped.")
            return None
        return footage

    def items(self, data: dict[str, Any], name: str, limit: int) -> list[dict[str, Any]]:
        value = data.get(name, [])
        if not isinstance(value, list):
            self.warn(f"“{name}” is not a list — ignored.")
            return []
        if len(value) > limit:
            self.warn(f"Only the first {limit} entries of “{name}” are used.")
        good = []
        for i, item in enumerate(value[:limit]):
            if isinstance(item, dict):
                good.append(item)
            else:
                self.warn(f"{name} #{i + 1} is not an object — dropped.")
        return good


def validate_recipe(data: Any, refs: list[FootageRef], *, decisions: bool = False) -> RecipeResult:
    """Check structured recipe data (already decoded JSON) against the selected footage.

    ``decisions``: read the user's accept marks (only for recipes the app itself wrote;
    an AI answer can never pre-accept anything)."""

    def accepted(item: dict[str, Any], default: bool) -> bool:
        value = item.get("accepted") if decisions else None
        return value if isinstance(value, bool) else default

    if not isinstance(data, dict):
        return RecipeResult(None, ["The editing recipe is not a JSON object."])
    c = _Checker(refs)
    unknown = sorted(set(data) - set(RECIPE_SCHEMA["properties"]) - {"version"})
    if unknown:
        c.warn("Ignored unknown fields: " + ", ".join(clean_text(u, 30) for u in unknown[:10]) + ".")
    recipe = EditRecipe(summary=clean_text(data.get("summary"), MAX_NOTE_CHARS, multiline=True),
                        notes=clean_text(data.get("notes"), MAX_NOTE_CHARS, multiline=True))

    seen_notes: set[str] = set()
    for i, item in enumerate(c.items(data, "footage", 200)):
        footage = c.ref(item.get("ref"), f"Footage note #{i + 1}",
                        kinds=(MediaType.VIDEO, MediaType.IMAGE, MediaType.AUDIO))
        if footage is None or footage.ref in seen_notes:
            continue
        seen_notes.add(footage.ref)
        category = item.get("category") if item.get("category") in CATEGORIES else "other"
        description = clean_text(item.get("description"), MAX_NOTE_CHARS, multiline=True)
        if not footage.seen and footage.visual and description:
            c.warn(f"{footage.ref} ({footage.filename}): no image of it was sent, so its description is a guess "
                   "from the file information only.")
        recipe.footage.append(FootageNote(footage.ref, description, category, footage.seen,
                                          clean_text(item.get("suggested_use"), MAX_NOTE_CHARS),
                                          accepted(item, False)))

    for i, item in enumerate(c.items(data, "sequence", MAX_SEQUENCE)):
        where = f"Sequence clip #{i + 1}"
        footage = c.ref(item.get("ref"), where, kinds=(MediaType.VIDEO, MediaType.IMAGE))
        if footage is None:
            continue
        start, end = _number(item.get("source_start")), _number(item.get("source_end"))
        if start is None or end is None:
            c.warn(f"{where}: start/end are not valid numbers — dropped.")
            continue
        if footage.media_type is MediaType.IMAGE:
            length = min(max(end - start, 0.5), MAX_IMAGE_SECONDS)
            if abs(length - (end - start)) > 0.01:
                c.warn(f"{where}: photo shown for {length:g} s (allowed 0.5–{MAX_IMAGE_SECONDS:g} s).")
            start, end = 0.0, length
        else:
            fixed = clamp_range(footage.media_type, footage.duration, start, max(end, start))
            if abs(fixed[0] - start) > 0.05 or abs(fixed[1] - end) > 0.05:
                c.warn(f"{where}: {footage.ref} is {footage.duration or 0:.1f} s long; the range "
                       f"{start:.1f}–{end:.1f} s was corrected to {fixed[0]:.1f}–{fixed[1]:.1f} s.")
            start, end = fixed
        transition = item.get("transition_to_next")
        if transition not in RECIPE_TRANSITIONS:
            if transition is not None:
                c.warn(f"{where}: unknown transition “{clean_text(transition, 30)}” — a cut is used.")
            transition = TRANSITION_CUT
        seconds = _number(item.get("transition_seconds"))
        seconds = 0.5 if seconds is None else seconds
        if transition == TRANSITION_CROSSFADE and not 0.2 <= seconds <= MAX_CROSSFADE:
            c.warn(f"{where}: crossfade of {seconds:g} s changed to the allowed 0.2–{MAX_CROSSFADE:g} s.")
        seconds = round(min(max(seconds, 0.2), MAX_CROSSFADE), 3)
        role = item.get("role") if item.get("role") in ROLES else "middle"
        recipe.sequence.append(SequenceItem(footage.ref, round(start, 3), round(end, 3), role, transition, seconds,
                                            clean_text(item.get("reason"), MAX_NOTE_CHARS), accepted(item, True)))
    if recipe.sequence:
        recipe.sequence[-1].transition = TRANSITION_CUT          # nothing follows the last clip

    total = planned_duration(recipe.accepted_sequence()) or MAX_VIDEO_SECONDS
    for i, item in enumerate(c.items(data, "texts", MAX_TEXTS)):
        where = f"Text #{i + 1}"
        text = clean_text(item.get("text"), MAX_TEXT_CHARS, multiline=True)
        start, duration = _number(item.get("start")), _number(item.get("duration"))
        if not text or start is None or duration is None:
            c.warn(f"{where}: empty text or invalid timing — dropped.")
            continue
        if isinstance(item.get("text"), str) and len(item["text"].strip()) > MAX_TEXT_CHARS:
            c.warn(f"{where}: shortened to {MAX_TEXT_CHARS} characters.")
        start = max(start, 0.0)
        if start >= total:
            c.warn(f"{where}: starts after the end of the planned video — dropped.")
            continue
        duration = min(max(duration, 0.5), total - start)
        style = item.get("style") if item.get("style") in TEXT_STYLES else "Caption"
        recipe.texts.append(TextSuggestion(text, round(start, 3), round(duration, 3), style,
                                           clean_text(item.get("reason"), MAX_NOTE_CHARS), accepted(item, True)))

    music = c.items(data, "music", 3)
    if len(music) > 1:
        c.warn("Only the first music suggestion is used.")
    for item in music[:1]:
        footage = c.ref(item.get("ref"), "Music", kinds=(MediaType.AUDIO,))
        if footage is None:
            continue
        values = {k: _number(item.get(k)) for k in ("start", "source_start", "volume", "fade_in", "fade_out")}
        start = min(max(values["start"] or 0.0, 0.0), max(total - 1.0, 0.0))
        source = min(max(values["source_start"] or 0.0, 0.0), max((footage.duration or 0.0) - 1.0, 0.0))
        volume = 0.8 if values["volume"] is None else min(max(values["volume"], 0.1), MAX_MUSIC_VOLUME)
        fade_in = min(max(values["fade_in"] or 0.0, 0.0), 10.0)
        fade_out = min(max(values["fade_out"] or 0.0, 0.0), 10.0)
        recipe.music.append(MusicSuggestion(footage.ref, round(start, 3), round(source, 3), round(volume, 3),
                                            fade_in, fade_out, clean_text(item.get("reason"), MAX_NOTE_CHARS),
                                            accepted(item, True)))

    if not recipe.sequence:
        errors = ["The proposal contains no usable clips from your selected footage."]
    elif decisions and not recipe.accepted_sequence():
        errors = ["No clip is accepted. Tick at least one clip in the sequence, or reject the proposal."]
    else:
        errors = []
    return RecipeResult(recipe, errors, c.warnings)


def parse_recipe(text: str, refs: list[FootageRef]) -> RecipeResult:
    """Decode and validate a model answer."""
    try:
        data = extract_json(text)
    except ValueError as exc:
        return RecipeResult(None, [str(exc)])
    return validate_recipe(data, refs)


def revalidate(recipe: EditRecipe, refs: list[FootageRef]) -> RecipeResult:
    """Validate a recipe again after the user edited it, keeping the user's accept marks."""
    return validate_recipe(recipe.to_dict(decisions=True), refs, decisions=True)


# --------------------------------------------------------- recipe → timeline
def planned_duration(sequence: list[SequenceItem]) -> float:
    clips = [Clip("x", s.source_start, s.source_end, transition=s.transition, transition_duration=s.transition_seconds)
             for s in sequence]
    return Timeline(clips=clips).duration if clips else 0.0


def build_timeline(recipe: EditRecipe, refs: list[FootageRef], current: Timeline, *, mode: str = REPLACE,
                   styles: list[TextStyle] | None = None) -> Timeline:
    """A new timeline with the **accepted** suggestions applied (``current`` is not changed).

    ``replace``: the accepted clips, texts and music replace the current clips, text
    overlays and music (logos, images and shapes are kept). ``append``: clips go after
    the current clips; texts and music are shifted by the current length.
    """
    by_ref = {r.ref: r for r in refs}
    timeline = copy.deepcopy(current)
    sequence = [s for s in recipe.accepted_sequence() if s.ref in by_ref]
    offset = 0.0
    if mode == REPLACE:
        timeline.clips = []
        timeline.overlays = [o for o in timeline.overlays if o.kind != "text"]
        timeline.music = []
    else:
        if timeline.clips and sequence:
            last = timeline.clips[-1]
            last.transition = TRANSITION_CUT
        offset = timeline.duration
    for i, item in enumerate(sequence):
        footage = by_ref[item.ref]
        start, end = clamp_range(footage.media_type, footage.duration, item.source_start, item.source_end)
        if end - start < MIN_CLIP_DURATION:
            continue
        transition = item.transition if i < len(sequence) - 1 else TRANSITION_CUT
        timeline.clips.append(Clip(footage.media_id, start, end, transition=transition,
                                   transition_duration=item.transition_seconds))
    end_of_video = timeline.duration
    style_list = list(styles or []) or list(BUILTIN_STYLES)
    for text in recipe.texts:
        if not text.accepted:
            continue
        start = offset + text.start
        if start >= end_of_video:
            continue
        style = next((s for s in style_list if s.name == text.style),
                     next((s for s in BUILTIN_STYLES if s.name == text.style), BUILTIN_STYLES[0]))
        timeline.overlays.append(text_overlay(text.text, style, start, min(text.duration, end_of_video - start)))
    for music in recipe.music:
        footage = by_ref.get(music.ref)
        if not music.accepted or footage is None or footage.media_type is not MediaType.AUDIO:
            continue
        start = offset + music.start
        length = min((footage.duration or 0.0) - music.source_start, end_of_video - start)
        if length < 1.0:
            continue
        fade = min(MAX_FADE, length / 2)
        timeline.music.append(MusicClip(footage.media_id, start, music.source_start, music.source_start + length,
                                        music.volume, min(music.fade_in, fade), min(music.fade_out, fade)))
    return timeline


def describe_changes(before: Timeline, after: Timeline) -> list[str]:
    """Short lines for the confirmation before applying."""
    lines = [f"Video length: {before.duration:.1f} s → {after.duration:.1f} s",
             f"Clips: {len(before.clips)} → {len(after.clips)}",
             f"Text overlays: {sum(o.kind == 'text' for o in before.overlays)} → "
             f"{sum(o.kind == 'text' for o in after.overlays)}",
             f"Music clips: {len(before.music)} → {len(after.music)}",
             f"Crossfades: {sum(c.transition == TRANSITION_CROSSFADE for c in after.clips[:-1])}"]
    return lines
