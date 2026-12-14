"""The prompt for an AI edit proposal (a structured editing recipe).

Pure: the exact text is shown to the user before anything is sent. The footage list
names each selected item by reference (F1, F2…) with its type, length and size; file
names only when the user allowed them; still images are labelled with the same
references so the model can match them.
"""

from __future__ import annotations

import json

from creative_studio.core.media import MediaType
from creative_studio.core.recipe import (
    CATEGORIES,
    MAX_CROSSFADE,
    MAX_IMAGE_SECONDS,
    RECIPE_SCHEMA,
    EditRecipe,
    FootageRef,
)

RECIPE_RULES = (
    "You are an assistant inside a desktop video editor. You propose an edit; the person reviews every "
    "suggestion and decides. Answer ONLY with one JSON object that follows the given schema — no code, no "
    "commands, no FFmpeg options, no file paths. Use only the footage references listed (F1, F2, …). You cannot "
    "create, generate or alter pictures or sound: you can only choose, order and trim the listed footage, suggest "
    "text overlays and choose music from the listed audio. Describe footage ONLY from the images provided; if "
    "there is no image of a piece of footage, set \"seen\" to false, leave \"description\" empty and do not guess "
    "what it shows. Never claim the footage shows something you cannot see. Write text overlays and notes in the "
    "language of the person's notes (for example Bangla or English).")


def _seconds(value: float | None) -> str:
    return "unknown length" if value is None else f"{value:.1f} s"


def footage_lines(refs: list[FootageRef], *, file_names: bool) -> list[str]:
    lines = []
    for r in refs:
        kind = {MediaType.VIDEO: "video", MediaType.IMAGE: "photo", MediaType.AUDIO: "audio (music)"}[r.media_type]
        parts = [kind]
        if r.media_type is not MediaType.IMAGE:
            parts.append(_seconds(r.duration))
        if r.width and r.height:
            parts.append(f"{r.width}×{r.height}" + (" (vertical)" if r.height > r.width else ""))
        if r.media_type is MediaType.VIDEO:
            parts.append("has sound" if r.has_audio else "no sound")
        if r.visual:
            parts.append("image attached" if r.seen else "no image attached")
        name = f" “{r.filename}”" if file_names else ""
        lines.append(f"  {r.ref}{name}: " + ", ".join(parts))
    return lines


def build_recipe_prompt(refs: list[FootageRef], goal: str, *, target_seconds: float = 0.0,
                        output: str = "", file_names: bool = False,
                        previous: EditRecipe | None = None, feedback: str = "") -> tuple[str, str]:
    """(system, text) for the editing-recipe request."""
    parts = ["Task: Describe and categorise the selected footage, then propose an edit of it as an editing "
             "recipe: the clip order, the part of each clip to use (source_start/source_end in seconds) with an "
             "opening and a closing scene, transitions (cut, or crossfade of 0.2–"
             f"{MAX_CROSSFADE:g} s), text overlays and captions with their timing, and the timing of background "
             "music if music is listed. Explain each choice briefly in \"reason\"."]
    if goal.strip():
        parts.append(f"The person's goal and notes:\n{goal.strip()}")
    if target_seconds > 0:
        parts.append(f"Aim for a finished video of about {target_seconds:g} seconds.")
    if output:
        parts.append(f"Output format: {output}.")
    parts.append("Selected footage:\n" + "\n".join(footage_lines(refs, file_names=file_names)))
    parts.append("Rules for the recipe: use each video's real length (source_end ≤ its length); for photos "
                 f"source_start is 0 and source_end is how long it is shown (1–{MAX_IMAGE_SECONDS:g} s); text "
                 "start times are seconds from the start of the finished video; keep captions short; music volume "
                 "1 = unchanged; categories must be one of: " + ", ".join(CATEGORIES) + ".")
    if previous is not None:
        parts.append("Your previous proposal, with the person's decisions (\"accepted\": false = rejected) and their "
                     "own changes:\n" + json.dumps(previous.to_dict(decisions=True), ensure_ascii=False, indent=1))
        parts.append("Revise the proposal. The person's feedback:\n" + (feedback.strip() or "(no comment)"))
    parts.append("JSON schema of the answer:\n" + json.dumps(RECIPE_SCHEMA, ensure_ascii=False))
    return RECIPE_RULES, "\n\n".join(parts)
