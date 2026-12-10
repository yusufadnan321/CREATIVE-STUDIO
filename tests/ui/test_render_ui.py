"""Project Settings, Export, Preview Render and transition controls in the real main window
(fake FFmpeg runner; no real processes)."""

import re
import threading
import time
from pathlib import Path

import pytest
from conftest import wait_for_environment, write_media
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from creative_studio.core.media import MediaInfo, MediaType
from creative_studio.core.output import FitMode, OutputProfile
from creative_studio.errors import OperationCancelled, RenderError
from creative_studio.core.review import ReviewStatus
from creative_studio.services.render_service import RenderService
from creative_studio.services.review_service import ReviewService
from creative_studio.storage.export_history import STATUS_CANCELLED, STATUS_COMPLETED, STATUS_FAILED
from creative_studio.storage.library_files import PresetStore
from creative_studio.ui.dialogs.project_settings_dialog import ProjectSettingsDialog
from creative_studio.ui.main_window import MainWindow

pytestmark = pytest.mark.ui


class FakeRunner:
    def __init__(self):
        self.mode = "ok"
        self.total = 0.0
        self.calls = 0
        self.release = threading.Event()

    def __call__(self, args, total, log_file, *, on_progress=None, is_cancelled=None):
        self.calls += 1
        self.total = total
        graph = Path(args[args.index("-/filter_complex") + 1]).read_text(encoding="utf-8")
        self.size = tuple(int(n) for n in re.search(r"scale=(\d+):(\d+)", graph).groups())
        output = Path(args[-1].removeprefix("file:"))
        if self.mode == "fail":
            raise RenderError("x", user_message="FFmpeg could not render the video:\nsimulated failure")
        if self.mode == "wait":
            while not self.release.is_set():
                if is_cancelled():
                    raise OperationCancelled("cancelled")
                time.sleep(0.01)
        on_progress(0.5, total / 2)
        output.write_bytes(b"new video")


@pytest.fixture
def studio(qtbot, make_context, tmp_path, monkeypatch):
    ctx = make_context()
    wait_for_environment(ctx)
    runner = FakeRunner()

    def prober(ffprobe, path, **_):
        return MediaType.VIDEO, MediaInfo(duration=runner.total, width=runner.size[0], height=runner.size[1])

    ctx.render = RenderService(ctx.projects, ctx.jobs, lambda: ctx.environment.status.ffmpeg,
                               lambda: ctx.environment.status.encoders, runner=runner, prober=prober)
    ctx.review = ReviewService(ctx.projects, ctx.render, lambda: ctx.settings, PresetStore(tmp_path / "presets.json"))
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    monkeypatch.setattr(win, "ask_save_changes", lambda name: QMessageBox.StandardButton.Discard)
    r = win.renderer
    r.log = []
    r.exec_dialog = lambda dialog: (r.log.append(dialog), True)[1]
    r.show_error = lambda title, text: r.log.append(("error", text))
    r.show_result = lambda text: (r.log.append(("result", text)), "")[1]
    r.open_file = lambda path: r.log.append(("open", Path(path)))
    r.confirm_overwrite = lambda path: r.log.append(("overwrite?", path)) or r.answer
    r.answer = False
    r.change_text = "Make the title bigger"
    r.ask_change_text = lambda: r.change_text

    ctx.projects.create(tmp_path / "projects", "Promo")
    files = [write_media(tmp_path / "media", n) for n in ("video.mp4", "photo.jpg")]
    with qtbot.waitSignal(win.media_panel.import_finished, timeout=10000):
        win.media_panel.import_paths(files)
    qtbot.waitUntil(lambda: len(ctx.media.items()) == 2, timeout=5000)
    ctx.timeline.add_media([i.id for i in ctx.media.items()])
    yield win, ctx, runner
    win.preview.shutdown()


