"""AI menu, AI Providers dialog and the AI Assistant with its consent dialog, in the
real main window — against a local fake provider (no real API calls)."""

import pytest
from conftest import wait_for_environment, write_media
from fake_ai_server import OPENAI_CHAT, OPENAI_MODELS, FakeAIServer
from PySide6.QtWidgets import QDialogButtonBox, QMessageBox

from creative_studio.ai.base import ProviderConfig, ProviderKind
from creative_studio.core.overlays import KIND_TEXT
from creative_studio.storage.credentials import SERVICE, CredentialStore, MemoryKeyring
from creative_studio.ui.dialogs.ai_assistant_dialog import ConsentDialog
from creative_studio.ui.dialogs.ai_providers_dialog import AIProvidersDialog, ProviderEditor
from creative_studio.ui.main_window import MainWindow

pytestmark = pytest.mark.ui
KEY = "sk-ui-SECRET-55555"


@pytest.fixture
def server():
    s = FakeAIServer()
    s.route("POST", "/chat/completions", 200, {**OPENAI_CHAT, "choices": [
        {"finish_reason": "stop", "message": {"content": "1. Sunny Days\n- “Beach Time”\n\nGolden Hour"}}]})
    s.route("GET", "/models", 200, OPENAI_MODELS)
    yield s
    s.close()


@pytest.fixture
def studio(qtbot, make_context, tmp_path, monkeypatch, no_real_credential_store):
    ctx = make_context()
    wait_for_environment(ctx)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    monkeypatch.setattr(win, "ask_save_changes", lambda name: QMessageBox.StandardButton.Discard)
    c = win.ai
    c.log = []
    c.dialogs = []
    c.exec_dialog = lambda dialog: (c.dialogs.append(dialog), c.on_dialog(dialog))[1]
    c.on_dialog = lambda dialog: False
    c.show_error = lambda title, text: c.log.append(("error", text))
    c.confirm = lambda title, text: (c.log.append(("confirm", text)), c.answer)[1]
    c.answer = True
    c.consents = []
    c.consent = True
    c.confirm_send = lambda prepared: (c.consents.append(prepared), c.consent)[1]
    ctx.projects.create(tmp_path / "projects", "Promo")
    files = [write_media(tmp_path / "media", "clip_one.mp4")]
    with qtbot.waitSignal(win.media_panel.import_finished, timeout=10000):
        win.media_panel.import_paths(files)
    qtbot.waitUntil(lambda: len(ctx.media.items()) == 1, timeout=5000)
    ctx.timeline.add_media([i.id for i in ctx.media.items()])
    yield win, ctx, c, no_real_credential_store
    win.ai.detach()
    win.preview.shutdown()


def add_provider(ctx, server, key=KEY, **kw):
    return ctx.ai.save_provider(ProviderConfig(kw.pop("name", "Cloud"), kw.pop("kind", ProviderKind.OPENAI),
                                               model=kw.pop("model", "gpt-test"), base_url=server.url, **kw), key)


def test_ai_menu_and_editor_work_without_any_provider(studio, qtbot):
    win, ctx, c, _ = studio
    menus = {a.text(): a.menu() for a in win.menuBar().actions()}
    names = [a.objectName() for a in menus["&AI"].actions()]
    assert [n for n in names if n] == ["aiAssistantAction", "aiEditAction", "aiProvidersAction"]
    assert win.findChild(type(win.undo_action), "aiAssistantAction").shortcut().toString() == "Ctrl+Shift+A"
    assert c.open_assistant()
    a = c.assistant
    assert a.isVisible() and "optional" in a.notice.text() and not a.review_button.isEnabled()
    assert "optional" in win.statusBar().currentMessage()
    assert win.export_action.isEnabled() and win.save_action.isEnabled()      # editing unaffected
    assert not a.review_and_send()
    assert "optional" in a.error.text()


