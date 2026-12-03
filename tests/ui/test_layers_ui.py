"""Phase 5 in the real main window: text/logo/shape overlays, background music, the
Properties panel (clip volume, audio mix, brand choice) and the brand manager.

Modal dialogs are driven through the controller's ``exec_dialog`` hook."""

import pytest
from conftest import wait_for_environment, write_media
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QMessageBox

from creative_studio.core.brand import BrandProfile
from creative_studio.core.overlays import KIND_IMAGE, KIND_SHAPE, KIND_TEXT
from creative_studio.ui.dialogs.brand_dialog import BrandEditor, BrandManagerDialog
from creative_studio.ui.dialogs.music_dialog import MusicDialog
from creative_studio.ui.dialogs.overlay_dialog import OverlayDialog
from creative_studio.ui.panels.properties_panel import PAGE_CLIPS, PAGE_ITEM, PAGE_PROJECT
from creative_studio.ui.widgets.timeline_view import LANE_MUSIC, LANE_OVERLAY

pytestmark = pytest.mark.ui

VIDEO_DURATION = 12.5   # fake_probe
SONG_DURATION = 95.0


@pytest.fixture
def studio(qtbot, make_context, tmp_path, monkeypatch):
    ctx = make_context()
    wait_for_environment(ctx)
    from creative_studio.ui.main_window import MainWindow

    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    messages = []
    win.overlays.info = lambda title, text: messages.append(text)
    monkeypatch.setattr(win, "ask_save_changes", lambda name: QMessageBox.StandardButton.Discard)
    ctx.projects.create(tmp_path / "projects", "Demo")
    files = [write_media(tmp_path / "media", n) for n in ("video.mp4", "song.mp3")]
    with qtbot.waitSignal(win.media_panel.import_finished, timeout=10000):
        win.media_panel.import_paths(files)
    ids = {i.filename: i.id for i in ctx.media.items()}
    ctx.timeline.add_media([ids["video.mp4"]])
    logo = tmp_path / "logo.png"
    image = QImage(200, 100, QImage.Format.Format_ARGB32)
    image.fill(QColor(255, 0, 0, 128))
    image.save(str(logo))
    yield win, ctx, ids, messages, logo
    win.preview.shutdown()


def accept_with(edit):
    """An exec_dialog replacement: apply ``edit`` to the dialog, then accept it."""
    seen = []

    def run(dialog):
        seen.append(dialog)
        edit(dialog)
        return True
    run.seen = seen
    return run


def test_add_bangla_text_from_the_timeline_toolbar(studio, qtbot):
    win, ctx, _, _, _ = studio
    win.overlays.exec_dialog = accept_with(lambda d: d.text_edit.setPlainText("আমার সোনার বাংলা"))
    win.timeline_panel.text_button.click()
    overlays = ctx.timeline.overlays()
    assert len(overlays) == 1 and overlays[0].kind == KIND_TEXT and overlays[0].text == "আমার সোনার বাংলা"
    assert overlays[0].style.name == "Title"
    lanes = win.timeline_panel.view.lane_items()
    assert [(i.lane, i.label) for i in lanes] == [(LANE_OVERLAY, "T  আমার সোনার বাংলা")]
    assert ctx.timeline.undo_text == "Add Text"
    win.undo()
    assert ctx.timeline.overlays() == [] and win.timeline_panel.view.lane_items() == []


def test_text_style_menu_and_dialog_controls(studio):
    win, ctx, _, _, _ = studio
    panel = win.timeline_panel
    panel._fill_text_menu()
    names = [a.text() for a in panel.text_menu.actions()]
    assert names[:2] == ["Add Title", "Add Subtitle"]

    def edit(d: OverlayDialog):
        d.text_edit.setPlainText("Grand opening\nনতুন দোকান")
        d.font_size.setValue(72)
        d.bold.setChecked(True)
        d.color.set_color("#FFCC00")
        d.align.setCurrentIndex(d.align.findData("left"))
        d.panel.setChecked(True)
        d.place("top-left")
        d.start.setValue(1.0)
        d.duration.setValue(4.0)
        d.fade_in.setValue(0.5)
    win.overlays.exec_dialog = accept_with(edit)
    win.overlays.add_text("Subtitle")
    o = ctx.timeline.overlays()[0]
    assert o.style.name == "Subtitle" and o.style.font_size == 72 and o.style.bold
    assert (o.style.color, o.style.align, o.style.background) == ("#FFCC00", "left", True)
    assert (o.anchor, o.start, o.duration, o.fade_in) == ("top-left", 1.0, 4.0, 0.5)


