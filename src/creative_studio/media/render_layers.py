"""Render layers on top of the video track: overlays and background music.

* Overlays arrive as pre-drawn transparent PNGs (see ``graphics.overlay_renderer``) with
  a pixel position. Each PNG becomes a looped still input, gets its fades (alpha), is
  shifted to its start time and composited with ``overlay`` — later overlays on top.
* Music clips are trimmed at the input (``-ss``/``-t``), resampled to 48 kHz stereo,
  given volume and fades, delayed to their timeline position and mixed with the video's
  own sound (``amix`` without normalisation, so volumes mean what they say, followed by
  a limiter that only acts on peaks to avoid clipping).

The finished video is as long as the video track; overlays and music are cut there.
Timings are rounded to whole frames. No Qt.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from creative_studio.core.audio import AudioMix, MusicClip
from creative_studio.core.media import MediaItem, MediaStatus, MediaType

AUDIO_RATE = 48000
MIN_LAYER_SECONDS = 0.05


@dataclass(frozen=True)
class RenderOverlay:
    image: bytes          # PNG with transparency, already sized for the output frame
    x: int
    y: int
    start: float
    duration: float
    fade_in: float = 0.0
    fade_out: float = 0.0


@dataclass(frozen=True)
class RenderMusic:
    path: Path
    source_in: float
    duration: float
    start: float
    volume: float          # clip volume × music master volume
    fade_in: float = 0.0
    fade_out: float = 0.0


def num(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _on_frames(seconds: float, fps: float) -> float:
    return math.floor(seconds * fps + 0.5) / fps


def fit_overlays(overlays: Sequence[RenderOverlay], total: float, fps: float) -> tuple[RenderOverlay, ...]:
    """Drop overlays starting after the end, cut the rest at the end, keep fades inside."""
    result = []
    for o in overlays:
        start = _on_frames(o.start, fps)
        duration = min(_on_frames(o.duration, fps), total - start)
        if duration < MIN_LAYER_SECONDS:
            continue
        result.append(RenderOverlay(o.image, o.x, o.y, start, duration,
                                    min(o.fade_in, duration / 2), min(o.fade_out, duration / 2)))
    return tuple(result)


def plan_music(music: Sequence[MusicClip], lookup: Callable[[str], MediaItem | None], mix: AudioMix,
               total: float, exists: Callable[[Path], bool]) -> tuple[tuple[RenderMusic, ...], list[str]]:
    """Music clips cut to the video length, plus the names of missing audio files."""
    result, missing = [], []
    for clip in music:
        item = lookup(clip.media_id)
        if item is None or item.media_type is not MediaType.AUDIO:
            missing.append("(music file removed from the project)")
            continue
        if item.status is MediaStatus.MISSING or not exists(Path(item.path)):
            missing.append(item.filename)
            continue
        duration = min(clip.duration, total - clip.start)
        volume = clip.volume * mix.music_volume
        if duration < MIN_LAYER_SECONDS or volume <= 0:
            continue
        result.append(RenderMusic(Path(item.path), clip.source_in, duration, clip.start, round(volume, 4),
                                  min(clip.fade_in, duration / 2), min(clip.fade_out, duration / 2)))
    return tuple(result), missing


def overlay_input_args(overlay_file: Path, overlay: RenderOverlay, rate: str) -> list[str]:
    return ["-loop", "1", "-framerate", rate, "-t", num(overlay.duration),
            "-f", "image2", "-pattern_type", "none", "-i", f"file:{overlay_file}"]


def music_input_args(music: RenderMusic) -> list[str]:
    return ["-ss", num(music.source_in), "-t", num(music.duration), "-i", f"file:{music.path}"]


def overlay_filters(video: str, overlays: Sequence[RenderOverlay], first_input: int) -> tuple[list[str], str]:
    """Filter lines compositing the overlays onto ``video``; returns (lines, output label)."""
    lines: list[str] = []
    current = video
    for j, o in enumerate(overlays):
        chain = ["format=rgba"]
        if o.fade_in > 0:
            chain.append(f"fade=t=in:st=0:d={num(o.fade_in)}:alpha=1")
        if o.fade_out > 0:
            chain.append(f"fade=t=out:st={num(o.duration - o.fade_out)}:d={num(o.fade_out)}:alpha=1")
        chain.append(f"setpts=PTS-STARTPTS+{num(o.start)}/TB")
        lines.append(f"[{first_input + j}:v:0]{','.join(chain)}[ov{j}]")
        lines.append(f"[{current}][ov{j}]overlay=x={o.x}:y={o.y}:eof_action=pass:format=auto[vo{j}]")
        current = f"vo{j}"
    if overlays:
        lines.append(f"[{current}]format=yuv420p[vlayers]")
        current = "vlayers"
    return lines, current


def music_filters(audio: str, music: Sequence[RenderMusic], first_input: int) -> tuple[list[str], str]:
    """Filter lines mixing the music into ``audio``; returns (lines, output label)."""
    if not music:
        return [], audio
    lines: list[str] = []
    labels = [f"[{audio}]"]
    for k, m in enumerate(music):
        chain = [f"aresample={AUDIO_RATE}", "aformat=sample_fmts=fltp:channel_layouts=stereo",
                 "asetpts=PTS-STARTPTS", f"volume={num(m.volume)}"]
        if m.fade_in > 0:
            chain.append(f"afade=t=in:st=0:d={num(m.fade_in)}")
        if m.fade_out > 0:
            chain.append(f"afade=t=out:st={num(m.duration - m.fade_out)}:d={num(m.fade_out)}")
        if m.start > 0:
            chain.append(f"adelay=delays={round(m.start * 1000)}:all=1")
        lines.append(f"[{first_input + k}:a:0]{','.join(chain)}[mu{k}]")
        labels.append(f"[mu{k}]")
    lines.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0,"
                 f"alimiter=limit=0.97:level=0[amixed]")
    return lines, "amixed"
