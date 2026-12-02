"""Position bar: click or drag to seek. Shows the trim range and clip boundaries.

Keyboard control (frame step, Home/End) is provided by the preview panel's shortcuts."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

_MARGIN = 8


class ScrubBar(QWidget):
    seek_requested = Signal(float)
    scrub_started = Signal()
    scrub_finished = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("scrubBar")
        self.setMinimumHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(False)
        self._duration = 0.0
        self._position = 0.0
        self._range: tuple[float, float] | None = None
        self._markers: list[float] = []
        self._dragging = False

    # ---------------------------------------------------------------- state
    def set_duration(self, duration: float) -> None:
        self._duration = max(0.0, duration)
        self.update()

    def set_position(self, position: float) -> None:
        self._position = position
        self.update()

    def set_range(self, start: float | None, end: float | None) -> None:
        self._range = None if start is None or end is None else (start, end)
        self.update()

    def set_markers(self, markers: list[float]) -> None:
        self._markers = list(markers)
        self.update()

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def position(self) -> float:
        return self._position

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(400, 26)

    # ------------------------------------------------------------ geometry
    def _track(self) -> QRectF:
        return QRectF(_MARGIN, self.height() / 2 - 3, max(1, self.width() - 2 * _MARGIN), 6)

    def x_for(self, seconds: float) -> float:
        track = self._track()
        if self._duration <= 0:
            return track.left()
        return track.left() + track.width() * min(max(seconds / self._duration, 0.0), 1.0)

    def time_at(self, x: float) -> float:
        track = self._track()
        if self._duration <= 0:
            return 0.0
        return min(max((x - track.left()) / track.width(), 0.0), 1.0) * self._duration

    # -------------------------------------------------------------- input
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            self._dragging = True
            self.scrub_started.emit()
            self.seek_requested.emit(self.time_at(event.position().x()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging:
            self.seek_requested.emit(self.time_at(event.position().x()))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.seek_requested.emit(self.time_at(event.position().x()))
            self.scrub_finished.emit()

    # --------------------------------------------------------------- paint
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        track = self._track()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.mid())
        painter.drawRoundedRect(track, 3, 3)
        if self._range is not None and self._duration > 0:
            x1, x2 = self.x_for(self._range[0]), self.x_for(self._range[1])
            painter.setBrush(QColor(255, 193, 7, 200))
            painter.drawRect(QRectF(x1, track.top() - 2, max(2.0, x2 - x1), track.height() + 4))
        painter.setPen(QColor(255, 255, 255, 140))
        for marker in self._markers:
            x = self.x_for(marker)
            painter.drawLine(QPointF(x, track.top() - 5), QPointF(x, track.bottom() + 5))
        if self._duration > 0:
            x = self.x_for(self._position)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette.highlight() if self.isEnabled() else palette.mid())
            painter.drawPolygon(QPolygonF([QPointF(x - 6, 1), QPointF(x + 6, 1), QPointF(x, 9)]))
            painter.drawRect(QRectF(x - 1, 1, 2, self.height() - 2))
        if self.hasFocus():
            painter.setPen(palette.highlight().color())
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()
