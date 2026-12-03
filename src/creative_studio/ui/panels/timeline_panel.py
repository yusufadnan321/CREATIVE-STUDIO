"""Timeline panel: toolbars + scrollable clip track with overlay and music lanes.

Every edit goes through ``TimelineService`` (undoable). The panel tells the main
window when the user wants to play a position or edit a clip in the preview.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QResizeEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QScrollArea,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from creative_studio.app.context import AppContext
from creative_studio.core.media import MediaStatus
from creative_studio.core.overlays import KIND_IMAGE, KIND_TEXT, SHAPE_BAR, SHAPE_ELLIPSE, SHAPE_RECTANGLE
from creative_studio.core.timeline import (
    DEFAULT_TRANSITION_DURATION,
    MAX_TRANSITION_DURATION,
    TRANSITION_CROSSFADE,
    TRANSITION_CUT,
    Timeline,
)
from creative_studio.errors import CreativeStudioError
from creative_studio.services.timeline_service import AddResult
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.signals import MediaSignals, TimelineSignals
from creative_studio.ui.overlay_controller import OverlayController
from creative_studio.ui.widgets.timeline_view import (
    DEFAULT_PPS,
    LANE_MUSIC,
    LANE_OVERLAY,
    MAX_PPS,
    MIN_PPS,
    ClipView,
    LaneItem,
    TimelineView,
)

log = logging.getLogger(__name__)

_ZOOM_STEPS = 100   # slider resolution (logarithmic between MIN_PPS and MAX_PPS)


def _pps_to_slider(pps: float) -> int:
    return round((math.log(pps) - math.log(MIN_PPS)) / (math.log(MAX_PPS) - math.log(MIN_PPS)) * _ZOOM_STEPS)


def _slider_to_pps(value: int) -> float:
    return math.exp(math.log(MIN_PPS) + value / _ZOOM_STEPS * (math.log(MAX_PPS) - math.log(MIN_PPS)))


class TimelinePanel(QWidget):
    seek_requested = Signal(float)          # timeline position to show in the preview
    edit_clip_requested = Signal(str)       # clip id to open in the preview
    add_selected_requested = Signal()       # "Add Selected Media" (the window knows the selection)
    status_message = Signal(str)
    selection_changed = Signal(list)        # selected ids: clips, overlays and music clips

    def __init__(self, context: AppContext, undo_action: QAction | None = None,
                 redo_action: QAction | None = None, parent: QWidget | None = None,
                 controller: OverlayController | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("timelinePanel")
        self.context = context
        self.controller = controller
        self._timeline = context.timeline
        self._fitted_once = False

        self.view = TimelineView(self)
        self.view.menu_builder = self._build_menu
        self.view.seek_requested.connect(self.seek_requested)
        self.view.move_requested.connect(self.move_clip)
        self.view.remove_requested.connect(self.remove_clips)
        self.view.edit_requested.connect(self.edit_item)
        self.view.media_dropped.connect(self.add_media)
        self.view.selection_changed.connect(self._update_buttons)
        self.view.selection_changed.connect(lambda: self.selection_changed.emit(self.view.selected_ids()))

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("timelineScroll")
        self.scroll.setWidget(self.view)
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._fit_scroll_height()

        self.add_button = self._button("Add Selected Media", "Add the media selected in the library to the end",
                                       self.add_selected_requested.emit, "addSelectedButton")
        self.edit_button = self._button("Edit…", "Trim the selected clip in the preview, or edit the selected "
                                        "text, image, shape or music (Enter / double-click)",
                                        self._edit_selected, "editClipButton")
        self.left_button = self._button("◀ Move", "Move the selected clip earlier (Alt+Left)",
                                        lambda: self.move_selected(-1), "moveLeftButton")
        self.left_button.setShortcut("Alt+Left")
        self.right_button = self._button("Move ▶", "Move the selected clip later (Alt+Right)",
                                         lambda: self.move_selected(1), "moveRightButton")
        self.right_button.setShortcut("Alt+Right")
        self.remove_button = self._button("Remove", "Remove the selected clips from the timeline (Delete).\n"
                                          "The media stays in the library.", self._remove_selected,
                                          "removeClipButton")
        self.transition_combo = QComboBox(self)
        self.transition_combo.setObjectName("transitionCombo")
        self.transition_combo.addItem("Cut", TRANSITION_CUT)
        self.transition_combo.addItem("Crossfade", TRANSITION_CROSSFADE)
        self.transition_combo.setToolTip("How the selected clip(s) change into the NEXT clip")
        self.transition_combo.activated.connect(lambda _i: self.apply_transition())
        self.transition_length = QDoubleSpinBox(self)
        self.transition_length.setObjectName("transitionLength")
        self.transition_length.setRange(0.1, MAX_TRANSITION_DURATION)
        self.transition_length.setSingleStep(0.1)
        self.transition_length.setDecimals(1)
        self.transition_length.setSuffix(" s")
        self.transition_length.setValue(DEFAULT_TRANSITION_DURATION)
        self.transition_length.setKeyboardTracking(False)
        self.transition_length.setToolTip("Crossfade length. A crossfade never takes more than half of "
                                          "either clip.")
        self.transition_length.valueChanged.connect(lambda _v: self._length_changed())
        self._syncing = False

        self.undo_button = QToolButton(self)
        self.redo_button = QToolButton(self)
        if undo_action is not None:
            self.undo_button.setDefaultAction(undo_action)
        if redo_action is not None:
            self.redo_button.setDefaultAction(redo_action)

        self.zoom = QSlider(Qt.Orientation.Horizontal, self)
        self.zoom.setObjectName("zoomSlider")
        self.zoom.setRange(0, _ZOOM_STEPS)
        self.zoom.setValue(_pps_to_slider(DEFAULT_PPS))
        self.zoom.setFixedWidth(120)
        self.zoom.setToolTip("Zoom")
        self.zoom.valueChanged.connect(lambda v: self.view.set_pixels_per_second(_slider_to_pps(v)))
        self.fit_button = self._button("Fit", "Show the whole timeline", self.fit, "fitButton")
        self.info = QLabel(self)
        self.info.setObjectName("timelineInfo")

        bar = QHBoxLayout()
        for w in (self.add_button, self.edit_button, self.left_button, self.right_button, self.remove_button):
            bar.addWidget(w)
        bar.addSpacing(12)
        bar.addWidget(QLabel("Transition", self))
        bar.addWidget(self.transition_combo)
        bar.addWidget(self.transition_length)
        bar.addSpacing(12)
        bar.addWidget(self.undo_button)
        bar.addWidget(self.redo_button)
        bar.addStretch(1)
        bar.addWidget(self.info)
        bar.addSpacing(12)
        bar.addWidget(QLabel("Zoom", self))
        bar.addWidget(self.zoom)
        bar.addWidget(self.fit_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(bar)
        layout.addLayout(self._layer_bar())
        layout.addWidget(self.scroll)
        layout.addStretch(1)

        self._timeline_signals = TimelineSignals(self._timeline, self)
        self._timeline_signals.changed.connect(self.refresh)
        self._media_signals = MediaSignals(context.media, self)
        self._media_signals.changed.connect(self.refresh)
        self.refresh()

    def _layer_bar(self) -> QHBoxLayout:
        """Second toolbar row: add text, logo/image, shapes and music."""
        c = self.controller
        self.text_button = self._button("Add Text", "Add a text overlay at the playhead (click the arrow for "
                                        "title/subtitle styles)", lambda: c and c.add_text(), "addTextButton")
        self.text_menu = QMenu(self)
        self.text_menu.aboutToShow.connect(self._fill_text_menu)
        self.text_button.setMenu(self.text_menu)
        self.text_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.logo_button = self._button("Add Logo", "Add the project brand's logo (or choose a transparent PNG)",
                                        lambda: c and c.add_logo(), "addLogoButton")
        self.image_button = self._button("Add Image…", "Add a picture or transparent PNG on top of the video",
                                         lambda: c and c.add_image(), "addImageButton")
        self.shape_button = self._button("Add Shape", "Add a background bar or panel (arrow: more shapes)",
                                         lambda: c and c.add_shape(SHAPE_BAR), "addShapeButton")
        shape_menu = QMenu(self)
        for label, shape in (("Bar (full width)", SHAPE_BAR), ("Rectangle", SHAPE_RECTANGLE),
                             ("Ellipse", SHAPE_ELLIPSE)):
            shape_menu.addAction(label, lambda s=shape: c and c.add_shape(s))
        self.shape_button.setMenu(shape_menu)
        self.shape_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.music_button = self._button("Add Music…", "Add background music from an audio file in the "
                                         "Media Library", lambda: c and c.add_music(), "addMusicButton")
        bar = QHBoxLayout()
        for w in (self.text_button, self.logo_button, self.image_button, self.shape_button, self.music_button):
            w.setEnabled(c is not None)
            bar.addWidget(w)
        bar.addStretch(1)
        return bar

    def _fill_text_menu(self) -> None:
        self.text_menu.clear()
        if self.controller is None:
            return
        for style in self.context.brands.styles():
            self.text_menu.addAction(f"Add {style.name}", lambda n=style.name: self.controller.add_text(n))

    def _button(self, text: str, tip: str, slot, name: str) -> QToolButton:
        button = QToolButton(self)
        button.setText(text)
        button.setToolTip(tip)
        button.setObjectName(name)
        button.clicked.connect(slot)
        return button

    # ============================================================= refresh
    def refresh(self) -> None:
        known = [(c, self._timeline.media(c.media_id)) for c in self._timeline.clips()]
        known = [(c, item) for c, item in known if item is not None]
        timeline = Timeline([c for c, _ in known])
        views: list[ClipView] = []
        for index, ((clip, item), start) in enumerate(zip(known, timeline.positions(), strict=True)):
            views.append(ClipView(
                clip_id=clip.id, name=item.filename, media_type=item.media_type, duration=clip.duration,
                start=start, source_in=clip.start, missing=item.status is MediaStatus.MISSING,
                thumbnail=self.context.media.thumbnail_path(item), overlap_next=timeline.overlap(index)))
        position = timeline.duration
        self.view.set_clips(views)
        self.view.set_lanes(self._lane_items() if self.context.projects.is_open else [])
        self._fit_scroll_height()
        self.info.setText(f"{len(views)} clip{'s' if len(views) != 1 else ''} · {format_timecode(position)}"
                          if self.context.projects.is_open else "")
        if views and not self._fitted_once and self.scroll.viewport().width() > 100:
            self._fitted_once = True
            if position * self.view.pixels_per_second > self.scroll.viewport().width():
                self.fit()
        if not views:
            self._fitted_once = False
        self.setEnabled(self.context.projects.is_open)
        self._update_buttons()

    def _fit_scroll_height(self) -> None:
        """The track area grows when overlapping overlays/music need more rows."""
        height = self.view.height() + self.scroll.horizontalScrollBar().sizeHint().height() + 4
        if self.scroll.height() != height:
            self.scroll.setFixedHeight(height)

    def _lane_items(self) -> list[LaneItem]:
        items: list[LaneItem] = []
        for o in self._timeline.overlays():
            prefix = {KIND_TEXT: "T", KIND_IMAGE: "Img"}.get(o.kind, "▭")
            missing = o.kind == KIND_IMAGE and not Path(o.image_path).is_file()
            items.append(LaneItem(o.id, LANE_OVERLAY, f"{prefix}  {o.label}", o.start, o.duration, missing))
        for m in self._timeline.music():
            media = self._timeline.media(m.media_id)
            missing = media is None or media.status is MediaStatus.MISSING
            items.append(LaneItem(m.id, LANE_MUSIC, f"♪  {media.filename if media else '(missing)'}",
                                  m.start, m.duration, missing))
        return items

    def _update_buttons(self) -> None:
        everything = self.view.selected_ids()
        self.remove_button.setEnabled(bool(everything))
        selected = self.view.selected_clip_ids()
        clips = self.view.clips()
        single = len(selected) == 1
        index = self.view.index_of(selected[0]) if single else -1
        self.edit_button.setEnabled(len(everything) == 1)
        self.left_button.setEnabled(single and index > 0)
        self.right_button.setEnabled(single and 0 <= index < len(clips) - 1)
        self.transition_combo.setEnabled(bool(selected))
        first = self._timeline.clip(selected[0]) if selected else None
        self._syncing = True
        if first is not None:
            self.transition_combo.setCurrentIndex(self.transition_combo.findData(first.transition))
            self.transition_length.setValue(first.transition_duration)
        self._syncing = False
        self.transition_length.setEnabled(bool(selected)
                                          and self.transition_combo.currentData() == TRANSITION_CROSSFADE)

    def set_playhead(self, seconds: float) -> None:
        self.view.set_playhead(seconds)
        x = int(self.view.x_for(seconds))
        bar = self.scroll.horizontalScrollBar()
        viewport = self.scroll.viewport().width()
        if not bar.value() <= x <= bar.value() + viewport - 20:   # keep the playhead visible
            bar.setValue(max(0, x - viewport // 3))

    def fit(self) -> None:
        self.view.fit_width(self.scroll.viewport().width())
        self.zoom.blockSignals(True)
        self.zoom.setValue(_pps_to_slider(self.view.pixels_per_second))
        self.zoom.blockSignals(False)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._fitted_once and self.view.clips():
            self.refresh()

    # =============================================================== edits
    def add_media(self, media_ids: list[str], index: int | None = None) -> AddResult | None:
        try:
            result = self._timeline.add_media(media_ids, index)
        except CreativeStudioError as exc:
            self.status_message.emit(exc.user_message)
            return None
        if result.clip_ids:
            self.view.select(result.clip_ids)
            self.status_message.emit(f"Added {len(result.clip_ids)} clip(s) to the timeline")
        if result.skipped:
            names = "\n".join(f"• {name}: {reason}" for name, reason in result.skipped[:10])
            self._info("Add to timeline", f"Some items were not added:\n{names}")
        return result

    def move_clip(self, clip_id: str, to_index: int) -> None:
        self._apply(lambda: self._timeline.move(clip_id, to_index))
        self.view.select([clip_id])

    def move_selected(self, delta: int) -> None:
        selected = self.view.selected_clip_ids()
        if len(selected) == 1:
            self._apply(lambda: self._timeline.move_by(selected[0], delta))

    def remove_clips(self, ids: list[str]) -> None:
        """Remove clips, overlays and/or music clips (Undo restores them)."""
        if ids:
            self._apply(lambda: self._timeline.remove_any(ids))
            self.status_message.emit(f"Removed {len(ids)} item(s) from the timeline (Undo restores them)")

    def apply_transition(self, kind: str | None = None) -> None:
        """Set the transition into the next clip for every selected clip (one undo step)."""
        selected = self.view.selected_clip_ids()
        if not selected:
            return
        kind = kind or self.transition_combo.currentData()
        self._apply(lambda: self._timeline.set_transition(selected, kind, self.transition_length.value()))
        if kind == TRANSITION_CROSSFADE and self.view.index_of(selected[-1]) == len(self.view.clips()) - 1:
            self.status_message.emit("The last clip has no next clip, so its transition has no effect")

    def _length_changed(self) -> None:
        if not self._syncing and self.transition_combo.currentData() == TRANSITION_CROSSFADE:
            self.apply_transition()

    def _remove_selected(self) -> None:
        self.remove_clips(self.view.selected_ids())

    def _edit_selected(self) -> None:
        selected = self.view.selected_ids()
        if len(selected) == 1:
            self.edit_item(selected[0])

    def edit_item(self, item_id: str) -> None:
        """Clips open in the preview for trimming; overlays and music open their editor."""
        if self._timeline.clip(item_id) is not None:
            self.edit_clip_requested.emit(item_id)
        elif self.controller is not None and self.controller.can_edit(item_id):
            self.controller.edit_item(item_id)

    def _apply(self, action) -> None:
        try:
            action()
        except CreativeStudioError as exc:
            log.warning("Timeline edit failed: %s", exc)
            self.status_message.emit(exc.user_message)

    def _build_menu(self, menu: QMenu, ids: list[str]) -> None:
        clip_ids = [i for i in ids if self._timeline.clip(i) is not None]
        others = [i for i in ids if i not in clip_ids]
        if others and not clip_ids:
            menu.addAction("Edit…", self._edit_selected).setEnabled(len(others) == 1)
            menu.addAction("Remove", self._remove_selected)
            menu.addSeparator()
        if clip_ids:
            single = len(clip_ids) == 1
            menu.addAction("Edit Clip…", self._edit_selected).setEnabled(single)
            menu.addAction("Move Earlier", lambda: self.move_selected(-1)).setEnabled(
                single and self.left_button.isEnabled())
            menu.addAction("Move Later", lambda: self.move_selected(1)).setEnabled(
                single and self.right_button.isEnabled())
            menu.addSeparator()
            menu.addAction("Crossfade into Next Clip", lambda: self.apply_transition(TRANSITION_CROSSFADE))
            menu.addAction("Cut to Next Clip", lambda: self.apply_transition(TRANSITION_CUT))
            menu.addSeparator()
            menu.addAction("Remove from Timeline", self._remove_selected)
        menu.addAction("Add Selected Media", self.add_selected_requested.emit)
        if self.controller is not None:
            menu.addAction("Add Text", self.controller.add_text)
            menu.addAction("Add Music…", self.controller.add_music)

    # Wrapper so tests can replace the modal dialog.
    def _info(self, title: str, text: str) -> None:
        QMessageBox.information(self, title, text)
