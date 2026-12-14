"""AI tasks: what to ask for, and how the prompt is built from the project.

A task is data (name, instructions, which project information it suggests
including). New tasks are added with :func:`register_task`. The prompt contains only
what the user ticked; :func:`build_prompt` is pure, so the exact text can be shown
to the user before anything is sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# What the user may include (each one is shown and must be ticked).
INCLUDE_PROJECT = "project"        # project name, output format, length
INCLUDE_CLIPS = "clips"            # clip list: kind, length, transitions
INCLUDE_FILE_NAMES = "file_names"  # file names of clips and music (never folders)
INCLUDE_TEXT = "text"              # text overlays shown in the video
INCLUDE_NOTES = "notes"            # open change requests from the review
INCLUDE_FRAMES = "frames"          # one still image per clip (JPEG, small)
INCLUDE_LABELS = {
    INCLUDE_PROJECT: "Project name, output format and length",
    INCLUDE_CLIPS: "List of clips (type, length, transitions) and music timing",
    INCLUDE_FILE_NAMES: "File names of clips and music (no folders)",
    INCLUDE_TEXT: "Text shown in the video (overlays)",
    INCLUDE_NOTES: "Your open change requests",
    INCLUDE_FRAMES: "Still images: one small frame from each clip",
}

COMMON_RULES = ("You help a person edit their own video in a desktop video editor. Be concrete and brief. "
                "Answer in the language the person writes in (for example Bangla or English). Your answer is "
                "only a suggestion; the person decides what to use. Do not claim to have watched or heard "
                "anything beyond the information and images provided.")


@dataclass(frozen=True)
class AITask:
    id: str
    name: str
    description: str
    instructions: str
    includes: frozenset[str] = frozenset({INCLUDE_PROJECT, INCLUDE_CLIPS, INCLUDE_TEXT})
    line_results: bool = False       # one result per line (e.g. titles) → can be added as text
    text_style: str = "Title"        # style for "Add as Text"
    placeholder: str = ""
    assistant: bool = True           # listed in the AI Assistant (False: used by another window)


@dataclass
class ProjectSnapshot:
    """Plain facts about the project that a prompt may mention (built by the service)."""

    name: str = ""
    output: str = ""
    duration: float = 0.0
    clips: list[dict] = field(default_factory=list)      # index, kind, file, length, transition, start
    texts: list[dict] = field(default_factory=list)      # text, start, duration
    music: list[dict] = field(default_factory=list)      # file, start, length
    notes: list[str] = field(default_factory=list)


_TASKS: dict[str, AITask] = {}


def register_task(task: AITask) -> None:
    _TASKS[task.id] = task


def assistant_tasks() -> list[AITask]:
    return [t for t in _TASKS.values() if t.assistant]


def tasks() -> list[AITask]:
    return list(_TASKS.values())


def task(task_id: str) -> AITask:
    return _TASKS[task_id]


def _seconds(value: float) -> str:
    return f"{value:.1f} s"


def describe_project(snapshot: ProjectSnapshot, includes: set[str]) -> str:
    lines: list[str] = []
    if INCLUDE_PROJECT in includes:
        lines.append(f"Project: {snapshot.name}")
        lines.append(f"Output format: {snapshot.output}; total length {_seconds(snapshot.duration)}")
    if INCLUDE_CLIPS in includes and snapshot.clips:
        lines.append("Clips in order:")
        for c in snapshot.clips:
            name = f" \u201c{c['file']}\u201d" if INCLUDE_FILE_NAMES in includes and c.get("file") else ""
            transition = f", then {c['transition']} into the next clip" if c.get("transition") else ""
            lines.append(f"  {c['index']}. {c['kind']}{name}, at {_seconds(c['start'])}, "
                         f"length {_seconds(c['length'])}{transition}")
        for m in snapshot.music:
            name = f" \u201c{m['file']}\u201d" if INCLUDE_FILE_NAMES in includes and m.get("file") else ""
            lines.append(f"  Background music{name} from {_seconds(m['start'])}, length {_seconds(m['length'])}")
    if INCLUDE_TEXT in includes and snapshot.texts:
        lines.append("Text shown in the video:")
        for t in snapshot.texts:
            lines.append(f"  \u201c{t['text']}\u201d from {_seconds(t['start'])} for {_seconds(t['duration'])}")
    if INCLUDE_NOTES in includes and snapshot.notes:
        lines.append("Changes the person wants:")
        lines.extend(f"  - {note}" for note in snapshot.notes)
    return "\n".join(lines)


def build_prompt(t: AITask, user_text: str, snapshot: ProjectSnapshot, includes: set[str],
                 frame_labels: list[str] | None = None) -> tuple[str, str]:
    """(system, text) for a task. Only ticked information is included."""
    parts = [f"Task: {t.instructions}"]
    if user_text.strip():
        parts.append(f"The person's own notes:\n{user_text.strip()}")
    project = describe_project(snapshot, includes)
    if project:
        parts.append(f"About the video:\n{project}")
    if frame_labels:
        parts.append("Attached images, in order:\n" + "\n".join(f"  Image {i + 1}: {label}"
                                                                for i, label in enumerate(frame_labels)))
    if t.line_results:
        parts.append("Write each suggestion on its own line, without numbering or quotation marks.")
    return COMMON_RULES, "\n\n".join(parts)


for _t in (
    AITask("creative", "Creative suggestions", "Ideas to make the video more engaging.",
           "Suggest 5 creative ideas to make this video more engaging (story, hook, mood, visual touches).",
           placeholder="What is the video for? Who should watch it?"),
    AITask("structure", "Video structure suggestions", "A structure (hook, middle, ending) using the clips.",
           "Suggest a structure for this video: a strong opening hook, the middle and an ending with a call to "
           "action. Refer to the clips by their numbers and say which order and lengths you recommend.",
           placeholder="e.g. 30-second promo, ends with the shop's opening hours"),
    AITask("captions", "Caption writing", "Short on-screen captions or subtitles.",
           "Write short on-screen captions for this video, one per line, in the order they would appear. Keep "
           "each caption under 8 words.", line_results=True, text_style="Caption",
           placeholder="What should the captions say or explain?"),
    AITask("titles", "Title generation", "Title options for the video or its opening text.",
           "Suggest 8 short, catchy titles for this video.", line_results=True, text_style="Title",
           placeholder="Topic, tone or keywords"),
    AITask("scenes", "Scene descriptions", "Describe what each clip shows (best with still images).",
           "Describe what each clip shows, one short paragraph per clip, numbered like the clips. If images are "
           "attached, describe what you see in them; otherwise work only from the information given.",
           includes=frozenset({INCLUDE_CLIPS, INCLUDE_FRAMES}),
           placeholder="Anything the descriptions should focus on?"),
    AITask("editing", "Editing recommendations", "Pacing, trims, transitions and text placement.",
           "Give practical editing recommendations for this video: pacing, clip lengths, transitions, text "
           "timing and placement, and music. Refer to clips by number.",
           includes=frozenset({INCLUDE_PROJECT, INCLUDE_CLIPS, INCLUDE_TEXT, INCLUDE_NOTES}),
           placeholder="What are you unsure about?"),
    AITask("social", "Social media content ideas", "Post texts, hashtags and follow-up ideas.",
           "Suggest social media content for this video: 3 short post texts, a set of relevant hashtags and 3 "
           "ideas for follow-up posts. (The person publishes it themselves; nothing is posted automatically.)",
           placeholder="Audience, platform, tone"),
):
    register_task(_t)

# The AI Edit window's task (structured editing recipe; see ai.edit_prompt and core.recipe).
register_task(AITask(
    "edit_recipe", "AI edit proposal (editing recipe)",
    "Describe and categorise the selected footage and propose a complete edit as a structured recipe.",
    "Propose an edit of the selected footage as an editing recipe.", includes=frozenset(), assistant=False))
