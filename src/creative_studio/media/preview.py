"""Lightweight preview decoding with FFmpeg (no extra libraries).

* Video frames are decoded by an ``ffmpeg`` process already scaled down to the preview
  size (e.g. 960×540) and streamed as raw RGB through a pipe. Decoding 1080p H.264 this
  way runs ~10× faster than real time on a 4-core i5, so playback stays smooth.
* Still frames (pause, scrubbing, images) are single-frame decodes (~0.1–0.2 s).
* Audio is played by ``ffplay`` (shipped with FFmpeg) without a window. If ffplay is
  not available, preview is silent and the UI says so.

Only original files are *read*; nothing is written anywhere. Processes are always
started with argument lists, never through a shell, and are killed when no longer
needed.
"""

from __future__ import annotations

import logging
import queue
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from creative_studio.media.ffmpeg_locator import EXE_SUFFIX

log = logging.getLogger(__name__)

_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
FRAME_QUEUE_SIZE = 12           # ~0.4 s at 30 fps; bounds memory (~1.5 MB per 960×540 frame)
GRAB_TIMEOUT_S = 15.0
MAX_PREVIEW_FPS = 30.0


@dataclass(frozen=True)
class Frame:
    """One decoded RGB24 picture. ``time`` is seconds into the source file."""

    data: bytes
    width: int
    height: int
    time: float


