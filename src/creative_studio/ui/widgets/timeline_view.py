"""Timeline track widget: clips drawn to scale, with a ruler and playhead.

Interaction:
* click a clip to select it (Ctrl+click adds/removes), click the ruler or empty space
  to move the playhead; drag on the ruler to scrub;
* drag a clip left/right to reorder it;
* drop media from the library to insert it at the drop position;
* double-click a clip to edit its In/Out in the preview; Delete removes the selection.

Below the video track are two lanes: overlays (text, logos, shapes) and music. Their
items are shown at their timeline position; items that overlap in time are stacked in
rows (the lane grows, up to MAX_LANE_ROWS rows). Click selects, double-click edits.

The widget only *requests* edits through signals; the panel applies them via
``TimelineService`` so they are undoable.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QMenu, QSizePolicy, QWidget

from creative_studio.core.media import MediaType
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.models.media_model import MEDIA_MIME

RULER_HEIGHT = 22
TRACK_TOP = 28
TRACK_HEIGHT = 66
LEFT_PAD = 10
END_ROOM = 160            # empty space after the last clip (drop target)
LANE_HEIGHT = 22              # one row of a lane
LANE_GAP = 4
MAX_LANE_ROWS = 5
OVERLAY_TOP = TRACK_TOP + TRACK_HEIGHT + 6
LANE_OVERLAY, LANE_MUSIC = "overlay", "music"
_LANE_COLORS = {LANE_OVERLAY: QColor("#8a6d1f"), LANE_MUSIC: QColor("#5b3f86")}
MIN_PPS, MAX_PPS = 2.0, 400.0
DEFAULT_PPS = 40.0

_COLORS = {
    MediaType.VIDEO: QColor("#2f5f8f"),
    MediaType.IMAGE: QColor("#3f7a46"),
    MediaType.AUDIO: QColor("#6a4f8a"),
}
_MISSING = QColor("#8a2f2f")
_TICK_STEPS = (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600)


@dataclass(frozen=True)
class ClipView:
    """What the widget needs to draw one clip."""

    clip_id: str
    name: str
    media_type: MediaType
    duration: float
    start: float              # position on the timeline
    source_in: float
    missing: bool = False
    thumbnail: Path | None = None
    overlap_next: float = 0.0  # seconds of crossfade into the next clip (0 = cut)


def pack_rows(items: list[LaneItem]) -> dict[str, int]:
    """Row per item so that items overlapping in time never share a row (greedy, by
    start time). Rows beyond MAX_LANE_ROWS share the last row."""
    ends: list[float] = []
    rows: dict[str, int] = {}
    for item in sorted(items, key=lambda i: (i.start, -i.duration)):
        row = next((r for r, end in enumerate(ends) if end <= item.start + 1e-6), len(ends))
        if row == len(ends):
            ends.append(0.0)
        ends[row] = item.start + item.duration
        rows[item.item_id] = min(row, MAX_LANE_ROWS - 1)
    return rows


@dataclass(frozen=True)
class LaneItem:
    """An overlay or music clip drawn in its lane."""

    item_id: str
    lane: str                 # LANE_OVERLAY or LANE_MUSIC
    label: str
    start: float
    duration: float
    missing: bool = False


def parse_media_ids(data: bytes) -> list[str]:
    return [line for line in data.decode("ascii", "ignore").splitlines() if line.strip()]


class TimelineView(QWidget):
    selection_changed = Signal()
    seek_requested = Signal(float)
    move_requested = Signal(str, int)              # clip id, final index
    remove_requested = Signal(list)                # clip ids
    edit_requested = Signal(str)                   # clip id
    media_dropped = Signal(list, int)              # media ids, insert index

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("timelineView")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._clips: list[ClipView] = []
        self._lanes: list[LaneItem] = []
        self._rows: dict[str, int] = {}
        self._row_counts = {LANE_OVERLAY: 1, LANE_MUSIC: 1}
        self.setFixedHeight(self.view_height())
        self._selected: list[str] = []
        self._playhead = 0.0
        self._pps = DEFAULT_PPS
        self._press: tuple[str, QPointF] | None = None    # (clip id | "ruler", press position)
        self._drag_clip: str | None = None
        self._drop_index: int | None = None
        self._thumbs: dict[str, QPixmap] = {}
        self.menu_builder: Callable[[QMenu, list[str]], None] | None = None

    # ================================================================ state
    def set_clips(self, clips: list[ClipView]) -> None:
        self._clips = list(clips)
        ids = self._known_ids()
        selected = [c for c in self._selected if c in ids]
        changed = selected != self._selected
        self._selected = selected
        self._update_width()
        self.update()
        if changed:
            self.selection_changed.emit()

    def set_lanes(self, items: list[LaneItem]) -> None:
        self._lanes = list(items)
        self._rows = {}
        for lane in (LANE_OVERLAY, LANE_MUSIC):
            rows = pack_rows([i for i in items if i.lane == lane])
            self._rows.update(rows)
            self._row_counts[lane] = max(1, min(MAX_LANE_ROWS, max(rows.values(), default=0) + 1))
        self.setFixedHeight(self.view_height())
        ids = {c.clip_id for c in self._clips} | {i.item_id for i in items}
        selected = [s for s in self._selected if s in ids]
        changed = selected != self._selected
        self._selected = selected
        self._update_width()
        self.update()
        if changed:
            self.selection_changed.emit()

    def _known_ids(self) -> set[str]:
        return {c.clip_id for c in self._clips} | {i.item_id for i in self._lanes}

    def lane_items(self) -> list[LaneItem]:
        return list(self._lanes)

    def selected_clip_ids(self) -> list[str]:
        clip_ids = {c.clip_id for c in self._clips}
        return [s for s in self._selected if s in clip_ids]

    def clips(self) -> list[ClipView]:
        return list(self._clips)

    @property
    def duration(self) -> float:
        return max([c.start + c.duration for c in self._clips] + [i.start + i.duration for i in self._lanes],
                   default=0.0)

    def selected_ids(self) -> list[str]:
        return list(self._selected)

    def select(self, clip_ids: list[str]) -> None:
        """Select clips and/or lane items by id (unknown ids are ignored)."""
        ids = self._known_ids()
        selected = [c for c in clip_ids if c in ids]
        if selected != self._selected:
            self._selected = selected
            self.update()
            self.selection_changed.emit()

    def set_playhead(self, seconds: float) -> None:
        if abs(seconds - self._playhead) > 1e-4:
            old_x = self.x_for(self._playhead)
            self._playhead = seconds
            new_x = self.x_for(seconds)
            self.update(QRect(int(min(old_x, new_x)) - 8, 0, int(abs(new_x - old_x)) + 16, self.height()))

    @property
    def playhead(self) -> float:
        return self._playhead

    @property
    def pixels_per_second(self) -> float:
        return self._pps

    def set_pixels_per_second(self, pps: float) -> None:
        pps = min(max(pps, MIN_PPS), MAX_PPS)
        if abs(pps - self._pps) > 1e-6:
            self._pps = pps
            self._update_width()
            self.update()

    def fit_width(self, available: int) -> None:
        if self.duration > 0:
            self.set_pixels_per_second((available - LEFT_PAD - END_ROOM / 2) / self.duration)

    def _update_width(self) -> None:
        width = int(LEFT_PAD + self.duration * self._pps + END_ROOM)
        self.setMinimumWidth(width)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(int(LEFT_PAD + self.duration * self._pps + END_ROOM), self.view_height())

    # ============================================================= geometry
    def x_for(self, seconds: float) -> float:
        return LEFT_PAD + seconds * self._pps

    def time_at(self, x: float) -> float:
        return min(max((x - LEFT_PAD) / self._pps, 0.0), self.duration)

    def clip_rect(self, clip: ClipView) -> QRectF:
        return QRectF(self.x_for(clip.start), TRACK_TOP, max(1.0, clip.duration * self._pps), TRACK_HEIGHT)

    def clip_at(self, pos: QPointF) -> ClipView | None:
        if not TRACK_TOP <= pos.y() <= TRACK_TOP + TRACK_HEIGHT:
            return None
        # Inside a crossfade the later (incoming) clip is drawn on top, so it wins.
        return next((c for c in reversed(self._clips) if self.clip_rect(c).contains(pos)), None)

    def lane_top(self, lane: str) -> float:
        if lane == LANE_OVERLAY:
            return OVERLAY_TOP
        return OVERLAY_TOP + self._row_counts[LANE_OVERLAY] * LANE_HEIGHT + LANE_GAP + 2

    def lane_height(self, lane: str) -> float:
        return self._row_counts[lane] * LANE_HEIGHT

    def view_height(self) -> int:
        return int(self.lane_top(LANE_MUSIC) + self.lane_height(LANE_MUSIC) + LANE_GAP + 4)

    def lane_rect(self, item: LaneItem) -> QRectF:
        top = self.lane_top(item.lane) + self._rows.get(item.item_id, 0) * LANE_HEIGHT
        return QRectF(self.x_for(item.start), top + 1, max(3.0, item.duration * self._pps), LANE_HEIGHT - 2)

    def item_at(self, pos: QPointF) -> LaneItem | None:
        return next((i for i in reversed(self._lanes) if self.lane_rect(i).contains(pos)), None)

    def insert_index_at(self, x: float) -> int:
        """Gap index (0…n) nearest to x: before the first clip whose middle is right of x."""
        for index, clip in enumerate(self._clips):
            if x < self.x_for(clip.start + clip.duration / 2):
                return index
        return len(self._clips)

    def index_of(self, clip_id: str) -> int:
        return next(i for i, c in enumerate(self._clips) if c.clip_id == clip_id)

    # ================================================================ mouse
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus()
        if event.button() != Qt.MouseButton.LeftButton:
            if event.button() == Qt.MouseButton.RightButton:
                clip = self.clip_at(event.position())
                item = self.item_at(event.position())
                target = clip.clip_id if clip else item.item_id if item else None
                if target is not None and target not in self._selected:
                    self.select([target])
            return
        pos = event.position()
        item = self.item_at(pos)
        if item is not None:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                ids = [s for s in self._selected if s != item.item_id] if item.item_id in self._selected \
                    else [*self._selected, item.item_id]
                self.select(ids)
            else:
                self.select([item.item_id])
            self.seek_requested.emit(self.time_at(pos.x()))
            return
        clip = self.clip_at(pos)
        if clip is None:
            self._press = ("ruler", pos)
            if pos.y() > RULER_HEIGHT and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.select([])
            self.seek_requested.emit(self.time_at(pos.x()))
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            ids = [c for c in self._selected if c != clip.clip_id] if clip.clip_id in self._selected \
                else [*self._selected, clip.clip_id]
            self.select(ids)
        elif clip.clip_id not in self._selected or len(self._selected) > 1:
            self.select([clip.clip_id])
        self._press = (clip.clip_id, pos)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._press is None:
            return
        target, start = self._press
        pos = event.position()
        if target == "ruler":
            self.seek_requested.emit(self.time_at(pos.x()))
            return
        if self._drag_clip is None and (pos - start).manhattanLength() >= QApplication.startDragDistance():
            self._drag_clip = target
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if self._drag_clip is not None:
            self._drop_index = self.insert_index_at(pos.x())
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        press, self._press = self._press, None
        dragged, self._drag_clip = self._drag_clip, None
        drop, self._drop_index = self._drop_index, None
        self.unsetCursor()
        self.update()
        if dragged is not None and drop is not None:
            self.request_move_to_gap(dragged, drop)
        elif press is not None and press[0] != "ruler":
            clip = next((c for c in self._clips if c.clip_id == press[0]), None)
            if clip is not None:
                # A plain click on a clip moves the playhead to where it was clicked.
                self.seek_requested.emit(self.time_at(event.position().x()))

    def request_move_to_gap(self, clip_id: str, gap: int) -> None:
        """Move ``clip_id`` into gap ``gap`` (0…n, before clip ``gap``)."""
        from_index = self.index_of(clip_id)
        to_index = gap if gap <= from_index else gap - 1
        if to_index != from_index:
            self.move_requested.emit(clip_id, to_index)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        item = self.item_at(event.position())
        if item is not None and event.button() == Qt.MouseButton.LeftButton:
            self.edit_requested.emit(item.item_id)
            return
        clip = self.clip_at(event.position())
        if clip is not None and event.button() == Qt.MouseButton.LeftButton:
            self._press = None
            self.edit_requested.emit(clip.clip_id)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._selected:
            self.remove_requested.emit(list(self._selected))
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(self._selected) == 1:
            self.edit_requested.emit(self._selected[0])
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self._clips and \
                not event.modifiers() & Qt.KeyboardModifier.AltModifier:
            delta = -1 if event.key() == Qt.Key.Key_Left else 1
            clip_ids = self.selected_clip_ids()
            current = self.index_of(clip_ids[-1]) if clip_ids else (-1 if delta > 0 else len(self._clips))
            index = min(max(current + delta, 0), len(self._clips) - 1)
            self.select([self._clips[index].clip_id])
            self.seek_requested.emit(self._clips[index].start)
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        if self.menu_builder is None:
            return
        menu = QMenu(self)
        on_item = self.clip_at(QPointF(event.pos())) or self.item_at(QPointF(event.pos()))
        self.menu_builder(menu, list(self._selected) if on_item else [])
        if not menu.isEmpty():
            menu.exec(event.globalPos())

    # ================================================================= drop
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(MEDIA_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(MEDIA_MIME):
            self._drop_index = self.insert_index_at(event.position().x())
            self.update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._drop_index = None
        self.update()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        index = self.insert_index_at(event.position().x())
        self._drop_index = None
        self.update()
        ids = parse_media_ids(bytes(event.mimeData().data(MEDIA_MIME)))
        if ids:
            event.acceptProposedAction()
            self.media_dropped.emit(ids, index)

    # ================================================================ paint
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.base())
        self._paint_ruler(painter, event.rect())
        painter.fillRect(QRectF(0, TRACK_TOP - 2, self.width(), TRACK_HEIGHT + 4), palette.alternateBase())
        if not self._clips:
            painter.setPen(palette.placeholderText().color())
            painter.drawText(QRectF(LEFT_PAD, TRACK_TOP, max(self.width(), 600), TRACK_HEIGHT),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             "  Empty timeline — drag media here from the library, or use "
                             "“Add to Timeline” in the preview.")
        for clip in self._clips:
            rect = self.clip_rect(clip)
            if rect.right() >= event.rect().left() - 2 and rect.left() <= event.rect().right() + 2:
                self._paint_clip(painter, clip, rect)
        self._paint_lanes(painter)
        for index, clip in enumerate(self._clips[:-1]):
            if clip.overlap_next > 0:
                self._paint_crossfade(painter, self._clips[index + 1].start, clip.overlap_next)
        if self._drop_index is not None:
            x = self.x_for(self._clips[self._drop_index].start) if self._drop_index < len(self._clips) \
                else self.x_for(self.duration)
            painter.setPen(QPen(QColor("#ffca28"), 3))
            painter.drawLine(QPointF(x, TRACK_TOP - 4), QPointF(x, TRACK_TOP + TRACK_HEIGHT + 4))
        x = self.x_for(self._playhead)
        painter.setPen(QPen(QColor("#ff5252"), 2))
        painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        if self.hasFocus():
            painter.setPen(QPen(palette.highlight().color(), 1))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()

    def _paint_lanes(self, painter: QPainter) -> None:
        palette = self.palette()
        painter.save()
        font = QFont(painter.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        painter.setFont(font)
        for lane, name, what in ((LANE_OVERLAY, "Overlays", "text, a logo or a shape"),
                                 (LANE_MUSIC, "Music", "background music")):
            top = self.lane_top(lane)
            painter.fillRect(QRectF(0, top - 1, self.width(), self.lane_height(lane) + 2), palette.alternateBase())
            if not any(i.lane == lane for i in self._lanes):
                painter.setPen(palette.placeholderText().color())
                painter.drawText(QRectF(LEFT_PAD + 4, top, 600, LANE_HEIGHT), Qt.AlignmentFlag.AlignVCenter,
                                 f"{name} — use the buttons above to add {what}")
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = painter.fontMetrics()
        for item in self._lanes:
            rect = self.lane_rect(item)
            selected = item.item_id in self._selected
            color = _MISSING if item.missing else _LANE_COLORS[item.lane]
            painter.setPen(QPen(QColor("#ffffff") if selected else color.lighter(150), 2 if selected else 1))
            painter.setBrush(color.lighter(130) if selected else color)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
            if rect.width() > 20:
                painter.setPen(QColor("#ffffff"))
                text = metrics.elidedText(item.label, Qt.TextElideMode.ElideRight, int(rect.width() - 8))
                painter.drawText(rect.adjusted(4, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()

    def _paint_crossfade(self, painter: QPainter, start: float, length: float) -> None:
        """Marker over the stretch where two clips blend: a shaded band with an X."""
        rect = QRectF(self.x_for(start), TRACK_TOP + 1, max(4.0, length * self._pps), TRACK_HEIGHT - 2)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#ffca28"), 1.5))
        painter.setBrush(QColor(255, 202, 40, 70))
        painter.drawRect(rect)
        painter.drawLine(rect.topLeft(), rect.bottomRight())
        painter.drawLine(rect.bottomLeft(), rect.topRight())
        painter.restore()

    def _tick_step(self) -> float:
        for step in _TICK_STEPS:
            if step * self._pps >= 70:
                return step
        return _TICK_STEPS[-1]

    def _paint_ruler(self, painter: QPainter, area: QRect) -> None:
        palette = self.palette()
        painter.fillRect(QRectF(0, 0, self.width(), RULER_HEIGHT), palette.window())
        painter.setPen(palette.text().color())
        font = QFont(painter.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        painter.setFont(font)
        step = self._tick_step()
        first = max(0, math.floor((area.left() - LEFT_PAD) / self._pps / step))
        last = math.ceil((area.right() - LEFT_PAD) / self._pps / step) + 1
        for n in range(first, last + 1):
            t = n * step
            x = self.x_for(t)
            painter.drawLine(QPointF(x, RULER_HEIGHT - 6), QPointF(x, RULER_HEIGHT))
            label = format_timecode(t)
            if step >= 1:
                label = label.rsplit(".", 1)[0]
            painter.drawText(QPointF(x + 3, RULER_HEIGHT - 8), label)
        painter.drawLine(0, RULER_HEIGHT, self.width(), RULER_HEIGHT)

    def _thumbnail(self, clip: ClipView) -> QPixmap | None:
        if clip.thumbnail is None:
            return None
        key = str(clip.thumbnail)
        if key not in self._thumbs:
            pixmap = QPixmap(key)
            self._thumbs[key] = pixmap.scaledToHeight(TRACK_HEIGHT - 4, Qt.TransformationMode.SmoothTransformation) \
                if not pixmap.isNull() else QPixmap()
        pixmap = self._thumbs[key]
        return None if pixmap.isNull() else pixmap

    def clear_thumbnail_cache(self) -> None:
        self._thumbs.clear()
        self.update()

    def _paint_clip(self, painter: QPainter, clip: ClipView, rect: QRectF) -> None:
        selected = clip.clip_id in self._selected
        color = _MISSING if clip.missing else _COLORS[clip.media_type]
        if clip.clip_id == self._drag_clip:
            color = color.darker(160)
        painter.save()
        painter.setClipRect(rect.adjusted(-2, -2, 2, 2))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#ffffff") if selected else color.lighter(140), 2 if selected else 1))
        painter.setBrush(color.lighter(125) if selected else color)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
        thumb = self._thumbnail(clip)
        text_left = rect.left() + 4
        if thumb is not None and rect.width() > 50:
            painter.setClipRect(rect.adjusted(2, 2, -2, -2))
            painter.drawPixmap(QPointF(rect.left() + 2, rect.top() + 2), thumb)
            text_left = rect.left() + min(thumb.width() + 6, rect.width() / 2)
        if rect.width() > 24:
            painter.setClipRect(rect.adjusted(2, 2, -2, -2))
            metrics = painter.fontMetrics()
            width = int(rect.right() - text_left - 4)
            name = metrics.elidedText(clip.name, Qt.TextElideMode.ElideMiddle, max(width, 0))
            detail = format_timecode(clip.duration)
            if clip.missing:
                detail = "MISSING · " + detail
            detail = metrics.elidedText(detail, Qt.TextElideMode.ElideRight, max(width, 0))
            # Dark backing keeps the text readable when it overlaps the thumbnail.
            backing = QRectF(text_left - 2, rect.top() + 3,
                             max(metrics.horizontalAdvance(name), metrics.horizontalAdvance(detail)) + 4, 34)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 140))
            painter.drawRoundedRect(backing, 2, 2)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QPointF(text_left, rect.top() + 16), name)
            painter.drawText(QPointF(text_left, rect.top() + 32), detail)
        painter.restore()
