"""Preview playback engine (no Qt).

Plays a *playlist* of :class:`Segment` s back-to-back: one segment for the source
monitor (a single media file), or one per clip for the timeline. The UI calls
:meth:`PlaybackEngine.tick` from a timer while :attr:`PlaybackEngine.needs_ticks` is
true and displays :meth:`take_frame` results.

Timing: a wall clock drives the position. Frames are decoded ahead of time by the
backend (scaled down, bounded queue) and shown when their time is reached; frames
that arrive late are skipped, so slow decoding lowers the frame rate instead of
slowing the clock. Audio (if available) is started at the same moment from the same
position. The next segment's decoder is started shortly before a cut, so clip
changes do not stall.

Paused: seeking/scrubbing requests single frames from a background grabber that
always works on the most recent request and caches recent results.
"""

from __future__ import annotations

import bisect
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from creative_studio.core.media import MediaType
from creative_studio.media.preview import Frame, preview_fps, preview_size
from creative_studio.services.playlist import Segment, segment_for_media, segments_for_timeline
from creative_studio.services.still_grabber import StillGrabber, StillKey

__all__ = ["PlaybackEngine", "PreviewBackend", "Segment", "StillGrabber", "segment_for_media",
           "segments_for_timeline"]

log = logging.getLogger(__name__)

PREFETCH_S = 1.0          # start decoding the next video clip this long before the cut
DEFAULT_MAX_HEIGHT = 540
END_EPSILON = 1e-3


# ====================================================================== backend
class FrameSource(Protocol):
    frames: object            # queue.Queue[Frame | None]
    error: str | None

    def stop(self) -> None: ...


class AudioHandle(Protocol):
    def stop(self) -> None: ...


class PreviewBackend(Protocol):
    @property
    def audio_available(self) -> bool: ...

    def open_stream(self, source: Path, start: float, duration: float,
                    size: tuple[int, int], fps: float) -> FrameSource: ...

    def grab(self, source: Path, time: float, size: tuple[int, int]) -> Frame | None: ...

    def start_audio(self, source: Path, start: float, duration: float, volume: int) -> AudioHandle | None: ...


