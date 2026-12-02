"""Inspecting media files with FFprobe.

``probe_file`` runs FFprobe once (JSON output) and ``parse_probe`` turns the result
into a :class:`MediaType` and :class:`MediaInfo`. Parsing is separate so it can be
unit-tested with recorded FFprobe output.

Classification rules:
* video streams flagged ``attached_pic`` (cover art in MP3/M4A) are ignored;
* single-frame image formats (``*_pipe``, ``image2``) and single-frame GIFs → IMAGE;
* any other real video stream → VIDEO;
* audio streams only → AUDIO.

Width/height are *display* dimensions: a 1920×1080 phone recording with 90° rotation
metadata is reported as 1080×1920.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from creative_studio.core.media import MediaInfo, MediaType
from creative_studio.errors import MediaError
from creative_studio.media.process import ToolRunner, run_tool

log = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 30
_ANIMATABLE_IMAGE_FORMATS = {"gif", "apng"}


def _fraction(value: Any) -> float | None:
    if not value or not isinstance(value, str):
        return None
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            return float(num) / float(den) if float(den) else None
        return float(value)
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "", "N/A") else None
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    try:
        result = float(value) if value not in (None, "", "N/A") else None
    except (TypeError, ValueError):
        return None
    return result if result is None or result >= 0 else None


def _rotation(stream: dict[str, Any]) -> int:
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            return int(round(float(side["rotation"])))
    return _int((stream.get("tags") or {}).get("rotate")) or 0


def _is_still_image(fmt: str, stream: dict[str, Any], duration: float | None) -> bool:
    if fmt.endswith("_pipe") or fmt == "image2":       # png_pipe, jpeg_pipe, webp_pipe, …
        return True
    if fmt in _ANIMATABLE_IMAGE_FORMATS:               # GIF/APNG: still only if one frame
        frames = _int(stream.get("nb_frames"))
        if frames is not None:
            return frames <= 1
        return not duration or duration <= 0.1
    return False


def parse_probe(data: dict[str, Any]) -> tuple[MediaType, MediaInfo]:
    """Classify a file and extract its properties from FFprobe JSON."""
    streams = data.get("streams") or []
    fmt_info = data.get("format") or {}
    fmt = str(fmt_info.get("format_name") or "")
    video = [s for s in streams if s.get("codec_type") == "video"
             and not (s.get("disposition") or {}).get("attached_pic")]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if not video and not audio:
        raise MediaError("no audio or video streams",
                         user_message="The file contains no audio or video.")

    duration = _float(fmt_info.get("duration"))
    info = MediaInfo(format_name=fmt, bit_rate=_int(fmt_info.get("bit_rate")))
    if audio:
        a = audio[0]
        info.has_audio = True
        info.audio_codec = a.get("codec_name")
        info.sample_rate = _int(a.get("sample_rate"))
        info.channels = _int(a.get("channels"))

    if not video:
        info.duration = duration or _float(audio[0].get("duration"))
        return MediaType.AUDIO, info

    v = video[0]
    info.video_codec = v.get("codec_name")
    info.rotation = _rotation(v)
    width, height = _int(v.get("width")), _int(v.get("height"))
    if abs(info.rotation) % 180 == 90:
        width, height = height, width
    info.width, info.height = width, height

    if _is_still_image(fmt, v, duration):
        return MediaType.IMAGE, info

    info.duration = duration or _float(v.get("duration"))
    fps = _fraction(v.get("avg_frame_rate")) or _fraction(v.get("r_frame_rate"))
    info.fps = round(fps, 3) if fps and 0 < fps < 1000 else None
    return MediaType.VIDEO, info


def probe_file(
    ffprobe: Path,
    path: Path,
    *,
    runner: ToolRunner = run_tool,
    is_cancelled: Callable[[], bool] | None = None,
) -> tuple[MediaType, MediaInfo]:
    result = runner(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        timeout=PROBE_TIMEOUT_S, is_cancelled=is_cancelled,
    )
    if not result.ok:
        reason = result.stderr_tail(2) or f"exit code {result.returncode}"
        raise MediaError(f"ffprobe failed for {path}: {reason}",
                         user_message="The file is not a supported or readable media file.")
    try:
        data = json.loads(result.stdout or "{}")
    except ValueError as exc:
        raise MediaError(f"ffprobe returned invalid JSON for {path}: {exc}",
                         user_message="The file could not be inspected.") from exc
    return parse_probe(data)
