"""AI Providers: add / edit / remove / enable / disable providers, choose the default,
test a connection and choose a provider + model per task.

API keys are typed into a password field and go straight to the OS credential store
(Windows Credential Manager) through ``AIService``; they are never shown again, written
to a file or logged. *Test Connection* only asks the provider for its list of models —
no project information is sent. Modal prompts go through the AI controller so tests can
replace them.
"""

from __future__ import annotations

import copy
from urllib.parse import urlsplit

from PySide6.QtCore import Qt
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
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from creative_studio.ai import registry
from creative_studio.ai.base import ProviderConfig, ProviderKind, UsageLimits
from creative_studio.ai.tasks import tasks
from creative_studio.errors import CreativeStudioError
from creative_studio.services.jobs import JobSnapshot, JobState
from creative_studio.ui.signals import AISignals, JobSignals

NO_LIMIT = "no limit"


def url_problem(text: str, required: bool) -> str:
    """Why ``text`` is not a usable base URL ("" = fine)."""
    text = text.strip()
    if not text:
        return "Enter the endpoint's base URL, e.g. http://localhost:11434/v1" if required else ""
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return "The base URL must start with http:// or https://"
    return ""


class ProviderEditor(QDialog):
    """Edit one provider's settings. The key field is empty; leave it empty to keep the
    saved key."""

    def __init__(self, provider: ProviderConfig, *, has_key: bool, controller, parent: QWidget | None = None
                 ) -> None:
        super().__init__(parent)
        self.setWindowTitle("AI Provider")
        self.setMinimumWidth(560)
        self._provider = copy.deepcopy(provider)
        self._controller = controller
        self._has_key = has_key
        self._test_job: int | None = None

        self.kind = QComboBox(self)
        self.kind.setObjectName("kindCombo")
        for info in registry.kinds():
            self.kind.addItem(info.label, info.kind.value)
        self.kind.setCurrentIndex(self.kind.findData(provider.kind.value))
        self.name = QLineEdit(provider.name, self)
        self.name.setObjectName("providerName")
        self.model = QComboBox(self)
        self.model.setObjectName("modelCombo")
        self.model.setEditable(True)
        self.model.setEditText(provider.model)
        self.base_url = QLineEdit(provider.base_url, self)
        self.base_url.setObjectName("baseUrlEdit")
        self.organization = QLineEdit(provider.organization, self)
        self.organization.setObjectName("organizationEdit")
        self.project = QLineEdit(provider.project, self)
        self.project.setObjectName("projectEdit")
        self.key = QLineEdit(self)
        self.key.setObjectName("apiKeyEdit")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_status = QLabel(self)
        self.key_status.setObjectName("keyStatus")
        self.remove_key = QCheckBox("Remove the saved key", self)
        self.remove_key.setObjectName("removeKeyCheck")
        self.remove_key.setVisible(has_key)
        self.enabled = QCheckBox("Enabled", self)
        self.enabled.setObjectName("enabledCheck")
        self.enabled.setChecked(provider.enabled)

        limits = provider.limits
        self.max_output = self._spin("maxOutputBox", 16, 128_000, limits.max_output_tokens, " tokens")
        self.max_input = self._spin("maxInputBox", 200, 1_000_000, limits.max_input_chars, " characters")
        self.max_images = self._spin("maxImagesBox", 0, 20, limits.max_images, "")
        self.requests_day = self._spin("requestsDayBox", 0, 100_000, limits.requests_per_day, "", NO_LIMIT)
        self.tokens_day = self._spin("tokensDayBox", 0, 100_000_000, limits.tokens_per_day, "", NO_LIMIT)
        self.timeout = self._spin("timeoutBox", 5, 600, int(limits.timeout_s), " s")

        self.test_button = QPushButton("Test Connection", self)
        self.test_button.setObjectName("editorTestButton")
        self.test_button.clicked.connect(self.test_connection)
        self.test_status = QLabel(self)
        self.test_status.setObjectName("editorTestStatus")
        self.test_status.setWordWrap(True)
        self.hint = QLabel(self)
        self.hint.setObjectName("kindHint")
        self.hint.setWordWrap(True)
        self.problem = QLabel(self)
        self.problem.setObjectName("providerProblem")
        self.problem.setStyleSheet("QLabel { color: #e57373; }")
        self.problem.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Provider type:", self.kind)
        form.addRow("Name:", self.name)
        form.addRow("Model:", self.model)
        form.addRow("Base URL:", self.base_url)
        self.org_label, self.project_label = QLabel("Organization ID:", self), QLabel("Project ID:", self)
        form.addRow(self.org_label, self.organization)
        form.addRow(self.project_label, self.project)
        form.addRow("API key:", self.key)
        form.addRow("", self.key_status)
        form.addRow("", self.remove_key)
        form.addRow("", self.enabled)
        limits_box = QGroupBox("Limits (checked before every request)", self)
        limits_form = QFormLayout(limits_box)
        limits_form.addRow("Max answer length:", self.max_output)
        limits_form.addRow("Max request text:", self.max_input)
        limits_form.addRow("Max still images:", self.max_images)
        limits_form.addRow("Requests per day:", self.requests_day)
        limits_form.addRow("Tokens per day:", self.tokens_day)
        limits_form.addRow("Timeout:", self.timeout)
        test_row = QHBoxLayout()
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.test_status, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                        | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.hint)
        layout.addWidget(limits_box)
        layout.addLayout(test_row)
        layout.addWidget(self.problem)
        layout.addWidget(self.buttons)

        self._signals = JobSignals(controller.context.jobs, self)
        self._signals.job_changed.connect(self._on_job)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        for edit in (self.name, self.base_url):
            edit.textChanged.connect(self._sync)
        self.key.textChanged.connect(self._sync)
        self.remove_key.toggled.connect(self._sync)
        self.finished.connect(lambda _r: self._signals.detach())
        self._kind_changed(initial=True)

    def _spin(self, name: str, low: int, high: int, value: int, suffix: str, special: str = "") -> QSpinBox:
        box = QSpinBox(self)
        box.setObjectName(name)
        box.setRange(low, high)
        box.setSuffix(suffix)
        box.setGroupSeparatorShown(True)
        if special:
            box.setSpecialValueText(special)
        box.setValue(value)
        return box

    @property
    def info(self):
        return registry.kind_info(ProviderKind(self.kind.currentData()))

    def _kind_changed(self, _index: int = 0, *, initial: bool = False) -> None:
        info = self.info
        self.base_url.setPlaceholderText(info.default_base_url or info.hint or "https://…")
        for widget in (self.organization, self.project, self.org_label, self.project_label):
            widget.setVisible(info.org_and_project)
        if not initial:
            if not self.model.currentText().strip() and info.suggested_model:
                self.model.setEditText(info.suggested_model)
            if not self.name.text().strip() or self.name.text() in [k.label for k in registry.kinds()]:
                self.name.setText(info.label)
        notes = []
        if not info.key_required:
            notes.append("An API key is optional for this type (local servers usually need none).")
        notes.append("Provider prices and free tiers change; check your provider account. "
                     "The app never sends anything without showing it to you first.")
        self.hint.setText(" ".join(notes))
        self._sync()

    def _sync(self) -> None:
        typed = bool(self.key.text().strip())
        if typed:
            self.key_status.setText("The new key will be saved in Windows Credential Manager.")
        elif self._has_key and not self.remove_key.isChecked():
            self.key_status.setText("A key is saved. Leave the field empty to keep it.")
        elif self.info.key_required:
            self.key_status.setText("No key saved yet.")
        else:
            self.key_status.setText("No key (optional).")
        self.key.setPlaceholderText("leave empty to keep the saved key" if self._has_key else "paste your API key")
        problem = self.problem_text()
        self.problem.setText(problem)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(not problem)
        self.test_button.setEnabled(not url_problem(self.base_url.text(), self._url_required())
                                    and self._test_job is None)

    def _url_required(self) -> bool:
        return not self.info.default_base_url

    def problem_text(self) -> str:
        if not self.name.text().strip():
            return "Enter a name."
        return url_problem(self.base_url.text(), self._url_required())

    def result_provider(self) -> ProviderConfig:
        info = self.info
        p = copy.deepcopy(self._provider)
        p.kind = info.kind
        p.name = self.name.text().strip()
        p.model = self.model.currentText().strip()
        p.base_url = self.base_url.text().strip().rstrip("/")
        p.organization = self.organization.text().strip() if info.org_and_project else ""
        p.project = self.project.text().strip() if info.org_and_project else ""
        p.enabled = self.enabled.isChecked()
        p.limits = UsageLimits(max_output_tokens=self.max_output.value(), max_input_chars=self.max_input.value(),
                               max_images=self.max_images.value(), requests_per_day=self.requests_day.value(),
                               tokens_per_day=self.tokens_day.value(), timeout_s=self.timeout.value())
        return p

    def api_key(self) -> str | None:
        return self.key.text().strip() or None

    def wants_key_removed(self) -> bool:
        return self.remove_key.isChecked() and not self.api_key()

    # ---------------------------------------------------------- test
    def test_connection(self) -> bool:
        """List the provider's models with the settings as typed (nothing is saved)."""
        try:
            snap = self._controller.context.ai.test_connection(self.result_provider(), self.api_key())
        except CreativeStudioError as exc:
            self.test_status.setText(exc.user_message)
            return False
        self._test_job = snap.id
        self.test_status.setText("Connecting…")
        self._sync()
        return True

    def _on_job(self, snap: JobSnapshot) -> None:
        if snap.id != self._test_job or not snap.state.finished:
            return
        self._test_job = None
        if snap.state is JobState.SUCCEEDED:
            models = list(snap.result or [])
            current = self.model.currentText()
            self.model.clear()
            self.model.addItems(models)
            self.model.setEditText(current or (models[0] if models else ""))
            self.test_status.setText(f"Connected. {len(models)} model(s) available — choose one in the list."
                                     if models else "Connected, but the provider listed no models.")
        elif snap.state is JobState.CANCELLED:
            self.test_status.setText("Test cancelled.")
        else:
            self.test_status.setText(f"Connection failed: {snap.error_message}")
        self._sync()