# ======================================================================= engine
class PlaybackEngine:
    def __init__(self, backend: Callable[[], PreviewBackend | None], *,
                 clock: Callable[[], float] = time.monotonic,
                 max_height: int = DEFAULT_MAX_HEIGHT) -> None:
        self._backend = backend
        self._clock = clock
        self.max_height = max_height
        self._segments: list[Segment] = []
        self._starts: list[float] = []
        self._position = 0.0
        self._playing = False
        self._origin = 0.0
        self._active: int | None = None          # segment index streams/audio belong to
        self._stream: FrameSource | None = None
        self._lookahead: Frame | None = None
        self._stream_done = False
        self._prefetch: tuple[int, FrameSource] | None = None
        self._audio: AudioHandle | None = None
        self._frame: Frame | None = None
        self._frame_segment: int | None = None
        self._new_frame = False
        self._still_key: StillKey | None = None
        self.volume = 80
        self.muted = False
        self.error: str | None = None
        self._grabber = StillGrabber(self._grab)

    # ------------------------------------------------------------- playlist
    def set_segments(self, segments: list[Segment], position: float | None = None) -> None:
        was_playing = self._playing
        self._stop_media()
        self._playing = False
        self._segments = list(segments)
        self._starts = [s.start for s in segments]
        self._frame = None
        self._frame_segment = None
        self._new_frame = True
        self.error = None
        target = self._position if position is None else position
        self._position = min(max(0.0, target), self.duration)
        if was_playing and self._segments:
            self.play()
        else:
            self._request_still()

    @property
    def segments(self) -> list[Segment]:
        return list(self._segments)

    @property
    def duration(self) -> float:
        return self._segments[-1].end if self._segments else 0.0

    @property
    def position(self) -> float:
        return self._position

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def needs_ticks(self) -> bool:
        return self._playing or self._grabber.pending

    @property
    def audio_available(self) -> bool:
        backend = self._backend()
        return backend is not None and backend.audio_available

    def segment_index_at(self, position: float) -> int | None:
        if not self._segments:
            return None
        index = bisect.bisect_right(self._starts, position) - 1
        return max(0, min(index, len(self._segments) - 1))

    @property
    def current_index(self) -> int | None:
        return self.segment_index_at(min(self._position, max(0.0, self.duration - END_EPSILON)))

    @property
    def current_segment(self) -> Segment | None:
        index = self.current_index
        return self._segments[index] if index is not None else None

    def frame_duration(self) -> float:
        segment = self.current_segment
        fps = segment.fps if segment and segment.fps else 25.0
        return 1.0 / fps

    # ------------------------------------------------------------ transport
    def play(self) -> None:
        if not self._segments or self._backend() is None:
            return
        if self._position >= self.duration - END_EPSILON:
            self._position = 0.0
        self._grabber.cancel()
        self._playing = True
        self._origin = self._clock() - self._position
        self._active = None

    def pause(self) -> None:
        if not self._playing:
            return
        self._playing = False
        self._stop_media()

    def toggle(self) -> None:
        self.pause() if self._playing else self.play()

    def seek(self, position: float) -> None:
        self._position = min(max(0.0, position), self.duration)
        if self._playing:
            self._stop_media()
            self._origin = self._clock() - self._position
        else:
            self._request_still()

    def step(self, frames: int) -> None:
        """Pause and move by whole frames of the current source."""
        self.pause()
        self.seek(self._position + frames * self.frame_duration())

    def set_volume(self, volume: int, muted: bool) -> None:
        changed = (volume, muted) != (self.volume, self.muted)
        self.volume, self.muted = max(0, min(100, volume)), muted
        if changed and self._playing and self._active is not None:
            self._restart_audio(self._active, self._position - self._segments[self._active].start)

    def refresh_still(self) -> None:
        """Re-decode the paused frame (e.g. after the preview size changed)."""
        if not self._playing:
            self._request_still()

    def close(self) -> None:
        self._playing = False
        self._stop_media()
        self._grabber.close()

    # ----------------------------------------------------------------- tick
    def tick(self) -> bool:
        """Advance playback / collect decoded frames. Returns True when playback ended."""
        ended = False
        if self._playing:
            position = self._clock() - self._origin
            if position >= self.duration:
                position = self.duration
                ended = True
            self._position = position
            index = self.current_index
            if index is not None:
                if index != self._active:
                    self._enter(index, position - self._segments[index].start)
                self._pull_frames(index, position)
                self._maybe_prefetch(index, position)
            if ended:
                self._playing = False
                self._stop_media()
        self._collect_still()
        return ended

    def take_frame(self) -> tuple[bool, Frame | None]:
        """(changed, frame). ``frame`` is None when nothing can be shown (audio, missing)."""
        changed, self._new_frame = self._new_frame, False
        return changed, self._frame

    # ------------------------------------------------------------ internals
    def _size(self, segment: Segment) -> tuple[int, int]:
        return preview_size(segment.width, segment.height, self.max_height)

    def _grab(self, path: Path, time_s: float, size: tuple[int, int]) -> Frame | None:
        backend = self._backend()
        return backend.grab(path, time_s, size) if backend is not None else None

    def _show(self, frame: Frame | None, index: int | None) -> None:
        if frame is not None:
            self.error = None
        if frame is not self._frame or index != self._frame_segment:
            self._frame, self._frame_segment = frame, index
            self._new_frame = True

    def _enter(self, index: int, offset: float) -> None:
        """Start decoding/audio for segment ``index`` at ``offset`` seconds into it."""
        self._stop_stream()
        self._stop_audio()
        self._active = index
        segment = self._segments[index]
        backend = self._backend()
        if backend is None or not segment.available:
            self._show(None, index)
            return
        if segment.media_type is MediaType.VIDEO:
            prefetched = self._prefetch
            self._prefetch = None
            if prefetched and prefetched[0] == index and offset < 0.25:
                self._stream = prefetched[1]
            else:
                if prefetched:
                    prefetched[1].stop()
                self._stream = backend.open_stream(
                    segment.path, segment.source_in + offset, segment.duration - offset,
                    self._size(segment), preview_fps(segment.fps))
        elif segment.media_type is MediaType.IMAGE:
            cached, frame = self._grabber.request(segment.path, 0.0, self._size(segment))
            if cached:
                self._show(frame, index)
            else:
                self._still_key = StillGrabber.key(segment.path, 0.0, self._size(segment))
        else:
            self._show(None, index)
        self._restart_audio(index, offset)

    def _restart_audio(self, index: int, offset: float) -> None:
        self._stop_audio()
        segment = self._segments[index]
        backend = self._backend()
        if (backend is None or self.muted or self.volume == 0 or not segment.has_audio
                or not segment.available or not backend.audio_available):
            return
        remaining = segment.duration - offset
        if remaining > 0.05:
            self._audio = backend.start_audio(segment.path, segment.source_in + offset, remaining, self.volume)

    def _pull_frames(self, index: int, position: float) -> None:
        if self._stream is None or self._stream_done:
            return
        segment = self._segments[index]
        source_time = segment.source_in + (position - segment.start)
        tolerance = 0.5 / preview_fps(segment.fps)
        latest = None
        while True:
            frame = self._lookahead
            self._lookahead = None
            if frame is None:
                try:
                    frame = self._stream.frames.get_nowait()   # type: ignore[attr-defined]
                except Exception:   # queue.Empty — nothing decoded yet
                    break
                if frame is None:   # end of stream
                    self._stream_done = True
                    if self._stream.error and latest is None and self._frame is None:
                        self.error = "This file could not be decoded for preview."
                    break
            if frame.time <= source_time + tolerance:
                latest = frame
            else:
                self._lookahead = frame
                break
        if latest is not None:
            self._show(latest, index)

    def _maybe_prefetch(self, index: int, position: float) -> None:
        next_index = index + 1
        if self._prefetch is not None or next_index >= len(self._segments):
            return
        segment, upcoming = self._segments[index], self._segments[next_index]
        if segment.end - position > PREFETCH_S or upcoming.media_type is not MediaType.VIDEO \
                or not upcoming.available:
            return
        backend = self._backend()
        if backend is not None:
            self._prefetch = (next_index, backend.open_stream(
                upcoming.path, upcoming.source_in, upcoming.duration,
                self._size(upcoming), preview_fps(upcoming.fps)))

    def _request_still(self) -> None:
        index = self.current_index
        if index is None:
            self._show(None, None)
            return
        segment = self._segments[index]
        if not segment.has_video or not segment.available or self._backend() is None:
            self._grabber.cancel()
            self._show(None, index)
            return
        offset = min(self._position - segment.start, max(0.0, segment.duration - END_EPSILON))
        source_time = 0.0 if segment.media_type is MediaType.IMAGE else segment.source_in + offset
        cached, frame = self._grabber.request(segment.path, source_time, self._size(segment))
        if cached:
            self._still_key = None
            self._show(frame, index)
        else:
            self._still_key = StillGrabber.key(segment.path, source_time, self._size(segment))

    def _collect_still(self) -> None:
        ready = self._grabber.poll()
        if ready is None or ready[0] != self._still_key:
            return
        self._still_key = None
        index = self.current_index
        if ready[1] is None and index is not None and self._segments[index].available:
            self.error = "This file could not be decoded for preview."
        self._show(ready[1], index)

    def _stop_stream(self) -> None:
        if self._stream is not None:
            self._stream.stop()
        self._stream = None
        self._lookahead = None
        self._stream_done = False

    def _stop_audio(self) -> None:
        if self._audio is not None:
            self._audio.stop()
        self._audio = None

    def _stop_media(self) -> None:
        self._stop_stream()
        self._stop_audio()
        if self._prefetch is not None:
            self._prefetch[1].stop()
            self._prefetch = None
        self._active = None
