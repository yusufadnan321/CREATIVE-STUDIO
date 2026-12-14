"""AI Edit Assistant window in the real main window: footage selection, consent,
the complete proposal, accept/reject/modify, apply (with the configured confirmation),
revision and reject — against a local fake provider."""

import json

import pytest
from conftest import wait_for_environment, write_media
from fake_ai_server import FakeAIServer, openai_answer, sample_recipe
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from creative_studio.ai.base import ProviderConfig, ProviderKind
from creative_studio.core.media import MediaInfo, MediaType
from creative_studio.core.overlays import KIND_TEXT

pytestmark = pytest.mark.ui


@pytest.fixture
def server():
    s = FakeAIServer()
    s.route("POST", "/chat/completions", 200, openai_answer(json.dumps(sample_recipe())))
    yield s
    s.close()


def probe(ffprobe, path, **_):
    name = path.name
    if name.endswith(".mp3"):
        return MediaType.AUDIO, MediaInfo(duration=10.0, has_audio=True)
    if name.endswith(".jpg"):
        return MediaType.IMAGE, MediaInfo(width=640, height=480)
    return MediaType.VIDEO, MediaInfo(duration=2.0, width=320, height=240, has_audio=True)


@pytest.fixture
def studio(qtbot, make_context, tmp_path, monkeypatch, server):
    from creative_studio.ui.main_window import MainWindow
    ctx = make_context(probe=probe)
    wait_for_environment(ctx)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    monkeypatch.setattr(win, "ask_save_changes", lambda name: QMessageBox.StandardButton.Discard)
    c = win.ai
    c.log, c.consents = [], []
    c.consent, c.answer, c.revision_text = True, True, "Make it shorter"
    c.show_error = lambda title, text: c.log.append(("error", text))
    c.confirm = lambda title, text: (c.log.append(("confirm", text)), c.answer)[1]
    c.confirm_send = lambda prepared: (c.consents.append(prepared), c.consent)[1]
    c.ask_text = lambda title, label: c.revision_text
    ctx.projects.create(tmp_path / "projects", "Promo")
    files = [write_media(tmp_path / "media", n) for n in ("beach.mp4", "shop.jpg", "song.mp3", "other.mp4")]
    with qtbot.waitSignal(win.media_panel.import_finished, timeout=10000):
        win.media_panel.import_paths(files)
    qtbot.waitUntil(lambda: len(ctx.media.items()) == 4, timeout=5000)
    ctx.ai.save_provider(ProviderConfig("Cloud", ProviderKind.OPENAI, model="gpt-test", base_url=server.url), "sk-x")
    by_name = {i.filename: i for i in ctx.media.items()}
    yield win, ctx, c, by_name
    win.ai.detach()
    win.preview.shutdown()


def open_with(c, by_name, names=("beach.mp4", "shop.jpg", "song.mp3")):
    assert c.open_edit([by_name[n].id for n in names])
    w = c.edit_window
    w.stills.setChecked(False)                       # no FFmpeg stills in UI tests
    return w


def propose(qtbot, w):
    w.goal.setPlainText("A short promo for a beach café")
    assert w.review_and_send()
    qtbot.waitUntil(lambda: w.proposal.recipe is not None or "could not" in w.status.text()
                    or w.status.text().startswith("Not sent"), timeout=10000)


def test_menu_selection_and_ai_optional(studio, qtbot):
    win, ctx, c, by_name = studio
    menu = next(a.menu() for a in win.menuBar().actions() if a.text() == "&AI")
    action = next(a for a in menu.actions() if a.objectName() == "aiEditAction")
    assert action.shortcut().toString() == "Ctrl+Alt+A"
    w = open_with(c, by_name, ("beach.mp4", "song.mp3"))
    assert w.isVisible() and sorted(w.selected_media()) == sorted([by_name["beach.mp4"].id, by_name["song.mp3"].id])
    assert w.footage.count() == 4 and w.send_button.isEnabled()
    assert "No proposal yet" in w.proposal.summary.text() and not w.apply_button.isEnabled()
    ctx.ai.set_enabled(ctx.ai.providers()[0].id, False)
    assert "optional" in w.notice.text() and not w.send_button.isEnabled()
    assert win.export_action.isEnabled()                                   # manual editing unaffected
    ctx.timeline.add_media([by_name["other.mp4"].id])
    assert len(ctx.timeline.clips()) == 1


def test_consent_declined_sends_nothing(studio, qtbot, server):
    win, ctx, c, by_name = studio
    w = open_with(c, by_name)
    c.consent = False
    propose(qtbot, w)
    assert server.requests == [] and "Not sent" in w.status.text() and w.proposal.recipe is None
    shown = c.consents[0]
    assert shown.task_name.startswith("AI edit proposal") and "F3: audio (music)" in shown.request.text
    assert "other.mp4" not in shown.request.text


