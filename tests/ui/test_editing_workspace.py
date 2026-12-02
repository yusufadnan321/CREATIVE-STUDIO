"""Preview + timeline working together in the real main window (fake FFmpeg backend)."""

import pytest
from conftest import wait_for_environment, write_media
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QMessageBox

from creative_studio.core.media import MediaStatus
from creative_studio.core.timeline import DEFAULT_IMAGE_DURATION
from creative_studio.ui.main_window import MainWindow
from creative_studio.ui.models.media_model import MEDIA_MIME
from creative_studio.ui.panels.preview_panel import MODE_SOURCE, MODE_TIMELINE
from creative_studio.ui.widgets.timeline_view import TRACK_HEIGHT, TRACK_TOP

pytestmark = pytest.mark.ui

VIDEO_DURATION = 12.5   # what fake_probe reports for videos


@pytest.fixture
def workspace(qtbot, make_context, tmp_path, monkeypatch):
    ctx = make_context()
    wait_for_environment(ctx)
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.resize(1360, 820)
    win.show()
    qtbot.waitExposed(win)
    messages = []
    win.media_panel.answers = []
    win.media_panel._ask = lambda title, text: (messages.append(text), win.media_panel.answers.pop(0))[1]
    win.media_panel._warn = lambda title, text: messages.append(text)
    win.media_panel._info = lambda title, text: messages.append(text)
    win.timeline_panel._info = lambda title, text: messages.append(text)
    monkeypatch.setattr(win, "ask_save_changes", lambda name: QMessageBox.StandardButton.Discard)

    ctx.projects.create(tmp_path / "projects", "Demo")
    files = [write_media(tmp_path / "media", n) for n in ("video.mp4", "photo.jpg", "song.mp3", "other.mov")]
    with qtbot.waitSignal(win.media_panel.import_finished, timeout=10000):
        win.media_panel.import_paths(files)
    qtbot.waitUntil(lambda: win.media_panel.model.rowCount() == 4, timeout=5000)
    by_name = {i.filename: i.id for i in ctx.media.items()}
    yield win, ctx, by_name, messages
    win.preview.shutdown()


def select(win, qtbot, media_id):
    win.media_panel.select_ids([media_id])
    qtbot.waitUntil(lambda: win.preview.source_id == media_id, timeout=2000)


def clip_ranges(ctx):
    return [(ctx.timeline.media(c.media_id).filename, c.start, c.end) for c in ctx.timeline.clips()]


def wait_frame(qtbot, win):
    qtbot.waitUntil(lambda: win.preview.view.has_image, timeout=3000)


# ------------------------------------------------------------------ preview
def test_selecting_media_shows_it_in_the_source_preview(workspace, qtbot):
    win, ctx, ids, _ = workspace
    select(win, qtbot, ids["video.mp4"])
    preview = win.preview
    assert preview.mode == MODE_SOURCE
    assert "video.mp4" in preview.title.text() and "1920×1080" in preview.title.text()
    assert preview.trim_range == (0.0, VIDEO_DURATION)
    assert preview.scrub.duration == VIDEO_DURATION
    assert preview.time_label.text() == "0:00.00 / 0:12.50"
    assert all(b.isEnabled() for b in (preview.play_button, preview.prev_button, preview.next_button,
                                       preview.start_button, preview.end_button, preview.scrub))
    wait_frame(qtbot, win)
    assert preview.view.message == ""


def test_play_pause_seek_and_frame_step(workspace, qtbot):
    win, ctx, ids, _ = workspace
    select(win, qtbot, ids["video.mp4"])
    preview = win.preview
    preview.play()
    assert preview.engine.playing
    qtbot.waitUntil(lambda: preview.engine.position > 0.15, timeout=3000)
    preview.pause()
    stopped_at = preview.engine.position
    qtbot.wait(100)
    assert preview.engine.position == stopped_at and not preview.engine.playing
    preview.seek(5.0)
    assert preview.engine.position == 5.0
    qtbot.waitUntil(lambda: preview.time_label.text().startswith("0:05.00"), timeout=2000)
    preview.step(1)
    assert preview.engine.position == pytest.approx(5.0 + 1 / 30)
    preview.go_to_end()
    assert preview.engine.position == VIDEO_DURATION
    preview.toggle_play()                                 # at the end: restarts from the beginning
    assert preview.engine.playing and preview.engine.position < 1
    preview.toggle_play()
    assert not preview.engine.playing


