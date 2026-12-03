"""Overlay rasterizer: draws one overlay into a transparent image for a given frame size.

Used for the final render (FFmpeg composites the PNGs) and for the live preview in the
overlay editor, so both show exactly the same result.

Text is laid out and *shaped* by Qt (HarfBuzz), which handles complex scripts such as
Bangla (conjuncts like ক্ষ, vowel signs, reph) and mixed Bangla/English lines. When the
chosen font has no Bengali glyphs, a Bengali-capable font installed on the system is
used for those characters (Qt font fallback with an explicit preferred family), instead
of an arbitrary fallback that might not shape correctly.

Needs a ``QGuiApplication``; call from the GUI thread.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QImage,
    QImageReader,
    QPainter,
    QPainterPath,
    QPen,
    QTextLayout,
    QTextOption,
)

from creative_studio.core.overlays import (
    ANCHORS,
    KIND_IMAGE,
    KIND_TEXT,
    REFERENCE_SIDE,
    SHAPE_ELLIPSE,
    Overlay,
    TextStyle,
    contains_bengali,
)
from creative_studio.errors import RenderError

log = logging.getLogger(__name__)

# Fonts known to shape Bangla well, most common on Windows first. Only installed ones are used.
PREFERRED_BENGALI_FONTS = ("Nirmala UI", "Kalpurush", "Siyam Rupali", "SolaimanLipi", "Noto Sans Bengali",
                           "Hind Siliguri", "Shonar Bangla", "Vrinda")
MAX_SIDE_FACTOR = 2           # an overlay image is never larger than 2× the frame


@dataclass(frozen=True)
class RasterOverlay:
    png: bytes
    x: int                    # top-left position in the frame (may be negative: partly outside)
    y: int
    width: int
    height: int


def scale_factor(frame_width: int, frame_height: int) -> float:
    return min(frame_width, frame_height) / REFERENCE_SIDE


def bengali_font_families() -> list[str]:
    """Installed fonts with Bengali glyphs, preferred (well-shaping) ones first."""
    available = QFontDatabase.families(QFontDatabase.WritingSystem.Bengali)
    preferred = [f for f in PREFERRED_BENGALI_FONTS if f in available]
    return preferred + [f for f in available if f not in preferred]


def supports_bengali(family: str) -> bool:
    return family in QFontDatabase.families(QFontDatabase.WritingSystem.Bengali)


def make_font(style: TextStyle, scale: float, text: str = "") -> QFont:
    families = [style.font_family]
    if contains_bengali(text) and not supports_bengali(style.font_family):
        families += bengali_font_families()[:1]
    font = QFont()
    font.setFamilies(families)
    font.setPixelSize(max(1, round(style.font_size * scale)))
    font.setBold(style.bold)
    font.setItalic(style.italic)
    return font


def _qcolor(hex_color: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_color)
    c.setAlphaF(max(0.0, min(alpha, 1.0)))
    return c


def _new_image(width: int, height: int) -> QImage:
    image = QImage(max(1, width), max(1, height), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    return image


def text_path(text: str, style: TextStyle, scale: float, max_width: float) -> tuple[QPainterPath, float, float]:
    """Shaped outlines of the text, wrapped to ``max_width`` and aligned. Returns
    (path with its top-left at 0,0, block width, block height)."""
    font = make_font(style, scale, text)
    layout = QTextLayout(text.replace("\r\n", "\n").replace("\n", " "), font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    lines, y = [], 0.0
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1.0, max_width))
        line.setPosition(QPointF(0, y))
        y += line.height()
        lines.append(line)
    layout.endLayout()
    block_width = max((ln.naturalTextWidth() for ln in lines), default=0.0)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)   # overlapping glyph parts (Bangla matra) stay filled
    for line in lines:
        slack = block_width - line.naturalTextWidth()
        dx = {"left": 0.0, "center": slack / 2, "right": slack}[style.align] - line.naturalTextRect().left()
        for run in line.glyphRuns():
            raw = run.rawFont()
            for index, pos in zip(run.glyphIndexes(), run.positions(), strict=False):
                glyph = raw.pathForGlyph(index)
                glyph.translate(pos.x() + dx, pos.y())
                path.addPath(glyph)
    return path, block_width, y


def draw_text(overlay: Overlay, frame_w: int, frame_h: int) -> QImage:
    style, scale = overlay.style, scale_factor(frame_w, frame_h)
    pad = style.padding * scale if style.background else 0.0
    outline = style.outline_width * scale
    shadow = max(2.0, style.font_size * scale * 0.05) if style.shadow else 0.0
    edge = math.ceil(outline + 2)
    path, block_w, block_h = text_path(overlay.text, style, scale, style.max_width * frame_w - 2 * pad - 2 * edge)
    if block_w <= 0 or block_h <= 0 or path.isEmpty():
        return _new_image(1, 1)
    width = math.ceil(block_w + 2 * pad + 2 * edge + shadow)
    height = math.ceil(block_h + 2 * pad + 2 * edge + shadow)
    image = _new_image(width, height)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(overlay.opacity)
    if style.background:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_qcolor(style.background_color, style.background_opacity))
        radius = style.corner_radius * scale
        painter.drawRoundedRect(QRectF(edge, edge, block_w + 2 * pad, block_h + 2 * pad), radius, radius)
    path.translate(edge + pad, edge + pad)
    pen = QPen(_qcolor(style.outline_color), 2 * outline, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    if shadow:
        shadow_path = path.translated(shadow, shadow)
        if outline:
            painter.strokePath(shadow_path, QPen(_qcolor(style.shadow_color, 0.6), 2 * outline))
        painter.fillPath(shadow_path, _qcolor(style.shadow_color, 0.6))
    if outline:
        painter.strokePath(path, pen)
    painter.fillPath(path, _qcolor(style.color))
    painter.end()
    return image


def load_image(path: str) -> QImage:
    reader = QImageReader(path)
    reader.setAutoTransform(True)              # honour EXIF orientation of photos
    image = reader.read()
    if image.isNull():
        name = Path(path).name or "(none)"
        raise RenderError(f"cannot read overlay image {path}: {reader.errorString()}",
                          user_message=f"The overlay image could not be read:\n{name}\n"
                                       "Check that the file exists and is a PNG/JPEG/WebP image.")
    return image


def draw_image(overlay: Overlay, frame_w: int, frame_h: int) -> QImage:
    source = load_image(overlay.image_path)
    width = max(1, min(round(overlay.width * frame_w), MAX_SIDE_FACTOR * frame_w))
    height = max(1, min(round(width * source.height() / max(1, source.width())), MAX_SIDE_FACTOR * frame_h))
    scaled = source.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
    image = _new_image(width, height)
    painter = QPainter(image)
    painter.setOpacity(overlay.opacity)
    painter.drawImage(0, 0, scaled)
    painter.end()
    return image


def draw_shape(overlay: Overlay, frame_w: int, frame_h: int) -> QImage:
    width = max(1, min(round(overlay.width * frame_w), MAX_SIDE_FACTOR * frame_w))
    height = max(1, min(round(overlay.height * frame_h), MAX_SIDE_FACTOR * frame_h))
    image = _new_image(width, height)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(overlay.opacity)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_qcolor(overlay.fill_color))
    rect = QRectF(0, 0, width, height)
    if overlay.shape == SHAPE_ELLIPSE:
        painter.drawEllipse(rect)
    else:
        radius = min(overlay.corner_radius * scale_factor(frame_w, frame_h), width / 2, height / 2)
        painter.drawRoundedRect(rect, radius, radius)
    painter.end()
    return image


def draw_overlay(overlay: Overlay, frame_w: int, frame_h: int) -> tuple[QImage, int, int]:
    """The overlay as an image and its top-left position in a frame of this size."""
    if overlay.kind == KIND_TEXT:
        image = draw_text(overlay, frame_w, frame_h)
    elif overlay.kind == KIND_IMAGE:
        image = draw_image(overlay, frame_w, frame_h)
    else:
        image = draw_shape(overlay, frame_w, frame_h)
    ax, ay = ANCHORS[overlay.anchor]
    x = round(overlay.x * frame_w - ax * image.width())
    y = round(overlay.y * frame_h - ay * image.height())
    return image, x, y


def to_png(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data.data())


def rasterize(overlay: Overlay, frame_w: int, frame_h: int) -> RasterOverlay:
    image, x, y = draw_overlay(overlay, frame_w, frame_h)
    return RasterOverlay(to_png(image), x, y, image.width(), image.height())


def compose(overlays: list[Overlay], frame_w: int, frame_h: int, background: QImage | None = None,
            time: float | None = None) -> QImage:
    """A frame-sized picture of the overlays (those visible at ``time``, or all) on top of
    ``background`` (scaled to fill) or a dark frame. Used for previews."""
    frame = QImage(frame_w, frame_h, QImage.Format.Format_ARGB32_Premultiplied)
    frame.fill(QColor("#202020"))
    painter = QPainter(frame)
    if background is not None and not background.isNull():
        scaled = background.scaled(frame_w, frame_h, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        painter.fillRect(0, 0, frame_w, frame_h, Qt.GlobalColor.black)
        painter.drawImage((frame_w - scaled.width()) // 2, (frame_h - scaled.height()) // 2, scaled)
    for overlay in overlays:
        if time is not None and not overlay.start <= time < overlay.end:
            continue
        try:
            image, x, y = draw_overlay(overlay, frame_w, frame_h)
        except RenderError as exc:
            log.debug("Preview skips overlay: %s", exc)
            continue
        painter.drawImage(x, y, image)
    painter.end()
    return frame