def test_save_reusable_style_from_the_dialog(studio):
    win, ctx, _, _, _ = studio

    def edit(d: OverlayDialog):
        d.font_size.setValue(99)
        d.ask_style_name = lambda: "Promo"
        d.save_current_style()
    win.overlays.exec_dialog = accept_with(edit)
    win.overlays.add_text()
    assert ctx.brands.user_style_names() == ["Promo"] and ctx.brands.style("Promo").font_size == 99
    win.timeline_panel._fill_text_menu()
    assert "Add Promo" in [a.text() for a in win.timeline_panel.text_menu.actions()]


def test_cancelled_dialog_changes_nothing(studio):
    win, ctx, _, _, _ = studio
    before = ctx.timeline.undo_text
    win.overlays.exec_dialog = lambda d: False
    assert win.overlays.add_text() is None and win.overlays.add_shape() is None
    assert ctx.timeline.overlays() == [] and ctx.timeline.undo_text == before


def test_add_logo_from_brand_and_image_from_file(studio):
    win, ctx, _, messages, logo = studio
    win.overlays.exec_dialog = accept_with(lambda d: d.width_box.setValue(15))
    win.overlays.choose_image = lambda: logo
    win.overlays.add_logo()                                   # no brand: asks for an image
    brand = ctx.brands.save_brand(BrandProfile("Shop"), logo_source=logo)
    ctx.brands.set_project_brand(brand.id)
    win.overlays.choose_image = lambda: pytest.fail("the brand logo should be used")
    win.overlays.add_logo()
    first, second = ctx.timeline.overlays()
    assert first.kind == second.kind == KIND_IMAGE
    assert first.image_path == str(logo) and second.image_path == brand.logo_path != str(logo)
    assert second.anchor == "top-right" and second.width == 0.15
    assert (second.start, second.duration) == (0.0, VIDEO_DURATION)     # logos default to the whole video


def test_missing_image_is_refused(studio, tmp_path):
    win, ctx, _, messages, _ = studio
    win.overlays.exec_dialog = accept_with(lambda d: None)
    assert win.overlays.add_image(tmp_path / "nope.png") is None
    assert ctx.timeline.overlays() == [] and "not found" in messages[-1]


def test_shape_uses_brand_colour(studio):
    win, ctx, _, _, _ = studio
    brand = ctx.brands.save_brand(BrandProfile("B", colors={"secondary": "#123456"}))
    ctx.brands.set_project_brand(brand.id)
    win.overlays.exec_dialog = accept_with(lambda d: None)
    win.overlays.add_shape()
    shape = ctx.timeline.overlays()[0]
    assert shape.kind == KIND_SHAPE and shape.fill_color == "#123456" and shape.width == 1.0


def test_add_and_edit_music(studio):
    win, ctx, ids, _, _ = studio

    def edit(d: MusicDialog):
        assert d.source_out.value() == VIDEO_DURATION          # fits the video by default
        d.start.setValue(2.0)
        d.fit_to_video()
        d.volume.setValue(60)
        d.fade_out.setValue(3.0)
    win.overlays.exec_dialog = accept_with(edit)
    win.timeline_panel.music_button.click()
    clip_id = ctx.timeline.music()[0].id
    clip = ctx.timeline.music_clip(clip_id)
    assert (clip.media_id, clip.start, clip.source_in) == (ids["song.mp3"], 2.0, 0.0)
    assert clip.source_out == pytest.approx(VIDEO_DURATION - 2.0) and clip.volume == 0.6 and clip.fade_out == 3
    lanes = win.timeline_panel.view.lane_items()
    assert [(i.lane, i.label) for i in lanes] == [(LANE_MUSIC, "♪  song.mp3")]
    win.overlays.exec_dialog = accept_with(lambda d: (d.source_in.setValue(30), d.source_out.setValue(40)))
    win.timeline_panel.edit_item(clip_id)                     # double-click routes here
    clip = ctx.timeline.music_clip(clip_id)
    assert (clip.source_in, clip.source_out) == (30, 40) and ctx.timeline.undo_text == "Edit Music"


