"""Free disk space checks."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

GB = 1024 ** 3
DEFAULT_LOW_SPACE_GB = 2.0


@dataclass(frozen=True)
class DiskSpace:
    path: Path
    free_bytes: int
    total_bytes: int

    @property
    def free_gb(self) -> float:
        return self.free_bytes / GB

    def is_low(self, threshold_gb: float) -> bool:
        return self.free_gb < threshold_gb

    def describe(self) -> str:
        return f"{self.free_gb:.1f} GB free on {self.path.anchor or self.path}"


def check_disk_space(path: Path, usage: Callable = shutil.disk_usage) -> DiskSpace | None:
    """Free space on the drive containing ``path`` (or its nearest existing parent)."""
    probe = Path(path)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        total, _used, free = usage(probe)
    except OSError as exc:
        log.warning("Cannot read disk space for %s: %s", path, exc)
        return None
    return DiskSpace(probe, free, total)


def format_size(size: int | float | None) -> str:
    if size is None:
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"