def test_providers_dialog_add_edit_toggle_default_test_remove(studio, qtbot, server):
    win, ctx, c, vault = studio
    dialog = AIProvidersDialog(c, win)
    qtbot.addWidget(dialog)
    assert "Credential Manager" in dialog.credential_status.text() or "credential store" in \
        dialog.credential_status.text()

    def fill(editor):
        assert isinstance(editor, ProviderEditor)
        editor.kind.setCurrentIndex(editor.kind.findData("openai_compatible"))
        save = editor.buttons.button(QDialogButtonBox.StandardButton.Save)
        assert not save.isEnabled() and "base URL" in editor.problem.text()   # compatible needs a URL
        editor.base_url.setText("not a url")
        assert not save.isEnabled()
        editor.base_url.setText(server.url + "/")
        editor.name.setText("My Endpoint")
        editor.model.setEditText("local-model")
        editor.key.setText(KEY)
        editor.requests_day.setValue(5)
        assert save.isEnabled() and editor.key.echoMode() == editor.key.EchoMode.Password
        return True
    c.on_dialog = fill
    assert dialog.add_provider()
    p = ctx.ai.providers()[0]
    assert (p.name, p.kind, p.model, p.base_url, p.limits.requests_per_day) == (
        "My Endpoint", ProviderKind.OPENAI_COMPATIBLE, "local-model", server.url, 5)
    assert vault.values[(SERVICE, p.id)] == KEY
    assert "My Endpoint" in dialog.list.item(0).text() and "default" in dialog.list.item(0).text()

    def edit(editor):                                     # key field empty → key kept
        assert editor.key.text() == "" and "keep" in editor.key.placeholderText()
        assert editor.remove_key.isVisible() is False or editor.remove_key.isEnabled()
        editor.model.setEditText("other-model")
        return True
    c.on_dialog = edit
    assert dialog.edit_provider()
    assert ctx.ai.provider(p.id).model == "other-model" and vault.values[(SERVICE, p.id)] == KEY

    dialog.toggle_enabled()
    assert not ctx.ai.provider(p.id).enabled and "disabled" in dialog.list.item(0).text()
    assert dialog.buttons["toggle"].text() == "Enable"
    dialog.toggle_enabled()

    assert dialog.test_connection()
    qtbot.waitUntil(lambda: "connected" in dialog.test_status.text(), timeout=10000)
    assert "gpt-a" in dialog.test_status.text()

    combo, model = dialog.task_rows["titles"]
    combo.setCurrentIndex(combo.findData(p.id))
    model.setText("title-model")
    dialog.apply_task_choice("titles")
    assert ctx.ai.task_choice("titles").model == "title-model"

    c.answer = False
    assert not dialog.remove_provider() and ctx.ai.providers()
    c.answer = True
    assert dialog.remove_provider()
    assert ctx.ai.providers() == [] and (SERVICE, p.id) not in vault.values and dialog.list.count() == 0
    assert "Credential Manager" in c.log[-1][1]


def test_editor_connection_test_fills_models_and_shows_failures(studio, qtbot, server):
    win, ctx, c, _ = studio
    editor = ProviderEditor(ProviderConfig("X", ProviderKind.OPENAI, base_url=server.url), has_key=False,
                            controller=c, parent=win)
    qtbot.addWidget(editor)
    assert editor.organization.isVisibleTo(editor)                       # OpenAI shows org / project
    editor.key.setText("sk-typed")
    assert editor.test_connection()
    qtbot.waitUntil(lambda: "Connected" in editor.test_status.text(), timeout=10000)
    assert [editor.model.itemText(i) for i in range(editor.model.count())] == ["gpt-a", "gpt-b"]
    assert server.last()["headers"]["authorization"] == "Bearer sk-typed"
    server.route("GET", "/models", 401, {"error": {"message": "Incorrect API key provided"}})
    assert editor.test_connection()
    qtbot.waitUntil(lambda: "failed" in editor.test_status.text(), timeout=10000)
    assert "Incorrect API key" in editor.test_status.text()
    editor.key.clear()
    assert not editor.test_connection() and "API key" in editor.test_status.text()   # missing key
    editor.kind.setCurrentIndex(editor.kind.findData("anthropic"))
    assert not editor.organization.isVisibleTo(editor)


def test_unavailable_secure_storage_is_explained_and_nothing_saved(studio, qtbot, server):
    win, ctx, c, _ = studio

    class Broken(MemoryKeyring):
        priority = 0
    ctx.ai._credentials = CredentialStore(Broken())
    dialog = AIProvidersDialog(c, win)
    qtbot.addWidget(dialog)
    assert "plain files" in dialog.credential_status.text()

    def fill(editor):
        editor.key.setText(KEY)
        editor.model.setEditText("m")
        return True
    c.on_dialog = fill
    assert not dialog.add_provider()
    assert ctx.ai.providers() == [] and "No secure credential store" in c.log[-1][1]


