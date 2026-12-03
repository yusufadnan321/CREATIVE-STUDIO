"""A button that shows a colour and opens a colour picker when clicked."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QPushButton, QWidget


class ColorButton(QPushButton):
    color_changed = Signal(str)       # "#RRGGBB"

    def __init__(self, color: str = "#FFFFFF", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(84)
        self._color = "#FFFFFF"
        self.set_color(color)
        self.clicked.connect(self.choose)

    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        qcolor = QColor(color)
        if not qcolor.isValid():
            return
        self._color = qcolor.name().upper()
        text = "#000000" if qcolor.lightness() > 140 else "#FFFFFF"
        self.setText(self._color)
        self.setStyleSheet(f"QPushButton {{ background: {self._color}; color: {text}; }}")

    def choose(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._color), self, "Choose colour")
        if chosen.isValid() and chosen.name().upper() != self._color:
            self.set_color(chosen.name())
            self.color_changed.emit(self._color)
