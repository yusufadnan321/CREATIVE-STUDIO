"""Export presets: aspect ratio + resolution + frame rate (+ fit and quality) under a name.

The four supported aspect ratios are 9:16 (vertical), 16:9 (landscape), 1:1 (square)
and 4:5 (portrait). Resolution is given as the length of the *shorter* side (e.g.
1080 → 1080×1920 for 9:16), so one number works for every shape. Built-in presets are
generic starting points; users add their own. Pure data: no Qt, no I/O.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from typing import Any

from creative_studio.core.output import MAX_FPS, MIN_FPS, FitMode, OutputProfile, even

ASPECT_RATIOS: dict[str, tuple[str, int, int]] = {      # key -> (label, width part, height part)
    "9:16": ("Vertical 9:16", 9, 16),
    "16:9": ("Landscape 16:9", 16, 9),
    "1:1": ("Square 1:1", 1, 1),
    "4:5": ("Portrait 4:5", 4, 5),
}
RESOLUTIONS = (480, 720, 1080, 1440, 2160)               # common shorter-side lengths
MIN_SHORT_SIDE, MAX_SHORT_SIDE = 240, 2160
QUALITY_KEYS = ("draft", "standard", "high")


def size_for(aspect: str, short_side: int) -> tuple[int, int]:
    """Frame size (even numbers) for an aspect ratio and the length of its shorter side."""
    _, wr, hr = ASPECT_RATIOS[aspect]
    short = even(min(max(int(short_side), MIN_SHORT_SIDE), MAX_SHORT_SIDE))
    if wr >= hr:
        return _nearest_even(short * wr / hr), short
    return short, _nearest_even(short * hr / wr)


def _nearest_even(value: float) -> int:
    return even(round(value / 2) * 2)          # 853.3 -> 854 (the usual 480p width)


def aspect_of(width: int, height: int) -> str | None:
    """The supported aspect ratio a frame size matches (within 1 %), or None."""
    for key, (_, wr, hr) in ASPECT_RATIOS.items():
        if abs(width / height - wr / hr) <= 0.01 * wr / hr:
            return key
    return None


@dataclass
class ExportPreset:
    name: str
    aspect: str = "9:16"
    short_side: int = 1080
    fps: float = 30.0
    fit: FitMode = FitMode.FIT
    quality: str = "standard"
    builtin: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        self.name = (str(self.name).strip() or "Untitled preset")[:80]
        self.aspect = self.aspect if self.aspect in ASPECT_RATIOS else "9:16"
        try:
            short = int(self.short_side)
        except (TypeError, ValueError):
            short = 1080
        self.short_side = even(min(max(short, MIN_SHORT_SIDE), MAX_SHORT_SIDE))
        try:
            fps = float(self.fps)
        except (TypeError, ValueError):
            fps = 30.0
        self.fps = round(min(max(fps, MIN_FPS), MAX_FPS), 3)
        if not isinstance(self.fit, FitMode):
            self.fit = FitMode(self.fit) if self.fit in {m.value for m in FitMode} else FitMode.FIT
        self.quality = self.quality if self.quality in QUALITY_KEYS else "standard"
        self.builtin = bool(self.builtin)

    @property
    def size(self) -> tuple[int, int]:
        return size_for(self.aspect, self.short_side)

    def profile(self) -> OutputProfile:
        width, height = self.size
        return OutputProfile(width, height, self.fps, self.fit)

    def describe(self) -> str:
        width, height = self.size
        return f"{ASPECT_RATIOS[self.aspect][0]} · {width}×{height} · {self.fps:g} fps · {self.fit.label}"

    def copy_as(self, name: str) -> ExportPreset:
        """An editable user copy (new id, not built in)."""
        return replace(self, name=name, builtin=False, id=uuid.uuid4().hex)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "aspect": self.aspect, "short_side": self.short_side,
                "fps": self.fps, "fit": self.fit.value, "quality": self.quality}

    @classmethod
    def from_dict(cls, data: Any) -> ExportPreset:
        if not isinstance(data, dict) or not data.get("id"):
            raise ValueError("export preset must be an object with an id")
        return cls(name=data.get("name", ""), aspect=data.get("aspect", "9:16"),
                   short_side=data.get("short_side", 1080), fps=data.get("fps", 30.0),
                   fit=data.get("fit", "fit"), quality=data.get("quality", "standard"), id=str(data["id"]))


def _builtin(key: str, name: str, aspect: str, short_side: int, fps: float = 30.0) -> ExportPreset:
    return ExportPreset(name, aspect, short_side, fps, builtin=True, id=f"builtin-{key}")


BUILTIN_PRESETS: tuple[ExportPreset, ...] = (
    _builtin("vertical-1080", "Vertical 9:16 — 1080×1920, 30 fps (phone / short-form video)", "9:16", 1080),
    _builtin("landscape-1080", "Landscape 16:9 — 1920×1080, 30 fps", "16:9", 1080),
    _builtin("square-1080", "Square 1:1 — 1080×1080, 30 fps", "1:1", 1080),
    _builtin("portrait-1080", "Portrait 4:5 — 1080×1350, 30 fps (feed posts)", "4:5", 1080),
    _builtin("landscape-720", "Landscape 16:9 — 1280×720, 30 fps (smaller file)", "16:9", 720),
    _builtin("vertical-720", "Vertical 9:16 — 720×1280, 30 fps (smaller file)", "9:16", 720),
)
