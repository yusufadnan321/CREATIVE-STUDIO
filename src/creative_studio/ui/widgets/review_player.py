"""In-app player for the low-resolution review preview (one MP4 file).

Uses the same background-decoding ``PlaybackEngine`` as the editor preview, with a
single segment. A permanent "PREVIEW" badge makes clear this is not the final video.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from creative_studio.core.media import MediaType
from creative_studio.services.playback import PlaybackEngine, PreviewBackend, Segment
from creative_studio.ui.widgets.scrub_bar import ScrubBar
from creative_studio.ui.widgets.transport_bar import TransportBar
from creative_studio.ui.widgets.video_view import VideoView

TICK_MS = 15
PREVIEW_MEDIA_ID = "review-preview"


class ReviewPlayer(QWidget):
    def __init__(self, backend, volume: int = 80, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewPlayer")
        self._backend_getter = backend
        self.engine = PlaybackEngine(backend, max_height=540)
        self.engine.set_volume(volume, False)
        self._path: Path | None = None
        self._resume_after_scrub = False
        self._empty_message = ""

        self.badge = QLabel("PREVIEW — low resolution, watermarked. Not the final video.", self)
        self.badge.setObjectName("previewBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setStyleSheet("#previewBadge { background: #8a5a00; color: white; font-weight: bold;"
                                 " padding: 3px; border-radius: 3px; }")
        self.view = VideoView(self)
        self.scrub = ScrubBar(self)
        self.scrub.seek_requested.connect(self.seek)
        self.scrub.scrub_started.connect(self._on_scrub_started)
        self.scrub.scrub_finished.connect(self._on_scrub_finished)
        self.transport = TransportBar(volume, 540, self)
        self.transport.quality.hide()          # the preview file already is low resolution
        t = self.transport
        t.start_button.clicked.connect(lambda: self.seek(0.0))
        t.prev_button.clicked.connect(lambda: self._step(-1))
        t.play_button.clicked.connect(self.toggle_play)
        t.next_button.clicked.connect(lambda: self._step(1))
        t.end_button.clicked.connect(lambda: self.seek(self.engine.duration))
        t.mute_button.toggled.connect(self._on_volume)
        t.volume.valueChanged.connect(self._on_volume)

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.badge)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.scrub)
        layout.addWidget(self.transport)
        self.load(None)

    # ------------------------------------------------------------------ API
    @property
    def path(self) -> Path | None:
        return self._path

    def load(self, path: Path | None, duration: float = 0.0, width: int = 0, height: int = 0,
             fps: float = 0.0, message: str = "") -> None:
        """Show a preview file (or nothing, with ``message``)."""
        if path is not None and (not path.is_file() or duration <= 0):
            path = None
        self.engine.pause()
        self._path = path
        if path is None:
            self.engine.set_segments([], position=0.0)
        else:
            segment = Segment(PREVIEW_MEDIA_ID, MediaType.VIDEO, path, 0.0, duration, 0.0,
                              width or None, height or None, fps or None, has_audio=True)
            self.engine.set_segments([segment], position=0.0)
        self._empty_message = message or "No preview yet. Click “Make Preview”."
        self._refresh(force=True)
        self._kick()

    def close_player(self) -> None:
        self._timer.stop()
        self.engine.close()

    def toggle_play(self) -> None:
        if self.engine.playing:
            self.engine.pause()
        elif self.engine.duration > 0:
            if self.engine.position >= self.engine.duration - 1e-3:
                self.engine.seek(0.0)
            self.engine.play()
        self._kick()

    def pause(self) -> None:
        self.engine.pause()
        self._kick()

    def seek(self, position: float) -> None:
        self.engine.seek(position)
        self._kick()

    def _step(self, frames: int) -> None:
        self.engine.step(frames)
        self._kick()

    # ------------------------------------------------------------- internals
    def _on_scrub_started(self) -> None:
        self._resume_after_scrub = self.engine.playing
        if self._resume_after_scrub:
            self.engine.pause()

    def _on_scrub_finished(self) -> None:
        if self._resume_after_scrub:
            self._resume_after_scrub = False
            self.engine.play()
            self._kick()

    def _on_volume(self, *_args) -> None:
        self.engine.set_volume(self.transport.volume.value(), self.transport.mute_button.isChecked())
        self.transport.show_audio(self.engine.audio_available)

    def _kick(self) -> None:
        self._refresh()
        if not self._timer.isActive():
            self._timer.start()

    def _tick(self) -> None:
        self.engine.tick()
        self._refresh()
        if not self.engine.needs_ticks:
            self._timer.stop()

    def _refresh(self, force: bool = False) -> None:
        changed, frame = self.engine.take_frame()
        if changed or force:
            self.view.set_frame(frame)
        if self._path is None:
            text = self._empty_message
        elif self._backend_getter() is None:
            text = "Playing the preview needs FFmpeg."
        else:
            text = self.engine.error or ""
        self.view.set_message(text)
        position, duration = self.engine.position, self.engine.duration
        self.transport.show_state(has_content=duration > 0, playing=self.engine.playing,
                                  position=position, duration=duration)
        self.transport.show_audio(self.engine.audio_available)
        self.scrub.setEnabled(duration > 0)
        self.scrub.set_duration(duration)
        self.scrub.set_position(position)
