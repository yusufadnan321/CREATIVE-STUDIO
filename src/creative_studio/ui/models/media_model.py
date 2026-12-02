"""Qt model presenting media items to the grid and list views.

The model holds an already filtered and sorted list (see ``core.media_query``);
the panel calls :meth:`set_items` whenever the library or the filter changes.
Thumbnails are loaded lazily and cached by (file, mtime).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QMimeData, QModelIndex, QPersistentModelIndex, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QStyle

from creative_studio.core.media import MediaItem, MediaStatus, MediaType
from creative_studio.ui.formatting import describe_item, format_duration, format_fps, format_size, status_text

ID_ROLE = Qt.ItemDataRole.UserRole + 1
MEDIA_MIME = "application/x-creative-studio-media-ids"   # newline-separated media ids
THUMB_SIZE = QSize(160, 90)

COLUMNS = ("Name", "Status", "Type", "Duration", "Resolution", "Frame rate", "Size", "Category")
_PROBLEM_COLOR = QColor("#e57373")

_Index = QModelIndex | QPersistentModelIndex


class MediaTableModel(QAbstractTableModel):
    def __init__(self, thumbnail_path: Callable[[MediaItem], Path | None], parent=None) -> None:
        super().__init__(parent)
        self._items: list[MediaItem] = []
        self._thumbnail_path = thumbnail_path
        self._icons: dict[tuple[str, float, str], QIcon] = {}

    # ------------------------------------------------------------- content
    def set_items(self, items: list[MediaItem]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()

    def item_at(self, row: int) -> MediaItem | None:
        return self._items[row] if 0 <= row < len(self._items) else None

    def items(self) -> list[MediaItem]:
        return list(self._items)

    def clear_thumbnail_cache(self) -> None:
        self._icons.clear()

    # ------------------------------------------------------ Qt model API
    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def flags(self, index: _Index) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled

    # Dragging items onto the timeline carries their ids (never file paths).
    def mimeTypes(self) -> list[str]:  # noqa: N802
        return [MEDIA_MIME]

    def mimeData(self, indexes) -> QMimeData:  # noqa: N802
        rows = sorted({i.row() for i in indexes if i.isValid()})
        ids = [self._items[r].id for r in rows if 0 <= r < len(self._items)]
        mime = QMimeData()
        mime.setData(MEDIA_MIME, "\n".join(ids).encode("ascii"))
        return mime

    def supportedDragActions(self) -> Qt.DropAction:  # noqa: N802
        return Qt.DropAction.CopyAction

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole):
        item = self.item_at(index.row()) if index.isValid() else None
        if item is None:
            return None
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(item, column)
        if role == Qt.ItemDataRole.DecorationRole and column == 0:
            return self._icon(item)
        if role == Qt.ItemDataRole.ToolTipRole:
            return describe_item(item)
        if role == ID_ROLE:
            return item.id
        if role == Qt.ItemDataRole.ForegroundRole and item.status in (MediaStatus.MISSING, MediaStatus.CHANGED):
            return QBrush(_PROBLEM_COLOR)
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (3, 5, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @staticmethod
    def _display(item: MediaItem, column: int) -> str:
        info = item.info
        return (
            item.filename,
            status_text(item.status),
            item.media_type.label,
            format_duration(info.duration),
            info.resolution,
            format_fps(info.fps),
            format_size(item.file_size),
            item.category,
        )[column]

    # ---------------------------------------------------------- thumbnails
    def _icon(self, item: MediaItem) -> QIcon:
        path = self._thumbnail_path(item)
        mtime = 0.0
        if path is not None:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                path = None
        key = (str(path) if path else item.media_type.value, mtime, item.status.value)
        icon = self._icons.get(key)
        if icon is None:
            pixmap = QPixmap(str(path)) if path is not None else QPixmap()
            if pixmap.isNull():
                pixmap = _fallback_pixmap(item.media_type)
            pixmap = _fit(pixmap)
            if item.status in (MediaStatus.MISSING, MediaStatus.CHANGED):
                pixmap = _badge(pixmap, status_text(item.status).upper())
            icon = QIcon(pixmap)
            self._icons[key] = icon
        return icon


def _fit(pixmap: QPixmap) -> QPixmap:
    """Centre the image on a fixed-size dark canvas so the grid stays aligned."""
    scaled = pixmap.scaled(THUMB_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
    canvas = QPixmap(THUMB_SIZE)
    canvas.fill(QColor("#111111"))
    painter = QPainter(canvas)
    painter.drawPixmap((THUMB_SIZE.width() - scaled.width()) // 2,
                       (THUMB_SIZE.height() - scaled.height()) // 2, scaled)
    painter.end()
    return canvas


def _fallback_pixmap(media_type: MediaType) -> QPixmap:
    style = QApplication.style()
    icon = {
        MediaType.VIDEO: QStyle.StandardPixmap.SP_MediaPlay,
        MediaType.IMAGE: QStyle.StandardPixmap.SP_FileIcon,
        MediaType.AUDIO: QStyle.StandardPixmap.SP_MediaVolume,
    }[media_type]
    return style.standardIcon(icon).pixmap(48, 48)


def _badge(pixmap: QPixmap, text: str) -> QPixmap:
    result = QPixmap(pixmap)
    painter = QPainter(result)
    painter.fillRect(0, result.height() - 22, result.width(), 22, QColor(198, 40, 40, 220))
    font = QFont()
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("white"))
    painter.drawText(0, result.height() - 22, result.width(), 22, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return result