def test_assistant_review_consent_send_and_add_as_text(studio, qtbot, server):
    win, ctx, c, _ = studio
    add_provider(ctx, server)
    c.open_assistant()
    a = c.assistant
    assert a.review_button.isEnabled() and "review" in a.notice.text()
    a.task.setCurrentIndex(a.task.findData("titles"))
    assert a.includes["clips"].isChecked() and not a.includes["file_names"].isChecked()
    assert a.model.text() == "gpt-test"
    a.notes.setPlainText("for a beach café")

    c.consent = False                                                       # user cancels at consent
    assert a.review_and_send()
    qtbot.waitUntil(lambda: a.status.text() == "Not sent.", timeout=10000)
    assert server.requests == [] and len(c.consents) == 1
    shown = c.consents[0]
    assert "for a beach café" in shown.request.text and "clip_one" not in shown.request.text

    c.consent = True
    assert a.review_and_send()
    qtbot.waitUntil(lambda: a.lines.count() == 3, timeout=10000)
    assert len(server.requests) == 1 and server.last()["body"]["messages"][1]["content"] == \
        c.consents[-1].request.text
    assert [a.lines.item(i).text() for i in range(3)] == ["1. Sunny Days", "Beach Time", "Golden Hour"]
    assert "Answer from" in a.status.text() and a.copy_button.isEnabled()
    a.copy_answer()
    from PySide6.QtGui import QGuiApplication
    assert "Golden Hour" in QGuiApplication.clipboard().text()

    before = len(ctx.timeline.overlays()) if callable(getattr(ctx.timeline, "overlays", None)) else None
    win.overlays.exec_dialog = lambda dialog: True
    a.lines.setCurrentRow(2)
    assert a.add_text_button.isEnabled()
    overlay_id = a.add_selected_as_text()
    assert overlay_id
    added = [o for o in ctx.projects.project.timeline.overlays if o.id == overlay_id][0]
    assert added.kind == KIND_TEXT and added.text == "Golden Hour"
    assert before is None or len(ctx.timeline.overlays()) == before + 1


def test_assistant_shows_provider_errors_and_limits(studio, qtbot, server):
    win, ctx, c, _ = studio
    p = add_provider(ctx, server)
    c.open_assistant()
    a = c.assistant
    server.route("POST", "/chat/completions", 401, {"error": {"message": "Incorrect API key provided"}})
    assert a.review_and_send()
    qtbot.waitUntil(lambda: "Incorrect API key" in a.error.text(), timeout=10000)
    assert "Cloud" in a.error.text() and not a.busy and a.review_button.isEnabled()
    p.limits.requests_per_day = 1
    ctx.ai.save_provider(p)
    server.route("POST", "/chat/completions", 200, OPENAI_CHAT)
    assert a.review_and_send()
    qtbot.waitUntil(lambda: "Answer from" in a.status.text(), timeout=10000)
    assert a.review_and_send()
    qtbot.waitUntil(lambda: "daily limit" in a.error.text(), timeout=10000)
    assert len([r for r in server.requests if r["method"] == "POST"]) == 2
    ctx.ai.save_provider(p, None, remove_key=True)
    assert not a.review_and_send() and "No API key" in a.error.text()


def test_consent_dialog_shows_everything_and_defaults_to_cancel(studio, qtbot, server):
    win, ctx, c, _ = studio
    add_provider(ctx, server, name="Remote")
    snap = ctx.jobs.wait(ctx.ai.prepare("captions", "hello", {"clips", "text"}).id, timeout=10)
    prepared = snap.result
    object.__setattr__(prepared, "endpoint", "https://api.example.com/v1")       # as if external
    dialog = ConsentDialog(prepared, (3, 1200), win)
    qtbot.addWidget(dialog)
    from PySide6.QtWidgets import QLabel
    labels = {w.objectName(): w.text() for w in dialog.findChildren(QLabel) if w.objectName()}
    assert "api.example.com" in labels["consentDestination"] and "leaves this computer" in labels[
        "consentDestination"]
    assert "List of clips" in labels["consentIncluded"] and "Your notes" in labels["consentIncluded"]
    assert "cost money" in labels["consentCost"] and "3 request(s)" in labels["consentUsage"]
    assert prepared.request.text in dialog.text.toPlainText() and prepared.request.system in dialog.text.toPlainText()
    cancel = dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel)
    assert cancel.isDefault() and not dialog.send_button.isDefault()
    assert ctx.ai.usage_today(prepared.provider.id) == (0, 0)
