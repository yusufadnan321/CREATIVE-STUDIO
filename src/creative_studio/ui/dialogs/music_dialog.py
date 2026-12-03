"""Background-music clip editor: which audio file, where it starts, which part, volume, fades."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from creative_studio.core.audio import MAX_FADE, MAX_VOLUME, MusicClip
from creative_studio.core.media import MediaItem
from creative_studio.ui.formatting import format_timecode


def _seconds(value: float, high: float, name: str) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setObjectName(name)
    box.setRange(0.0, max(high, 0.1))
    box.setDecimals(2)
    box.setSingleStep(0.5)
    box.setSuffix(" s")
    box.setValue(value)
    return box


class MusicDialog(QDialog):
    def __init__(self, clip: MusicClip, audio_items: list[MediaItem], video_duration: float,
                 playhead: float = 0.0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Background Music")
        self.setMinimumWidth(520)
        self.clip = clip
        self.items = {i.id: i for i in audio_items}
        self.video_duration = video_duration

        self.file = QComboBox(self)
        self.file.setObjectName("musicFile")
        for item in audio_items:
            self.file.addItem(f"{item.filename} ({format_timecode(item.info.duration or 0)})", item.id)
        self.file.setCurrentIndex(max(0, self.file.findData(clip.media_id)))
        length = self._length()
        self.start = _seconds(clip.start, max(video_duration, clip.start) + 3600, "musicStart")
        at_playhead = QPushButton("At playhead", self)
        at_playhead.clicked.connect(lambda: self.start.setValue(playhead))
        self.source_in = _seconds(clip.source_in, length, "musicIn")
        self.source_out = _seconds(clip.source_out, length, "musicOut")
        fit = QPushButton("Fit to video", self)
        fit.setToolTip("Use as much of the music as fits from its start to the end of the video")
        fit.clicked.connect(self.fit_to_video)
        self.volume = QSpinBox(self)
        self.volume.setObjectName("musicVolume")
        self.volume.setRange(0, round(MAX_VOLUME * 100))
        self.volume.setSuffix(" %")
        self.volume.setValue(round(clip.volume * 100))
        self.fade_in = QDoubleSpinBox(self)
        self.fade_out = QDoubleSpinBox(self)
        for box, value, name in ((self.fade_in, clip.fade_in, "musicFadeIn"),
                                 (self.fade_out, clip.fade_out, "musicFadeOut")):
            box.setObjectName(name)
            box.setRange(0, MAX_FADE)
            box.setDecimals(1)
            box.setSingleStep(0.5)
            box.setSuffix(" s")
            box.setValue(value)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Audio file:", self.file)
        start_row = QHBoxLayout()
        start_row.addWidget(self.start)
        start_row.addWidget(at_playhead)
        form.addRow("Starts on the timeline at:", start_row)
        trim_row = QHBoxLayout()
        for w in (QLabel("from"), self.source_in, QLabel("to"), self.source_out, fit):
            trim_row.addWidget(w)
        form.addRow("Part of the file:", trim_row)
        form.addRow("Volume:", self.volume)
        fade_row = QHBoxLayout()
        for w in (QLabel("in"), self.fade_in, QLabel("out"), self.fade_out):
            fade_row.addWidget(w)
        form.addRow("Fade:", fade_row)
        note = QLabel("Only use music you have the right to use. The video's own sound is mixed "
                      "with the music; set their balance under Properties → Audio mix.", self)
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.summary)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self.file.currentIndexChanged.connect(self._file_changed)
        for box in (self.start, self.source_in, self.source_out):
            box.valueChanged.connect(self._update_summary)
        self._update_summary()

    def _length(self) -> float:
        item = self.items.get(self.file.currentData())
        return float(item.info.duration or 0.0) if item else 0.0

    def _file_changed(self) -> None:
        length = self._length()
        for box in (self.source_in, self.source_out):
            box.setMaximum(max(length, 0.1))
        self.source_in.setValue(0.0)
        self.source_out.setValue(length)
        self._update_summary()

    def fit_to_video(self) -> None:
        room = self.video_duration - self.start.value()
        if room > 0:
            self.source_out.setValue(min(self._length(), self.source_in.value() + room))

    def _update_summary(self) -> None:
        length = self.source_out.value() - self.source_in.value()
        end = self.start.value() + length
        text = f"Plays {format_timecode(max(length, 0))}, until {format_timecode(end)} on the timeline."
        if end > self.video_duration > 0:
            text += f" The video ends at {format_timecode(self.video_duration)}; the rest is cut off " \
                    "(the fade-out is applied at the new end)."
        self.summary.setText(text)

    def result_clip(self) -> MusicClip:
        return MusicClip(media_id=self.file.currentData() or self.clip.media_id, start=self.start.value(),
                         source_in=self.source_in.value(), source_out=self.source_out.value(),
                         volume=self.volume.value() / 100, fade_in=self.fade_in.value(),
                         fade_out=self.fade_out.value(), id=self.clip.id)