def test_trim_with_in_out_and_add_to_timeline(workspace, qtbot):
    win, ctx, ids, _ = workspace
    select(win, qtbot, ids["video.mp4"])
    preview = win.preview
    preview.seek(2.0)
    preview.set_in()
    preview.seek(6.5)
    preview.set_out()
    assert preview.trim_range == (2.0, 6.5)
    assert preview.clip_length.text() == "Clip length: 0:04.50"
    assert (preview.in_spin.value(), preview.out_spin.value()) == (2.0, 6.5)
    preview.in_spin.setValue(3.0)                         # typing a value works too
    assert preview.trim_range == (3.0, 6.5) and preview.engine.position == 3.0
    preview.out_spin.setValue(1.0)                        # out before in: in moves back
    assert preview.trim_range[1] == 1.0 and preview.trim_range[0] < 1.0

    preview.set_range(2.0, 6.5)
    clip_id = preview.add_to_timeline()
    assert clip_id and clip_ranges(ctx) == [("video.mp4", 2.0, 6.5)]
    assert win.timeline_panel.info.text() == "1 clip · 0:04.50"
    assert win.windowTitle().startswith("Demo*")
    assert win.undo_action.isEnabled() and win.undo_action.text() == "&Undo Add Clip"


def test_image_duration_and_audio_rules(workspace, qtbot):
    win, ctx, ids, _ = workspace
    preview = win.preview
    select(win, qtbot, ids["photo.jpg"])
    assert preview.duration_spin.isVisible() and not preview.in_spin.isVisible()
    assert preview.duration_spin.value() == DEFAULT_IMAGE_DURATION
    preview.duration_spin.setValue(5.0)
    assert preview.engine.duration == 5.0
    preview.add_to_timeline()
    assert clip_ranges(ctx) == [("photo.jpg", 0.0, 5.0)]

    select(win, qtbot, ids["song.mp3"])
    assert not preview.add_button.isEnabled()
    assert "later phase" in preview.add_button.toolTip()
    assert preview.engine.current_segment.media_type.value == "audio"
    assert preview.view.message == ""          # waveform placeholder, no error


# ----------------------------------------------------------------- timeline
def add_three(win, ctx, ids):
    win.timeline_panel.add_media([ids["video.mp4"], ids["photo.jpg"], ids["other.mov"]])
    return [c.id for c in ctx.timeline.clips()]


def test_add_selected_and_skip_audio(workspace, qtbot):
    win, ctx, ids, messages = workspace
    win.media_panel.select_ids([ids["video.mp4"], ids["song.mp3"]])
    win.add_to_timeline_action.trigger()
    assert [name for name, _, _ in clip_ranges(ctx)] == ["video.mp4"]
    assert messages and "song.mp3" in messages[-1]
    assert win.timeline_panel.view.selected_ids() == [ctx.timeline.clips()[0].id]


def test_reorder_with_buttons_drag_and_undo_redo(workspace, qtbot):
    win, ctx, ids, _ = workspace
    a, b, c = add_three(win, ctx, ids)
    panel, view = win.timeline_panel, win.timeline_panel.view

    view.select([a])
    panel.move_selected(1)
    assert [x.id for x in ctx.timeline.clips()] == [b, a, c]
    assert panel.left_button.isEnabled() and panel.right_button.isEnabled()

    # Drag clip c (last) to the very start with the mouse.
    clip_c = next(x for x in view.clips() if x.clip_id == c)
    rect = view.clip_rect(clip_c)
    start = QPoint(int(rect.center().x()), int(rect.center().y()))
    target = QPoint(int(view.x_for(0.0)) + 2, start.y())
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view, QPoint(start.x() - 20, start.y()))
    qtbot.mouseMove(view, target)
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)
    assert [x.id for x in ctx.timeline.clips()] == [c, b, a]
    assert win.undo_action.text() == "&Undo Move Clip"

    win.undo_action.trigger()
    assert [x.id for x in ctx.timeline.clips()] == [b, a, c]
    win.undo_action.trigger()
    assert [x.id for x in ctx.timeline.clips()] == [a, b, c]
    win.redo_action.trigger()
    win.redo_action.trigger()
    assert [x.id for x in ctx.timeline.clips()] == [c, b, a]
    assert not win.redo_action.isEnabled()


