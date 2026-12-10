"""Adds and edits overlays (text, logo/image, shape) and background music.

Owned by the main window; the timeline panel and Properties panel call into it. Every
change goes through ``TimelineService`` (undoable). Dialogs are opened through
:meth:`exec_dialog` and files chosen through :meth:`choose_image` so tests can replace
them.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QWidget

from creative_studio.app.context import AppContext
from creative_studio.core.audio import MusicClip
from creative_studio.core.media import MediaStatus, MediaType
from creative_studio.core.overlays import (
    BUILTIN_STYLES,
    DEFAULT_OVERLAY_DURATION,
    KIND_IMAGE,
    KIND_SHAPE,
    KIND_TEXT,
    SHAPE_BAR,
    Overlay,
    text_overlay,
)
from creative_studio.errors import CreativeStudioError
from creative_studio.services.playlist import segments_for_timeline
from creative_studio.ui.dialogs.music_dialog import MusicDialog
from creative_studio.ui.dialogs.overlay_dialog import IMAGE_FILTER, OverlayDialog

log = logging.getLogger(__name__)

DEFAULT_TEXT = "Your text"
BACKGROUND_SIDE = 480        # longest side of the still behind the overlay editor's preview


class _FrameBridge(QObject):
    """Delivers a frame decoded on a worker thread to the GUI thread (queued signal)."""

    ready = Signal(object, object)     # dialog, QImage


class OverlayController(QObject):
    status_message = Signal(str)

    def __init__(self, context: AppContext, parent: QWidget | None = None,
                 playhead: Callable[[], float] | None = None,
                 frame: Callable[[], QImage | None] | None = None) -> None:
        super().__init__(parent)
        self.context = context
        self._parent = parent
        self._playhead = playhead or (lambda: 0.0)
        self._frame = frame or (lambda: None)
        self._bridge = _FrameBridge(self)
        self._bridge.ready.connect(self._set_background)

    # ------------------------------------------------------------ hooks (tests replace)
    def exec_dialog(self, dialog: QDialog) -> bool:
        return dialog.exec() == QDialog.DialogCode.Accepted

    def choose_image(self) -> Path | None:
        path, _ = QFileDialog.getOpenFileName(self._parent, "Choose Image or Logo", "", IMAGE_FILTER)
        return Path(path) if path else None

    def info(self, title: str, text: str) -> None:
        QMessageBox.information(self._parent, title, text)

    # ------------------------------------------------------------------ helpers
    @property
    def timeline(self):
        return self.context.timeline

    def frame_size(self) -> tuple[int, int]:
        output = self.context.projects.project.settings.output
        return output.width, output.height

    def video_duration(self) -> float:
        return self.timeline.duration()

    def _start(self) -> float:
        """New overlays start at the playhead (or 0 past the end of the video)."""
        position = max(0.0, self._playhead())
        duration = self.video_duration()
        return position if duration <= 0 or position < duration - 0.1 else 0.0

    def _whole_video(self, overlay: Overlay) -> Overlay:
        duration = self.video_duration()
        if duration > 0:
            overlay.start, overlay.duration = 0.0, duration
        return overlay

    def audio_items(self):
        project = self.context.projects.project
        return [m for m in project.media if m.media_type is MediaType.AUDIO and m.status is not MediaStatus.MISSING] \
            if project else []

    def _dialog(self, overlay: Overlay) -> OverlayDialog:
        brands = self.context.brands
        dialog = OverlayDialog(overlay, self.frame_size(), styles=brands.styles(), save_style=brands.save_style,
                               video_duration=self.video_duration(), parent=self._parent)
        self._load_background(dialog, overlay.start)
        return dialog

    def _load_background(self, dialog: OverlayDialog, time: float) -> None:
        """Show the video behind the overlay preview: the frame on screen if the preview
        shows the timeline, otherwise a still decoded in the background (never blocks)."""
        on_screen = self._frame()
        if on_screen is not None:
            dialog.set_background(on_screen)
            return
        backend = self.context.preview_backend()
        segments = [s for s in segments_for_timeline(self.timeline.clips(), self.timeline.media) if s.available]
        segment = next((s for s in reversed(segments) if s.start <= time), segments[0] if segments else None)
        if backend is None or segment is None:
            return
        is_image = segment.media_type is MediaType.IMAGE
        source_time = 0.0 if is_image else segment.source_in + min(max(0.0, time - segment.start),
                                                                    max(0.0, segment.duration - 0.05))
        w, h = segment.width or self.frame_size()[0], segment.height or self.frame_size()[1]
        scale = min(1.0, BACKGROUND_SIDE / max(w, h))
        size = (max(2, round(w * scale / 2) * 2), max(2, round(h * scale / 2) * 2))

        def work() -> None:
            try:
                frame = backend.grab(segment.path, source_time, size)
            except Exception:                       # a preview still is optional
                log.debug("Background still for the overlay editor failed", exc_info=True)
                return
            if frame is not None:
                image = QImage(frame.data, frame.width, frame.height, frame.width * 3,
                               QImage.Format.Format_RGB888).copy()
                self._bridge.ready.emit(dialog, image)
        threading.Thread(target=work, name="overlay-background", daemon=True).start()

    @staticmethod
    def _set_background(dialog: OverlayDialog, image: QImage) -> None:
        try:
            if dialog.isVisible():
                dialog.set_background(image)
        except RuntimeError:                        # the dialog is already gone
            pass

    def _result(self, dialog: OverlayDialog) -> Overlay | None:
        """The edited overlay, or None (after telling the user) if it cannot be used."""
        try:
            result = dialog.result_overlay()
        except (ValueError, CreativeStudioError) as exc:
            self.info("Overlay", str(getattr(exc, "user_message", exc)))
            return None
        if result.kind == KIND_IMAGE and not Path(result.image_path).is_file():
            self.info("Image", "The image file was not found:\n" + (result.image_path or "(none chosen)"))
            return None
        return result

    def _run(self, action: Callable[[], object], done: str = "") -> bool:
        try:
            action()
        except CreativeStudioError as exc:
            self.status_message.emit(exc.user_message)
            return False
        if done:
            self.status_message.emit(done)
        return True

    # ---------------------------------------------------------------- adding
    def add_text(self, style_name: str | None = None, text: str | None = None) -> str | None:
        """Open the text editor for a new text item (``text`` pre-filled, e.g. an AI
        suggestion); it is added only when the user confirms the editor."""
        styles = self.context.brands.styles()
        style = next((s for s in styles if s.name == style_name), styles[0] if styles else BUILTIN_STYLES[0])
        start = self._start()
        overlay = text_overlay((text or "").strip() or DEFAULT_TEXT, style, start=start,
                               duration=DEFAULT_OVERLAY_DURATION)
        return self._add(overlay)

    def add_image(self, path: Path | None = None) -> str | None:
        path = path or self.choose_image()
        if path is None:
            return None
        overlay = self._whole_video(Overlay(KIND_IMAGE, image_path=str(path), width=0.2))
        overlay.place("top-right")
        return self._add(overlay)

    def add_logo(self) -> str | None:
        """Add the project brand's logo, or ask for an image if the brand has none."""
        brand = self.context.brands.project_brand()
        if brand is None or not brand.logo_path:
            if brand is None:
                self.status_message.emit("No brand is chosen for this project; choose the logo image")
            else:
                self.status_message.emit(f'Brand "{brand.name}" has no logo; choose an image')
            return self.add_image()
        return self.add_image(Path(brand.logo_path))

    def add_shape(self, shape: str = SHAPE_BAR) -> str | None:
        brand = self.context.brands.project_brand()
        fill = brand.colors["secondary"] if brand else "#000000"
        if shape == SHAPE_BAR:
            overlay = Overlay(KIND_SHAPE, shape=shape, width=1.0, height=0.12, fill_color=fill, opacity=0.6,
                              anchor="bottom", x=0.5, y=1.0)
        else:
            overlay = Overlay(KIND_SHAPE, shape=shape, width=0.3, height=0.2, fill_color=fill, opacity=0.8)
        return self._add(self._whole_video(overlay))

    def _add(self, overlay: Overlay) -> str | None:
        dialog = self._dialog(overlay)
        if not self.exec_dialog(dialog):
            return None
        result = self._result(dialog)
        if result is None:
            return None
        ok = self._run(lambda: self.timeline.add_overlay(result), f"Added {result.kind}: {result.label}")
        return result.id if ok else None

    def add_music(self, media_id: str | None = None) -> str | None:
        items = self.audio_items()
        if not items:
            self.info("Add Music", "Import an audio file (MP3, WAV, M4A…) into the Media Library first.\n\n"
                      "Only use music you have the right to use; none is included with the app.")
            return None
        media_id = media_id if any(i.id == media_id for i in items) else items[0].id
        item = next(i for i in items if i.id == media_id)
        length = float(item.info.duration or 0.0)
        start = self._start()
        video = self.video_duration()
        out = min(length, video - start) if video > start else length
        clip = MusicClip(media_id=media_id, start=start, source_in=0.0, source_out=max(out, 0.1),
                         fade_in=1.0, fade_out=2.0)
        dialog = MusicDialog(clip, items, video, start, self._parent)
        if not self.exec_dialog(dialog):
            return None
        result = dialog.result_clip()
        new_id: list[str] = []
        ok = self._run(lambda: new_id.append(self.timeline.add_music(
            result.media_id, result.start, result.source_in, result.source_out, volume=result.volume,
            fade_in=result.fade_in, fade_out=result.fade_out)), "Added background music")
        return new_id[0] if ok and new_id else None

    # --------------------------------------------------------------- editing
    def can_edit(self, item_id: str) -> bool:
        return self.timeline.overlay(item_id) is not None or self.timeline.music_clip(item_id) is not None

    def edit_item(self, item_id: str) -> bool:
        overlay = self.timeline.overlay(item_id)
        if overlay is not None:
            dialog = self._dialog(overlay)
            if not self.exec_dialog(dialog):
                return False
            result = self._result(dialog)
            if result is None:
                return False
            return self._run(lambda: self.timeline.update_overlays([result]))
        clip = self.timeline.music_clip(item_id)
        if clip is not None:
            items = self.audio_items()
            if not any(i.id == clip.media_id for i in items):
                self.info("Music", "The audio file for this music clip is missing. Use Tools → Re-check Media "
                          "Files or relink it in the Media Library.")
                return False
            dialog = MusicDialog(clip, items, self.video_duration(), self._playhead(), self._parent)
            if not self.exec_dialog(dialog):
                return False
            return self._run(lambda: self.timeline.update_music(dialog.result_clip()))
        return False

    def apply_brand_to_text(self) -> int:
        """Restyle every text overlay with the project brand's fonts and colours (one undo step).

        Text that uses a built-in style gets the brand's version of that style; other text
        gets the brand's body font and text colour. Positions and timing are kept.
        """
        brand = self.context.brands.project_brand()
        if brand is None:
            self.status_message.emit("Choose a brand for this project first (Properties panel)")
            return 0
        builtin = {s.name: s for s in BUILTIN_STYLES}
        changed: list[Overlay] = []
        for overlay in self.timeline.overlays():
            if overlay.kind != KIND_TEXT:
                continue
            base = builtin.get(overlay.style.name)
            if base is not None:
                style = brand.style(replace(base, **{k: getattr(overlay.style, k) for k in
                                                     ("font_size", "bold", "italic", "align", "max_width")}))
            else:
                style = replace(overlay.style, font_family=brand.body_font, color=brand.colors["text"])
            updated = replace(overlay, style=style)
            if updated != overlay:
                changed.append(updated)
        if not changed:
            self.status_message.emit("No text overlays to change")
            return 0
        if self._run(lambda: self.timeline.update_overlays(changed, f"Apply Brand {brand.name}"),
                     f'Applied brand "{brand.name}" to {len(changed)} text overlay(s)'):
            return len(changed)
        return 0
