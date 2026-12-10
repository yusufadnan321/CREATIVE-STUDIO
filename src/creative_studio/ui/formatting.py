"""Human-readable formatting of media properties (pure functions)."""

from __future__ import annotations

from datetime import datetime

from creative_studio.core.media import MediaItem, MediaStatus
from creative_studio.storage.disk_space import format_size

__all__ = ["format_duration", "format_timecode", "format_fps", "format_size", "status_text", "describe_item",
           "local_time"]


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    if total == 0 and seconds > 0:
        return f"{seconds:.1f}s"
    return f"{minutes}:{secs:02d}"


def format_timecode(seconds: float | None) -> str:
    """Precise position/length for editing: ``m:ss.cc`` or ``h:mm:ss.cc``."""
    if seconds is None:
        return ""
    centis = int(round(max(0.0, seconds) * 100))
    total, cc = divmod(centis, 100)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}.{cc:02d}"
    return f"{minutes}:{secs:02d}.{cc:02d}"


def format_fps(fps: float | None) -> str:
    if not fps:
        return ""
    return f"{fps:.0f} fps" if abs(fps - round(fps)) < 0.01 else f"{fps:.2f} fps"


def status_text(status: MediaStatus) -> str:
    return {
        MediaStatus.OK: "OK",
        MediaStatus.MISSING: "Missing",
        MediaStatus.CHANGED: "Changed",
        MediaStatus.UNKNOWN: "",
    }[status]


def describe_item(item: MediaItem) -> str:
    """Multi-line tooltip text."""
    info = item.info
    lines = [item.filename, f"Type: {item.media_type.label}"]
    if info.duration:
        lines.append(f"Duration: {format_duration(info.duration)}")
    if info.resolution:
        lines.append(f"Resolution: {info.resolution}" + (f" (rotated {info.rotation}°)" if info.rotation else ""))
    if info.fps:
        lines.append(f"Frame rate: {format_fps(info.fps)}")
    codecs = ", ".join(c for c in (info.video_codec, info.audio_codec) if c)
    if codecs:
        lines.append(f"Codecs: {codecs}")
    lines.append(f"Size: {format_size(item.file_size)}")
    if item.category:
        lines.append(f"Category: {item.category}")
    if item.status is MediaStatus.MISSING:
        lines.append("⚠ File not found — right-click → Relink")
    elif item.status is MediaStatus.CHANGED:
        lines.append("⚠ File content changed since import")
    lines.append(item.path)
    return "\n".join(lines)


def local_time(iso: str | None) -> str:
    """An ISO timestamp (stored in UTC) as local date and time, e.g. "2026-12-10 23:05"."""
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso
