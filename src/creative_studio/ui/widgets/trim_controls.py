"""Trim row of the source preview: In/Out fields and buttons (video/audio) or a display
duration (images), clip length, and Add to Timeline / Update Clip. Layout and display
only — the preview panel owns the values and connects the signals."""

from __future__ import annotations

from PySide6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QWidget

from creative_studio.core.timeline import MAX_IMAGE_DURATION, MIN_CLIP_DURATION
from creative_studio.ui.formatting import format_timecode

ADD_TIP = "Append the In→Out part to the end of the timeline"
AUDIO_TIP = "Audio files go on audio tracks, which come in a later phase."


def time_spin(parent: QWidget, name: str, tip: str) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setObjectName(name)
    spin.setDecimals(2)
    spin.setSingleStep(0.1)
    spin.setSuffix(" s")
    spin.setToolTip(tip)
    spin.setKeyboardTracking(False)
    spin.setMaximum(10 ** 6)
    return spin


class TrimControls(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.in_label = QLabel("In", self)
        self.in_spin = time_spin(self, "inSpin", "Start of the part to use (In point)")
        self.set_in_button = self._button("Set In (I)", "setInButton", "Use the current position as the start")
        self.out_label = QLabel("Out", self)
        self.out_spin = time_spin(self, "outSpin", "End of the part to use (Out point)")
        self.set_out_button = self._button("Set Out (O)", "setOutButton", "Use the current position as the end")
        self.duration_label = QLabel("Show for", self)
        self.duration_spin = time_spin(self, "imageDurationSpin", "How long the image is shown")
        self.duration_spin.setRange(MIN_CLIP_DURATION, MAX_IMAGE_DURATION)
        self.duration_spin.setSingleStep(0.5)
        self.play_range_button = self._button("Play In→Out", "playRangeButton", "Play only the chosen part")
        self.reset_range_button = self._button("Reset", "resetRangeButton", "Use the whole file")
        self.clip_length = QLabel(self)
        self.clip_length.setObjectName("clipLength")
        self.update_button = self._button("Update Clip", "updateClipButton",
                                          "Apply the new In/Out (or duration) to the clip being edited")
        self.add_button = self._button("Add to Timeline", "addToTimelineButton", ADD_TIP)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for w in (self.in_label, self.in_spin, self.set_in_button, self.out_label, self.out_spin,
                  self.set_out_button, self.duration_label, self.duration_spin, self.play_range_button,
                  self.reset_range_button):
            layout.addWidget(w)
        layout.addSpacing(8)
        layout.addWidget(self.clip_length)
        layout.addStretch(1)
        layout.addWidget(self.update_button)
        layout.addWidget(self.add_button)

    def _button(self, text: str, name: str, tip: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(name)
        button.setToolTip(tip)
        return button

    def range_widgets(self) -> tuple[QWidget, ...]:
        """Widgets used for In/Out trimming (hidden for images)."""
        return (self.in_label, self.in_spin, self.set_in_button, self.out_label, self.out_spin,
                self.set_out_button, self.play_range_button)

    def show_for(self, *, is_image: bool, trimmable: bool) -> None:
        for w in self.range_widgets():
            w.setVisible(not is_image)
            w.setEnabled(trimmable)
        self.duration_label.setVisible(is_image)
        self.duration_spin.setVisible(is_image)

    def show_values(self, start: float, end: float, maximum: float, image_duration: float) -> None:
        """Update the fields without emitting change signals."""
        for spin, value, top in ((self.in_spin, start, maximum), (self.out_spin, end, maximum),
                                 (self.duration_spin, image_duration, None)):
            spin.blockSignals(True)
            if top is not None:
                spin.setRange(0.0, top)
            spin.setValue(value)
            spin.blockSignals(False)

    def show_clip_length(self, seconds: float | None) -> None:
        self.clip_length.setText(f"Clip length: {format_timecode(seconds)}" if seconds is not None else "")

    def show_add(self, *, enabled: bool, audio: bool, editing: bool) -> None:
        self.add_button.setEnabled(enabled)
        self.add_button.setText("Add as New Clip" if editing else "Add to Timeline")
        self.add_button.setToolTip(AUDIO_TIP if audio else ADD_TIP)