def wait_idle(qtbot, win):
    qtbot.waitUntil(lambda: not win.renderer.busy and win.preview_render_action.isEnabled(), timeout=10000)


def events(win, kind):
    return [e[1] for e in win.renderer.log if isinstance(e, tuple) and e[0] == kind]


def make_preview(qtbot, win):
    assert win.renderer.preview_render()
    wait_idle(qtbot, win)
    review = win.renderer.review_window
    qtbot.waitUntil(lambda: review.player.path is not None, timeout=5000)
    return review


def test_menu_actions_follow_project_and_render_state(studio, qtbot):
    win, ctx, runner = studio
    names = [a.objectName() for a in win.menuBar().actions()[0].menu().actions()]
    for name in ("projectSettingsAction", "exportAction", "previewRenderAction", "cancelRenderAction",
                 "exportHistoryAction"):
        assert name in names
    assert win.export_action.shortcut().toString() == "Ctrl+E"
    assert win.preview_render_action.shortcut().toString() == "Ctrl+Shift+E"
    assert win.export_action.isEnabled() and not win.cancel_render_action.isEnabled()
    runner.mode = "wait"
    assert win.renderer.preview_render()
    qtbot.waitUntil(lambda: win.cancel_render_action.isEnabled(), timeout=5000)
    assert win.export_action.isEnabled() and not win.preview_render_action.isEnabled()   # window shows progress
    review = win.renderer.review_window
    assert review.isVisible() and review.progress.isVisible() and review.cancel_button.isVisible()
    assert "preview" in review.progress_label.text().lower()
    assert not win.clean_cache_action.isEnabled()
    qtbot.waitUntil(lambda: win.job_progress.isVisible(), timeout=5000)
    review.cancel_button.click()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: "cancelled" in win.statusBar().currentMessage().lower(), timeout=5000)
    assert not review.progress.isVisible()
    ctx.projects.close()
    assert not win.export_action.isEnabled() and not win.project_settings_action.isEnabled()


def test_project_settings_dialog_presets_and_result(qtbot):
    from creative_studio.core.output import ProjectSettings

    dialog = ProjectSettingsDialog(ProjectSettings())
    qtbot.addWidget(dialog)
    assert dialog.preset.currentText().startswith("Horizontal 16:9 — Full HD")
    dialog.preset.setCurrentIndex(0)
    dialog._apply_preset(0)
    assert (dialog.width_box.value(), dialog.height_box.value()) == (1080, 1920)
    dialog.width_box.setValue(1000)
    assert dialog.preset.currentText() == "Custom size"
    dialog.fps.setValue(25)
    dialog.fit.setCurrentIndex(dialog.fit.findData(FitMode.FILL))
    dialog.image_duration.setValue(4.0)
    result = dialog.result_settings()
    assert result.output == OutputProfile(1000, 1920, 25, FitMode.FILL) and result.default_image_duration == 4.0
    assert "vertical" in dialog.summary.text()


def test_edit_project_settings_marks_project_changed(studio):
    win, ctx, _ = studio
    ctx.projects.save()
    win.renderer.exec_dialog = lambda dialog: (dialog.width_box.setValue(720), dialog.height_box.setValue(1280),
                                               True)[2]
    assert win.renderer.edit_project_settings()
    assert ctx.projects.project.settings.output.width == 720 and ctx.projects.is_dirty
    assert "720×1280" in win.statusBar().currentMessage()