def test_remove_with_delete_key_and_undo(workspace, qtbot):
    win, ctx, ids, _ = workspace
    a, b, c = add_three(win, ctx, ids)
    view = win.timeline_panel.view
    view.select([a, c])
    view.setFocus()
    qtbot.keyClick(view, Qt.Key.Key_Delete)
    assert [x.id for x in ctx.timeline.clips()] == [b]
    assert ctx.media.items() and len(ctx.media.items()) == 4      # media stays in the library
    win.undo()
    assert [x.id for x in ctx.timeline.clips()] == [a, b, c]


def test_drop_media_from_library_at_position(workspace, qtbot):
    win, ctx, ids, _ = workspace
    a, b, c = add_three(win, ctx, ids)
    view = win.timeline_panel.view
    mime = QMimeData()
    mime.setData(MEDIA_MIME, ids["photo.jpg"].encode())
    gap_x = view.x_for(view.clips()[1].start) + 1          # just after the start of clip b → before b
    event = QDropEvent(QPointF(gap_x, TRACK_TOP + TRACK_HEIGHT / 2), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    view.dropEvent(event)
    order = [x.id for x in ctx.timeline.clips()]
    assert len(order) == 4 and order[0] == a and order[2] == b
    assert ctx.timeline.media(ctx.timeline.clips()[1].media_id).filename == "photo.jpg"


def test_library_items_are_draggable_with_ids(workspace):
    win, _, ids, _ = workspace
    model = win.media_panel.model
    indexes = [model.index(r, 0) for r in range(model.rowCount())]
    data = bytes(model.mimeData(indexes).data(MEDIA_MIME)).decode().splitlines()
    assert sorted(data) == sorted(ids.values())
    assert model.flags(indexes[0]) & Qt.ItemFlag.ItemIsDragEnabled


def test_edit_clip_in_preview_then_update_and_undo(workspace, qtbot):
    win, ctx, ids, _ = workspace
    a, b, c = add_three(win, ctx, ids)
    view, preview = win.timeline_panel.view, win.preview
    clip_a = view.clips()[0]
    rect = view.clip_rect(clip_a)
    qtbot.mouseDClick(view, Qt.MouseButton.LeftButton, pos=QPoint(int(rect.center().x()), int(rect.center().y())))
    assert preview.editing_clip_id == a and preview.mode == MODE_SOURCE
    assert preview.edit_banner.isVisible() and "clip 1 of 3" in preview.edit_label.text()
    assert not preview.update_button.isEnabled()          # nothing changed yet
    preview.set_range(1.0, 4.0)
    assert preview.update_button.isEnabled()
    preview.update_button.click()
    assert clip_ranges(ctx)[0] == ("video.mp4", 1.0, 4.0)
    assert win.undo_action.text() == "&Undo Trim Clip"
    win.undo()
    assert clip_ranges(ctx)[0] == ("video.mp4", 0.0, VIDEO_DURATION)

    # Editing an image clip changes its duration.
    preview.edit_clip(b)
    preview.duration_spin.setValue(7.5)
    preview.apply_to_clip()
    assert clip_ranges(ctx)[1] == ("photo.jpg", 0.0, 7.5)
    preview.stop_editing()
    assert not preview.edit_banner.isVisible()

    # The edited clip disappearing (undo of its creation) ends editing.
    preview.edit_clip(c)
    win.timeline_panel.remove_clips([c])
    assert preview.editing_clip_id is None


def test_timeline_playback_mode_and_playhead(workspace, qtbot):
    win, ctx, ids, _ = workspace
    add_three(win, ctx, ids)
    preview, view = win.preview, win.timeline_panel.view
    total = VIDEO_DURATION * 2 + DEFAULT_IMAGE_DURATION
    x = int(view.x_for(14.0))
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(x, 8))      # click on the ruler
    assert preview.mode == MODE_TIMELINE
    assert preview.engine.duration == pytest.approx(total)
    assert preview.engine.position == pytest.approx(14.0, abs=1 / view.pixels_per_second)
    assert preview.engine.current_segment.media_type.value == "image"
    assert view.playhead == pytest.approx(preview.engine.position)
    assert preview.title.text() == "Timeline · 3 clips"
    assert len(preview.scrub._markers) == 2

    preview.play()
    qtbot.waitUntil(lambda: view.playhead > 14.2, timeout=3000)
    preview.pause()
    # Switching back to Source remembers the timeline position.
    position = preview.engine.position
    preview.set_mode(MODE_SOURCE)
    preview.set_mode(MODE_TIMELINE)
    assert preview.engine.position == pytest.approx(position)


