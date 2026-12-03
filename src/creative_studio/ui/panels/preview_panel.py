"""Preview panel: source monitor (trim one media item) and timeline playback.

* **Source** mode plays the media item selected in the library. In/Out points choose
  the part to use; *Add to Timeline* creates a clip. Images get a display duration
  instead. A clip opened from the timeline is edited here and applied with *Update Clip*.
* **Timeline** mode plays the clips in sequence.

Decoding happens in background threads (see ``services/playback.py``); a timer only
runs while something is playing or a frame is being decoded.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from creative_studio.app.context import AppContext
from creative_studio.core.media import MediaItem, MediaType
from creative_studio.core.timeline import DEFAULT_IMAGE_DURATION, MIN_CLIP_DURATION, clamp_range
from creative_studio.errors import CreativeStudioError
from creative_studio.services.playback import PlaybackEngine, Segment, segment_for_media, segments_for_timeline
from creative_studio.ui.formatting import format_timecode
from creative_studio.ui.signals import EnvironmentSignals, MediaSignals, ProjectSignals, TimelineSignals
from creative_studio.ui.widgets.scrub_bar import ScrubBar
from creative_studio.ui.widgets.transport_bar import TransportBar
from creative_studio.ui.widgets.trim_controls import TrimControls
from creative_studio.ui.widgets.video_view import VideoView

log = logging.getLogger(__name__)

MODE_SOURCE, MODE_TIMELINE = "source", "timeline"
TICK_MS = 15


class PreviewPanel(QWidget):
    status_message = Signal(str)
    timeline_position_changed = Signal(float)
    mode_changed = Signal(str)

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("previewPanel")
        self.context = context
        self.engine = PlaybackEngine(context.preview_backend, max_height=context.settings.preview_height)
        self.engine.set_volume(context.settings.preview_volume, False)
        self._mode = MODE_SOURCE
        self._project = context.projects.project
        self._source_id: str | None = None
        self._source_key: tuple | None = None
        self._editing_clip: str | None = None
        self._in = 0.0
        self._out = 0.0
        self._image_duration = DEFAULT_IMAGE_DURATION
        self._positions = {MODE_SOURCE: 0.0, MODE_TIMELINE: 0.0}
        self._stop_at: float | None = None
        self._resume_after_scrub = False

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

        self._build_ui()
        self._build_shortcuts()

        self._project_signals = ProjectSignals(context.projects, self)
        self._project_signals.changed.connect(self._on_project_changed)
        self._media_signals = MediaSignals(context.media, self)
        self._media_signals.changed.connect(self._on_media_changed)
        self._timeline_signals = TimelineSignals(context.timeline, self)
        self._timeline_signals.changed.connect(self._on_timeline_changed)
        self._env_signals = EnvironmentSignals(context.environment, self)
        self._env_signals.status_changed.connect(lambda _status: self._refresh_all())
        self._refresh_all()

    # ================================================================ layout
    def _build_ui(self) -> None:
        # --- mode switch + title
        self.source_button = QPushButton("Source", self)
        self.timeline_button = QPushButton("Timeline", self)
        self.mode_group = QButtonGroup(self)
        for button, mode in ((self.source_button, MODE_SOURCE), (self.timeline_button, MODE_TIMELINE)):
            button.setCheckable(True)
            button.clicked.connect(lambda _=False, m=mode: self.set_mode(m))
            self.mode_group.addButton(button)
        self.source_button.setChecked(True)
        self.source_button.setToolTip("Preview and trim the media selected in the library")
        self.timeline_button.setToolTip("Play the timeline from clip to clip")
        self.title = QLabel(self)
        self.title.setObjectName("previewTitle")
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top = QHBoxLayout()
        top.addWidget(self.source_button)
        top.addWidget(self.timeline_button)
        top.addSpacing(8)
        top.addWidget(self.title, 1)

        # --- editing banner
        self.edit_banner = QFrame(self)
        self.edit_banner.setObjectName("editBanner")
        self.edit_banner.setStyleSheet("#editBanner { background: #5d4a00; border-radius: 3px; }")
        self.edit_label = QLabel(self.edit_banner)
        self.stop_editing_button = QPushButton("Stop Editing", self.edit_banner)
        self.stop_editing_button.clicked.connect(self.stop_editing)
        banner_layout = QHBoxLayout(self.edit_banner)
        banner_layout.setContentsMargins(8, 2, 4, 2)
        banner_layout.addWidget(self.edit_label, 1)
        banner_layout.addWidget(self.stop_editing_button)
        self.edit_banner.hide()

        # --- picture + position
        self.view = VideoView(self)
        self.scrub = ScrubBar(self)
        self.scrub.seek_requested.connect(self.seek)
        self.scrub.scrub_started.connect(self._on_scrub_started)
        self.scrub.scrub_finished.connect(self._on_scrub_finished)

        # --- transport (play controls, time, volume, preview size)
        self.transport = TransportBar(self.engine.volume, self.engine.max_height, self)
        t = self.transport
        self.start_button, self.prev_button, self.play_button = t.start_button, t.prev_button, t.play_button
        self.next_button, self.end_button, self.time_label = t.next_button, t.end_button, t.time_label
        self.mute_button, self.volume, self.quality = t.mute_button, t.volume, t.quality
        self.start_button.clicked.connect(self.go_to_start)
        self.prev_button.clicked.connect(lambda: self.step(-1))
        self.play_button.clicked.connect(self.toggle_play)
        self.next_button.clicked.connect(lambda: self.step(1))
        self.end_button.clicked.connect(self.go_to_end)
        self.mute_button.toggled.connect(self._on_volume_changed)
        self.volume.valueChanged.connect(self._on_volume_changed)
        self.volume.sliderReleased.connect(self._save_volume)
        self.quality.currentIndexChanged.connect(self._on_quality_changed)

        # --- trim controls (source mode)
        self.trim_row = TrimControls(self)
        r = self.trim_row
        self.in_spin, self.out_spin, self.duration_spin = r.in_spin, r.out_spin, r.duration_spin
        self.clip_length, self.add_button, self.update_button = r.clip_length, r.add_button, r.update_button
        r.in_spin.valueChanged.connect(self._on_in_changed)
        r.out_spin.valueChanged.connect(self._on_out_changed)
        r.duration_spin.valueChanged.connect(self._on_image_duration_changed)
        r.set_in_button.clicked.connect(self.set_in)
        r.set_out_button.clicked.connect(self.set_out)
        r.play_range_button.clicked.connect(self.play_range)
        r.reset_range_button.clicked.connect(self.reset_range)
        r.add_button.clicked.connect(self.add_to_timeline)
        r.update_button.clicked.connect(self.apply_to_clip)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(top)
        layout.addWidget(self.edit_banner)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.scrub)
        layout.addWidget(self.transport)
        layout.addWidget(self.trim_row)

    def _build_shortcuts(self) -> None:
        window_wide = Qt.ShortcutContext.WindowShortcut
        in_panel = Qt.ShortcutContext.WidgetWithChildrenShortcut
        for keys, slot, context in (
            ("Space", self.toggle_play, window_wide),
            ("I", self.set_in, window_wide),
            ("O", self.set_out, window_wide),
            (",", lambda: self.step(-1), window_wide),
            (".", lambda: self.step(1), window_wide),
            ("Left", lambda: self.step(-1), in_panel),
            ("Right", lambda: self.step(1), in_panel),
            ("Home", self.go_to_start, in_panel),
            ("End", self.go_to_end, in_panel),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(context)
            shortcut.activated.connect(slot)

    # ================================================================ state
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def source_id(self) -> str | None:
        return self._source_id

    @property
    def editing_clip_id(self) -> str | None:
        return self._editing_clip

    @property
    def trim_range(self) -> tuple[float, float]:
        if self._source_item() is not None and self._source_item().media_type is MediaType.IMAGE:
            return 0.0, self._image_duration
        return self._in, self._out

    @property
    def timeline_position(self) -> float:
        """The playhead position on the timeline (seconds)."""
        return self.engine.position if self._mode == MODE_TIMELINE else self._positions[MODE_TIMELINE]

    def timeline_frame(self) -> QImage | None:
        """The frame on screen, if the preview is currently showing the timeline."""
        return self.view.current_image() if self._mode == MODE_TIMELINE else None

    def _source_item(self) -> MediaItem | None:
        return self.context.timeline.media(self._source_id) if self._source_id else None

    @staticmethod
    def _item_key(item: MediaItem | None) -> tuple | None:
        return None if item is None else (item.path, item.status, item.info.duration, item.media_type)

    # ======================================================= loading media
    def load_media(self, media_id: str | None) -> None:
        """Show a library item in the source monitor (whole file, no clip being edited)."""
        if media_id == self._source_id and self._editing_clip is None and self._mode == MODE_SOURCE:
            return
        self._editing_clip = None
        self._load_source(media_id, None)

    def edit_clip(self, clip_id: str) -> None:
        """Open a timeline clip in the source monitor to change its In/Out or duration."""
        clip = self.context.timeline.clip(clip_id)
        if clip is None:
            return
        self._editing_clip = clip_id
        self._load_source(clip.media_id, (clip.start, clip.end))

    def stop_editing(self) -> None:
        self._editing_clip = None
        self._refresh_all()

    def _load_source(self, media_id: str | None, clip_range: tuple[float, float] | None) -> None:
        item = self.context.timeline.media(media_id) if media_id else None
        self._source_id = item.id if item else None
        self._source_key = self._item_key(item)
        self._stop_at = None
        if item is None:
            self._in = self._out = 0.0
        elif item.media_type is MediaType.IMAGE:
            self._in = 0.0
            self._image_duration = clip_range[1] - clip_range[0] if clip_range else DEFAULT_IMAGE_DURATION
            self._out = self._image_duration
        else:
            duration = item.info.duration or 0.0
            self._in, self._out = clip_range if clip_range else (0.0, duration)
        self._positions[MODE_SOURCE] = self._in
        if self._mode != MODE_SOURCE:
            self._mode = MODE_SOURCE
            self.source_button.setChecked(True)
            self.mode_changed.emit(self._mode)
        self.engine.set_segments(self._source_segments(), position=self._in)
        self._refresh_all()

    def _source_segments(self) -> list[Segment]:
        item = self._source_item()
        if item is None:
            return []
        segment = segment_for_media(item, self._image_duration)
        return [segment] if segment else []

    def _timeline_segments(self) -> list[Segment]:
        return segments_for_timeline(self.context.timeline.clips(), self.context.timeline.media)

    # ================================================================ modes
    def set_mode(self, mode: str) -> None:
        if mode == self._mode:
            self._update_mode_buttons()
            return
        self._positions[self._mode] = self.engine.position
        self.engine.pause()
        self._stop_at = None
        self._mode = mode
        segments = self._source_segments() if mode == MODE_SOURCE else self._timeline_segments()
        self.engine.set_segments(segments, position=self._positions[mode])
        self._update_mode_buttons()
        self.mode_changed.emit(mode)
        self._refresh_all()

    def show_timeline(self, position: float | None = None) -> None:
        self.set_mode(MODE_TIMELINE)
        if position is not None:
            self.seek(position)

    def _update_mode_buttons(self) -> None:
        (self.source_button if self._mode == MODE_SOURCE else self.timeline_button).setChecked(True)

    # ============================================================ transport
    def toggle_play(self) -> None:
        if self.engine.playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        if self.context.preview_backend() is None:
            self.status_message.emit("Preview needs FFmpeg (see Tools → Settings).")
            return
        self.engine.play()
        self._kick()

    def pause(self) -> None:
        self._stop_at = None
        self.engine.pause()
        self._refresh_transport()

    def seek(self, position: float) -> None:
        self._stop_at = None
        self.engine.seek(position)
        self._kick()

    def step(self, frames: int) -> None:
        self._stop_at = None
        self.engine.step(frames)
        self._kick()

    def go_to_start(self) -> None:
        self.seek(0.0)

    def go_to_end(self) -> None:
        self.seek(self.engine.duration)

    def play_range(self) -> None:
        """Play from In to Out once (source mode)."""
        if self._mode != MODE_SOURCE or self._source_item() is None:
            return
        start, end = self.trim_range
        self.engine.pause()
        self.engine.seek(start)
        self.play()
        self._stop_at = end

    def _on_scrub_started(self) -> None:
        self._resume_after_scrub = self.engine.playing
        if self._resume_after_scrub:
            self.pause()

    def _on_scrub_finished(self) -> None:
        if self._resume_after_scrub:
            self._resume_after_scrub = False
            self.play()

    def _kick(self) -> None:
        self._refresh_transport()
        if not self._timer.isActive():
            self._timer.start()

    def _tick(self) -> None:
        self.engine.tick()
        if self._stop_at is not None and self.engine.position >= self._stop_at:
            stop_at, self._stop_at = self._stop_at, None
            self.engine.pause()
            self.engine.seek(stop_at)
        self._refresh_frame()
        self._refresh_transport()
        if not self.engine.needs_ticks:
            self._timer.stop()

    # =============================================================== volume
    def _on_volume_changed(self, *_args) -> None:
        self.engine.set_volume(self.volume.value(), self.mute_button.isChecked())
        self._refresh_volume()

    def _save_volume(self) -> None:
        self.context.save_preferences(preview_volume=self.volume.value())

    def _on_quality_changed(self) -> None:
        height = self.quality.currentData()
        self.engine.max_height = height
        self.context.save_preferences(preview_height=height)
        if self.engine.playing:
            self.engine.seek(self.engine.position)   # restarts decoding at the new size
        else:
            self.engine.refresh_still()
        self._kick()

    # ================================================================= trim
    def set_in(self) -> None:
        if not self._can_trim():
            return
        self._apply_range(self.engine.position, max(self._out, self.engine.position + MIN_CLIP_DURATION))

    def set_out(self) -> None:
        if not self._can_trim():
            return
        position = self.engine.position
        self._apply_range(min(self._in, max(0.0, position - MIN_CLIP_DURATION)), position)

    def reset_range(self) -> None:
        item = self._source_item()
        if item is None:
            return
        if item.media_type is MediaType.IMAGE:
            self._set_image_duration(DEFAULT_IMAGE_DURATION)
        else:
            self._apply_range(0.0, item.info.duration or 0.0)

    def set_range(self, start: float, end: float) -> None:
        """Set In/Out directly (used by the spin boxes and tests)."""
        if self._can_trim():
            self._apply_range(start, end)

    def _can_trim(self) -> bool:
        item = self._source_item()
        return self._mode == MODE_SOURCE and item is not None and item.media_type is not MediaType.IMAGE

    def _apply_range(self, start: float, end: float) -> None:
        item = self._source_item()
        if item is None:
            return
        self._in, self._out = clamp_range(item.media_type, item.info.duration, start, end)
        self._refresh_trim()

    def _on_in_changed(self, value: float) -> None:
        if self._can_trim() and abs(value - self._in) > 1e-6:
            self._apply_range(value, max(self._out, value + MIN_CLIP_DURATION))
            self.seek(self._in)

    def _on_out_changed(self, value: float) -> None:
        if self._can_trim() and abs(value - self._out) > 1e-6:
            self._apply_range(min(self._in, value - MIN_CLIP_DURATION), value)
            self.seek(self._out)

    def _on_image_duration_changed(self, value: float) -> None:
        if abs(value - self._image_duration) > 1e-6:
            self._set_image_duration(value)

    def _set_image_duration(self, seconds: float) -> None:
        _, self._image_duration = clamp_range(MediaType.IMAGE, None, 0.0, seconds)
        self._out = self._image_duration
        if self._mode == MODE_SOURCE:
            self.engine.set_segments(self._source_segments())
        self._refresh_all()

    # ======================================================= timeline edits
    def add_to_timeline(self) -> str | None:
        item = self._source_item()
        if item is None:
            return None
        start, end = self.trim_range
        try:
            clip_id = self.context.timeline.add_range(item.id, start, end)
        except CreativeStudioError as exc:
            self.status_message.emit(exc.user_message)
            return None
        self.status_message.emit(f"Added {item.filename} ({format_timecode(end - start)}) to the timeline")
        return clip_id

    def apply_to_clip(self) -> None:
        if self._editing_clip is None:
            return
        start, end = self.trim_range
        try:
            self.context.timeline.set_range(self._editing_clip, start, end)
        except CreativeStudioError as exc:
            self.status_message.emit(exc.user_message)
            return
        self.status_message.emit("Clip updated")
        self._refresh_all()

    # ============================================================ listeners
    def _on_project_changed(self) -> None:
        if self.context.projects.project is self._project:
            return
        self._project = self.context.projects.project
        self.engine.pause()
        self._editing_clip = None
        self._source_id = None
        self._source_key = None
        self._positions = {MODE_SOURCE: 0.0, MODE_TIMELINE: 0.0}
        self._mode = MODE_TIMELINE if self._project and self._project.timeline.clips else MODE_SOURCE
        self._update_mode_buttons()
        self.engine.set_segments(self._timeline_segments() if self._mode == MODE_TIMELINE else [], position=0.0)
        self.mode_changed.emit(self._mode)
        self._refresh_all()

    def _on_media_changed(self) -> None:
        item = self._source_item()
        if self._source_id is not None and item is None:   # removed from the project
            self._source_id = None
            self._editing_clip = None
            if self._mode == MODE_SOURCE:
                self.engine.set_segments([])
        elif self._item_key(item) != self._source_key:    # relinked / went missing / came back
            self._source_key = self._item_key(item)
            if self._mode == MODE_SOURCE:
                self.engine.set_segments(self._source_segments())
        if self._mode == MODE_TIMELINE:
            self._reload_timeline_segments()
        self._refresh_all()

    def _on_timeline_changed(self) -> None:
        if self._editing_clip is not None and self.context.timeline.clip(self._editing_clip) is None:
            self._editing_clip = None
        if self._mode == MODE_TIMELINE:
            self._reload_timeline_segments()
        self._refresh_all()

    def _reload_timeline_segments(self) -> None:
        segments = self._timeline_segments()
        if segments != self.engine.segments:
            self.engine.set_segments(segments)
            self._kick()

    # ============================================================== refresh
    def _refresh_all(self) -> None:
        self._refresh_frame(force=True)
        self._refresh_transport()
        self._refresh_trim()
        self._refresh_volume()
        self._kick()

    def _refresh_frame(self, force: bool = False) -> None:
        changed, frame = self.engine.take_frame()
        if changed or force:
            self.view.set_frame(frame)
        segment = self.engine.current_segment
        item = self.context.timeline.media(segment.media_id) if segment else None
        placeholder = None
        if item is not None and item.media_type is MediaType.AUDIO:
            path = self.context.media.thumbnail_path(item)
            placeholder = QPixmap(str(path)) if path else None
        self.view.set_placeholder(placeholder)
        self.view.set_message(self._message(segment, item))

    def _message(self, segment: Segment | None, item: MediaItem | None) -> str:
        if not self.context.projects.is_open:
            return "No project is open."
        if self.context.preview_backend() is None:
            return "Preview needs FFmpeg.\nCheck the FFmpeg status in the bottom-right corner or Tools → Settings."
        if segment is None:
            if self._mode == MODE_SOURCE:
                return "Select a video, photo or audio file in the Media Library to preview it."
            return ("The timeline is empty.\nAdd clips with “Add to Timeline”, or drag media from the "
                    "library onto the timeline.")
        if not segment.available:
            name = item.filename if item else "a media file"
            return f"Media file missing:\n{name}\n\nRelink it in the Media Library (right-click → Relink…)."
        if self.engine.error:
            return self.engine.error
        return ""

    def _refresh_transport(self) -> None:
        position, duration = self.engine.position, self.engine.duration
        self.transport.show_state(has_content=duration > 0, playing=self.engine.playing,
                                  position=position, duration=duration)
        self.scrub.setEnabled(duration > 0)
        self.scrub.set_duration(duration)
        self.scrub.set_position(position)
        if self._mode == MODE_TIMELINE:
            self._positions[MODE_TIMELINE] = position
            self.timeline_position_changed.emit(position)

    def _refresh_trim(self) -> None:
        item = self._source_item()
        source = self._mode == MODE_SOURCE and item is not None
        is_image = source and item.media_type is MediaType.IMAGE
        trimmable = source and not is_image
        self.trim_row.setVisible(self._mode == MODE_SOURCE)
        self.trim_row.setEnabled(source)
        self.trim_row.show_for(is_image=is_image, trimmable=trimmable)
        maximum = item.info.duration if trimmable and item.info.duration else 0.0
        self.trim_row.show_values(self._in, self._out, maximum, self._image_duration)

        start, end = self.trim_range
        self.trim_row.show_clip_length(end - start if source else None)
        self.scrub.set_range(start, end) if trimmable else self.scrub.set_range(None, None)
        self.scrub.set_markers([s.start for s in self.engine.segments[1:]] if self._mode == MODE_TIMELINE else [])
        is_audio = source and item.media_type is MediaType.AUDIO
        self.trim_row.show_add(enabled=source and not is_audio, audio=is_audio,
                               editing=self._editing_clip is not None)
        self._refresh_editing(source)
        self._refresh_title(item)

    def _refresh_editing(self, source: bool) -> None:
        clip = self.context.timeline.clip(self._editing_clip) if self._editing_clip else None
        editing = source and clip is not None
        self.edit_banner.setVisible(editing)
        self.update_button.setVisible(editing)
        if editing:
            index = self.context.timeline.index_of(clip.id) + 1
            total = len(self.context.timeline.clips())
            self.edit_label.setText(f"Editing clip {index} of {total} on the timeline — change "
                                    "In/Out (or duration), then click Update Clip.")
            self.update_button.setEnabled((clip.start, clip.end) != tuple(round(v, 6) for v in self.trim_range))

    def _refresh_title(self, item: MediaItem | None) -> None:
        if self._mode == MODE_SOURCE:
            text = item.filename if item else ""
            if item and item.info.resolution:
                text += f"  ·  {item.info.resolution}"
        else:
            clips = len(self.engine.segments)
            text = f"Timeline · {clips} clip{'s' if clips != 1 else ''}"
        self.title.setText(text)

    def _refresh_volume(self) -> None:
        self.transport.show_audio(self.engine.audio_available)

    # ============================================================== cleanup
    def shutdown(self) -> None:
        self._timer.stop()
        self.engine.close()