def test_review_window_preview_approve_and_final_export(studio, qtbot):
    win, ctx, runner = studio
    assert win.renderer.export()
    review = win.renderer.review_window
    assert review.isVisible() and review.preset_id is None          # "Project format"
    target = ctx.projects.folder / "exports" / "Promo.mp4"
    assert Path(review.path_edit.text()) == target
    assert review.encoder.count() == 1 and review.encoder.currentData() == "libx264"
    # approval is required by default: no final render before a preview was approved
    assert not review.render_button.isEnabled() and "preview" in review.final_note.text().lower()
    assert not review.approve_button.isEnabled()
    assert not win.renderer.render_final(str(target), "standard", "libx264", None)
    assert runner.calls == 0 and "approve" in events(win, "error")[-1].lower()

    review.make_preview_button.click()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: review.player.path is not None, timeout=5000)
    assert runner.size[1] <= 540                                     # low resolution
    assert review.player.path.parent == ctx.projects.folder / "cache" / "previews"
    assert "PREVIEW" in review.player.badge.text()
    assert not any(e[0] == "open" for e in win.renderer.log if isinstance(e, tuple))   # watched in the app
    assert ctx.review.status(None) is ReviewStatus.AWAITING_APPROVAL
    assert review.approve_button.isEnabled() and not review.render_button.isEnabled()

    review.approve_button.click()
    assert ctx.review.status(None) is ReviewStatus.APPROVED
    assert review.render_button.isEnabled() and "approved" in review.status_label.text().lower()
    review.render_button.click()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: bool(events(win, "result")), timeout=5000)
    assert target.read_bytes() == b"new video"
    assert runner.size == (1920, 1080)                               # full size, not the preview size
    text = events(win, "result")[0]
    assert "Promo.mp4" in text and "1920×1080" in text and "libx264" in text and "uploaded" in text
    record = ctx.review.history().records()[-1]
    assert record.status == STATUS_COMPLETED and record.approved and Path(record.output) == target


def test_preset_choice_changes_final_size_and_needs_its_own_approval(studio, qtbot):
    win, ctx, runner = studio
    review = make_preview(qtbot, win)
    review.approve_button.click()
    review.set_preset("builtin-square-1080")
    assert ctx.review.status("builtin-square-1080") is ReviewStatus.PREVIEW_OUTDATED
    assert not review.render_button.isEnabled() and "1080×1080" in review.format_label.text()
    assert ctx.settings.last_preset_id == "builtin-square-1080"
    review.make_preview_button.click()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: ctx.review.status("builtin-square-1080") is ReviewStatus.AWAITING_APPROVAL,
                    timeout=5000)
    assert runner.size[0] == runner.size[1]                          # square preview
    review.approve_button.click()
    review.path_edit.setText(str(ctx.projects.folder / "exports" / "square.mp4"))
    assert review.render_final()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: bool(events(win, "result")), timeout=5000)
    assert runner.size == (1080, 1080)
    assert ctx.review.history().records()[-1].preset.startswith("Square 1:1")


def test_request_changes_then_edit_makes_preview_outdated(studio, qtbot):
    win, ctx, runner = studio
    review = make_preview(qtbot, win)
    review.request_button.click()
    assert ctx.review.status(None) is ReviewStatus.CHANGES_REQUESTED
    assert review.requests.count() == 1 and review.requests.item(0).text() == "Make the title bigger"
    assert not review.render_button.isEnabled()
    win.renderer.change_text = "   "
    assert not win.renderer.request_changes()                        # empty text: nothing recorded
    review.back_button.click()
    assert not review.isVisible()
    # back in the editor: the edit makes the preview outdated
    ctx.timeline.remove([ctx.timeline.clips()[-1].id])
    win.renderer.open_review()
    assert ctx.review.status(None) is ReviewStatus.PREVIEW_OUTDATED
    assert "outdated" in review.status_label.text().lower() and not review.approve_button.isEnabled()
    review.requests.item(0).setCheckState(Qt.CheckState.Checked)
    assert ctx.review.state().change_requests[0].resolved
    review.requests.setCurrentRow(0)
    review.remove_request_button.click()
    assert ctx.review.state().change_requests == [] and review.requests.count() == 0