def test_timeline_edits_update_timeline_preview(workspace, qtbot):
    win, ctx, ids, _ = workspace
    a, b, c = add_three(win, ctx, ids)
    win.preview.show_timeline(0.0)
    win.timeline_panel.remove_clips([b])
    assert [s.clip_id for s in win.preview.engine.segments] == [a, c]
    win.undo()
    assert [s.clip_id for s in win.preview.engine.segments] == [a, b, c]


def test_save_and_reopen_restores_timeline(workspace, qtbot):
    win, ctx, ids, _ = workspace
    a, b, c = add_three(win, ctx, ids)
    ctx.timeline.set_range(a, 2.0, 5.0)
    ctx.timeline.move(c, 0)
    assert win.save_project()
    folder = ctx.projects.folder
    win.close_project()
    assert win.timeline_panel.view.clips() == [] and not win.undo_action.isEnabled()
    win.open_project(folder)
    assert [x.clip_id for x in win.timeline_panel.view.clips()] == [c, a, b]
    assert clip_ranges(ctx)[1] == ("video.mp4", 2.0, 5.0)
    assert win.preview.mode == MODE_TIMELINE          # an edited project opens on its timeline
    assert not win.undo_action.isEnabled()            # history does not survive reopening
    assert not win.windowTitle().startswith("Demo*")


def test_removing_library_media_used_on_timeline(workspace, qtbot):
    win, ctx, ids, messages = workspace
    add_three(win, ctx, ids)
    win.media_panel.select_ids([ids["video.mp4"]])
    win.media_panel.answers = [False]
    win.media_panel.remove_selected()
    assert "1 clip(s) on the timeline" in messages[-1] and len(ctx.timeline.clips()) == 3
    win.media_panel.answers = [True]
    win.media_panel.remove_selected()
    assert [name for name, _, _ in clip_ranges(ctx)] == ["photo.jpg", "other.mov"]
    assert not win.undo_action.isEnabled()


def test_missing_media_is_flagged_on_timeline_and_in_preview(workspace, qtbot, tmp_path):
    win, ctx, ids, _ = workspace
    add_three(win, ctx, ids)
    (tmp_path / "media" / "video.mp4").unlink()
    win.media_panel.recheck()
    qtbot.waitUntil(lambda: ctx.timeline.media(ids["video.mp4"]).status is MediaStatus.MISSING, timeout=5000)
    qtbot.waitUntil(lambda: win.timeline_panel.view.clips()[0].missing, timeout=2000)
    win.preview.show_timeline(1.0)
    assert "Media file missing" in win.preview.view.message and "video.mp4" in win.preview.view.message


def test_keyboard_shortcuts_for_in_out_and_play(workspace, qtbot):
    win, ctx, ids, _ = workspace
    select(win, qtbot, ids["video.mp4"])
    win.activateWindow()
    win.preview.scrub.setFocus()
    qtbot.waitUntil(lambda: win.isActiveWindow(), timeout=2000)
    win.preview.seek(1.5)
    qtbot.keyClick(win.preview.scrub, Qt.Key.Key_I)
    win.preview.seek(3.0)
    qtbot.keyClick(win.preview.scrub, Qt.Key.Key_O)
    assert win.preview.trim_range == (1.5, 3.0)
    qtbot.keyClick(win.preview.scrub, Qt.Key.Key_Space)
    assert win.preview.engine.playing
    qtbot.keyClick(win.preview.scrub, Qt.Key.Key_Space)
    assert not win.preview.engine.playing