def test_music_needs_an_audio_file(studio):
    win, ctx, ids, messages, _ = studio
    ctx.media.remove([ids["song.mp3"]])
    assert win.overlays.audio_items() == []
    assert win.overlays.add_music() is None and "Import an audio file" in messages[-1]


def test_lane_selection_drives_properties_and_delete(studio, qtbot):
    win, ctx, _, _, _ = studio
    win.overlays.exec_dialog = accept_with(lambda d: None)
    overlay_id = win.overlays.add_text()
    view, props = win.timeline_panel.view, win.properties
    assert props.stack.currentIndex() == PAGE_PROJECT
    view.select([overlay_id])
    assert props.stack.currentIndex() == PAGE_ITEM and "Your text" in props.item_summary.text()
    assert win.timeline_panel.remove_button.isEnabled() and win.timeline_panel.edit_button.isEnabled()
    assert not win.timeline_panel.left_button.isEnabled()      # clip-only actions stay off
    win.overlays.exec_dialog = accept_with(lambda d: d.text_edit.setPlainText("Edited"))
    props.edit_item_button.click()
    assert ctx.timeline.overlay(overlay_id).text == "Edited"
    win.timeline_panel._remove_selected()
    assert ctx.timeline.overlays() == []
    assert props.stack.currentIndex() == PAGE_PROJECT


def test_clip_volume_and_mute_from_properties(studio):
    win, ctx, _, _, _ = studio
    clip_id = ctx.timeline.clips()[0].id
    win.timeline_panel.view.select([clip_id])
    props = win.properties
    assert props.stack.currentIndex() == PAGE_CLIPS and "video.mp4" in props.clip_title.text()
    props.clip_volume.box.setValue(40)
    assert ctx.timeline.clip(clip_id).volume == 0.4
    props.mute.setChecked(True)
    assert ctx.timeline.clip(clip_id).volume == 0 and not props.clip_volume.isEnabled()
    win.undo()
    assert ctx.timeline.clip(clip_id).volume == 0.4


def test_audio_mix_and_brand_choice(studio):
    win, ctx, _, _, _ = studio
    props = win.properties
    props.original_volume.box.setValue(50)
    props.music_volume.box.setValue(120)
    assert (ctx.timeline.mix().original_volume, ctx.timeline.mix().music_volume) == (0.5, 1.2)
    assert [props.brand_combo.itemText(i) for i in range(props.brand_combo.count())] == ["No brand"]
    brand = ctx.brands.save_brand(BrandProfile("Café", heading_font="Georgia"))
    assert props.brand_combo.count() == 2
    props.brand_combo.setCurrentIndex(1)
    props._brand_chosen()
    assert ctx.projects.project.brand_id == brand.id
    props.brand_combo.setCurrentIndex(0)
    props._brand_chosen()
    assert ctx.projects.project.brand_id is None


def test_apply_brand_to_existing_text(studio):
    win, ctx, _, _, _ = studio
    win.overlays.exec_dialog = accept_with(lambda d: None)
    win.overlays.add_text("Title")
    win.overlays.add_text("Subtitle")
    original_font = ctx.timeline.overlays()[0].style.font_family
    brand = ctx.brands.save_brand(BrandProfile("B", heading_font="Georgia", body_font="Nirmala UI",
                                               colors={"primary": "#FF0000", "text": "#00FF00"}))
    ctx.brands.set_project_brand(brand.id)
    assert win.properties.apply_brand_button.isEnabled()
    win.properties.apply_brand_button.click()
    title, subtitle = ctx.timeline.overlays()
    assert (title.style.font_family, title.style.color) == ("Georgia", "#FF0000")
    assert (subtitle.style.font_family, subtitle.style.color) == ("Nirmala UI", "#00FF00")
    assert ctx.timeline.undo_text == "Apply Brand B"
    win.undo()
    assert ctx.timeline.overlays()[0].style.font_family == original_font != "Georgia"


