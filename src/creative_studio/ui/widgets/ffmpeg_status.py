"""Status-bar indicator showing whether FFmpeg is available."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QWidget

from creative_studio.media.encoders import HARDWARE_H264
from creative_studio.services.environment import EnvironmentStatus, FFmpegState

_COLORS = {
    FFmpegState.AVAILABLE: "#2e7d32",
    FFmpegState.UNAVAILABLE: "#c62828",
}


class FFmpegStatusLabel(QLabel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ffmpegStatus")
        self.set_status(EnvironmentStatus())

    def set_status(self, status: EnvironmentStatus) -> None:
        self.setText(self.describe(status))
        color = _COLORS.get(status.state)
        self.setStyleSheet(f"QLabel {{ color: {color}; }}" if color else "")
        self.setToolTip(self.tooltip(status))

    @staticmethod
    def describe(status: EnvironmentStatus) -> str:
        if status.state is FFmpegState.NOT_CHECKED:
            return "FFmpeg: not checked"
        if status.state is FFmpegState.CHECKING:
            return "FFmpeg: checking…"
        if status.state is FFmpegState.UNAVAILABLE or status.ffmpeg is None:
            return "FFmpeg: not available"
        text = f"FFmpeg {status.ffmpeg.ffmpeg.short_version}"
        caps = status.encoders
        if caps and caps.default_h264:
            encoder = caps.default_h264
            text += f" · Encoder: {encoder} ({HARDWARE_H264.get(encoder, 'CPU')})"
            if caps.working_hardware:
                text += f" · GPU: {', '.join(caps.working_hardware)}"
        elif caps:
            text += " · No working H.264 encoder"
        return text

    @staticmethod
    def tooltip(status: EnvironmentStatus) -> str:
        if status.state is FFmpegState.UNAVAILABLE:
            return status.message
        if status.ffmpeg is None:
            return ""
        lines = [f"FFmpeg: {status.ffmpeg.ffmpeg.path}",
                 f"FFprobe: {status.ffmpeg.ffprobe.path}",
                 f"Version: {status.ffmpeg.ffmpeg.version}"]
        if status.encoders:
            lines.append(status.encoders.summary())
        return "\n".join(lines)
