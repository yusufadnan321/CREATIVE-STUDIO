"""Thumbnail generation with FFmpeg.

* Video: one frame at 10 % of the duration (max 3 s in) — avoids black first frames.
* Image: the image itself, scaled down.
* Audio: a waveform picture.

Thumbnails fit inside 320×180, keep their aspect ratio, honour rotation metadata
(FFmpeg auto-rotates), and are JPEGs of a few KB each. They are written to a temporary
name and renamed, so a cancelled or failed run never leaves a broken file.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from creative_studio.core.media import MediaInfo, MediaType
from creative_studio.errors import MediaError
from creative_studio.media.process import ToolRunner, run_tool

THUMB_WIDTH, THUMB_HEIGHT = 320, 180
THUMBNAIL_TIMEOUT_S = 60
_FIT = (f"scale={THUMB_WIDTH}:{THUMB_HEIGHT}:force_original_aspect_ratio=decrease,"
        "scale=trunc(iw/2)*2:trunc(ih/2)*2")


def seek_time(info: MediaInfo) -> float:
    if not info.duration:
        return 0.0
    return round(min(info.duration * 0.1, 3.0), 3)


def thumbnail_args(ffmpeg: Path, source: Path, target: Path, media_type: MediaType,
                   info: MediaInfo) -> list[str | Path]:
    base: list[str | Path] = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    if media_type is MediaType.AUDIO:
        return [*base, "-i", source, "-filter_complex",
                f"aformat=channel_layouts=mono,showwavespic=s={THUMB_WIDTH}x{THUMB_HEIGHT}:colors=0x4fc3f7",
                "-frames:v", "1", "-update", "1", "-f", "image2", target]
    seek: list[str | Path] = []
    if media_type is MediaType.VIDEO and seek_time(info) > 0:
        seek = ["-ss", f"{seek_time(info):.3f}"]
    return [*base, *seek, "-i", source, "-map", "0:v:0", "-vf", _FIT,
            "-frames:v", "1", "-q:v", "4", "-update", "1", "-f", "image2", target]


def generate_thumbnail(
    ffmpeg: Path,
    source: Path,
    target: Path,
    media_type: MediaType,
    info: MediaInfo,
    *,
    runner: ToolRunner = run_tool,
    is_cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Create ``target`` (a .jpg/.png). Raises MediaError on failure."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.stem}.tmp{target.suffix}")
    try:
        result = runner(thumbnail_args(ffmpeg, source, tmp, media_type, info),
                        timeout=THUMBNAIL_TIMEOUT_S, is_cancelled=is_cancelled)
        if not result.ok or not tmp.is_file() or tmp.stat().st_size == 0:
            # Seeking past the end of very short/odd videos can yield nothing: retry at 0.
            if media_type is MediaType.VIDEO and seek_time(info) > 0:
                result = runner(thumbnail_args(ffmpeg, source, tmp, media_type, MediaInfo()),
                                timeout=THUMBNAIL_TIMEOUT_S, is_cancelled=is_cancelled)
            if not result.ok or not tmp.is_file() or tmp.stat().st_size == 0:
                raise MediaError(f"thumbnail failed for {source}: {result.stderr_tail(3)}",
                                 user_message="A preview image could not be created.")
        os.replace(tmp, target)
        return target
    finally:
        tmp.unlink(missing_ok=True)
