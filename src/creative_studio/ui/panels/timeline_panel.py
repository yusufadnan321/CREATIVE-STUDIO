"""Timeline panel: toolbar + scrollable clip track.

Every edit goes through ``TimelineService`` (undoable). The panel tells the main
window when the user wants to play a position or edit a clip in the preview.
"""

from __future__ import annotations

import logging
import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QResizeEvent
from PySide6.QtWidgets import (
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
from creative_studio.errors import CreativeStudioError
from creative_studio.services.timeline_service import AddResult
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.signals import MediaSignals, TimelineSignals
from creative_studio.ui.widgets.timeline_view import DEFAULT_PPS, MAX_PPS, MIN_PPS, ClipView, TimelineView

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

    def __init__(self, context: AppContext, undo_action: QAction | None = None,
                 redo_action: QAction | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("timelinePanel")
        self.context = context
        self._timeline = context.timeline
        self._fitted_once = False

        self.view = TimelineView(self)
        self.view.menu_builder = self._build_menu
        self.view.seek_requested.connect(self.seek_requested)
        self.view.move_requested.connect(self.move_clip)
        self.view.remove_requested.connect(self.remove_clips)
        self.view.edit_requested.connect(self.edit_clip_requested)
        self.view.media_dropped.connect(self.add_media)
        self.view.selection_changed.connect(self._update_buttons)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("timelineScroll")
        self.scroll.setWidget(self.view)
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(self.view.height() + self.scroll.horizontalScrollBar().sizeHint().height() + 4)

        self.add_button = self._button("Add Selected Media", "Add the media selected in the library to the end",
                                       self.add_selected_requested.emit, "addSelectedButton")
        self.edit_button = self._button("Edit Clip…", "Open the selected clip in the preview to trim it (Enter)",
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
        layout.addWidget(self.scroll)
        layout.addStretch(1)

        self._timeline_signals = TimelineSignals(self._timeline, self)
        self._timeline_signals.changed.connect(self.refresh)
        self._media_signals = MediaSignals(context.media, self)
        self._media_signals.changed.connect(self.refresh)
        self.refresh()

    def _button(self, text: str, tip: str, slot, name: str) -> QToolButton:
        button = QToolButton(self)
        button.setText(text)
        button.setToolTip(tip)
        button.setObjectName(name)
        button.clicked.connect(slot)
        return button

    # ============================================================= refresh
    def refresh(self) -> None:
        clips = self._timeline.clips()
        views: list[ClipView] = []
        position = 0.0
        for clip in clips:
            item = self._timeline.media(clip.media_id)
            if item is None:
                continue
            views.append(ClipView(
                clip_id=clip.id, name=item.filename, media_type=item.media_type, duration=clip.duration,
                start=position, source_in=clip.start, missing=item.status is MediaStatus.MISSING,
                thumbnail=self.context.media.thumbnail_path(item)))
            position += clip.duration
        self.view.set_clips(views)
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

    def _update_buttons(self) -> None:
        selected = self.view.selected_ids()
        clips = self.view.clips()
        single = len(selected) == 1
        index = self.view.index_of(selected[0]) if single else -1
        self.edit_button.setEnabled(single)
        self.left_button.setEnabled(single and index > 0)
        self.right_button.setEnabled(single and 0 <= index < len(clips) - 1)
        self.remove_button.setEnabled(bool(selected))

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
        selected = self.view.selected_ids()
        if len(selected) == 1:
            self._apply(lambda: self._timeline.move_by(selected[0], delta))

    def remove_clips(self, clip_ids: list[str]) -> None:
        if clip_ids:
            self._apply(lambda: self._timeline.remove(clip_ids))
            self.status_message.emit(f"Removed {len(clip_ids)} clip(s) from the timeline (Undo restores them)")

    def _remove_selected(self) -> None:
        self.remove_clips(self.view.selected_ids())

    def _edit_selected(self) -> None:
        selected = self.view.selected_ids()
        if len(selected) == 1:
            self.edit_clip_requested.emit(selected[0])

    def _apply(self, action) -> None:
        try:
            action()
        except CreativeStudioError as exc:
            log.warning("Timeline edit failed: %s", exc)
            self.status_message.emit(exc.user_message)

    def _build_menu(self, menu: QMenu, clip_ids: list[str]) -> None:
        if clip_ids:
            single = len(clip_ids) == 1
            menu.addAction("Edit Clip…", self._edit_selected).setEnabled(single)
            menu.addAction("Move Earlier", lambda: self.move_selected(-1)).setEnabled(
                single and self.left_button.isEnabled())
            menu.addAction("Move Later", lambda: self.move_selected(1)).setEnabled(
                single and self.right_button.isEnabled())
            menu.addSeparator()
            menu.addAction("Remove from Timeline", self._remove_selected)
        menu.addAction("Add Selected Media", self.add_selected_requested.emit)

    # Wrapper so tests can replace the modal dialog.
    def _info(self, title: str, text: str) -> None:
        QMessageBox.information(self, title, text)
