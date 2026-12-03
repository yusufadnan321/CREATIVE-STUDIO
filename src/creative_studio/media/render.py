"""Rendering a timeline to an H.264 MP4 with FFmpeg.

Three parts, kept separate so each can be tested on its own:

* :func:`build_plan` turns timeline clips into a :class:`RenderPlan` (frame-accurate
  durations and crossfade overlaps, missing media rejected).
* :func:`build_filter_graph` / :func:`build_args` turn a plan into an FFmpeg filter
  graph and argument list.
* :func:`run_render` runs FFmpeg, reports progress, and supports cancellation.

Safety of the FFmpeg command:

* Arguments are a list, never a shell string.
* File paths appear only as ``-i`` / output arguments, prefixed with ``file:`` so a
  name can never be read as a protocol (``concat:…``) or an image pattern (``%03d``).
* The filter graph contains only numbers and labels, never paths or user text, and is
  passed in a file (no command-line length limit).
* FFmpeg runs at below-normal priority so the application stays responsive.
"""

from __future__ import annotations

import logging
import math
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from creative_studio.core.audio import AudioMix, MusicClip
from creative_studio.core.media import MediaItem, MediaStatus, MediaType
from creative_studio.core.output import FitMode, OutputProfile
from creative_studio.core.timeline import Clip, Timeline
from creative_studio.errors import OperationCancelled, RenderError
from creative_studio.media.encoders import CPU_H264, HARDWARE_H264, failure_reason
from creative_studio.media.render_layers import (
    RenderMusic,
    RenderOverlay,
    fit_overlays,
    music_filters,
    music_input_args,
    overlay_filters,
    overlay_input_args,
    plan_music,
)

log = logging.getLogger(__name__)

AUDIO_RATE = 48000
STALL_TIMEOUT_S = 300.0        # no progress output for this long → treat FFmpeg as hung
_POLL_S = 0.2

if sys.platform == "win32":
    _CREATION_FLAGS = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
else:
    _CREATION_FLAGS = 0


# ---------------------------------------------------------------- quality
@dataclass(frozen=True)
class Quality:
    key: str
    label: str
    x264_preset: str
    crf: int              # constant-quality value (lower = better, larger file)
    audio_kbps: int


QUALITIES = (
    Quality("draft", "Draft — fast, larger file", "veryfast", 26, 128),
    Quality("standard", "Standard — good quality", "faster", 21, 192),
    Quality("high", "High — best quality, slowest", "medium", 18, 192),
)
PREVIEW_QUALITY = Quality("preview", "Preview — quick, low quality", "ultrafast", 30, 96)
PREVIEW_MAX_HEIGHT = 540
DEFAULT_QUALITY = "standard"


def quality_by_key(key: str) -> Quality:
    for q in (*QUALITIES, PREVIEW_QUALITY):
        if q.key == key:
            return q
    return next(q for q in QUALITIES if q.key == DEFAULT_QUALITY)


def video_codec_args(encoder: str, quality: Quality) -> list[str]:
    """Encoder-specific constant-quality settings. Only libx264 is used unless the
    user picks a hardware encoder that passed detection."""
    q = str(quality.crf)
    if encoder == CPU_H264:
        return ["-c:v", CPU_H264, "-preset", quality.x264_preset, "-crf", q]
    if encoder == "h264_nvenc":
        return ["-c:v", encoder, "-preset", "p4", "-rc", "vbr", "-cq", q, "-b:v", "0"]
    if encoder == "h264_qsv":
        return ["-c:v", encoder, "-preset", "medium", "-global_quality", q]
    if encoder == "h264_amf":
        return ["-c:v", encoder, "-rc", "cqp", "-qp_i", q, "-qp_p", q]
    raise RenderError(f"unsupported encoder {encoder}", user_message=f"The encoder {encoder} is not supported.")


def choose_encoder(requested: str | None, cpu_works: bool, working_hardware: Sequence[str]) -> str:
    """The encoder to use: the user's choice if it was detected as working, otherwise
    libx264. Hardware is never assumed to exist."""
    if requested and requested != CPU_H264 and requested in working_hardware and requested in HARDWARE_H264:
        return requested
    if cpu_works:
        return CPU_H264
    if working_hardware:
        return working_hardware[0]
    raise RenderError("no working H.264 encoder",
                      user_message="No working H.264 encoder was found in this FFmpeg build.")