def test_brand_manager_create_edit_use_delete(studio, tmp_path):
    win, ctx, _, _, logo = studio
    dialog = BrandManagerDialog(ctx.brands, win)

    def fill(editor: BrandEditor):
        editor.name.setText("Bakery ✓")
        editor.colors["primary"].set_color("#AA5500")
        editor.set_logo_source(logo)
        return True
    dialog.exec_editor = fill
    dialog.new_brand()
    brand = ctx.brands.brands()[0]
    assert brand.name == "Bakery ✓" and brand.colors["primary"] == "#AA5500"
    assert brand.logo_path.endswith("logo.png") and brand.logo_path != str(logo) and logo.exists()
    dialog.exec_editor = lambda editor: (editor.name.setText("Bakery 2"), True)[1]
    dialog.edit_selected()
    assert ctx.brands.brands()[0].name == "Bakery 2" and ctx.brands.brands()[0].logo_path == brand.logo_path
    dialog.use_selected()
    assert ctx.projects.project.brand_id == brand.id and "(this project)" in dialog.list.item(0).text()
    dialog.confirm_delete = lambda name: True
    dialog.delete_selected()
    assert ctx.brands.brands() == [] and ctx.projects.project.brand_id is None
    assert "No brand profiles yet" in dialog.status.text()


def test_layer_actions_follow_project_state(studio):
    win, ctx, _, _, _ = studio
    assert all(a.isEnabled() for a in win.layer_actions)
    win.close_project()
    assert not any(a.isEnabled() for a in win.layer_actions)
    assert not win.properties.isEnabled()


def test_overlapping_lane_items_are_stacked_in_rows(studio):
    from creative_studio.ui.widgets.timeline_view import MAX_LANE_ROWS, LaneItem, pack_rows

    items = [LaneItem("a", LANE_OVERLAY, "a", 0, 5), LaneItem("b", LANE_OVERLAY, "b", 1, 2),
             LaneItem("c", LANE_OVERLAY, "c", 3.5, 1), LaneItem("d", LANE_OVERLAY, "d", 5, 1)]
    assert pack_rows(items) == {"a": 0, "b": 1, "c": 1, "d": 0}
    many = [LaneItem(str(i), LANE_OVERLAY, "x", 0, 5) for i in range(MAX_LANE_ROWS + 3)]
    assert max(pack_rows(many).values()) == MAX_LANE_ROWS - 1

    win, ctx, _, _, _ = studio
    view = win.timeline_panel.view
    height = view.height()
    win.overlays.exec_dialog = accept_with(lambda d: None)
    first, second = win.overlays.add_text(), win.overlays.add_shape()       # both start at 0
    rects = {i.item_id: view.lane_rect(i) for i in view.lane_items()}
    assert not rects[first].intersects(rects[second])                        # nothing hidden
    assert view.height() > height
    assert win.timeline_panel.scroll.height() >= view.height()
    win.undo()
    win.undo()
    assert view.height() == height


def test_overlay_editor_shows_a_video_still_behind_the_preview(studio, qtbot):
    win, ctx, _, _, _ = studio
    backend = ctx.preview_backend()
    grabs_before = len(backend.grabs)
    shown = []

    def run(dialog):
        dialog.show()
        qtbot.waitUntil(lambda: dialog._background is not None, timeout=3000)
        shown.append(dialog._background.size())
        return False
    win.overlays.exec_dialog = run
    win.overlays.add_text()
    assert len(backend.grabs) == grabs_before + 1 and "video.mp4" in backend.grabs[-1][0]
    assert shown and not shown[0].isEmpty()
