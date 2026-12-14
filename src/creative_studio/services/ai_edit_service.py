"""AI-assisted editing: selected footage → AI edit proposal → review → apply.

1. :meth:`AIEditService.prepare` builds the request for the selected footage (nothing
   is sent). The caller shows it in the consent dialog and, after approval, calls
   :meth:`send` — the same privacy path as every AI request (``AIService``).
2. :meth:`parse` validates the answer (``core.recipe``): structured data only, every
   value checked against the selected footage.
3. The user accepts, rejects or edits each suggestion; :meth:`preview` shows the
   resulting timeline figures, :meth:`apply` re-validates the edited recipe and replaces
   the timeline in **one undo step**. Accepted footage categories go to the library.

Nothing is applied automatically. The render engine is unchanged: it renders the
applied timeline like any manual edit, so no AI output ever reaches FFmpeg directly.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from creative_studio.ai.consent import PreparedRequest
from creative_studio.ai.edit_prompt import build_recipe_prompt
from creative_studio.core.media import MediaStatus, MediaType
from creative_studio.core.overlays import TextStyle
from creative_studio.core.recipe import (
    REPLACE,
    RECIPE_SCHEMA,
    RECIPE_SCHEMA_NAME,
    EditRecipe,
    FootageRef,
    RecipeResult,
    build_timeline,
    describe_changes,
    parse_recipe,
    revalidate,
)
from creative_studio.core.timeline import Timeline
from creative_studio.errors import EditError
from creative_studio.services.ai_service import AIService
from creative_studio.services.jobs import JobSnapshot
from creative_studio.services.media_library import MediaLibraryService
from creative_studio.services.project_service import ProjectService
from creative_studio.services.timeline_service import TimelineService

log = logging.getLogger(__name__)

TASK_ID = "edit_recipe"
MAX_FOOTAGE = 60


@dataclass
class EditSession:
    """One AI edit conversation: the footage, the goal and the proposals so far."""

    media_ids: list[str]
    goal: str = ""
    target_seconds: float = 0.0
    file_names: bool = False
    stills: bool = True
    refs: list[FootageRef] = field(default_factory=list)     # as sent (``seen`` = image included)
    result: RecipeResult | None = None                        # the current proposal
    revisions: int = 0


class AIEditService:
    def __init__(self, ai: AIService, projects: ProjectService, timeline: TimelineService,
                 media: MediaLibraryService, styles: Callable[[], list[TextStyle]] = lambda: []) -> None:
        self._ai = ai
        self._projects = projects
        self._timeline = timeline
        self._media = media
        self._styles = styles

    # ------------------------------------------------------------ footage
    def usable_media(self, media_ids: list[str] | None = None) -> list:
        """Library items that can be used (present, known type), in library order."""
        with self._projects.lock:
            project = self._projects.project
            items = list(project.media) if project else []
        wanted = set(media_ids) if media_ids is not None else None
        return [m for m in items if (wanted is None or m.id in wanted) and m.status is not MediaStatus.MISSING
                and (m.media_type is MediaType.IMAGE or (m.info.duration or 0) > 0)]

    def footage_refs(self, media_ids: list[str], seen: set[str] = frozenset()) -> list[FootageRef]:
        refs = []
        for i, item in enumerate(self.usable_media(media_ids)[:MAX_FOOTAGE]):
            ref = f"F{i + 1}"
            refs.append(FootageRef(ref, item.id, item.filename, item.media_type,
                                   None if item.media_type is MediaType.IMAGE else item.info.duration,
                                   item.info.width, item.info.height, item.info.has_audio, ref in seen))
        return refs

    # ------------------------------------------------------------ request
    def prepare(self, session: EditSession, *, previous: EditRecipe | None = None, feedback: str = "",
                provider_id: str | None = None, model: str | None = None) -> JobSnapshot:
        """Build the request (job; result: PreparedRequest). Fills ``session.refs``."""
        if not self._projects.is_open:
            raise EditError("no project", user_message="Open or create a project first.")
        refs = self.footage_refs(session.media_ids)
        if not any(r.visual for r in refs):
            raise EditError("no visual footage", user_message="Select at least one video or photo for the AI edit "
                                                              "(missing files cannot be used).")
        with self._projects.lock:
            output = self._projects.project.settings.output.describe()
        stills = []
        if session.stills:
            for r in refs:
                if r.visual:
                    time = 0.0 if r.media_type is MediaType.IMAGE else max(0.0, (r.duration or 0.0) / 2)
                    kind = "photo" if r.media_type is MediaType.IMAGE else f"video, frame at {time:.1f} s"
                    stills.append((r.ref, r.media_id, time, f"{r.ref} ({kind})"))

        def build(made: set[str]) -> tuple[str, str, list[str]]:
            session.refs = self.footage_refs(session.media_ids, made)
            system, text = build_recipe_prompt(session.refs, session.goal, target_seconds=session.target_seconds,
                                               output=output, file_names=session.file_names,
                                               previous=previous, feedback=feedback)
            included = []
            if session.goal.strip():
                included.append("Your goal and notes")
            included.append(f"List of {len(refs)} selected footage item(s): type, length, size, sound"
                            + (", file names (no folders)" if session.file_names else " (no file names)"))
            included.append("Output format of the project")
            if previous is not None:
                included.append("The previous proposal with your decisions and edits"
                                + (" and your feedback" if feedback.strip() else ""))
            return system, text, included

        import json
        return self._ai.prepare_structured(TASK_ID, build, stills=stills,
                                           schema_json=json.dumps(RECIPE_SCHEMA, ensure_ascii=False),
                                           schema_name=RECIPE_SCHEMA_NAME, provider_id=provider_id, model=model)

    def send(self, prepared: PreparedRequest, approved_digest: str) -> JobSnapshot:
        return self._ai.send(prepared, approved_digest)

    def parse(self, session: EditSession, answer_text: str, *, truncated: bool = False) -> RecipeResult:
        result = parse_recipe(answer_text, session.refs)
        if truncated:
            result.errors.insert(0, "The answer was cut off at the length limit, so the recipe is incomplete. "
                                    "Raise “Max answer length” in AI Providers and request a revision.")
            if result.recipe is None:
                result.errors = result.errors[:1]
        session.result = result
        log.info("AI edit proposal: %s clip(s), %s text(s), %d warning(s), %d error(s)",
                 len(result.recipe.sequence) if result.recipe else 0, len(result.recipe.texts) if result.recipe else 0,
                 len(result.warnings), len(result.errors))
        return result

    # ------------------------------------------------------------ apply
    def check(self, session: EditSession, recipe: EditRecipe) -> RecipeResult:
        """Validate the user's edited recipe (no changes are made)."""
        return revalidate(recipe, session.refs)

    def preview(self, session: EditSession, recipe: EditRecipe, mode: str = REPLACE) -> tuple[Timeline, list[str]]:
        """The timeline the accepted suggestions would produce, and a summary of changes."""
        result = self.check(session, recipe)
        if not result.ok:
            raise EditError("invalid recipe", user_message="\n".join(result.errors))
        before = self._timeline.timeline_copy()
        after = build_timeline(result.recipe, session.refs, before, mode=mode, styles=self._styles())
        return after, describe_changes(before, after)

    def apply(self, session: EditSession, recipe: EditRecipe, mode: str = REPLACE) -> list[str]:
        """Re-validate and apply the accepted suggestions (one undo step). Returns the summary."""
        after, changes = self.preview(session, recipe, mode)
        self._timeline.replace_timeline(after, "Apply AI Edit")     # checks the media still exist
        result = self.check(session, recipe)
        by_ref = {r.ref: r for r in session.refs}
        for note in result.recipe.footage:
            if note.accepted and note.ref in by_ref:
                self._media.set_category([by_ref[note.ref].media_id], note.category)
        log.info("AI edit applied (%s): %s", mode, "; ".join(changes))
        return changes

