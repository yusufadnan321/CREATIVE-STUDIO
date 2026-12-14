"""AI Edit: select footage, ask a provider for an edit proposal, review it, apply what
you accept.

Flow: tick footage (or start from the Media Library selection), describe the video,
*Review & Send…* → the exact request is shown in the consent dialog → after *Send*
the answer is validated and shown as a complete proposal (overview + checks, footage
descriptions and categories, sequence with durations and transitions, text overlays and
captions, music timing). Each suggestion can be accepted, rejected or changed. *Apply
Accepted…* re-validates, shows a summary (unless switched off in Settings) and replaces
or extends the timeline in one undo step. *Request Revision…* sends the proposal with
your decisions and feedback (after consent again). Manual editing is never blocked.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from creative_studio.ai.consent import PreparedRequest
from creative_studio.core.media import MediaType
from creative_studio.core.recipe import APPEND, REPLACE
from creative_studio.errors import CreativeStudioError
from creative_studio.services.ai_edit_service import TASK_ID, EditSession
from creative_studio.services.jobs import JobSnapshot, JobState
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.signals import AISignals, JobSignals, MediaSignals, ProjectSignals
from creative_studio.ui.widgets.ai_proposal_view import ProposalView

PREPARE, SEND = "prepare", "send"
KIND_LABEL = {MediaType.VIDEO: "video", MediaType.IMAGE: "photo", MediaType.AUDIO: "audio"}


class AIEditWindow(QWidget):
    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("aiEditWindow")
        self.setWindowTitle("AI Edit Assistant")
        self.resize(1100, 780)
        self.controller = controller
        self.context = controller.context
        self.edit = self.context.ai_edit
        self.ai = self.context.ai
        self.session: EditSession | None = None
        self._job_id: int | None = None
        self._phase: str | None = None
        self._revision: tuple | None = None          # (previous recipe, feedback) while a revision runs
        self.applied = False

        self.notice = QLabel(self)
        self.notice.setObjectName("aiEditNotice")
        self.notice.setWordWrap(True)
        self.setup_button = QPushButton("AI Providers…", self)
        self.setup_button.clicked.connect(controller.open_providers)

        self.footage = QListWidget(self)
        self.footage.setObjectName("footageList")
        self.footage.itemChanged.connect(lambda _i: self._sync())
        self.use_selection = QPushButton("Use Library Selection", self)
        self.use_selection.setObjectName("useSelectionButton")
        self.use_selection.clicked.connect(lambda: self.select_media(controller.library_selection()))
        self.select_all = QPushButton("All", self)
        self.select_all.clicked.connect(lambda: self._check_all(True))
        self.select_none = QPushButton("None", self)
        self.select_none.clicked.connect(lambda: self._check_all(False))

        self.goal = QPlainTextEdit(self)
        self.goal.setObjectName("goalEdit")
        self.goal.setPlaceholderText("What should the video be? e.g. “A 30-second promo for our café, friendly, "
                                     "end with the opening hours”")
        self.goal.setMaximumHeight(80)
        self.target = QSpinBox(self)
        self.target.setObjectName("targetBox")
        self.target.setRange(0, 3600)
        self.target.setSuffix(" s")
        self.target.setSpecialValueText("let the AI suggest")
        self.file_names = QCheckBox("Include file names (no folders)", self)
        self.file_names.setObjectName("includeFileNames")
        self.stills = QCheckBox("Include one small still image per video/photo (lets the AI describe them)", self)
        self.stills.setObjectName("includeStills")
        self.stills.setChecked(True)
        self.provider = QComboBox(self)
        self.provider.setObjectName("editProviderCombo")
        self.model = QLineEdit(self)
        self.model.setObjectName("editModelEdit")
        self.provider.currentIndexChanged.connect(self._provider_changed)

        self.send_button = QPushButton("Review && Send…", self)
        self.send_button.setObjectName("editSendButton")
        self.send_button.clicked.connect(self.review_and_send)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.setObjectName("editCancelButton")
        self.cancel_button.clicked.connect(self.cancel)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(140)
        self.status = QLabel(self)
        self.status.setObjectName("editStatus")
        self.status.setWordWrap(True)
        self.error = QLabel(self)
        self.error.setObjectName("editError")
        self.error.setWordWrap(True)
        self.error.setStyleSheet("QLabel { color: #e57373; }")

        self.proposal = ProposalView(self)
        self.proposal.changed.connect(self._sync)
        self.planned = QLabel(self)
        self.planned.setObjectName("plannedLength")
        self.mode = QComboBox(self)
        self.mode.setObjectName("applyMode")
        self.mode.addItem("Replace the timeline (clips, texts and music)", REPLACE)
        self.mode.addItem("Add after the current clips", APPEND)
        self.apply_button = QPushButton("Apply Accepted…", self)
        self.apply_button.setObjectName("applyButton")
        self.apply_button.clicked.connect(self.apply)
        self.revise_button = QPushButton("Request Revision…", self)
        self.revise_button.setObjectName("reviseButton")
        self.revise_button.clicked.connect(self.request_revision)
        self.reject_button = QPushButton("Reject Proposal", self)
        self.reject_button.setObjectName("rejectButton")
        self.reject_button.clicked.connect(self.reject)

        # layout: request on the left, proposal on the right
        left = QWidget(self)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("1. Footage for the AI edit (only ticked items are used):", left))
        lv.addWidget(self.footage, 1)
        sel = QHBoxLayout()
        sel.addWidget(self.use_selection)
        sel.addWidget(self.select_all)
        sel.addWidget(self.select_none)
        lv.addLayout(sel)
        lv.addWidget(QLabel("2. The video you want:", left))
        lv.addWidget(self.goal)
        form = QFormLayout()
        form.addRow("Length:", self.target)
        prow = QHBoxLayout()
        prow.addWidget(self.provider, 1)
        prow.addWidget(self.model, 1)
        form.addRow("Provider / model:", prow)
        lv.addLayout(form)
        lv.addWidget(self.file_names)
        lv.addWidget(self.stills)
        actions = QHBoxLayout()
        actions.addWidget(self.send_button)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.progress)
        lv.addLayout(actions)
        lv.addWidget(self.status)
        lv.addWidget(self.error)

        right = QWidget(self)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(QLabel("3. Proposal — accept, reject or change each suggestion:", right))
        rv.addWidget(self.proposal, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.planned, 1)
        bottom.addWidget(self.mode)
        bottom.addWidget(self.apply_button)
        bottom.addWidget(self.revise_button)
        bottom.addWidget(self.reject_button)
        rv.addLayout(bottom)

        splitter = QSplitter(self)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([380, 720])
        top = QHBoxLayout()
        top.addWidget(self.notice, 1)
        top.addWidget(self.setup_button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)

        self._jobs = JobSignals(self.context.jobs, self)
        self._jobs.job_changed.connect(self._on_job)
        self._ai_signals = AISignals(self.ai, self)
        self._ai_signals.changed.connect(self.refresh_providers)
        self._media_signals = MediaSignals(self.context.media, self)
        self._media_signals.changed.connect(self.refresh_footage)
        self._project_signals = ProjectSignals(self.context.projects, self)
        self._project_signals.changed.connect(self.refresh_footage)
        self.refresh_providers()
        self.refresh_footage()

    def shutdown(self) -> None:
        self._jobs.detach()
        if self._job_id is not None:
            self.ai.cancel(self._job_id)
        self.close()

    @property
    def busy(self) -> bool:
        return self._job_id is not None

    # ---------------------------------------------------------- footage
    def refresh_footage(self) -> None:
        checked = set(self.selected_media())
        first = self.footage.count() == 0
        self.footage.blockSignals(True)
        self.footage.clear()
        for item in self.edit.usable_media():
            length = "" if item.media_type is MediaType.IMAGE else f", {format_timecode(item.info.duration or 0)}"
            row = QListWidgetItem(f"{item.filename} — {KIND_LABEL[item.media_type]}{length}")
            row.setData(Qt.ItemDataRole.UserRole, item.id)
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(Qt.CheckState.Checked if (item.id in checked or (first and not checked))
                              else Qt.CheckState.Unchecked)
            self.footage.addItem(row)
        self.footage.blockSignals(False)
        self._sync()

    def select_media(self, media_ids: list[str]) -> None:
        """Tick exactly these items (e.g. the Media Library selection); empty = keep."""
        if not media_ids:
            return
        wanted = set(media_ids)
        for i in range(self.footage.count()):
            row = self.footage.item(i)
            row.setCheckState(Qt.CheckState.Checked if row.data(Qt.ItemDataRole.UserRole) in wanted
                              else Qt.CheckState.Unchecked)

    def _check_all(self, value: bool) -> None:
        for i in range(self.footage.count()):
            self.footage.item(i).setCheckState(Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)

    def selected_media(self) -> list[str]:
        return [self.footage.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.footage.count())
                if self.footage.item(i).checkState() == Qt.CheckState.Checked]

    # ---------------------------------------------------------- providers
    def refresh_providers(self) -> None:
        current = self.provider.currentData()
        self.provider.blockSignals(True)
        self.provider.clear()
        chosen, _ = self.ai.provider_for(TASK_ID)
        self.provider.addItem(f"Task default ({chosen.name})" if chosen else "Task default (none)", None)
        for p in self.ai.enabled_providers():
            self.provider.addItem(p.name, p.id)
        self.provider.setCurrentIndex(max(0, self.provider.findData(current)))
        self.provider.blockSignals(False)
        self.notice.setText(
            "No AI provider is enabled. AI editing is optional — you can edit everything by hand. To use it, add a "
            "provider in AI Providers." if not self.ai.any_enabled else
            "The AI proposes an edit of your own footage; you review every suggestion and nothing changes until "
            "you apply it. Requests are shown before sending and may cost money with your provider.")
        self._provider_changed()

    def _provider_changed(self, _index: int = 0) -> None:
        pid = self.provider.currentData()
        provider = self.ai.provider(pid) if pid else None
        self.model.setText(provider.model if provider else self.ai.provider_for(TASK_ID)[1])
        self._sync()

    # ---------------------------------------------------------- state
    def _sync(self) -> None:
        busy = self.busy
        has = self.proposal.recipe is not None
        self.send_button.setEnabled(not busy and self.ai.any_enabled and bool(self.selected_media())
                                    and self.context.projects.is_open)
        self.cancel_button.setVisible(busy)
        self.progress.setVisible(busy)
        for w in (self.footage, self.goal, self.target, self.file_names, self.stills, self.provider, self.model,
                  self.use_selection, self.proposal):
            w.setEnabled(not busy)
        accepted = has and bool(self.proposal.recipe.accepted_sequence())
        self.apply_button.setEnabled(not busy and accepted)
        self.revise_button.setEnabled(not busy and has and self.session is not None)
        self.reject_button.setEnabled(not busy and (has or self.session is not None and
                                                    self.session.result is not None))
        self.mode.setEnabled(not busy and has)
        if has:
            r = self.proposal.recipe
            self.planned.setText(f"Planned video: {format_timecode(self.proposal.planned_seconds())} · "
                                 f"{len(r.accepted_sequence())}/{len(r.sequence)} clips, "
                                 f"{sum(t.accepted for t in r.texts)}/{len(r.texts)} texts accepted")
        else:
            self.planned.setText("")

    # ---------------------------------------------------------- request flow
    def _new_session(self) -> EditSession:
        return EditSession(self.selected_media(), self.goal.toPlainText(), float(self.target.value()),
                           self.file_names.isChecked(), self.stills.isChecked())

    def review_and_send(self) -> bool:
        self.session = self._new_session()
        self._revision = None
        return self._prepare()

    def request_revision(self) -> bool:
        if self.session is None or self.proposal.recipe is None:
            return False
        feedback = self.controller.ask_text("Request Revision", "What should the AI change? Your accept/reject "
                                                                "marks and edits are sent with the request.")
        if feedback is None:
            return False
        self._revision = (self.proposal.recipe, feedback)
        return self._prepare()

    def _prepare(self) -> bool:
        self.error.clear()
        previous, feedback = self._revision or (None, "")
        try:
            snap = self.edit.prepare(self.session, previous=previous, feedback=feedback,
                                     provider_id=self.provider.currentData(),
                                     model=self.model.text().strip() or None)
        except CreativeStudioError as exc:
            self.error.setText(exc.user_message)
            return False
        self._start(snap, PREPARE, "Preparing the request (nothing is sent yet)…")
        return True

    def _start(self, snap: JobSnapshot, phase: str, text: str) -> None:
        self._job_id, self._phase = snap.id, phase
        self.status.setText(text)
        self._sync()

    def _send(self, prepared: PreparedRequest) -> None:
        if not self.controller.confirm_send(prepared):
            self.status.setText("Not sent. Nothing was changed.")
            return
        try:
            snap = self.edit.send(prepared, prepared.digest)
        except CreativeStudioError as exc:
            self.error.setText(exc.user_message)
            self.status.setText("Not sent.")
            return
        self._start(snap, SEND, f"Waiting for {prepared.provider.name}… (proposals can take a minute)")

    def cancel(self) -> None:
        if self._job_id is not None:
            self.ai.cancel(self._job_id)
            if self._phase == SEND:
                self.status.setText("Cancelling… A request that already reached the provider may still be "
                                    "processed and charged.")

    def _on_job(self, snap: JobSnapshot) -> None:
        if snap.id != self._job_id or not snap.state.finished:
            return
        phase = self._phase
        self._job_id = self._phase = None
        if snap.state is JobState.CANCELLED:
            self.status.setText("Cancelled. Nothing was changed.")
        elif snap.state is JobState.FAILED:
            self.status.setText("Not sent." if phase == PREPARE else "The provider returned an error.")
            self.error.setText(snap.error_message)
        elif phase == PREPARE:
            self._sync()
            self._send(snap.result)
        else:
            self._show(snap.result)
        self._sync()

    def _show(self, response) -> None:
        result = self.edit.parse(self.session, response.text, truncated=response.truncated)
        if self._revision is not None:
            self.session.revisions += 1
        self.applied = False
        self.proposal.set_result(result, self.session.refs)
        what = "Revised proposal" if self._revision is not None else "Proposal"
        if result.recipe is None:
            self.status.setText(f"{what} from {response.provider_name or 'the provider'} could not be used. "
                                "Nothing was changed.")
            self.error.setText("\n".join(result.errors))
        else:
            self.status.setText(f"{what} received ({response.model}). Review it on the right — nothing is applied "
                                "until you press Apply Accepted….")
            if result.errors:
                self.error.setText("\n".join(result.errors))

    # ---------------------------------------------------------- decisions
    def apply(self) -> bool:
        recipe = self.proposal.recipe
        if recipe is None or self.session is None:
            return False
        self.error.clear()
        mode = self.mode.currentData()
        try:
            _, changes = self.edit.preview(self.session, recipe, mode)
        except CreativeStudioError as exc:
            self.error.setText(exc.user_message)
            return False
        summary = "\n".join(changes)
        if self.context.settings.confirm_ai_apply and not self.controller.confirm(
                "Apply AI Edit", "Apply the accepted suggestions?\n\n" + summary
                + ("\n\nThe current clips, text overlays and music are replaced (logos and shapes stay)."
                   if mode == REPLACE else "") + "\n\nYou can undo this with Edit → Undo (Ctrl+Z)."):
            self.status.setText("Not applied.")
            return False
        try:
            self.edit.apply(self.session, recipe, mode)
        except CreativeStudioError as exc:
            self.error.setText(exc.user_message)
            return False
        self.applied = True
        self.status.setText("Applied to the timeline (Edit → Undo reverts it). Make a preview in Review & Export "
                            "to watch the result.")
        self.controller.status_message.emit("AI edit applied — undo with Ctrl+Z")
        return True

    def reject(self) -> None:
        if self.session is not None:
            self.session.result = None
        self.proposal.clear()
        self.error.clear()
        self.status.setText("Proposal rejected. Nothing was changed.")
        self._sync()