def test_complete_proposal_modify_accept_reject_and_apply(studio, qtbot, server):
    win, ctx, c, by_name = studio
    ctx.timeline.add_media([by_name["other.mp4"].id])
    w = open_with(c, by_name)
    propose(qtbot, w)
    p = w.proposal
    assert len(server.requests) == 1 and "response_format" in server.last()["body"]
    assert "Short promo" in p.summary.text() and p.checks.count() >= 1
    assert p.footage.rowCount() == 3 and p.sequence.rowCount() == 2 and p.texts.rowCount() == 2
    assert p.music.rowCount() == 1 and '"sequence"' in p.recipe_json.toPlainText()
    assert p.tabs.tabText(2) == "Sequence (2)"
    assert ctx.timeline.clips()[0].media_id == by_name["other.mp4"].id     # nothing applied yet
    # modify: photo shown 3 s, reject the caption, edit the title, move the photo first
    p.sequence.cellWidget(1, 5).setValue(3.0)
    p.texts.cellWidget(1, 0).check.setChecked(False)
    p.texts.cellWidget(0, 1).setText("Sommer am Strand")
    p.footage.cellWidget(1, 0).check.setChecked(True)
    p.footage.cellWidget(1, 2).setCurrentText("food")
    p.sequence.selectRow(1)
    p.move_selected(-1)
    assert [s.ref for s in p.recipe.sequence] == ["F2", "F1"]
    assert "1/2 texts accepted" in w.planned.text()
    c.answer = False                                                       # confirmation declined
    assert not w.apply()
    assert ctx.timeline.clips()[0].media_id == by_name["other.mp4"].id and "Not applied" in w.status.text()
    c.answer = True
    assert w.apply()
    assert "Clips: 1 → 2" in c.log[-1][1] and "Undo" in c.log[-1][1]
    clips = ctx.timeline.clips()
    assert [(c_.media_id, c_.end) for c_ in clips] == [(by_name["shop.jpg"].id, 3.0), (by_name["beach.mp4"].id, 1.8)]
    texts = [o.text for o in ctx.timeline.overlays() if o.kind == KIND_TEXT]
    assert texts == ["Sommer am Strand"]
    assert ctx.projects.project.find(by_name["shop.jpg"].id).category == "food"
    assert win.undo_action.isEnabled() and "Apply AI Edit" in ctx.timeline.undo_text
    win.undo()
    assert [c_.media_id for c_ in ctx.timeline.clips()] == [by_name["other.mp4"].id]


def test_confirmation_setting_off_and_append_mode(studio, qtbot):
    win, ctx, c, by_name = studio
    ctx.settings.confirm_ai_apply = False
    ctx.timeline.add_media([by_name["other.mp4"].id])
    w = open_with(c, by_name)
    propose(qtbot, w)
    w.mode.setCurrentIndex(w.mode.findData("append"))
    assert w.apply() and not [e for e in c.log if e[0] == "confirm"]
    assert len(ctx.timeline.clips()) == 3


def test_reject_and_revision(studio, qtbot, server):
    win, ctx, c, by_name = studio
    w = open_with(c, by_name)
    propose(qtbot, w)
    w.proposal.texts.cellWidget(0, 0).check.setChecked(False)
    revised = sample_recipe()
    revised["sequence"] = revised["sequence"][:1]
    revised["summary"] = "Shorter version"
    server.route("POST", "/chat/completions", 200, openai_answer(json.dumps(revised)))
    assert w.request_revision()
    qtbot.waitUntil(lambda: "Revised proposal" in w.status.text(), timeout=10000)
    sent = server.last()["body"]["messages"][1]["content"]
    assert "Make it shorter" in sent and '"accepted": false' in sent and len(c.consents) == 2
    assert w.proposal.sequence.rowCount() == 1 and "Shorter version" in w.proposal.summary.text()
    w.reject()
    assert w.proposal.recipe is None and "rejected" in w.status.text() and ctx.timeline.clips() == []
    c.revision_text = None                                                 # cancelled dialog
    assert not w.request_revision()


def test_unusable_answer_and_errors_are_shown(studio, qtbot, server):
    win, ctx, c, by_name = studio
    w = open_with(c, by_name)
    server.route("POST", "/chat/completions", 200, openai_answer("rm -rf / && ffmpeg -i x"))
    propose(qtbot, w)
    assert w.proposal.recipe is None and "could not be used" in w.status.text()
    assert "no JSON" in w.error.text() and not w.apply_button.isEnabled()
    server.route("POST", "/chat/completions", 429, {"error": {"message": "You exceeded your current quota"}})
    assert w.review_and_send()
    qtbot.waitUntil(lambda: "quota" in w.error.text().lower(), timeout=10000)
    assert ctx.timeline.clips() == []


def test_library_context_action_emits_selection(studio, qtbot):
    win, ctx, c, by_name = studio
    opened = []
    win.media_panel.ai_edit_requested.disconnect()
    win.media_panel.ai_edit_requested.connect(opened.append)
    win.media_panel.ai_edit_requested.emit([by_name["shop.jpg"].id])
    assert opened == [[by_name["shop.jpg"].id]]
    c.library_selection = lambda: [by_name["beach.mp4"].id]
    c.open_edit()
    assert c.edit_window.selected_media() == [by_name["beach.mp4"].id]
    item = c.edit_window.footage.item(0)
    assert item.flags() & Qt.ItemFlag.ItemIsUserCheckable