def preview_size(width: int | None, height: int | None, max_height: int) -> tuple[int, int]:
    """Frame size that fits ``max_height`` (and a 16:9 box of that height) keeping the
    aspect ratio, with even dimensions. Unknown sizes default to a 16:9 frame."""
    max_width = (max_height * 16 // 9) // 2 * 2
    if not width or not height:
        return max_width, max_height
    scale = min(1.0, max_height / height, max_width / width)
    w = max(2, int(round(width * scale / 2)) * 2)
    h = max(2, int(round(height * scale / 2)) * 2)
    return w, h


def preview_fps(source_fps: float | None) -> float:
    if not source_fps or source_fps <= 0:
        return 25.0
    return min(source_fps, MAX_PREVIEW_FPS)


def _scale_filter(size: tuple[int, int]) -> str:
    w, h = size
    # Exact output size whatever the source's pixel aspect: fit, then pad.
    return (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1")


def stream_args(ffmpeg: Path, source: Path, start: float, duration: float,
                size: tuple[int, int], fps: float) -> list[str]:
    return [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error",
            "-ss", f"{max(0.0, start):.3f}", "-i", str(source), "-t", f"{max(0.0, duration):.3f}",
            "-map", "0:v:0", "-an", "-sn", "-vf", f"fps={fps:.3f},{_scale_filter(size)}",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]


def grab_args(ffmpeg: Path, source: Path, time: float, size: tuple[int, int]) -> list[str]:
    seek = ["-ss", f"{time:.3f}"] if time > 0 else []
    return [str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", *seek, "-i", str(source),
            "-map", "0:v:0", "-an", "-sn", "-frames:v", "1", "-vf", _scale_filter(size),
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]


def audio_args(ffplay: Path, source: Path, start: float, duration: float, volume: int) -> list[str]:
    return [str(ffplay), "-hide_banner", "-loglevel", "error", "-nostats", "-nodisp", "-autoexit", "-vn", "-sn",
            "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.0, duration):.3f}",
            "-volume", str(max(0, min(100, volume))), str(source)]


def find_ffplay(ffmpeg: Path) -> Path | None:
    """ffplay is normally installed next to ffmpeg."""
    candidate = Path(ffmpeg).with_name("ffplay" + EXE_SUFFIX)
    return candidate if candidate.is_file() else None


def _popen(args: list[str], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) -> subprocess.Popen[bytes]:
    log.debug("Preview: %s", subprocess.list2cmdline(args))
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                            creationflags=_CREATION_FLAGS)


def _kill(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        log.warning("Preview process %s did not exit", proc.pid)


def grab_frame(ffmpeg: Path, source: Path, time: float, size: tuple[int, int], *,
               _retry: bool = True) -> Frame | None:
    """Decode one frame at ``time`` (seconds). None if nothing could be decoded."""
    try:
        proc = _popen(grab_args(ffmpeg, source, time, size), stdout=subprocess.PIPE)
    except OSError as exc:
        log.warning("Cannot start ffmpeg for preview: %s", exc)
        return None
    try:
        out, err = proc.communicate(timeout=GRAB_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _kill(proc)
        log.warning("Preview frame decode timed out: %s @ %.3f", source, time)
        return None
    expected = size[0] * size[1] * 3
    if len(out) < expected:
        if _retry and time > 0:   # at/after the last frame of an odd file: show an earlier frame
            earlier = time - 0.5 if time > 0.6 else 0.0
            return grab_frame(ffmpeg, source, earlier, size, _retry=earlier > 0)
        log.debug("Preview decode produced no frame for %s: %s", source,
                  err.decode("utf-8", "replace").strip()[-300:])
        return None
    return Frame(out[:expected], size[0], size[1], time)


class FrameStream:
    """Decodes frames from ``start`` for ``duration`` seconds on a background thread.

    Frames arrive in :attr:`frames` (bounded queue; ``None`` marks the end). Frame ``n``
    shows source time ``start + n / fps``.
    """

    def __init__(self, ffmpeg: Path, source: Path, start: float, duration: float,
                 size: tuple[int, int], fps: float) -> None:
        self.start, self.duration, self.size, self.fps = start, duration, size, fps
        self.frames: queue.Queue[Frame | None] = queue.Queue(maxsize=FRAME_QUEUE_SIZE)
        self.error: str | None = None
        self._stopped = threading.Event()
        self._proc: subprocess.Popen[bytes] | None = None
        self._args = stream_args(ffmpeg, source, start, duration, size, fps)
        self._thread = threading.Thread(target=self._run, name="preview-stream", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        frame_bytes = self.size[0] * self.size[1] * 3
        count = 0
        try:
            # stderr discarded: a damaged file can print decode errors for every frame, and
            # an unread pipe would fill up and stall the decoder.
            self._proc = _popen(self._args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if self._stopped.is_set():
                return
            assert self._proc.stdout is not None
            while not self._stopped.is_set():
                data = self._proc.stdout.read(frame_bytes)
                if len(data) < frame_bytes:
                    break
                frame = Frame(data, self.size[0], self.size[1], self.start + count / self.fps)
                count += 1
                while not self._stopped.is_set():
                    try:
                        self.frames.put(frame, timeout=0.1)
                        break
                    except queue.Full:
                        continue
            if not self._stopped.is_set() and count == 0:
                self.error = "no frames decoded"
                log.warning("Preview stream produced no frames: %s", self._args)
        except OSError as exc:
            self.error = str(exc)
            log.warning("Preview stream failed: %s", exc)
        finally:
            _kill(self._proc)
            if not self._stopped.is_set():
                try:
                    self.frames.put(None, timeout=1)
                except queue.Full:
                    pass

    def stop(self) -> None:
        self._stopped.set()
        _kill(self._proc)
        self._thread.join(timeout=2)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()


class AudioProcess:
    """One ffplay process playing part of a file; stop() ends it immediately."""

    def __init__(self, ffplay: Path, source: Path, start: float, duration: float, volume: int) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        try:
            # stderr is discarded: ffplay writes a status line continuously, and an unread
            # pipe would fill up and stall playback.
            self._proc = _popen(audio_args(ffplay, source, start, duration, volume),
                                stderr=subprocess.DEVNULL)
        except OSError as exc:
            log.warning("Cannot start ffplay: %s", exc)

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        _kill(self._proc)


class FFmpegPreviewBackend:
    """Real decoding via the FFmpeg tools reported by the environment service."""

    def __init__(self, ffmpeg_path: Path) -> None:
        self.ffmpeg = Path(ffmpeg_path)
        self.ffplay = find_ffplay(self.ffmpeg)

    @property
    def audio_available(self) -> bool:
        return self.ffplay is not None

    def open_stream(self, source: Path, start: float, duration: float,
                    size: tuple[int, int], fps: float) -> FrameStream:
        return FrameStream(self.ffmpeg, source, start, duration, size, fps)

    def grab(self, source: Path, time: float, size: tuple[int, int]) -> Frame | None:
        return grab_frame(self.ffmpeg, source, time, size)

    def start_audio(self, source: Path, start: float, duration: float, volume: int) -> AudioProcess | None:
        if self.ffplay is None:
            return None
        return AudioProcess(self.ffplay, source, start, duration, volume)