def test_approval_setting_off_allows_direct_final_render(studio, qtbot):
    win, ctx, runner = studio
    ctx.settings.require_approval = False
    win.renderer.open_review()
    review = win.renderer.review_window
    review.refresh()
    assert review.render_button.isEnabled() and "turned off" in review.final_note.text()
    review.render_button.click()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: bool(events(win, "result")), timeout=5000)
    assert not ctx.review.history().records()[-1].approved


def test_existing_export_needs_approval_to_replace(studio, qtbot):
    win, ctx, runner = studio
    ctx.settings.require_approval = False
    target = ctx.projects.folder / "exports" / "Promo.mp4"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"old video")
    win.renderer.open_review()
    review = win.renderer.review_window
    review.path_edit.setText(str(target))
    win.renderer.answer = False
    assert not review.render_final()
    assert ("overwrite?", target) in win.renderer.log and runner.calls == 0
    assert target.read_bytes() == b"old video"
    win.renderer.answer = True
    assert review.render_final()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: target.read_bytes() == b"new video", timeout=5000)


def test_failed_and_cancelled_final_renders_are_in_history(studio, qtbot):
    win, ctx, runner = studio
    ctx.settings.require_approval = False
    win.renderer.open_review()
    review = win.renderer.review_window
    runner.mode = "fail"
    assert review.render_final()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: bool(events(win, "error")), timeout=5000)
    error = events(win, "error")[0]
    assert "simulated failure" in error and "log" in error.lower()
    runner.mode = "wait"
    assert review.render_final()
    qtbot.waitUntil(lambda: review.cancel_button.isVisible(), timeout=5000)
    assert "FINAL" in review.progress_label.text()
    review.cancel_button.click()
    wait_idle(qtbot, win)
    statuses = [r.status for r in ctx.review.history().records()]
    assert statuses == [STATUS_FAILED, STATUS_CANCELLED]
    assert not (ctx.projects.folder / "exports" / "Promo.mp4").exists()

    dialog = win.renderer.show_history()
    assert dialog.table.rowCount() == 2 and dialog.records[0].status == STATUS_CANCELLED   # newest first
    assert not dialog.play_button.isEnabled() and dialog.remove_button.isEnabled()
    dialog.remove_selected()
    assert [r.status for r in ctx.review.history().records()] == [STATUS_FAILED]


def test_empty_timeline_preview_is_explained(studio):
    win, ctx, _ = studio
    ctx.timeline.remove([c.id for c in ctx.timeline.clips()])
    assert not win.renderer.preview_render()
    assert any("empty" in text for text in events(win, "error"))
    assert not win.renderer.review_window.make_preview_button.isEnabled()


def test_preview_is_watched_in_app_and_replaced(studio, qtbot):
    win, ctx, runner = studio
    review = make_preview(qtbot, win)
    first = review.player.path
    assert review.player.engine.duration == pytest.approx(runner.total)
    make_preview(qtbot, win)
    qtbot.waitUntil(lambda: review.player.path != first, timeout=5000)
    assert not first.exists() and review.player.path.exists()      # the older preview was cleaned up


def test_export_history_dialog_lists_and_opens(studio, qtbot):
    win, ctx, runner = studio
    ctx.settings.require_approval = False
    win.renderer.open_review()
    assert win.renderer.review_window.render_final()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: bool(events(win, "result")), timeout=5000)
    dialog = win.renderer.show_history()
    assert dialog.table.rowCount() == 1 and dialog.table.item(0, 1).text() == "Completed"
    dialog.play_selected()
    dialog.show_folder()
    target = ctx.projects.folder / "exports" / "Promo.mp4"
    assert ("open", target) in win.renderer.log and ("open", target.parent) in win.renderer.log
    target.unlink()
    dialog.refresh()
    assert "no longer there" in dialog.table.item(0, 1).text() and not dialog.play_button.isEnabled()


