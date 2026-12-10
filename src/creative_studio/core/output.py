"""Project output settings: frame size, frame rate, how footage fills the frame.

No Qt, no I/O. Values are validated and clamped so a damaged or hand-edited project
file can never produce an impossible render.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from creative_studio.core.timeline import DEFAULT_IMAGE_DURATION, MAX_IMAGE_DURATION, MIN_CLIP_DURATION

MIN_SIZE, MAX_SIZE = 16, 7680
FRAME_RATES = (24.0, 25.0, 30.0, 50.0, 60.0)
MIN_FPS, MAX_FPS = 1.0, 120.0


class FitMode(enum.Enum):
    FIT = "fit"     # whole picture visible, black bars where the shape differs
    FILL = "fill"   # frame completely filled, edges cropped

    @property
    def label(self) -> str:
        return {"fit": "Fit (black bars)", "fill": "Fill (crop edges)"}[self.value]


@dataclass(frozen=True)
class Preset:
    name: str
    width: int
    height: int


PRESETS = (
    Preset("Vertical 9:16 — phone / short-form video (1080×1920)", 1080, 1920),
    Preset("Horizontal 16:9 — Full HD (1920×1080)", 1920, 1080),
    Preset("Square 1:1 (1080×1080)", 1080, 1080),
    Preset("Portrait 4:5 — feed posts (1080×1350)", 1080, 1350),
    Preset("Horizontal 16:9 — HD (1280×720)", 1280, 720),
    Preset("Vertical 9:16 — HD (720×1280)", 720, 1280),
)


def even(value: int) -> int:
    """H.264 with 4:2:0 colour needs even dimensions."""
    return max(MIN_SIZE, min(MAX_SIZE, int(value) // 2 * 2))


@dataclass
class OutputProfile:
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    fit: FitMode = FitMode.FIT

    def __post_init__(self) -> None:
        self.width, self.height = even(self.width), even(self.height)
        self.fps = round(min(max(float(self.fps), MIN_FPS), MAX_FPS), 3)

    @property
    def orientation(self) -> str:
        if self.width == self.height:
            return "square"
        return "vertical" if self.height > self.width else "horizontal"

    @property
    def aspect(self) -> float:
        return self.width / self.height

    def describe(self) -> str:
        fps = f"{self.fps:g}"
        return f"{self.width}×{self.height} · {fps} fps · {self.orientation} · {self.fit.label}"

    def preset_name(self) -> str | None:
        return next((p.name for p in PRESETS if (p.width, p.height) == (self.width, self.height)), None)

    def scaled_to_height(self, max_height: int) -> OutputProfile:
        """Same shape, at most ``max_height`` tall (used for quick preview renders)."""
        if self.height <= max_height:
            return OutputProfile(self.width, self.height, self.fps, self.fit)
        scale = max_height / self.height
        return OutputProfile(round(self.width * scale), round(self.height * scale), self.fps, self.fit)

    def to_dict(self) -> dict[str, Any]:
        return {"width": self.width, "height": self.height, "fps": self.fps, "fit": self.fit.value}

    @classmethod
    def from_dict(cls, data: Any) -> OutputProfile:
        if not isinstance(data, dict):
            return cls()
        try:
            fit = FitMode(data.get("fit", "fit"))
        except ValueError:
            fit = FitMode.FIT
        return cls(int(data.get("width", 1920)), int(data.get("height", 1080)), float(data.get("fps", 30.0)), fit)


@dataclass
class ProjectSettings:
    output: OutputProfile = field(default_factory=OutputProfile)
    default_image_duration: float = DEFAULT_IMAGE_DURATION

    def __post_init__(self) -> None:
        self.default_image_duration = min(max(float(self.default_image_duration), MIN_CLIP_DURATION),
                                          MAX_IMAGE_DURATION)

    def to_dict(self) -> dict[str, Any]:
        return {"output": self.output.to_dict(), "default_image_duration": self.default_image_duration}

    @classmethod
    def from_dict(cls, data: Any) -> ProjectSettings:
        if not isinstance(data, dict):
            return cls()
        return cls(OutputProfile.from_dict(data.get("output")),
                   float(data.get("default_image_duration", DEFAULT_IMAGE_DURATION)))