# ------------------------------------------------------------------ plan
@dataclass(frozen=True)
class RenderClip:
    path: Path
    media_type: MediaType          # VIDEO or IMAGE
    source_in: float               # seconds into the source (0 for images)
    duration: float                # seconds on the output, a whole number of frames
    has_audio: bool
    overlap_next: float = 0.0      # crossfade with the next clip, a whole number of frames
    volume: float = 1.0            # clip volume × original-audio master volume


@dataclass(frozen=True)
class RenderPlan:
    clips: tuple[RenderClip, ...]
    profile: OutputProfile
    quality: Quality
    encoder: str
    overlays: tuple[RenderOverlay, ...] = ()
    music: tuple[RenderMusic, ...] = ()

    @property
    def duration(self) -> float:
        return sum(c.duration - c.overlap_next for c in self.clips)

    @property
    def source_paths(self) -> set[Path]:
        return {c.path for c in self.clips} | {m.path for m in self.music}


def _frames(seconds: float, fps: float) -> int:
    return int(math.floor(seconds * fps + 0.5))   # half-up, not banker's rounding


def build_plan(
    clips: Sequence[Clip],
    lookup: Callable[[str], MediaItem | None],
    profile: OutputProfile,
    quality: Quality,
    encoder: str,
    *,
    overlays: Sequence[RenderOverlay] = (),
    music: Sequence[MusicClip] = (),
    mix: AudioMix | None = None,
    exists: Callable[[Path], bool] = Path.is_file,
) -> RenderPlan:
    """Check every clip and convert durations to whole frames; fit overlays and music
    to the video length.

    Raises RenderError if the timeline is empty or any original file is missing.
    """
    mix = mix or AudioMix()
    if not clips:
        raise RenderError("empty timeline", user_message="The timeline is empty. Add clips before rendering.")
    missing: list[str] = []
    items: list[MediaItem] = []
    for clip in clips:
        item = lookup(clip.media_id)
        if item is None or item.media_type not in (MediaType.VIDEO, MediaType.IMAGE):
            raise RenderError(f"clip {clip.id} has no usable media",
                              user_message="A timeline clip refers to media that is no longer usable.")
        if item.status is MediaStatus.MISSING or not exists(Path(item.path)):
            missing.append(item.filename)
        items.append(item)
    fps = profile.fps
    timeline = Timeline(list(clips))
    frames = [max(1, _frames(c.duration, fps)) for c in clips]
    overlaps = [min(_frames(timeline.overlap(i), fps), frames[i] // 2, frames[i + 1] // 2)
                if i < len(clips) - 1 else 0 for i in range(len(clips))]
    total = (sum(frames) - sum(overlaps)) / fps
    music_plan, missing_music = plan_music(music, lookup, mix, total, exists)
    missing += missing_music
    if missing:
        names = "\n".join(f"• {n}" for n in dict.fromkeys(missing))
        raise RenderError(f"missing media: {missing}",
                          user_message=f"These original files are missing; relink them first:\n{names}")

    result: list[RenderClip] = []
    for index, (clip, item) in enumerate(zip(clips, items, strict=True)):
        overlap = overlaps[index]
        is_image = item.media_type is MediaType.IMAGE
        result.append(RenderClip(
            path=Path(item.path), media_type=item.media_type,
            source_in=0.0 if is_image else clip.start,
            duration=frames[index] / fps,
            has_audio=item.info.has_audio and not is_image,
            overlap_next=overlap / fps,
            volume=round(clip.volume * mix.original_volume, 4),
        ))
    return RenderPlan(tuple(result), profile, quality, encoder, fit_overlays(overlays, total, fps), music_plan)


# ---------------------------------------------------------- filter graph
def _num(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _rate(fps: float) -> str:
    frac = Fraction(fps).limit_denominator(1001)
    return str(frac.numerator) if frac.denominator == 1 else f"{frac.numerator}/{frac.denominator}"


def _frame_filter(profile: OutputProfile) -> str:
    w, h = profile.width, profile.height
    if profile.fit is FitMode.FILL:
        return f"scale={w}:{h}:force_original_aspect_ratio=increase:out_range=tv,crop={w}:{h}"
    return (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:out_range=tv,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black")


def build_filter_graph(plan: RenderPlan) -> str:
    """One chain per clip (normalise size/rate/format, exact length), then join the
    clips with concat (cut) or xfade/acrossfade (crossfade), then add the overlays and
    mix in the music (see ``render_layers``). Output labels: [vout] [aout].

    Every clip is put on the same time base (AVTB) because xfade refuses inputs whose time
    bases differ, and concat output uses AVTB — a crossfade after a cut would fail otherwise."""
    rate, frame = _rate(plan.profile.fps), _frame_filter(plan.profile)
    lines: list[str] = []
    for i, clip in enumerate(plan.clips):
        d = _num(clip.duration)
        lines.append(
            f"[{i}:v:0]fps={rate},{frame},setsar=1,format=yuv420p,"
            f"tpad=stop_mode=clone:stop_duration={d},trim=duration={d},setpts=PTS-STARTPTS,settb=AVTB[v{i}]"
        )
        if clip.has_audio and clip.volume > 0:
            gain = f",volume={_num(clip.volume)}" if clip.volume != 1 else ""
            lines.append(
                f"[{i}:a:0]aresample={AUDIO_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo{gain},"
                f"apad,atrim=duration={d},asetpts=PTS-STARTPTS[a{i}]"
            )
        else:
            lines.append(
                f"anullsrc=channel_layout=stereo:sample_rate={AUDIO_RATE},"
                f"aformat=sample_fmts=fltp,atrim=duration={d},asetpts=PTS-STARTPTS[a{i}]"
            )

    v, a = "v0", "a0"
    length = plan.clips[0].duration
    for i in range(1, len(plan.clips)):
        overlap = plan.clips[i - 1].overlap_next
        nv, na = f"vj{i}", f"aj{i}"
        if overlap > 0:
            lines.append(f"[{v}][v{i}]xfade=transition=fade:duration={_num(overlap)}"
                         f":offset={_num(length - overlap)}[{nv}]")
            lines.append(f"[{a}][a{i}]acrossfade=d={_num(overlap)}:c1=tri:c2=tri[{na}]")
        else:
            lines.append(f"[{v}][{a}][v{i}][a{i}]concat=n=2:v=1:a=1[{nv}][{na}]")
        length += plan.clips[i].duration - overlap
        v, a = nv, na
    overlay_lines, v = overlay_filters(v, plan.overlays, len(plan.clips))
    music_lines, a = music_filters(a, plan.music, len(plan.clips) + len(plan.overlays))
    lines += overlay_lines + music_lines
    lines.append(f"[{v}]null[vout]")
    lines.append(f"[{a}]anull[aout]")
    return ";\n".join(lines) + "\n"


def ffmpeg_major_version(version: str) -> int | None:
    match = re.match(r"n?(\d+)\.", version)
    return int(match.group(1)) if match else None


def _input_args(clip: RenderClip) -> list[str]:
    target = f"file:{clip.path}"
    if clip.media_type is MediaType.IMAGE:
        if clip.path.suffix.lower() == ".gif":
            return ["-i", target]
        return ["-f", "image2", "-pattern_type", "none", "-i", target]
    return ["-ss", _num(clip.source_in), "-t", _num(clip.duration), "-i", target]


def build_args(ffmpeg: Path, plan: RenderPlan, graph_file: Path, output: Path,
               ffmpeg_version: str = "", overlay_files: Sequence[Path] = ()) -> list[str]:
    """``overlay_files``: the overlay PNGs written to disk, in ``plan.overlays`` order."""
    if len(overlay_files) != len(plan.overlays):
        raise ValueError("one file per overlay is required")
    major = ffmpeg_major_version(ffmpeg_version)
    # FFmpeg 7 replaced -filter_complex_script with the generic "-/option file" form.
    graph_option = "-filter_complex_script" if major is not None and major < 7 else "-/filter_complex"
    args = [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "warning", "-y"]
    for clip in plan.clips:
        args += _input_args(clip)
    for overlay, path in zip(plan.overlays, overlay_files, strict=True):
        args += overlay_input_args(path, overlay, _rate(plan.profile.fps))
    for music in plan.music:
        args += music_input_args(music)
    args += [graph_option, str(graph_file), "-map", "[vout]", "-map", "[aout]"]
    args += video_codec_args(plan.encoder, plan.quality)
    args += ["-pix_fmt", "yuv420p", "-r", _rate(plan.profile.fps),
             "-c:a", "aac", "-b:a", f"{plan.quality.audio_kbps}k", "-ar", str(AUDIO_RATE), "-ac", "2",
             "-t", _num(plan.duration), "-movflags", "+faststart",
             "-progress", "pipe:1", "-stats_period", "0.5", "-nostats",
             "-f", "mp4", f"file:{output}"]
    return args


# --------------------------------------------------------------- running
class ProgressParser:
    """Reads FFmpeg's ``-progress`` key=value lines; returns rendered seconds."""

    def __init__(self) -> None:
        self.seconds = 0.0
        self.finished = False

    def feed(self, line: str) -> float | None:
        key, _, value = line.strip().partition("=")
        if key in ("out_time_us", "out_time_ms"):        # both are microseconds
            try:
                self.seconds = max(self.seconds, int(value) / 1_000_000)
            except ValueError:
                return None                                # "N/A" before the first frame
            return self.seconds
        if key == "progress" and value == "end":
            self.finished = True
        return None


def _read_lines(stream, out: queue.Queue) -> None:
    try:
        for raw in iter(stream.readline, b""):
            out.put(raw.decode("utf-8", errors="replace"))
    finally:
        out.put(None)


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        log.warning("FFmpeg %s did not exit after kill", proc.pid)


def run_render(
    args: Sequence[str],
    total_seconds: float,
    log_file: Path,
    *,
    on_progress: Callable[[float, float], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    stall_timeout: float = STALL_TIMEOUT_S,
) -> None:
    """Run FFmpeg to completion. ``on_progress(fraction, rendered_seconds)``.

    FFmpeg's messages go to ``log_file``. Raises OperationCancelled (FFmpeg is killed)
    or RenderError with the first FFmpeg error lines.
    """
    log.info("Render command: %s", subprocess.list2cmdline(list(args)))
    with open(log_file, "wb") as err:
        try:
            proc = subprocess.Popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=err, creationflags=_CREATION_FLAGS)
        except OSError as exc:
            raise RenderError(f"cannot start FFmpeg: {exc}",
                              user_message="FFmpeg could not be started.") from exc
        lines: queue.Queue = queue.Queue()
        reader = threading.Thread(target=_read_lines, args=(proc.stdout, lines), daemon=True,
                                  name="render-progress")
        reader.start()
        parser = ProgressParser()
        last_activity = time.monotonic()
        try:
            while True:
                if is_cancelled is not None and is_cancelled():
                    _kill(proc)
                    raise OperationCancelled("render cancelled")
                try:
                    line = lines.get(timeout=_POLL_S)
                except queue.Empty:
                    if time.monotonic() - last_activity > stall_timeout:
                        _kill(proc)
                        raise RenderError("FFmpeg stopped responding",
                                          user_message="Rendering stopped responding and was stopped.") from None
                    continue
                if line is None:
                    break
                last_activity = time.monotonic()
                seconds = parser.feed(line)
                if seconds is not None and on_progress is not None and total_seconds > 0:
                    on_progress(min(seconds / total_seconds, 1.0), seconds)
            proc.wait()
        finally:
            if proc.poll() is None:
                _kill(proc)
            reader.join(timeout=5)
            if proc.stdout:
                proc.stdout.close()

    if proc.returncode != 0:
        stderr = log_file.read_text(encoding="utf-8", errors="replace")
        reason = failure_reason(stderr, max_lines=3) or f"exit code {proc.returncode}"
        raise RenderError(f"FFmpeg failed ({proc.returncode}): {stderr[-2000:]}",
                          user_message=f"FFmpeg could not render the video:\n{reason}")
    if on_progress is not None:
        on_progress(1.0, total_seconds)
