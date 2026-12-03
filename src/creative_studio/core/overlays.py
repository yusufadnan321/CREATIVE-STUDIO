"""Overlays drawn on top of the video: text, images (logos, transparent PNGs) and shapes.

Positions and sizes are *relative to the output frame*, so the same overlay works in a
vertical, square or horizontal project:

* ``x``/``y`` (0–1) is where the overlay's ``anchor`` point sits in the frame
  (anchor "top-right" at x=0.95, y=0.05 → the overlay's top-right corner near the
  frame's top-right corner);
* text sizes, outlines, padding and corner radii are in pixels *for a frame whose
  shorter side is 1080 px* and scale with the frame (``REFERENCE_SIDE``);
* image and shape widths are fractions of the frame width, shape heights fractions of
  the frame height.

Timing is in timeline seconds. Pure data + validation: no Qt, no I/O.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any

REFERENCE_SIDE = 1080
SAFE_MARGIN = 0.05

KIND_TEXT, KIND_IMAGE, KIND_SHAPE = "text", "image", "shape"
KINDS = (KIND_TEXT, KIND_IMAGE, KIND_SHAPE)
SHAPE_RECTANGLE, SHAPE_ELLIPSE, SHAPE_BAR = "rectangle", "ellipse", "bar"
SHAPES = (SHAPE_RECTANGLE, SHAPE_ELLIPSE, SHAPE_BAR)
ALIGNMENTS = ("left", "center", "right")

# anchor name -> (fraction of overlay width, fraction of overlay height)
ANCHORS: dict[str, tuple[float, float]] = {
    "top-left": (0.0, 0.0), "top": (0.5, 0.0), "top-right": (1.0, 0.0),
    "left": (0.0, 0.5), "center": (0.5, 0.5), "right": (1.0, 0.5),
    "bottom-left": (0.0, 1.0), "bottom": (0.5, 1.0), "bottom-right": (1.0, 1.0),
}

MIN_OVERLAY_DURATION = 0.1
DEFAULT_OVERLAY_DURATION = 3.0
MAX_FONT_SIZE = 600.0
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def clamp(value: Any, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:            # NaN
        return default
    return min(max(number, low), high)


def color(value: Any, default: str) -> str:
    return value.upper() if isinstance(value, str) and _COLOR.match(value) else default


def anchor_position(anchor: str, margin: float = SAFE_MARGIN) -> tuple[float, float]:
    """Default x/y for an anchor: the matching point of the frame, inside a safe margin."""
    ax, ay = ANCHORS.get(anchor, (0.5, 0.5))
    pick = {0.0: margin, 0.5: 0.5, 1.0: 1.0 - margin}
    return pick[ax], pick[ay]


def contains_bengali(text: str) -> bool:
    return any("ঀ" <= ch <= "৿" for ch in text)


@dataclass
class TextStyle:
    """How text looks (and where it goes by default). Reusable as a named style."""

    name: str = ""
    font_family: str = "Segoe UI"
    font_size: float = 64.0
    bold: bool = False
    italic: bool = False
    color: str = "#FFFFFF"
    align: str = "center"
    outline_width: float = 0.0
    outline_color: str = "#000000"
    shadow: bool = False
    shadow_color: str = "#000000"
    background: bool = False
    background_color: str = "#000000"
    background_opacity: float = 0.6
    padding: float = 24.0
    corner_radius: float = 12.0
    max_width: float = 0.9            # fraction of the frame width before lines wrap
    anchor: str = "center"
    x: float = 0.5
    y: float = 0.5

    def __post_init__(self) -> None:
        self.name = str(self.name)[:80]
        self.font_family = str(self.font_family or "Segoe UI")[:120]
        self.font_size = clamp(self.font_size, 4.0, MAX_FONT_SIZE, 64.0)
        self.bold, self.italic, self.shadow, self.background = (
            bool(self.bold), bool(self.italic), bool(self.shadow), bool(self.background))
        self.color = color(self.color, "#FFFFFF")
        self.align = self.align if self.align in ALIGNMENTS else "center"
        self.outline_width = clamp(self.outline_width, 0.0, 40.0, 0.0)
        self.outline_color = color(self.outline_color, "#000000")
        self.shadow_color = color(self.shadow_color, "#000000")
        self.background_color = color(self.background_color, "#000000")
        self.background_opacity = clamp(self.background_opacity, 0.0, 1.0, 0.6)
        self.padding = clamp(self.padding, 0.0, 300.0, 24.0)
        self.corner_radius = clamp(self.corner_radius, 0.0, 300.0, 12.0)
        self.max_width = clamp(self.max_width, 0.1, 1.0, 0.9)
        self.anchor = self.anchor if self.anchor in ANCHORS else "center"
        self.x = clamp(self.x, 0.0, 1.0, 0.5)
        self.y = clamp(self.y, 0.0, 1.0, 0.5)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> TextStyle:
        if not isinstance(data, dict):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def renamed(self, name: str) -> TextStyle:
        return replace(self, name=name)


# Generic starting points; brand profiles adapt fonts and colours (see core.brand).
BUILTIN_STYLES: tuple[TextStyle, ...] = (
    TextStyle("Title", font_size=110, bold=True, outline_width=3, shadow=True, anchor="center", x=0.5, y=0.4),
    TextStyle("Subtitle", font_size=56, background=True, background_opacity=0.55, anchor="bottom",
              x=0.5, y=0.88),
    TextStyle("Caption", font_size=44, outline_width=2, anchor="bottom", x=0.5, y=0.95),
    TextStyle("Lower third", font_size=52, bold=True, align="left", background=True, background_opacity=0.8,
              corner_radius=6, anchor="bottom-left", x=0.05, y=0.82, max_width=0.7),
)


@dataclass
class Overlay:
    kind: str
    start: float = 0.0
    duration: float = DEFAULT_OVERLAY_DURATION
    anchor: str = "center"
    x: float = 0.5
    y: float = 0.5
    opacity: float = 1.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    # text
    text: str = ""
    style: TextStyle = field(default_factory=TextStyle)
    # image (logo, transparent PNG) and shape size
    image_path: str = ""
    width: float = 0.2              # fraction of the frame width
    # shape
    shape: str = SHAPE_RECTANGLE
    height: float = 0.1             # fraction of the frame height
    fill_color: str = "#000000"
    corner_radius: float = 0.0
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown overlay kind {self.kind!r}")
        self.start = clamp(self.start, 0.0, 86400.0, 0.0)
        self.duration = clamp(self.duration, MIN_OVERLAY_DURATION, 86400.0, DEFAULT_OVERLAY_DURATION)
        self.anchor = self.anchor if self.anchor in ANCHORS else "center"
        self.x = clamp(self.x, -0.5, 1.5, 0.5)
        self.y = clamp(self.y, -0.5, 1.5, 0.5)
        self.opacity = clamp(self.opacity, 0.0, 1.0, 1.0)
        self.fade_in = clamp(self.fade_in, 0.0, self.duration / 2, 0.0)
        self.fade_out = clamp(self.fade_out, 0.0, self.duration / 2, 0.0)
        self.text = str(self.text)[:5000]
        if not isinstance(self.style, TextStyle):
            self.style = TextStyle.from_dict(self.style)
        self.image_path = str(self.image_path or "")
        self.width = clamp(self.width, 0.01, 2.0, 0.2)
        self.shape = self.shape if self.shape in SHAPES else SHAPE_RECTANGLE
        self.height = clamp(self.height, 0.002, 2.0, 0.1)
        self.fill_color = color(self.fill_color, "#000000")
        self.corner_radius = clamp(self.corner_radius, 0.0, 500.0, 0.0)

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def label(self) -> str:
        if self.kind == KIND_TEXT:
            first = self.text.strip().splitlines()[0] if self.text.strip() else "(empty text)"
            return first[:40]
        if self.kind == KIND_IMAGE:
            return self.image_path.replace("\\", "/").rsplit("/", 1)[-1] or "(no image)"
        return self.shape.capitalize()

    def place(self, anchor: str) -> None:
        """Move to one of the nine standard positions (inside the safe margin)."""
        self.anchor = anchor if anchor in ANCHORS else "center"
        self.x, self.y = anchor_position(self.anchor)

    def apply_style(self, style: TextStyle, *, placement: bool = True) -> None:
        self.style = replace(style)
        if placement:
            self.anchor, self.x, self.y = style.anchor, style.x, style.y

    def to_dict(self) -> dict[str, Any]:
        data = {k: v for k, v in asdict(self).items() if k != "style"}
        data["style"] = self.style.to_dict()
        for key in ("start", "duration", "fade_in", "fade_out"):
            data[key] = round(data[key], 6)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Overlay:
        if not isinstance(data, dict):
            raise ValueError("overlay must be an object")
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        values["style"] = TextStyle.from_dict(data.get("style"))
        return cls(**values)


def text_overlay(text: str, style: TextStyle, start: float = 0.0,
                 duration: float = DEFAULT_OVERLAY_DURATION) -> Overlay:
    overlay = Overlay(KIND_TEXT, start=start, duration=duration, text=text)
    overlay.apply_style(style)
    return overlay
