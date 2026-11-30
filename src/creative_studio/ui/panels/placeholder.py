"""Placeholder panels for features that are not implemented yet.

They exist so the window layout can be designed and tested early. Each one states
clearly that the feature is not available and in which phase it is planned.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget, QLabel, QWidget

NOT_IMPLEMENTED = "Not yet implemented"


class PlaceholderPanel(QLabel):
    def __init__(self, title: str, phase: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setText(f"<b>{title}</b><br>{NOT_IMPLEMENTED} (planned for Phase {phase})")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setEnabled(False)  # greyed out: nothing to interact with
        self.setMinimumSize(160, 80)


def placeholder_dock(title: str, phase: int, object_name: str, parent: QWidget) -> QDockWidget:
    dock = QDockWidget(title, parent)
    dock.setObjectName(object_name)
    dock.setWidget(PlaceholderPanel(title, phase, dock))
    return dock
