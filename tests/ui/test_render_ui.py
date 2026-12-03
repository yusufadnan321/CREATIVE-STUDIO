"""Project Settings, Export, Preview Render and transition controls in the real main window
(fake FFmpeg runner; no real processes)."""

import re
import threading
import time
from pathlib import Path

import pytest
from conftest import wait_for_environment, write_media
from PySide6.QtWidgets import QMessageBox

from creative_studio.core.media import MediaInfo, MediaType
from creative_studio.core.output import FitMode, OutputProfile
from creative_studio.errors import OperationCancelled, RenderError
from creative_studio.services.render_service import RenderService
from creative_studio.ui.dialogs.export_dialog import ExportDialog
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

    ctx.projects.create(tmp_path / "projects", "Promo")
    files = [write_media(tmp_path / "media", n) for n in ("video.mp4", "photo.jpg")]
    with qtbot.waitSignal(win.media_panel.import_finished, timeout=10000):
        win.media_panel.import_paths(files)
    qtbot.waitUntil(lambda: len(ctx.media.items()) == 2, timeout=5000)
    ctx.timeline.add_media([i.id for i in ctx.media.items()])
    yield win, ctx, runner
    win.preview.shutdown()


def wait_idle(qtbot, win):
    qtbot.waitUntil(lambda: not win.renderer.busy and win.export_action.isEnabled(), timeout=10000)


def test_menu_actions_follow_project_and_render_state(studio, qtbot):
    win, ctx, runner = studio
    names = [a.objectName() for a in win.menuBar().actions()[0].menu().actions()]
    for name in ("projectSettingsAction", "exportAction", "previewRenderAction", "cancelRenderAction"):
        assert name in names
    assert win.export_action.shortcut().toString() == "Ctrl+E"
    assert win.export_action.isEnabled() and not win.cancel_render_action.isEnabled()
    runner.mode = "wait"
    assert win.renderer.preview_render()
    qtbot.waitUntil(lambda: win.cancel_render_action.isEnabled(), timeout=5000)
    assert not win.export_action.isEnabled() and not win.preview_render_action.isEnabled()
    assert not win.clean_cache_action.isEnabled()
    qtbot.waitUntil(lambda: win.job_progress.isVisible(), timeout=5000)
    win.cancel_render_action.trigger()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: "cancelled" in win.statusBar().currentMessage().lower(), timeout=5000)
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


def test_export_flow_writes_file_and_reports(studio, qtbot):
    win, ctx, runner = studio
    assert win.renderer.export()
    dialog = win.renderer.log[0]
    assert isinstance(dialog, ExportDialog)
    assert dialog.output_path() == ctx.projects.folder / "exports" / "Promo.mp4"
    assert dialog.encoder.count() == 1 and dialog.encoder.currentData() == "libx264"
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: any(e[0] == "result" for e in win.renderer.log if isinstance(e, tuple)), timeout=5000)
    target = ctx.projects.folder / "exports" / "Promo.mp4"
    assert target.read_bytes() == b"new video"
    text = next(e[1] for e in win.renderer.log if isinstance(e, tuple) and e[0] == "result")
    assert "Promo.mp4" in text and "1920×1080" in text and "libx264" in text


def test_existing_export_needs_approval(studio, qtbot):
    win, ctx, runner = studio
    target = ctx.projects.folder / "exports" / "Promo.mp4"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"old video")

    def choose_existing(dialog):
        dialog.path_edit.setText(str(target))
        return True
    win.renderer.exec_dialog = choose_existing
    win.renderer.answer = False
    assert not win.renderer.export()
    assert ("overwrite?", target) in win.renderer.log and runner.calls == 0
    assert target.read_bytes() == b"old video"
    win.renderer.answer = True
    assert win.renderer.export()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: target.read_bytes() == b"new video", timeout=5000)


def test_failed_render_shows_error(studio, qtbot):
    win, ctx, runner = studio
    runner.mode = "fail"
    assert win.renderer.export()
    wait_idle(qtbot, win)
    qtbot.waitUntil(lambda: any(e[0] == "error" for e in win.renderer.log if isinstance(e, tuple)), timeout=5000)
    error = next(e[1] for e in win.renderer.log if isinstance(e, tuple) and e[0] == "error")
    assert "simulated failure" in error and "log" in error.lower()


def test_empty_timeline_export_is_explained(studio):
    win, ctx, _ = studio
    ctx.timeline.remove([c.id for c in ctx.timeline.clips()])
    assert not win.renderer.export()
    assert any(e[0] == "error" and "empty" in e[1] for e in win.renderer.log if isinstance(e, tuple))


def test_preview_render_opens_result(studio, qtbot):
    win, ctx, runner = studio
    win.preview_render_action.trigger()
    wait_idle(qtbot, win)
    preview = ctx.projects.folder / "cache" / "previews" / "preview.mp4"
    qtbot.waitUntil(lambda: ("open", preview) in win.renderer.log, timeout=5000)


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
