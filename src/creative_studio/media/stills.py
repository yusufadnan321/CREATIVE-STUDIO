"""Small JPEG stills for AI requests (only made when the user asks for them).

FFmpeg decodes one frame (phone rotation applied), scales it to fit ``max_side`` and
writes a JPEG to a working file in the project cache, which is read and removed. The
original file is only read.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

from creative_studio.errors import ExternalToolError
from creative_studio.media.process import run_tool

log = logging.getLogger(__name__)

STILL_MAX_SIDE = 512


def extract_jpeg(ffmpeg: Path, source: Path, time: float, work_dir: Path, max_side: int = STILL_MAX_SIDE,
                 timeout: float = 30.0) -> bytes | None:
    work_dir.mkdir(parents=True, exist_ok=True)
    target = work_dir / f"still-{uuid.uuid4().hex[:10]}.jpg"
    # No -ss for time 0: FFmpeg 9 drops the only frame of a still image when seeking.
    seek = ["-ss", f"{time:.3f}"] if time > 0 else []
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *seek,
            "-i", f"file:{source}", "-frames:v", "1",
            "-vf", f"scale={max_side}:{max_side}:force_original_aspect_ratio=decrease",
            "-q:v", "5", "-f", "image2", "-update", "1", f"file:{target}"]
    try:
        result = run_tool(args, timeout=timeout)
        if not result.ok or not target.is_file():
            log.warning("Could not make a still of %s at %.2f s: %s", source.name, time, result.stderr_tail(2))
            return None
        return target.read_bytes()
    except (ExternalToolError, OSError) as exc:
        log.warning("Could not make a still of %s: %s", source.name, exc)
        return None
    finally:
        target.unlink(missing_ok=True)
