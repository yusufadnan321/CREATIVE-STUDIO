"""The AI Assistant window and the consent dialog shown before every request.

Flow: choose a task, provider/model, type notes and tick what may be included →
*Review & Send…* builds the exact request locally (nothing is sent) → the consent
dialog shows the provider, where the data goes, the full text, the images, the
estimated size and the limits → only *Send* submits exactly that request, once.
Answers are suggestions: they can be copied, and line-by-line results (titles,
captions) can be added to the timeline as text — through the normal text editor,
so the user reviews each one.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from creative_studio.ai import registry
from creative_studio.ai.consent import PreparedRequest
from creative_studio.ai.tasks import INCLUDE_FRAMES, INCLUDE_LABELS, assistant_tasks, task
from creative_studio.errors import CreativeStudioError
from creative_studio.services.jobs import JobSnapshot, JobState
from creative_studio.storage.disk_space import format_size
from creative_studio.ui.signals import AISignals, JobSignals, ProjectSignals

PHASE_PREPARE, PHASE_SEND = "prepare", "send"


class ConsentDialog(QDialog):
    """Shows exactly what will be sent and to whom. Cancel is the default button."""

    def __init__(self, prepared: PreparedRequest, usage_today: tuple[int, int], parent: QWidget | None = None
                 ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Send to AI provider?")
        self.setMinimumSize(640, 600)
        p = prepared.provider
        info = registry.kind_info(p.kind)
        where = ("on this computer (local endpoint)" if prepared.is_local
                 else "an external service on the internet — the data leaves this computer")

        summary = QFormLayout()
        summary.addRow("Provider:", QLabel(f"{p.name} ({info.label})", self))
        dest = QLabel(f"{prepared.host} — {where}", self)
        dest.setObjectName("consentDestination")
        dest.setWordWrap(True)
        summary.addRow("Sent to:", dest)
        summary.addRow("Model:", QLabel(prepared.model, self))
        summary.addRow("Task:", QLabel(prepared.task_name, self))
        included = QLabel("\n".join(f"• {line}" for line in prepared.included) or "• Only the task instructions",
                          self)
        included.setObjectName("consentIncluded")
        summary.addRow("Included:", included)
        images = prepared.request.images
        size = (f"{prepared.text_chars:,} characters of text"
                + (f" and {len(images)} image(s) ({format_size(prepared.image_bytes)})" if images else "")
                + f"; about {prepared.estimated_input_tokens:,} input tokens; the answer is limited to "
                  f"{prepared.request.max_output_tokens:,} tokens.")
        size_label = QLabel(size, self)
        size_label.setObjectName("consentSize")
        size_label.setWordWrap(True)
        summary.addRow("Size:", size_label)
        requests, tokens = usage_today
        limits = p.limits
        parts = [f"{requests} request(s) and {tokens:,} tokens used today with this provider"]
        if limits.requests_per_day:
            parts.append(f"daily limit {limits.requests_per_day} requests")
        if limits.tokens_per_day:
            parts.append(f"daily limit {limits.tokens_per_day:,} tokens")
        usage = QLabel("; ".join(parts) + ".", self)
        usage.setObjectName("consentUsage")
        usage.setWordWrap(True)
        summary.addRow("Usage:", usage)

        cost = QLabel("This request may cost money with your provider. The app does not know your plan's prices "
                      "or free allowance; check them in your provider account. Nothing is sent unless you press "
                      "Send." if not prepared.is_local else
                      "Local endpoints usually cost nothing, but check your setup. Nothing is sent unless you "
                      "press Send.", self)
        cost.setObjectName("consentCost")
        cost.setWordWrap(True)
        cost.setStyleSheet("QLabel { color: #ffb74d; }")

        self.text = QPlainTextEdit(self)
        self.text.setObjectName("consentText")
        self.text.setReadOnly(True)
        self.text.setPlainText(f"[Instructions to the model]\n{prepared.request.system}\n\n"
                               f"[Request]\n{prepared.request.text}")
        layout = QVBoxLayout(self)
        layout.addLayout(summary)
        layout.addWidget(cost)
        layout.addWidget(QLabel("Exact text that will be sent:", self))
        layout.addWidget(self.text, 1)
        if images:
            strip = QWidget(self)
            row = QHBoxLayout(strip)
            for image in images:
                pix = QPixmap()
                pix.loadFromData(image.data)
                thumb = QLabel(strip)
                thumb.setObjectName("consentImage")
                thumb.setToolTip(image.label)
                if not pix.isNull():
                    thumb.setPixmap(pix.scaled(140, 140, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
                else:
                    thumb.setText(image.label)
                row.addWidget(thumb)
            row.addStretch(1)
            scroll = QScrollArea(self)
            scroll.setWidget(strip)
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(170)
            layout.addWidget(QLabel("Images that will be sent:", self))
            layout.addWidget(scroll)
        self.buttons = QDialogButtonBox(self)
        self.send_button = self.buttons.addButton("Send", QDialogButtonBox.ButtonRole.AcceptRole)
        self.send_button.setObjectName("sendButton")
        cancel = self.buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        self.send_button.setAutoDefault(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)


class AIAssistantWindow(QWidget):
    """Non-modal window: ask a provider for suggestions about the open project."""

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("aiAssistantWindow")
        self.setWindowTitle("AI Assistant")
        self.resize(760, 720)
        self.controller = controller
        self.context = controller.context
        self.ai = self.context.ai
        self._job_id: int | None = None
        self._phase: str | None = None
        self.last_prepared: PreparedRequest | None = None
        self.last_answer: str = ""

        self.notice = QLabel(self)
        self.notice.setObjectName("aiNotice")
        self.notice.setWordWrap(True)
        self.setup_button = QPushButton("AI Providers…", self)
        self.setup_button.setObjectName("setupProvidersButton")
        self.setup_button.clicked.connect(controller.open_providers)
        notice_row = QHBoxLayout()
        notice_row.addWidget(self.notice, 1)
        notice_row.addWidget(self.setup_button)

        self.task = QComboBox(self)
        self.task.setObjectName("taskCombo")
        for t in assistant_tasks():
            self.task.addItem(t.name, t.id)
        self.task_description = QLabel(self)
        self.task_description.setWordWrap(True)
        self.provider = QComboBox(self)
        self.provider.setObjectName("providerCombo")
        self.model = QLineEdit(self)
        self.model.setObjectName("modelEdit")
        self.notes = QPlainTextEdit(self)
        self.notes.setObjectName("notesEdit")
        self.notes.setMaximumHeight(90)
        form = QFormLayout()
        form.addRow("Task:", self.task)
        form.addRow("", self.task_description)
        provider_row = QHBoxLayout()
        provider_row.addWidget(self.provider, 1)
        provider_row.addWidget(QLabel("Model:", self))
        provider_row.addWidget(self.model, 1)
        form.addRow("Provider:", provider_row)
        form.addRow("Your notes:", self.notes)

        include_box = QGroupBox("May include (only ticked information is sent, after you review it)", self)
        include_layout = QVBoxLayout(include_box)
        self.includes: dict[str, QCheckBox] = {}
        for key, label in INCLUDE_LABELS.items():
            box = QCheckBox(label, include_box)
            box.setObjectName(f"include_{key}")
            include_layout.addWidget(box)
            self.includes[key] = box

        self.review_button = QPushButton("Review && Send…", self)
        self.review_button.setObjectName("reviewSendButton")
        self.review_button.clicked.connect(self.review_and_send)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.setObjectName("cancelAIButton")
        self.cancel_button.clicked.connect(self.cancel)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(160)
        self.status = QLabel(self)
        self.status.setObjectName("aiStatus")
        self.status.setWordWrap(True)
        self.error = QLabel(self)
        self.error.setObjectName("aiError")
        self.error.setWordWrap(True)
        self.error.setStyleSheet("QLabel { color: #e57373; }")
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        action_row = QHBoxLayout()
        action_row.addWidget(self.review_button)
        action_row.addWidget(self.cancel_button)
        action_row.addWidget(self.progress)
        action_row.addWidget(self.status, 1)

        self.result = QPlainTextEdit(self)
        self.result.setObjectName("resultEdit")
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("The answer appears here. It is only a suggestion — nothing in your "
                                       "project changes unless you add it yourself.")
        self.lines = QListWidget(self)
        self.lines.setObjectName("resultLines")
        self.lines.setMaximumHeight(140)
        self.copy_button = QPushButton("Copy Answer", self)
        self.copy_button.setObjectName("copyAnswerButton")
        self.copy_button.clicked.connect(self.copy_answer)
        self.add_text_button = QPushButton("Add Selected as Text…", self)
        self.add_text_button.setObjectName("addAsTextButton")
        self.add_text_button.clicked.connect(self.add_selected_as_text)
        self.lines.currentRowChanged.connect(lambda _r: self._sync())
        result_buttons = QHBoxLayout()
        result_buttons.addWidget(self.copy_button)
        result_buttons.addWidget(self.add_text_button)
        result_buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(notice_row)
        layout.addLayout(form)
        layout.addWidget(include_box)
        layout.addLayout(action_row)
        layout.addWidget(self.error)
        layout.addWidget(QLabel("Answer:", self))
        layout.addWidget(self.result, 1)
        layout.addWidget(self.lines)
        layout.addLayout(result_buttons)

        self._signals = JobSignals(self.context.jobs, self)
        self._signals.job_changed.connect(self._on_job)
        self._ai_signals = AISignals(self.ai, self)
        self._ai_signals.changed.connect(self.refresh_providers)
        self._project_signals = ProjectSignals(self.context.projects, self)
        self._project_signals.changed.connect(self._sync)
        self.task.currentIndexChanged.connect(self._task_changed)
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.refresh_providers()
        self._task_changed()

    def shutdown(self) -> None:
        self._signals.detach()
        if self._job_id is not None:
            self.ai.cancel(self._job_id)
        self.close()

    @property
    def busy(self) -> bool:
        return self._job_id is not None

    @property
    def task_id(self) -> str:
        return self.task.currentData()

    # ---------------------------------------------------------- state
    def refresh_providers(self) -> None:
        current = self.provider.currentData()
        self.provider.blockSignals(True)
        self.provider.clear()
        default = self.ai.default_provider()
        self.provider.addItem(f"Task default ({default.name})" if default else "Task default (none)", None)
        for p in self.ai.enabled_providers():
            self.provider.addItem(p.name, p.id)
        self.provider.setCurrentIndex(max(0, self.provider.findData(current)))
        self.provider.blockSignals(False)
        if not self.ai.any_enabled:
            self.notice.setText("No AI provider is enabled. AI features are optional — everything else in the "
                                "editor works without them. To use them, add a provider and your own API key.")
        else:
            self.notice.setText("Nothing is sent until you review the exact request and press Send. Requests may "
                                "cost money with your provider.")
        self._provider_changed()

    def _task_changed(self, _index: int = 0) -> None:
        t = task(self.task_id)
        self.task_description.setText(t.description)
        self.notes.setPlaceholderText(t.placeholder)
        for key, box in self.includes.items():
            box.setChecked(key in t.includes)
        self._provider_changed()

    def _provider_changed(self, _index: int = 0) -> None:
        pid = self.provider.currentData()
        if pid:
            provider = self.ai.provider(pid)
            choice = self.ai.task_choice(self.task_id)
            model = choice.model if choice.provider_id == pid and choice.model else (provider.model if provider
                                                                                       else "")
        else:
            model = self.ai.provider_for(self.task_id)[1]
        self.model.setText(model)
        self._sync()

    def _sync(self) -> None:
        busy = self.busy
        self.review_button.setEnabled(not busy and self.ai.any_enabled)
        self.cancel_button.setVisible(busy)
        self.progress.setVisible(busy)
        for widget in (self.task, self.provider, self.model, self.notes, *self.includes.values()):
            widget.setEnabled(not busy)
        line_task = task(self.task_id).line_results
        self.lines.setVisible(line_task and self.lines.count() > 0)
        self.add_text_button.setVisible(line_task)
        self.add_text_button.setEnabled(line_task and self.lines.currentRow() >= 0
                                        and self.context.projects.is_open)
        self.copy_button.setEnabled(bool(self.last_answer))

    def selected_includes(self) -> set[str]:
        return {key for key, box in self.includes.items() if box.isChecked()}

    # ---------------------------------------------------------- request flow
    def review_and_send(self) -> bool:
        """Build the request locally; the consent dialog opens when it is ready."""
        self.error.clear()
        try:
            snap = self.ai.prepare(self.task_id, self.notes.toPlainText(), self.selected_includes(),
                                   provider_id=self.provider.currentData(), model=self.model.text().strip() or None)
        except CreativeStudioError as exc:
            self.error.setText(exc.user_message)
            return False
        self._start(snap, PHASE_PREPARE, "Preparing the request (nothing is sent yet)…")
        return True

    def _start(self, snap: JobSnapshot, phase: str, text: str) -> None:
        self._job_id, self._phase = snap.id, phase
        self.status.setText(text)
        self._sync()

    def _send(self, prepared: PreparedRequest) -> bool:
        if not self.controller.confirm_send(prepared):
            self.status.setText("Not sent.")
            return False
        try:
            snap = self.ai.send(prepared, prepared.digest)
        except CreativeStudioError as exc:
            self.error.setText(exc.user_message)
            self.status.setText("Not sent.")
            return False
        self._start(snap, PHASE_SEND, f"Waiting for {prepared.provider.name}…")
        return True

    def cancel(self) -> None:
        if self._job_id is None:
            return
        self.ai.cancel(self._job_id)
        if self._phase == PHASE_SEND:
            self.status.setText("Cancelling… If the request already reached the provider, it may still be "
                                "processed and charged.")

    def _on_job(self, snap: JobSnapshot) -> None:
        if snap.id != self._job_id or not snap.state.finished:
            return
        phase = self._phase
        self._job_id = self._phase = None
        if snap.state is JobState.CANCELLED:
            self.status.setText("Cancelled." if phase == PHASE_PREPARE else
                                "Cancelled. The answer (if any) was discarded.")
        elif snap.state is JobState.FAILED:
            self.status.setText("Not sent." if phase == PHASE_PREPARE else "The provider returned an error.")
            self.error.setText(snap.error_message)
        elif phase == PHASE_PREPARE:
            self.last_prepared = snap.result
            self._sync()
            self._send(snap.result)
        else:
            self._show_answer(snap.result)
        self._sync()

    def _show_answer(self, response) -> None:
        self.last_answer = response.text
        self.result.setPlainText(response.text)
        parts = [f"Answer from {response.provider_name or self.last_prepared.provider.name} ({response.model})"]
        if response.total_tokens is not None:
            parts.append(f"{response.total_tokens:,} tokens reported")
        status = "; ".join(parts) + "."
        if response.truncated:
            status += " The answer was cut off at the length limit."
        self.status.setText(status)
        self.lines.clear()
        if task(self.last_prepared.task_id).line_results:
            for line in response.text.splitlines():
                line = line.strip().lstrip("-•*").strip().strip('"“”').strip()
                if line:
                    self.lines.addItem(line)

    def copy_answer(self) -> None:
        if self.last_answer:
            QGuiApplication.clipboard().setText(self.last_answer)
            self.status.setText("Answer copied.")

    def add_selected_as_text(self) -> str | None:
        item = self.lines.currentItem()
        if item is None or self.last_prepared is None:
            return None
        style = task(self.last_prepared.task_id).text_style
        return self.controller.add_text(style, item.text())
