"""Displays preview frames (scaled to fit, letterboxed) or a message."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPaintEvent, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from creative_studio.media.preview import Frame


class VideoView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("videoView")
        self.setMinimumSize(240, 135)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._image: QImage | None = None
        self._frame: Frame | None = None      # keeps the bytes behind _image alive
        self._placeholder: QPixmap | None = None
        self._message = ""

    @property
    def message(self) -> str:
        return self._message

    @property
    def has_image(self) -> bool:
        return self._image is not None

    def current_image(self) -> QImage | None:
        """A copy of the frame on screen (None if no frame is shown)."""
        return self._image.copy() if self._image is not None else None

    def set_frame(self, frame: Frame | None) -> None:
        self._frame = frame
        self._image = None if frame is None else QImage(
            frame.data, frame.width, frame.height, frame.width * 3, QImage.Format.Format_RGB888)
        self.update()

    def set_placeholder(self, pixmap: QPixmap | None) -> None:
        """Shown when there is no frame (e.g. an audio file's waveform)."""
        self._placeholder = pixmap if pixmap is not None and not pixmap.isNull() else None
        self.update()

    def set_message(self, text: str) -> None:
        self._message = text
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(640, 360)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#000000"))
        picture = self._image if self._image is not None else (
            self._placeholder.toImage() if self._placeholder is not None else None)
        if picture is not None and not picture.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(self._fit(picture.size()), picture)
        if self._message:
            metrics = painter.fontMetrics()
            box = metrics.boundingRect(self.rect().adjusted(20, 0, -20, 0), Qt.TextFlag.TextWordWrap
                                       | Qt.AlignmentFlag.AlignCenter, self._message)
            box = box.adjusted(-12, -8, 12, 8)
            box.moveCenter(self.rect().center())
            painter.fillRect(box, QColor(0, 0, 0, 170))
            painter.setPen(QColor("#eeeeee"))
            painter.drawText(box, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignCenter, self._message)
        painter.end()

    def _fit(self, size: QSize) -> QRect:
        scaled = size.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        rect = QRect(0, 0, scaled.width(), scaled.height())
        rect.moveCenter(self.rect().center())
        return rect