class AIProvidersDialog(QDialog):
    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("AI Providers")
        self.setMinimumSize(680, 480)
        self.controller = controller
        self.ai = controller.context.ai
        self._test_job: int | None = None
        self._test_name = ""

        intro = QLabel("AI features are optional; the editor works without any provider. Requests are only "
                       "sent after you review them, and may cost money with your provider.", self)
        intro.setWordWrap(True)
        self.credential_status = QLabel(self.ai.credential_status(), self)
        self.credential_status.setObjectName("credentialStatus")
        self.credential_status.setWordWrap(True)
        if not self.ai.credentials_available:
            self.credential_status.setStyleSheet("QLabel { color: #e57373; }")

        self.list = QListWidget(self)
        self.list.setObjectName("providerList")
        self.list.currentRowChanged.connect(lambda _r: self._sync())
        self.list.itemDoubleClicked.connect(lambda _i: self.edit_provider())
        self.buttons: dict[str, QPushButton] = {}
        side = QVBoxLayout()
        for key, text, slot in (("add", "Add…", self.add_provider), ("edit", "Edit…", self.edit_provider),
                                ("remove", "Remove", self.remove_provider),
                                ("toggle", "Disable", self.toggle_enabled),
                                ("default", "Set as Default", self.set_default),
                                ("test", "Test Connection", self.test_connection)):
            button = QPushButton(text, self)
            button.setObjectName(f"{key}ProviderButton")
            button.clicked.connect(slot)
            side.addWidget(button)
            self.buttons[key] = button
        side.addStretch(1)
        self.test_status = QLabel(self)
        self.test_status.setObjectName("testStatus")
        self.test_status.setWordWrap(True)
        providers_page = QWidget(self)
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        row.addLayout(side)
        page_layout = QVBoxLayout(providers_page)
        page_layout.addLayout(row)
        page_layout.addWidget(self.test_status)

        tasks_page = QWidget(self)
        tasks_form = QFormLayout(tasks_page)
        tasks_form.addRow(QLabel("Choose which provider and model each task uses (empty model = the "
                                 "provider's model).", tasks_page))
        self.task_rows: dict[str, tuple[QComboBox, QLineEdit]] = {}
        for t in tasks():
            combo = QComboBox(tasks_page)
            combo.setObjectName(f"taskProvider_{t.id}")
            model = QLineEdit(tasks_page)
            model.setObjectName(f"taskModel_{t.id}")
            model.setPlaceholderText("provider's model")
            line = QHBoxLayout()
            line.addWidget(combo, 1)
            line.addWidget(model, 1)
            tasks_form.addRow(t.name + ":", line)
            self.task_rows[t.id] = (combo, model)
            combo.activated.connect(lambda _i, tid=t.id: self.apply_task_choice(tid))
            model.editingFinished.connect(lambda tid=t.id: self.apply_task_choice(tid))

        self.tabs = QTabWidget(self)
        self.tabs.addTab(providers_page, "Providers")
        self.tabs.addTab(tasks_page, "Task Models")
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        close.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.credential_status)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(close)

        self._signals = JobSignals(controller.context.jobs, self)
        self._signals.job_changed.connect(self._on_job)
        self._ai_signals = AISignals(self.ai, self)
        self._ai_signals.changed.connect(self.refresh)
        self.finished.connect(lambda _r: self._signals.detach())
        self.refresh()

    # ---------------------------------------------------------- view
    def selected_id(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh(self) -> None:
        current = self.selected_id()
        default = self.ai.config().default_provider
        self.list.clear()
        for p in self.ai.providers():
            info = registry.kind_info(p.kind)
            flags = []
            if p.id == default:
                flags.append("default")
            if not p.enabled:
                flags.append("disabled")
            if info.key_required and not self.ai.has_key(p.id):
                flags.append("no key")
            text = f"{p.name} — {info.label}, model {p.model or '(none)'}"
            if flags:
                text += "  [" + ", ".join(flags) + "]"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, p.id)
            self.list.addItem(item)
            if p.id == current:
                self.list.setCurrentItem(item)
        if self.list.currentRow() < 0 and self.list.count():
            self.list.setCurrentRow(0)
        providers = self.ai.providers()
        for task_id, (combo, model) in self.task_rows.items():
            choice = self.ai.task_choice(task_id)
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("Default provider", None)
            for p in providers:
                combo.addItem(p.name + ("" if p.enabled else " (disabled)"), p.id)
            combo.setCurrentIndex(max(0, combo.findData(choice.provider_id)))
            combo.blockSignals(False)
            if not model.hasFocus():
                model.setText(choice.model)
        self._sync()

    def _sync(self) -> None:
        pid = self.selected_id()
        provider = self.ai.provider(pid) if pid else None
        for key in ("edit", "remove", "toggle", "default", "test"):
            self.buttons[key].setEnabled(provider is not None)
        if provider is not None:
            self.buttons["toggle"].setText("Disable" if provider.enabled else "Enable")
        self.buttons["test"].setEnabled(provider is not None and self._test_job is None)

    # ---------------------------------------------------------- actions
    def _edit(self, provider: ProviderConfig, has_key: bool) -> bool:
        editor = ProviderEditor(provider, has_key=has_key, controller=self.controller, parent=self)
        if not self.controller.exec_dialog(editor):
            return False
        try:
            saved = self.ai.save_provider(editor.result_provider(), editor.api_key(),
                                          remove_key=editor.wants_key_removed())
        except CreativeStudioError as exc:
            self.controller.show_error("AI Provider", exc.user_message)
            return False
        self._select(saved.id)
        return True

    def _select(self, provider_id: str) -> None:
        for row in range(self.list.count()):
            if self.list.item(row).data(Qt.ItemDataRole.UserRole) == provider_id:
                self.list.setCurrentRow(row)

    def add_provider(self) -> bool:
        info = registry.kind_info(ProviderKind.OPENAI)
        return self._edit(ProviderConfig(info.label, info.kind, model=info.suggested_model), has_key=False)

    def edit_provider(self) -> bool:
        provider = self.ai.provider(self.selected_id())
        return provider is not None and self._edit(provider, self.ai.has_key(provider.id))

    def remove_provider(self) -> bool:
        provider = self.ai.provider(self.selected_id())
        if provider is None or not self.controller.confirm(
                "Remove Provider", f"Remove “{provider.name}” and delete its saved API key from Windows "
                                   "Credential Manager?"):
            return False
        try:
            self.ai.remove_provider(provider.id)
        except CreativeStudioError as exc:
            self.controller.show_error("Remove Provider", exc.user_message)
        return True

    def toggle_enabled(self) -> None:
        provider = self.ai.provider(self.selected_id())
        if provider is not None:
            self.ai.set_enabled(provider.id, not provider.enabled)

    def set_default(self) -> None:
        pid = self.selected_id()
        if pid:
            self.ai.set_default(pid)

    def apply_task_choice(self, task_id: str) -> None:
        combo, model = self.task_rows[task_id]
        self.ai.set_task_choice(task_id, combo.currentData(), model.text())

    def test_connection(self) -> bool:
        provider = self.ai.provider(self.selected_id())
        if provider is None:
            return False
        try:
            snap = self.ai.test_connection(provider)
        except CreativeStudioError as exc:
            self.test_status.setText(exc.user_message)
            return False
        self._test_job, self._test_name = snap.id, provider.name
        self.test_status.setText(f"Connecting to {provider.name}… (only the model list is requested)")
        self._sync()
        return True

    def _on_job(self, snap: JobSnapshot) -> None:
        if snap.id != self._test_job or not snap.state.finished:
            return
        self._test_job = None
        if snap.state is JobState.SUCCEEDED:
            models = snap.result or []
            sample = ", ".join(models[:6]) + (" …" if len(models) > 6 else "")
            self.test_status.setText(f"{self._test_name}: connected. {len(models)} model(s): {sample}")
        elif snap.state is JobState.FAILED:
            self.test_status.setText(f"{self._test_name}: connection failed. {snap.error_message}")
        else:
            self.test_status.setText("Test cancelled.")
        self._sync()
