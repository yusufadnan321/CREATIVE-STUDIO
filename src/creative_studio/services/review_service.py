"""Review, approval and final export.

Workflow: choose an export format (a preset, or the project's own format) → make a
low-resolution preview → watch it in the app → approve it, or write change requests and
go back to editing → render the final video. When the "require approval" setting is on
(the default), the final render is refused unless the preview of *exactly the current
content in that format* was approved (see ``core.review``).

Also owns the export presets (built-in + the user's own) and records every final export
— completed, failed or cancelled — in the project's export history. Nothing is ever
published or uploaded anywhere.

Called from the GUI thread; the completion listener runs on render worker threads.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from creative_studio.core.export_presets import BUILTIN_PRESETS, ExportPreset
from creative_studio.core.output import OutputProfile
from creative_studio.core.review import ChangeRequest, ReviewState, ReviewStatus, content_fingerprint, now_iso
from creative_studio.errors import EditError, RenderError, StorageError
from creative_studio.services.jobs import JobSnapshot
from creative_studio.services.project_service import ProjectService
from creative_studio.services.render_service import (
    OUTCOME_CANCELLED,
    OUTCOME_COMPLETED,
    RenderRequest,
    RenderResult,
    RenderService,
)
from creative_studio.storage.export_history import (
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    ExportHistory,
    ExportRecord,
)
from creative_studio.storage.library_files import PresetStore
from creative_studio.storage.settings import AppSettings

log = logging.getLogger(__name__)

PROJECT_FORMAT = None            # "preset id" meaning: the project's own output settings
PROJECT_FORMAT_NAME = "Project format"


class ReviewService:
    def __init__(self, projects: ProjectService, render: RenderService, settings: Callable[[], AppSettings],
                 presets: PresetStore) -> None:
        self._projects = projects
        self._render = render
        self._settings = settings
        self._preset_store = presets
        self._user_presets = presets.load()
        self._listeners: list[Callable[[], None]] = []
        render.add_completion_listener(self._on_render_completed)

    def add_listener(self, listener: Callable[[], None]) -> None:
        """Called when presets or the review state change (may be a worker thread)."""
        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("Review listener failed")

    # ============================================================ presets
    def presets(self) -> list[ExportPreset]:
        return [replace(p) for p in (*BUILTIN_PRESETS, *self._user_presets)]

    def preset(self, preset_id: str | None) -> ExportPreset | None:
        return next((p for p in self.presets() if p.id == preset_id), None)

    def save_preset(self, preset: ExportPreset) -> ExportPreset:
        if preset.builtin or any(p.id == preset.id for p in BUILTIN_PRESETS):
            raise StorageError("built-in preset", user_message="Built-in presets cannot be changed; "
                                                               "duplicate it and change the copy.")
        others = [p for p in self._user_presets if p.id != preset.id]
        index = next((i for i, p in enumerate(self._user_presets) if p.id == preset.id), len(others))
        updated = others[:index] + [replace(preset)] + others[index:]
        self._preset_store.save(updated)
        self._user_presets = updated
        self._notify()
        return replace(preset)

    def delete_preset(self, preset_id: str) -> None:
        if any(p.id == preset_id for p in BUILTIN_PRESETS):
            raise StorageError("built-in preset", user_message="Built-in presets cannot be deleted.")
        remaining = [p for p in self._user_presets if p.id != preset_id]
        if len(remaining) != len(self._user_presets):
            self._preset_store.save(remaining)
            self._user_presets = remaining
            self._notify()

    def profile_for(self, preset_id: str | None) -> OutputProfile:
        """The output format of a preset, or the project's own format (``PROJECT_FORMAT``)."""
        if preset_id is not PROJECT_FORMAT:
            preset = self.preset(preset_id)
            if preset is not None:
                return preset.profile()
        with self._projects.lock:
            project = self._require()
            return OutputProfile.from_dict(project.settings.output.to_dict())

    def format_name(self, preset_id: str | None) -> str:
        preset = self.preset(preset_id) if preset_id is not PROJECT_FORMAT else None
        return preset.name if preset else PROJECT_FORMAT_NAME

    # ======================================================= review state
    @property
    def approval_required(self) -> bool:
        return bool(self._settings().require_approval)

    def fingerprint(self, preset_id: str | None) -> str:
        profile = self.profile_for(preset_id)
        with self._projects.lock:
            project = self._require()
            used = project.timeline.media_ids()
            media = [{"id": m.id, "path": m.path, "fingerprint": m.fingerprint}
                     for m in project.media if m.id in used]
            return content_fingerprint(project.timeline.to_dict(), profile.to_dict(), media)

    def state(self) -> ReviewState:
        with self._projects.lock:
            return copy.deepcopy(self._require().review)

    def status(self, preset_id: str | None) -> ReviewStatus:
        return self.state().status(self.fingerprint(preset_id))

    def preview_file(self) -> Path | None:
        """The latest preview, if its file still exists."""
        recorded = self.state().preview_file
        return Path(recorded) if recorded and Path(recorded).is_file() else None

    def make_preview(self, preset_id: str | None) -> JobSnapshot:
        profile = self.profile_for(preset_id)
        return self._render.preview(profile, fingerprint=self.fingerprint(preset_id))

    def approve(self, preset_id: str | None) -> None:
        """Approve the current preview for final export (only if it shows the current content)."""
        current = self.fingerprint(preset_id)
        status = self.state().status(current)
        if status not in (ReviewStatus.AWAITING_APPROVAL, ReviewStatus.CHANGES_REQUESTED, ReviewStatus.APPROVED):
            raise EditError(f"cannot approve in state {status.value}",
                            user_message="Make a preview of the current project in this format and watch it "
                                         "before approving.")

        def change(review: ReviewState) -> None:
            review.approved_fingerprint = current
            review.approved_at = now_iso()
            review.changes_requested_fingerprint = None
        self._projects.update_review(change)
        log.info("Preview approved for final export (%s)", self.format_name(preset_id))
        self._notify()

    def request_changes(self, text: str) -> ChangeRequest:
        """Record a change request and withdraw any approval of the previewed version."""
        request = ChangeRequest(text)
        if not request.text:
            raise EditError("empty change request", user_message="Describe the change you want.")

        def change(review: ReviewState) -> None:
            review.change_requests.append(request)
            review.changes_requested_fingerprint = review.preview_fingerprint
            review.approved_fingerprint = None
            review.approved_at = None
        self._projects.update_review(change)
        self._notify()
        return request

    def set_resolved(self, request_id: str, resolved: bool = True) -> None:
        def change(review: ReviewState) -> None:
            for r in review.change_requests:
                if r.id == request_id:
                    r.resolved = resolved
        self._projects.update_review(change)
        self._notify()

    def remove_request(self, request_id: str) -> None:
        def change(review: ReviewState) -> None:
            review.change_requests = [r for r in review.change_requests if r.id != request_id]
        self._projects.update_review(change)
        self._notify()

    # ======================================================== final export
    def final_blocker(self, preset_id: str | None) -> str:
        """Why the final render is not allowed right now ("" = allowed)."""
        if not self.approval_required:
            return ""
        status = self.status(preset_id)
        if status is ReviewStatus.APPROVED:
            return ""
        return {
            ReviewStatus.NO_PREVIEW: "Make a preview and approve it first (approval is required — see "
                                     "Tools → Settings).",
            ReviewStatus.PREVIEW_OUTDATED: "The project changed after the last preview. Make a new preview "
                                           "and approve it.",
            ReviewStatus.AWAITING_APPROVAL: "Watch the preview and approve it first.",
            ReviewStatus.CHANGES_REQUESTED: "Changes were requested for this version. Edit the project and "
                                            "make a new preview, or approve it if it is fine after all.",
        }[status]

    def render_final(self, request: RenderRequest, preset_id: str | None) -> JobSnapshot:
        """Start the final export in the chosen format. Refused without approval when required."""
        blocker = self.final_blocker(preset_id)
        if blocker:
            raise RenderError("final export not approved", user_message=blocker)
        approved = self.status(preset_id) is ReviewStatus.APPROVED
        request = replace(request, profile=self.profile_for(preset_id), preset=self.format_name(preset_id),
                          fingerprint=self.fingerprint(preset_id), approved=approved, preview=False)
        return self._render.export(request)

    def history(self) -> ExportHistory | None:
        folder = self._projects.folder
        return ExportHistory(folder) if folder is not None else None

    # ============================================================ internals
    def _require(self):
        project = self._projects.project
        if project is None:
            raise EditError("no project open", user_message="Open or create a project first.")
        return project

    def _on_render_completed(self, request: RenderRequest, result: RenderResult | None, outcome: str,
                             message: str) -> None:
        if request.preview:
            if outcome == OUTCOME_COMPLETED and result is not None and request.fingerprint:
                self._record_preview(request, result)
            return
        self._record_export(request, result, outcome, message)

    def _record_preview(self, request: RenderRequest, result: RenderResult) -> None:
        profile = request.profile

        def change(review: ReviewState) -> None:
            review.preview_fingerprint = request.fingerprint
            review.preview_file = str(result.output)
            review.preview_at = now_iso()
            review.preview_format = profile.describe() if profile else ""
            review.preview_duration = result.duration
            review.preview_width, review.preview_height = result.width, result.height
            review.preview_fps = result.fps
        try:
            self._projects.update_review(change)
        except Exception:                   # project closed meanwhile
            log.info("Preview finished after the project was closed; not recorded")
            return
        self._render.remove_previews(keep=result.output)
        self._notify()

    def _record_export(self, request: RenderRequest, result: RenderResult | None, outcome: str,
                       message: str) -> None:
        history = self.history()
        if history is None:
            return
        profile = request.profile
        status = STATUS_COMPLETED if outcome == OUTCOME_COMPLETED else \
            STATUS_CANCELLED if outcome == OUTCOME_CANCELLED else STATUS_FAILED
        record = ExportRecord(
            status=status, output=str(request.output), preset=request.preset or PROJECT_FORMAT_NAME,
            width=result.width if result else (profile.width if profile else 0),
            height=result.height if result else (profile.height if profile else 0),
            fps=result.fps if result else (profile.fps if profile else 0.0),
            quality=request.quality, encoder=result.encoder if result else (request.encoder or ""),
            duration=result.duration if result else 0.0, size_bytes=result.size_bytes if result else 0,
            elapsed=result.elapsed if result else 0.0, approved=request.approved,
            message="" if status == STATUS_COMPLETED else message)
        try:
            history.add(record)
        except StorageError:
            log.exception("Could not write the export history")
        self._notify()
