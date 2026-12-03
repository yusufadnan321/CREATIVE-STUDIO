"""Properties panel: settings for whatever is selected on the timeline.

* video clip(s) selected → the clip's own sound volume / mute;
* an overlay or music clip selected → a summary and an Edit button;
* nothing selected → the project's audio mix (original sound vs. music) and its brand.

All changes are undoable timeline edits, except the brand choice, which is a project
setting (saved with the project).
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from creative_studio.app.context import AppContext
from creative_studio.core.audio import MAX_VOLUME, AudioMix
from creative_studio.core.overlays import KIND_TEXT
from creative_studio.errors import CreativeStudioError
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.overlay_controller import OverlayController
from creative_studio.ui.signals import ProjectSignals, TimelineSignals

PAGE_PROJECT, PAGE_CLIPS, PAGE_ITEM = 0, 1, 2


class _BrandSignals(QObject):
    changed = Signal()


class VolumeControl(QWidget):
    """Slider + percentage box, 0–200 %. Emits the new volume (1.0 = 100 %) when the user
    finishes changing it."""

    committed = Signal(float)

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(0, round(MAX_VOLUME * 100))
        self.slider.setObjectName(f"{name}Slider")
        self.box = QSpinBox(self)
        self.box.setRange(0, round(MAX_VOLUME * 100))
        self.box.setSuffix(" %")
        self.box.setObjectName(f"{name}Box")
        self.box.setKeyboardTracking(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.box)
        self.slider.valueChanged.connect(self.box.setValue)
        self.slider.sliderReleased.connect(self._commit)
        self.box.valueChanged.connect(self._box_changed)

    def _box_changed(self, value: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        if not self.slider.isSliderDown():
            self._commit()

    def _commit(self) -> None:
        self.committed.emit(self.box.value() / 100)

    def set_volume(self, volume: float) -> None:
        for w in (self.slider, self.box):
            w.blockSignals(True)
            w.setValue(round(volume * 100))
            w.blockSignals(False)

    def volume(self) -> float:
        return self.box.value() / 100


class PropertiesPanel(QWidget):
    status_message = Signal(str)
    manage_brands_requested = Signal()

    def __init__(self, context: AppContext, controller: OverlayController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("propertiesPanel")
        self.context = context
        self.controller = controller
        self._selected: list[str] = []
        self._syncing = False

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._project_page())
        self.stack.addWidget(self._clips_page())
        self.stack.addWidget(self._item_page())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.stack)
        layout.addStretch(1)

        self._timeline_signals = TimelineSignals(context.timeline, self)
        self._timeline_signals.changed.connect(self.refresh)
        self._project_signals = ProjectSignals(context.projects, self)
        self._project_signals.changed.connect(self.refresh)
        self._brand_signals = _BrandSignals(self)
        context.brands.add_listener(self._brand_signals.changed.emit)
        self._brand_signals.changed.connect(self.refresh)
        self.refresh()

    # ------------------------------------------------------------- pages
    def _project_page(self) -> QWidget:
        page = QWidget(self)
        mix = QGroupBox("Audio mix", page)
        self.original_volume = VolumeControl("originalVolume", mix)
        self.music_volume = VolumeControl("musicVolume", mix)
        self.original_volume.committed.connect(lambda v: self._set_mix(original=v))
        self.music_volume.committed.connect(lambda v: self._set_mix(music=v))
        form = QFormLayout(mix)
        form.addRow("Video sound:", self.original_volume)
        form.addRow("Music:", self.music_volume)
        hint = QLabel("Both are mixed in the exported video. Per-clip volume: select a clip.", mix)
        hint.setWordWrap(True)
        form.addRow(hint)

        brand = QGroupBox("Brand", page)
        self.brand_combo = QComboBox(brand)
        self.brand_combo.setObjectName("brandCombo")
        self.brand_combo.activated.connect(lambda _i: self._brand_chosen())
        manage = QPushButton("Manage Brands…", brand)
        manage.clicked.connect(self.manage_brands_requested)
        self.apply_brand_button = QPushButton("Apply Brand to Text", brand)
        self.apply_brand_button.setObjectName("applyBrandButton")
        self.apply_brand_button.setToolTip("Restyle existing text overlays with this brand's fonts and colours "
                                           "(undoable)")
        self.apply_brand_button.clicked.connect(self.controller.apply_brand_to_text)
        self.brand_note = QLabel(brand)
        self.brand_note.setWordWrap(True)
        b = QVBoxLayout(brand)
        b.addWidget(self.brand_combo)
        b.addWidget(self.brand_note)
        b.addWidget(self.apply_brand_button)
        b.addWidget(manage)

        return self._page(page, mix, brand)

    @staticmethod
    def _page(page: QWidget, *groups: QWidget) -> QWidget:
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        for group in groups:
            layout.addWidget(group)
        layout.addStretch(1)              # keep the groups at the top
        return page

    def _clips_page(self) -> QWidget:
        page = QWidget(self)
        group = QGroupBox("Clip sound", page)
        self.clip_title = QLabel(group)
        self.clip_title.setWordWrap(True)
        self.clip_volume = VolumeControl("clipVolume", group)
        self.clip_volume.committed.connect(self._set_clip_volume)
        self.mute = QCheckBox("Mute", group)
        self.mute.setObjectName("muteCheck")
        self.mute.toggled.connect(self._mute_toggled)
        form = QFormLayout(group)
        form.addRow(self.clip_title)
        form.addRow("Volume:", self.clip_volume)
        form.addRow(self.mute)
        return self._page(page, group)

    def _item_page(self) -> QWidget:
        page = QWidget(self)
        group = QGroupBox("", page)
        self.item_group = group
        self.item_summary = QLabel(group)
        self.item_summary.setObjectName("itemSummary")
        self.item_summary.setWordWrap(True)
        self.item_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.edit_item_button = QPushButton("Edit…", group)
        self.edit_item_button.setObjectName("editItemButton")
        self.edit_item_button.clicked.connect(self._edit_item)
        self.remove_item_button = QPushButton("Remove", group)
        self.remove_item_button.clicked.connect(self._remove_items)
        g = QVBoxLayout(group)
        g.addWidget(self.item_summary)
        g.addWidget(self.edit_item_button)
        g.addWidget(self.remove_item_button)
        return self._page(page, group)

    # ------------------------------------------------------------ refresh
    def set_selection(self, ids: list[str]) -> None:
        self._selected = list(ids)
        self.refresh()

    def refresh(self) -> None:
        is_open = self.context.projects.is_open
        self.setEnabled(is_open)
        if not is_open:
            self.stack.setCurrentIndex(PAGE_PROJECT)
            return
        timeline = self.context.timeline
        clips = [c for i in self._selected if (c := timeline.clip(i)) is not None]
        items = [i for i in self._selected if timeline.overlay(i) or timeline.music_clip(i)]
        if clips:
            self._show_clips(clips)
        elif items:
            self._show_items(items)
        else:
            self._show_project()

    def _show_project(self) -> None:
        self.stack.setCurrentIndex(PAGE_PROJECT)
        mix = self.context.timeline.mix()
        self.original_volume.set_volume(mix.original_volume)
        self.music_volume.set_volume(mix.music_volume)
        brands = self.context.brands
        current = brands.project_brand()
        self.brand_combo.clear()
        self.brand_combo.addItem("No brand", None)
        for brand in brands.brands():
            self.brand_combo.addItem(brand.name, brand.id)
        self.brand_combo.setCurrentIndex(max(0, self.brand_combo.findData(current.id if current else None)))
        has_text = any(o.kind == KIND_TEXT for o in self.context.timeline.overlays())
        self.apply_brand_button.setEnabled(current is not None and has_text)
        self.brand_note.setText(
            "New text, logos and shapes use this brand's fonts, colours and logo." if current else
            "Without a brand, new overlays use the plain built-in styles." if brands.brands() else
            "No brand profiles yet. Create one with Manage Brands… (optional).")

    def _show_clips(self, clips) -> None:
        self.stack.setCurrentIndex(PAGE_CLIPS)
        timeline = self.context.timeline
        names = [(timeline.media(c.media_id).filename if timeline.media(c.media_id) else "?") for c in clips]
        self.clip_title.setText(names[0] if len(names) == 1 else f"{len(names)} clips selected")
        volume = clips[0].volume
        self._syncing = True
        self.clip_volume.set_volume(volume)
        self.mute.setChecked(all(c.volume == 0 for c in clips))
        self._syncing = False
        self.clip_volume.setEnabled(not self.mute.isChecked())

    def _show_items(self, ids: list[str]) -> None:
        self.stack.setCurrentIndex(PAGE_ITEM)
        timeline = self.context.timeline
        if len(ids) > 1:
            self.item_group.setTitle(f"{len(ids)} items")
            self.item_summary.setText("Several overlays / music clips are selected.")
            self.edit_item_button.setEnabled(False)
            return
        self.edit_item_button.setEnabled(True)
        overlay = timeline.overlay(ids[0])
        if overlay is not None:
            self.item_group.setTitle({"text": "Text", "image": "Image / logo", "shape": "Shape"}[overlay.kind])
            lines = [overlay.label]
            if overlay.kind == KIND_TEXT:
                lines.append(f"{overlay.style.font_family}, {overlay.style.font_size:g} px, {overlay.style.color}")
            lines.append(f"Shown {format_timecode(overlay.start)} – {format_timecode(overlay.end)}")
            self.item_summary.setText("\n".join(lines))
            return
        clip = timeline.music_clip(ids[0])
        item = timeline.media(clip.media_id)
        self.item_group.setTitle("Music")
        self.item_summary.setText(
            f"{item.filename if item else '(missing file)'}\n"
            f"Plays {format_timecode(clip.start)} – {format_timecode(clip.end)} "
            f"(file {format_timecode(clip.source_in)} – {format_timecode(clip.source_out)})\n"
            f"Volume {round(clip.volume * 100)} %, fade in {clip.fade_in:g} s, out {clip.fade_out:g} s")

    # ------------------------------------------------------------- edits
    def _apply(self, action) -> None:
        try:
            action()
        except CreativeStudioError as exc:
            self.status_message.emit(exc.user_message)

    def _set_mix(self, original: float | None = None, music: float | None = None) -> None:
        mix = self.context.timeline.mix()
        new = AudioMix(original_volume=mix.original_volume if original is None else original,
                       music_volume=mix.music_volume if music is None else music)
        self._apply(lambda: self.context.timeline.set_mix(new))

    def _clip_ids(self) -> list[str]:
        return [i for i in self._selected if self.context.timeline.clip(i) is not None]

    def _set_clip_volume(self, volume: float) -> None:
        if not self._syncing:
            self._apply(lambda: self.context.timeline.set_volume(self._clip_ids(), volume))

    def _mute_toggled(self, muted: bool) -> None:
        if self._syncing:
            return
        volume = 0.0 if muted else (self.clip_volume.volume() or 1.0)
        self._apply(lambda: self.context.timeline.set_volume(self._clip_ids(), volume))

    def _brand_chosen(self) -> None:
        self._apply(lambda: self.context.brands.set_project_brand(self.brand_combo.currentData()))

    def _edit_item(self) -> None:
        if len(self._selected) == 1:
            self.controller.edit_item(self._selected[0])

    def _remove_items(self) -> None:
        self._apply(lambda: self.context.timeline.remove_any(list(self._selected)))
