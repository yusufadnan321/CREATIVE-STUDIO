"""Editor for one overlay (text, image/logo or shape) with a live preview.

The preview is drawn by the same rasterizer the final render uses, on a frame of the
project's output shape (optionally over a still of the video at the overlay's start),
so what you see is what FFmpeg will composite.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from creative_studio.core.overlays import (
    ALIGNMENTS,
    ANCHORS,
    KIND_IMAGE,
    KIND_SHAPE,
    KIND_TEXT,
    SHAPES,
    Overlay,
    TextStyle,
    contains_bengali,
)
from creative_studio.graphics.overlay_renderer import bengali_font_families, compose, supports_bengali
from creative_studio.ui.widgets.color_button import ColorButton

PREVIEW_BOX = 420
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
_ANCHOR_ARROWS = {"top-left": "↖", "top": "↑", "top-right": "↗", "left": "←", "center": "•", "right": "→",
                  "bottom-left": "↙", "bottom": "↓", "bottom-right": "↘"}


def _spin(low: float, high: float, value: float, step: float = 0.1, decimals: int = 1, suffix: str = "",
          name: str = "") -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(suffix)
    if name:
        box.setObjectName(name)
    return box


class OverlayDialog(QDialog):
    def __init__(self, overlay: Overlay, frame_size: tuple[int, int], *, styles: list[TextStyle] | None = None,
                 save_style: Callable[[TextStyle], None] | None = None, video_duration: float = 0.0,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.overlay = copy.deepcopy(overlay)
        self.kind = overlay.kind
        self.styles = list(styles or [])
        self._save_style = save_style
        self._background: QImage | None = None
        self._style_name = overlay.style.name       # the style this text is based on
        width, height = frame_size
        scale = PREVIEW_BOX / max(width, height)
        self.preview_size = (max(16, round(width * scale)), max(16, round(height * scale)))
        self.setWindowTitle({KIND_TEXT: "Text", KIND_IMAGE: "Image / Logo", KIND_SHAPE: "Shape"}[self.kind])
        self._building = True

        form_column = QVBoxLayout()
        if self.kind == KIND_TEXT:
            form_column.addWidget(self._text_group())
        elif self.kind == KIND_IMAGE:
            form_column.addWidget(self._image_group())
        else:
            form_column.addWidget(self._shape_group())
        form_column.addWidget(self._position_group())
        form_column.addWidget(self._timing_group(video_duration))
        form_column.addStretch(1)

        self.preview = QLabel(self)
        self.preview.setObjectName("overlayPreview")
        self.preview.setFixedSize(PREVIEW_BOX, PREVIEW_BOX)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        note = QLabel("Preview in the project's output frame. Use File → Preview Render to check "
                      "the result in motion.", self)
        note.setWordWrap(True)
        note.setMaximumWidth(PREVIEW_BOX)
        preview_column = QVBoxLayout()
        preview_column.addWidget(self.preview)
        preview_column.addWidget(note)
        preview_column.addStretch(1)

        columns = QHBoxLayout()
        columns.addLayout(form_column, 1)
        columns.addLayout(preview_column)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(columns)
        layout.addWidget(buttons)
        self._building = False
        self.refresh()

    # ------------------------------------------------------------ sections
    def _text_group(self) -> QGroupBox:
        style = self.overlay.style
        group = QGroupBox("Text", self)
        self.text_edit = QPlainTextEdit(self.overlay.text, self)
        self.text_edit.setObjectName("overlayText")
        self.text_edit.setPlaceholderText("Type your text — Bangla and English are both supported")
        self.text_edit.setFixedHeight(70)
        self.text_edit.textChanged.connect(self.refresh)
        self.style_combo = QComboBox(self)
        self.style_combo.setObjectName("styleCombo")
        self.style_combo.addItem("(choose a style…)", None)
        for s in self.styles:
            self.style_combo.addItem(s.name, s.name)
        self.style_combo.setCurrentIndex(max(0, self.style_combo.findData(style.name)))   # based on
        self.style_combo.activated.connect(self._style_chosen)
        save = QPushButton("Save Style…", self)
        save.setObjectName("saveStyleButton")
        save.setEnabled(self._save_style is not None)
        save.clicked.connect(self.save_current_style)
        style_row = QHBoxLayout()
        style_row.addWidget(self.style_combo, 1)
        style_row.addWidget(save)

        self.font_combo = QFontComboBox(self)
        self.font_combo.setObjectName("fontCombo")
        self.font_combo.setCurrentFont(QFont(style.font_family))
        self.font_size = _spin(4, 600, style.font_size, 2, 0, " px", "fontSize")
        self.bold = QCheckBox("Bold", self)
        self.italic = QCheckBox("Italic", self)
        self.color = ColorButton(style.color, self)
        self.align = QComboBox(self)
        for a in ALIGNMENTS:
            self.align.addItem(a.capitalize(), a)
        font_row = QHBoxLayout()
        for w in (self.font_size, self.bold, self.italic, self.color, self.align):
            font_row.addWidget(w)
        self.outline = _spin(0, 40, style.outline_width, 1, 0, " px", "outlineWidth")
        self.outline_color = ColorButton(style.outline_color, self)
        self.shadow = QCheckBox("Shadow", self)
        self.shadow_color = ColorButton(style.shadow_color, self)
        effects_row = QHBoxLayout()
        for w in (QLabel("Outline"), self.outline, self.outline_color, self.shadow, self.shadow_color):
            effects_row.addWidget(w)
        effects_row.addStretch(1)
        self.panel = QCheckBox("Background panel", self)
        self.panel.setObjectName("panelCheck")
        self.panel_color = ColorButton(style.background_color, self)
        self.panel_opacity = QSpinBox(self)
        self.panel_opacity.setRange(0, 100)
        self.panel_opacity.setSuffix(" %")
        self.padding = _spin(0, 300, style.padding, 2, 0, " px")
        self.radius = _spin(0, 300, style.corner_radius, 2, 0, " px")
        panel_row = QHBoxLayout()
        for w in (self.panel, self.panel_color, self.panel_opacity, QLabel("Padding"), self.padding,
                  QLabel("Corners"), self.radius):
            panel_row.addWidget(w)
        self.max_width = QSpinBox(self)
        self.max_width.setRange(10, 100)
        self.max_width.setSuffix(" % of frame width")
        self.font_note = QLabel(self)
        self.font_note.setObjectName("fontNote")
        self.font_note.setWordWrap(True)
        self.font_note.setStyleSheet("color: #ffb74d;")
        self._load_style(style)

        form = QFormLayout(group)
        form.addRow(self.text_edit)
        form.addRow("Style:", style_row)
        form.addRow("Font:", self.font_combo)
        form.addRow("", font_row)
        form.addRow("Effects:", effects_row)
        form.addRow("Panel:", panel_row)
        form.addRow("Wrap at:", self.max_width)
        form.addRow(self.font_note)
        for signal in (self.font_combo.currentFontChanged, self.font_size.valueChanged, self.bold.toggled,
                       self.italic.toggled, self.color.color_changed, self.align.currentIndexChanged,
                       self.outline.valueChanged, self.outline_color.color_changed, self.shadow.toggled,
                       self.shadow_color.color_changed, self.panel.toggled, self.panel_color.color_changed,
                       self.panel_opacity.valueChanged, self.padding.valueChanged, self.radius.valueChanged,
                       self.max_width.valueChanged):
            signal.connect(self.refresh)
        return group

    def _image_group(self) -> QGroupBox:
        group = QGroupBox("Image", self)
        self.image_path = QLineEdit(self.overlay.image_path, self)
        self.image_path.setObjectName("imagePath")
        self.image_path.textChanged.connect(self.refresh)
        browse = QPushButton("Browse…", self)
        browse.clicked.connect(self._browse_image)
        row = QHBoxLayout()
        row.addWidget(self.image_path, 1)
        row.addWidget(browse)
        self.width_box = QSpinBox(self)
        self.width_box.setObjectName("imageWidth")
        self.width_box.setRange(1, 200)
        self.width_box.setSuffix(" % of frame width")
        self.width_box.setValue(round(self.overlay.width * 100))
        self.width_box.valueChanged.connect(self.refresh)
        form = QFormLayout(group)
        form.addRow("File:", row)
        form.addRow("Size:", self.width_box)
        form.addRow(QLabel("PNG transparency is kept. The original file is only read.", self))
        return group

    def _shape_group(self) -> QGroupBox:
        group = QGroupBox("Shape", self)
        self.shape = QComboBox(self)
        self.shape.setObjectName("shapeCombo")
        for name in SHAPES:
            self.shape.addItem(name.capitalize(), name)
        self.shape.setCurrentIndex(self.shape.findData(self.overlay.shape))
        self.shape_w = _spin(0.2, 200, self.overlay.width * 100, 1, 1, " % width")
        self.shape_h = _spin(0.2, 200, self.overlay.height * 100, 1, 1, " % height")
        self.fill = ColorButton(self.overlay.fill_color, self)
        self.shape_radius = _spin(0, 500, self.overlay.corner_radius, 2, 0, " px")
        form = QFormLayout(group)
        form.addRow("Shape:", self.shape)
        size_row = QHBoxLayout()
        size_row.addWidget(self.shape_w)
        size_row.addWidget(self.shape_h)
        form.addRow("Size:", size_row)
        form.addRow("Colour:", self.fill)
        form.addRow("Corners:", self.shape_radius)
        for signal in (self.shape.currentIndexChanged, self.shape_w.valueChanged, self.shape_h.valueChanged,
                       self.fill.color_changed, self.shape_radius.valueChanged):
            signal.connect(self.refresh)
        return group

    def _position_group(self) -> QGroupBox:
        group = QGroupBox("Position", self)
        grid = QGridLayout()
        grid.setSpacing(2)
        self.anchor_buttons: dict[str, QToolButton] = {}
        for index, name in enumerate(ANCHORS):
            button = QToolButton(self)
            button.setText(_ANCHOR_ARROWS[name])
            button.setToolTip(name.replace("-", " ").capitalize())
            button.setCheckable(True)
            button.setFixedSize(28, 24)
            button.clicked.connect(lambda _c=False, n=name: self.place(n))
            grid.addWidget(button, index // 3, index % 3)
            self.anchor_buttons[name] = button
        self.x_box = _spin(-50, 150, self.overlay.x * 100, 1, 1, " %", "xBox")
        self.y_box = _spin(-50, 150, self.overlay.y * 100, 1, 1, " %", "yBox")
        self.x_box.valueChanged.connect(self.refresh)
        self.y_box.valueChanged.connect(self.refresh)
        fine = QFormLayout()
        fine.addRow("Across (X):", self.x_box)
        fine.addRow("Down (Y):", self.y_box)
        row = QHBoxLayout(group)
        row.addLayout(grid)
        row.addSpacing(12)
        row.addLayout(fine)
        row.addStretch(1)
        self._anchor = self.overlay.anchor
        self._check_anchor()
        return group

    def _timing_group(self, video_duration: float) -> QGroupBox:
        group = QGroupBox("Timing and look", self)
        o = self.overlay
        limit = max(video_duration, o.end, 1.0) + 3600
        self.start = _spin(0, limit, o.start, 0.1, 2, " s", "overlayStart")
        self.duration = _spin(0.1, limit, o.duration, 0.1, 2, " s", "overlayDuration")
        self.fade_in = _spin(0, 30, o.fade_in, 0.1, 2, " s", "fadeIn")
        self.fade_out = _spin(0, 30, o.fade_out, 0.1, 2, " s", "fadeOut")
        self.opacity = QSpinBox(self)
        self.opacity.setObjectName("opacity")
        self.opacity.setRange(0, 100)
        self.opacity.setSuffix(" %")
        self.opacity.setValue(round(o.opacity * 100))
        self.opacity.valueChanged.connect(self.refresh)
        whole = QPushButton("Whole video", self)
        whole.setToolTip("Show from the start to the end of the video")
        whole.setEnabled(video_duration > 0)
        whole.clicked.connect(lambda: (self.start.setValue(0), self.duration.setValue(video_duration)))
        form = QFormLayout(group)
        row = QHBoxLayout()
        for w in (self.start, QLabel("for"), self.duration, whole):
            row.addWidget(w)
        form.addRow("Show at:", row)
        fades = QHBoxLayout()
        for w in (QLabel("in"), self.fade_in, QLabel("out"), self.fade_out):
            fades.addWidget(w)
        form.addRow("Fade:", fades)
        form.addRow("Opacity:", self.opacity)
        if video_duration and o.start >= video_duration:
            form.addRow(QLabel("⚠ Starts after the end of the video — it will not be visible.", self))
        return group

    # ------------------------------------------------------------- actions
    def place(self, anchor: str) -> None:
        o = Overlay(self.kind)
        o.place(anchor)
        self._anchor = anchor
        self._building = True
        self.x_box.setValue(o.x * 100)
        self.y_box.setValue(o.y * 100)
        self._building = False
        self._check_anchor()
        self.refresh()

    def _check_anchor(self) -> None:
        for name, button in self.anchor_buttons.items():
            button.setChecked(name == self._anchor)

    def _browse_image(self) -> None:
        start = str(Path(self.image_path.text()).parent) if self.image_path.text() else ""
        chosen, _ = QFileDialog.getOpenFileName(self, "Choose image or logo", start, IMAGE_FILTER)
        if chosen:
            self.image_path.setText(chosen)

    def _style_chosen(self, index: int) -> None:
        name = self.style_combo.itemData(index)
        style = next((s for s in self.styles if s.name == name), None)
        if style is not None:
            self.apply_style(style)

    def apply_style(self, style: TextStyle) -> None:
        self._style_name = style.name
        self._building = True
        self._load_style(style)
        self._anchor = style.anchor
        self.x_box.setValue(style.x * 100)
        self.y_box.setValue(style.y * 100)
        self._building = False
        self._check_anchor()
        self.refresh()

    def _load_style(self, style: TextStyle) -> None:
        self.font_combo.setCurrentFont(QFont(style.font_family))
        self.font_size.setValue(style.font_size)
        self.bold.setChecked(style.bold)
        self.italic.setChecked(style.italic)
        self.color.set_color(style.color)
        self.align.setCurrentIndex(self.align.findData(style.align))
        self.outline.setValue(style.outline_width)
        self.outline_color.set_color(style.outline_color)
        self.shadow.setChecked(style.shadow)
        self.shadow_color.set_color(style.shadow_color)
        self.panel.setChecked(style.background)
        self.panel_color.set_color(style.background_color)
        self.panel_opacity.setValue(round(style.background_opacity * 100))
        self.padding.setValue(style.padding)
        self.radius.setValue(style.corner_radius)
        self.max_width.setValue(round(style.max_width * 100))

    def save_current_style(self) -> None:
        if self._save_style is None:
            return
        name = self.ask_style_name()
        if name:
            self._save_style(self.current_style().renamed(name))
            if self.style_combo.findData(name) < 0:
                self.style_combo.addItem(name, name)
            self.styles = [s for s in self.styles if s.name != name] + [self.current_style().renamed(name)]

    def ask_style_name(self) -> str:   # replaced in tests
        name, ok = QInputDialog.getText(self, "Save style", "Style name (e.g. “Promo title”):")
        return name.strip() if ok else ""

    def set_background(self, image: QImage | None) -> None:
        self._background = image
        self.refresh()

    # -------------------------------------------------------------- result
    def current_style(self) -> TextStyle:
        return TextStyle(
            name=self._style_name, font_family=self.font_combo.currentFont().family(), font_size=self.font_size.value(),
            bold=self.bold.isChecked(), italic=self.italic.isChecked(), color=self.color.color(),
            align=self.align.currentData(), outline_width=self.outline.value(),
            outline_color=self.outline_color.color(), shadow=self.shadow.isChecked(),
            shadow_color=self.shadow_color.color(), background=self.panel.isChecked(),
            background_color=self.panel_color.color(), background_opacity=self.panel_opacity.value() / 100,
            padding=self.padding.value(), corner_radius=self.radius.value(),
            max_width=self.max_width.value() / 100, anchor=self._anchor,
            x=self.x_box.value() / 100, y=self.y_box.value() / 100)

    def result_overlay(self) -> Overlay:
        o = copy.deepcopy(self.overlay)
        o.anchor, o.x, o.y = self._anchor, self.x_box.value() / 100, self.y_box.value() / 100
        o.start, o.duration = self.start.value(), self.duration.value()
        o.opacity = self.opacity.value() / 100
        if self.kind == KIND_TEXT:
            o.text = self.text_edit.toPlainText()
            o.style = self.current_style()
        elif self.kind == KIND_IMAGE:
            o.image_path = self.image_path.text().strip()
            o.width = self.width_box.value() / 100
        else:
            o.shape = self.shape.currentData()
            o.width, o.height = self.shape_w.value() / 100, self.shape_h.value() / 100
            o.fill_color, o.corner_radius = self.fill.color(), self.shape_radius.value()
        o.fade_in, o.fade_out = self.fade_in.value(), self.fade_out.value()
        return Overlay.from_dict(o.to_dict())          # validates and clamps

    def refresh(self) -> None:
        if self._building:
            return
        overlay = self.result_overlay()
        if self.kind == KIND_TEXT:
            needs_bangla = contains_bengali(overlay.text) and not supports_bengali(overlay.style.font_family)
            fallback = (bengali_font_families() or ["(none installed)"])[0]
            self.font_note.setText(f"This font has no Bangla letters; Bangla text is drawn with {fallback}."
                                   if needs_bangla else "")
        width, height = self.preview_size
        overlay.start, overlay.duration = 0.0, 1.0
        frame = compose([overlay], width, height, self._background)
        self.preview.setPixmap(QPixmap.fromImage(frame))
