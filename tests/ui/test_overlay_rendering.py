"""Overlay rasterizer (Qt): Bangla shaping and font fallback, logo/shape size and
placement, text panels, and the preview composer."""

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter, QTextLayout

from creative_studio.core.overlays import BUILTIN_STYLES, KIND_IMAGE, KIND_SHAPE, Overlay, TextStyle, text_overlay
from creative_studio.errors import RenderError
from creative_studio.graphics.overlay_renderer import (
    bengali_font_families,
    compose,
    draw_overlay,
    make_font,
    rasterize,
    scale_factor,
    supports_bengali,
)

pytestmark = pytest.mark.ui



@pytest.fixture
def bangla(qapp):
    """Skip when no Bengali font is installed (checked after the QApplication exists)."""
    if not bengali_font_families():
        pytest.skip("no Bengali font installed")


def glyphs(text, style, scale=1.0):
    """(glyph indexes, font families used) after Qt/HarfBuzz shaping."""
    layout = QTextLayout(text, make_font(style, scale, text))
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(10000)
    line.setPosition(QPointF(0, 0))
    layout.endLayout()
    indexes, families = [], set()
    for run in line.glyphRuns():
        indexes += list(run.glyphIndexes())
        families.add(run.rawFont().familyName())
    return indexes, families


def png_image(data: bytes) -> QImage:
    image = QImage()
    assert image.loadFromData(data, "PNG")
    return image


@pytest.fixture
def logo(tmp_path, qapp):
    """A 400×200 transparent PNG with a red ellipse."""
    image = QImage(400, 200, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setBrush(QColor("#FF0000"))
    painter.drawEllipse(0, 0, 400, 200)
    painter.end()
    path = tmp_path / "logo ✓.png"
    assert image.save(str(path))
    return path


# --------------------------------------------------------------- Bangla
def test_bangla_conjunct_is_shaped_into_one_glyph(bangla):
    if "Nirmala UI" not in bengali_font_families():
        pytest.skip("Nirmala UI not installed")
    style = TextStyle(font_family="Nirmala UI")
    indexes, _ = glyphs("ক্ষ", style)
    assert len(indexes) == 1 and indexes[0] != 0           # ক + ্ + ষ → one conjunct glyph
    indexes, _ = glyphs("আমার সোনার বাংলা", style)
    assert 0 not in indexes                                 # no "missing glyph" boxes


def test_font_without_bangla_falls_back_to_a_bangla_font(bangla):
    latin_only = next((f for f in ("Arial", "Georgia", "Times New Roman", "Courier New")
                       if not supports_bengali(f)), None)
    if latin_only is None:
        pytest.skip("no Latin-only font found")
    style = TextStyle(font_family=latin_only)
    indexes, families = glyphs("Sale বিক্রি 50%", style)
    assert 0 not in indexes
    assert latin_only in families and bengali_font_families()[0] in families    # mixed line, two fonts
    assert make_font(style, 1.0, "English only").families() == [latin_only]


def test_bangla_text_overlay_draws_visible_pixels(bangla):
    overlay = text_overlay("আমার সোনার বাংলা", BUILTIN_STYLES[0])
    raster = rasterize(overlay, 1080, 1920)
    image = png_image(raster.png)
    assert (image.width(), image.height()) == (raster.width, raster.height)
    assert 200 < raster.width <= 1080 and raster.height > 50
    opaque = sum(1 for x in range(0, image.width(), 4) for y in range(0, image.height(), 4)
                 if image.pixelColor(x, y).alpha() > 200)
    assert opaque > 100


def test_long_text_wraps_inside_the_frame(qapp):
    overlay = text_overlay("word " * 60, TextStyle(font_size=60, max_width=0.8))
    image, x, y = draw_overlay(overlay, 1080, 1920)
    assert image.width() <= 0.8 * 1080 + 10 and image.height() > 300 and x >= 0


def test_text_scales_with_the_frame(qapp):
    overlay = text_overlay("Hello", TextStyle(font_size=80))
    small, _, _ = draw_overlay(overlay, 640, 360)
    large, _, _ = draw_overlay(overlay, 1920, 1080)
    assert scale_factor(1920, 1080) == 1.0 and scale_factor(640, 360) == pytest.approx(1 / 3)
    assert large.height() == pytest.approx(3 * small.height(), rel=0.2)


def test_background_panel_is_semi_transparent(qapp):
    style = TextStyle(font_size=60, background=True, background_color="#0000FF", background_opacity=0.5,
                      padding=30)
    image, _, _ = draw_overlay(text_overlay("Hi", style), 1080, 1080)
    corner = image.pixelColor(8, image.height() // 2)       # inside the padding, outside the letters
    assert 110 <= corner.alpha() <= 145 and corner.blue() > 200 and corner.red() < 30


# ---------------------------------------------------------- logos/shapes
def test_logo_size_and_top_right_placement(logo):
    overlay = Overlay(KIND_IMAGE, image_path=str(logo), width=0.25)
    overlay.place("top-right")
    raster = rasterize(overlay, 1080, 1920)
    assert (raster.width, raster.height) == (270, 135)       # 25 % of 1080, aspect kept
    assert raster.x == round(0.95 * 1080 - 270) and raster.y == round(0.05 * 1920)
    image = png_image(raster.png)
    assert image.pixelColor(135, 67).red() > 240 and image.pixelColor(135, 67).alpha() == 255
    assert image.pixelColor(1, 1).alpha() == 0               # transparency kept


def test_logo_opacity(logo):
    image, _, _ = draw_overlay(Overlay(KIND_IMAGE, image_path=str(logo), width=0.2, opacity=0.5), 1000, 1000)
    assert 120 <= image.pixelColor(100, 50).alpha() <= 135


def test_unreadable_image_is_a_render_error(tmp_path, qapp):
    bad = tmp_path / "logo.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(RenderError):
        rasterize(Overlay(KIND_IMAGE, image_path=str(bad)), 1080, 1080)
    with pytest.raises(RenderError):
        rasterize(Overlay(KIND_IMAGE, image_path=str(tmp_path / "missing.png")), 1080, 1080)


def test_full_width_bar_at_the_bottom(qapp):
    bar = Overlay(KIND_SHAPE, shape="bar", width=1.0, height=0.1, fill_color="#00FF00", anchor="bottom",
                  x=0.5, y=1.0)
    image, x, y = draw_overlay(bar, 1920, 1080)
    assert (image.width(), image.height(), x, y) == (1920, 108, 0, 972)
    assert image.pixelColor(960, 54).green() == 255


def test_compose_shows_only_overlays_visible_at_time(qapp):
    red = Overlay(KIND_SHAPE, start=0, duration=2, width=1, height=1, fill_color="#FF0000")
    blue = Overlay(KIND_SHAPE, start=2, duration=2, width=1, height=1, fill_color="#0000FF")
    assert compose([red, blue], 64, 36, time=1.0).pixelColor(32, 18).red() == 255
    assert compose([red, blue], 64, 36, time=3.0).pixelColor(32, 18).blue() == 255
    assert compose([red, blue], 64, 36).pixelColor(32, 18).blue() == 255          # all: last on top
