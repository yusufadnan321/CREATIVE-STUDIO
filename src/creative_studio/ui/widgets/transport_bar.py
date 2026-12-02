"""Playback controls row: start / previous frame / play-pause / next frame / end, time
display, mute, volume and preview size. Layout and display only — the preview panel
connects the buttons to its actions."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSlider, QStyle, QToolButton, QWidget

from creative_studio.storage.settings import PREVIEW_HEIGHTS
from creative_studio.ui.formatting import format_timecode


class TransportBar(QWidget):
    def __init__(self, volume: int, preview_height: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.start_button = self._tool("SP_MediaSkipBackward", "Go to start (Home)", "goStartButton")
        self.prev_button = self._tool("SP_MediaSeekBackward", "Previous frame (, or Left)", "prevFrameButton")
        self.play_button = self._tool("SP_MediaPlay", "Play / pause (Space)", "playButton")
        self.next_button = self._tool("SP_MediaSeekForward", "Next frame (. or Right)", "nextFrameButton")
        self.end_button = self._tool("SP_MediaSkipForward", "Go to end (End)", "goEndButton")
        self.time_label = QLabel(self)
        self.time_label.setObjectName("timeLabel")
        font = self.time_label.font()
        font.setFamily("Consolas")
        self.time_label.setFont(font)

        self.mute_button = QToolButton(self)
        self.mute_button.setObjectName("muteButton")
        self.mute_button.setCheckable(True)
        self.mute_button.setAutoRaise(True)
        self.volume = QSlider(Qt.Orientation.Horizontal, self)
        self.volume.setObjectName("volumeSlider")
        self.volume.setRange(0, 100)
        self.volume.setValue(volume)
        self.volume.setFixedWidth(90)
        self.volume.setToolTip("Preview volume")
        self.quality = QComboBox(self)
        self.quality.setObjectName("previewQuality")
        for height in PREVIEW_HEIGHTS:
            self.quality.addItem(f"Preview {height}p", height)
        self.quality.setCurrentIndex(max(0, self.quality.findData(preview_height)))
        self.quality.setToolTip("Preview resolution. Lower is lighter on the computer.\n"
                                "It does not affect export quality.")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for w in self.transport_buttons():
            layout.addWidget(w)
        layout.addSpacing(8)
        layout.addWidget(self.time_label)
        layout.addStretch(1)
        layout.addWidget(self.mute_button)
        layout.addWidget(self.volume)
        layout.addWidget(self.quality)

    def _icon(self, name: str):
        return self.style().standardIcon(getattr(QStyle.StandardPixmap, name))

    def _tool(self, icon: str, tip: str, name: str) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(self._icon(icon))
        button.setToolTip(tip)
        button.setObjectName(name)
        button.setAutoRaise(True)
        return button

    def transport_buttons(self) -> tuple[QToolButton, ...]:
        return self.start_button, self.prev_button, self.play_button, self.next_button, self.end_button

    def show_state(self, *, has_content: bool, playing: bool, position: float, duration: float) -> None:
        self.play_button.setIcon(self._icon("SP_MediaPause" if playing else "SP_MediaPlay"))
        for button in self.transport_buttons():
            button.setEnabled(has_content)
        self.time_label.setText(f"{format_timecode(position)} / {format_timecode(duration)}")

    def show_audio(self, available: bool) -> None:
        muted = self.mute_button.isChecked() or self.volume.value() == 0
        self.mute_button.setIcon(self._icon("SP_MediaVolumeMuted" if muted or not available else "SP_MediaVolume"))
        self.mute_button.setEnabled(available)
        self.volume.setEnabled(available)
        self.mute_button.setToolTip(
            "Mute / unmute" if available else
            "Audio preview needs ffplay, which comes with FFmpeg (ffplay.exe next to ffmpeg.exe).")