def test_preset_manager_creates_edits_and_deletes(studio):
    from creative_studio.ui.dialogs.preset_dialog import PresetManagerDialog

    win, ctx, _ = studio
    dialog = PresetManagerDialog(ctx.review)
    first = dialog.selected()
    assert first.builtin and not dialog.edit_button.isEnabled() and not dialog.delete_button.isEnabled()

    def fill(editor):
        editor.name.setText("Story 720")
        editor.aspect.setCurrentIndex(editor.aspect.findData("9:16"))
        editor.short_side.setValue(720)
        editor.fps.setValue(25)
        return True
    dialog.exec_editor = fill
    saved = dialog.new_preset()
    assert saved.size == (720, 1280) and saved.fps == 25 and not saved.builtin
    assert dialog.selected().id == saved.id and dialog.edit_button.isEnabled()
    assert ctx.review.preset(saved.id).name == "Story 720"

    def rename(editor):
        editor.name.setText("Story 4:5")
        editor.aspect.setCurrentIndex(editor.aspect.findData("4:5"))
        return True
    dialog.exec_editor = rename
    dialog.edit_selected()
    assert ctx.review.preset(saved.id).size == (720, 900)
    dialog.list.setCurrentRow(0)
    dialog.exec_editor = lambda editor: True
    copy = dialog.duplicate_selected()
    assert copy.name.endswith("(copy)") and not copy.builtin and copy.id != first.id
    dialog.confirm_delete = lambda preset: True
    dialog.select(saved.id)
    assert dialog.delete_selected() and ctx.review.preset(saved.id) is None
    dialog.close()


def test_closing_during_render_asks_and_cancels(studio, qtbot, monkeypatch):
    win, ctx, runner = studio
    runner.mode = "wait"
    win.renderer.preview_render()
    qtbot.waitUntil(lambda: win.renderer.busy, timeout=5000)
    monkeypatch.setattr(win, "ask_stop_render", lambda: False)
    assert not win.confirm_stop_render() and win.renderer.busy
    monkeypatch.setattr(win, "ask_stop_render", lambda: True)
    assert win.confirm_stop_render()
    wait_idle(qtbot, win)


def test_transition_controls_set_crossfade_with_undo(studio, qtbot):
    win, ctx, _ = studio
    panel = win.timeline_panel
    first = ctx.timeline.clips()[0]
    assert not panel.transition_combo.isEnabled()
    panel.view.select([first.id])
    assert panel.transition_combo.isEnabled() and panel.transition_combo.currentData() == "cut"
    assert not panel.transition_length.isEnabled()
    panel.transition_length.setValue(1.0)          # cut selected: length change alone does nothing
    assert ctx.timeline.clip(first.id).transition == "cut"
    panel.transition_combo.setCurrentIndex(1)
    panel.apply_transition()
    clip = ctx.timeline.clip(first.id)
    assert clip.transition == "crossfade" and clip.transition_duration == 1.0
    views = panel.view.clips()
    assert views[0].overlap_next == pytest.approx(1.0) and views[1].start == pytest.approx(12.5 - 1.0)
    assert "12.5" not in panel.info.text() and panel.transition_length.isEnabled()
    panel.transition_length.setValue(2.0)
    assert ctx.timeline.clip(first.id).transition_duration == 2.0
    win.undo_action.trigger()
    assert ctx.timeline.clip(first.id).transition_duration == 1.0
    win.undo_action.trigger()
    assert ctx.timeline.clip(first.id).transition == "cut"


def test_transition_context_menu(studio):
    from PySide6.QtWidgets import QMenu

    win, ctx, _ = studio
    panel = win.timeline_panel
    ids = [c.id for c in ctx.timeline.clips()]
    panel.view.select(ids)
    menu = QMenu()
    panel._build_menu(menu, ids)
    crossfade = next(a for a in menu.actions() if a.text() == "Crossfade into Next Clip")
    crossfade.trigger()
    assert [c.transition for c in ctx.timeline.clips()] == ["crossfade", "crossfade"]
    assert ctx.timeline.undo_text == "Set Crossfade"
