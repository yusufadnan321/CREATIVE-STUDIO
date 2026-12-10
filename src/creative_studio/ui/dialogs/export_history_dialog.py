"""Export history of the open project: every final export, completed or not.

Play / Show Folder open the file with the system's own player or file manager.
*Remove from History* only forgets the record — the exported video is never deleted.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from creative_studio.storage.disk_space import format_size
from creative_studio.storage.export_history import STATUS_COMPLETED, ExportHistory, ExportRecord
from creative_studio.ui.formatting import format_timecode, local_time

COLUMNS = ("Finished", "Result", "File", "Format", "Length", "Size", "Approved")


def record_status_text(record: ExportRecord) -> str:
    if record.status == STATUS_COMPLETED:
        return "Completed" if Path(record.output).is_file() else "Completed — file no longer there"
    return record.status.capitalize()


class ExportHistoryDialog(QDialog):
    def __init__(self, history: ExportHistory, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.history = history
        self.setWindowTitle("Export History")
        self.setMinimumSize(860, 360)
        self.table = QTableWidget(0, len(COLUMNS), self)
        self.table.setObjectName("historyTable")
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _item: self.play_selected())
        self.detail = QLabel(self)
        self.detail.setObjectName("historyDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.play_button = QPushButton("Play", self)
        self.folder_button = QPushButton("Show Folder", self)
        self.remove_button = QPushButton("Remove from History", self)
        self.remove_button.setToolTip("Forget this entry. The video file itself is not deleted.")
        self.play_button.clicked.connect(self.play_selected)
        self.folder_button.clicked.connect(self.show_folder)
        self.remove_button.clicked.connect(self.remove_selected)
        buttons = QHBoxLayout()
        for b in (self.play_button, self.folder_button, self.remove_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        close.rejected.connect(self.reject)
        buttons.addWidget(close)

        layout = QVBoxLayout(self)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.detail)
        layout.addLayout(buttons)
        self.refresh()

    def refresh(self) -> None:
        self._records = list(reversed(self.history.records()))      # newest first
        self.table.setRowCount(len(self._records))
        for row, r in enumerate(self._records):
            values = (local_time(r.finished_at), record_status_text(r), r.output,
                      f"{r.width}×{r.height} · {r.fps:g} fps" if r.width else r.preset,
                      format_timecode(r.duration) if r.duration else "—",
                      format_size(r.size_bytes) if r.size_bytes else "—",
                      "Yes" if r.approved else "No")
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value if col != 1 or not r.message else r.message)
                self.table.setItem(row, col, item)
        if self._records:
            self.table.selectRow(0)
        self._update_buttons()

    @property
    def records(self) -> list[ExportRecord]:
        return list(self._records)

    def selected(self) -> ExportRecord | None:
        rows = self.table.selectionModel().selectedRows()
        return self._records[rows[0].row()] if rows else None

    def _update_buttons(self) -> None:
        r = self.selected()
        exists = r is not None and Path(r.output).is_file()
        self.play_button.setEnabled(exists)
        self.folder_button.setEnabled(r is not None and Path(r.output).parent.is_dir())
        self.remove_button.setEnabled(r is not None)
        if r is None:
            self.detail.setText("No final exports yet." if not self._records else "")
            return
        text = (f"{r.preset} · quality {r.quality or '—'} · encoder {r.encoder or '—'}"
                + (f" · rendered in {r.elapsed:.0f} s" if r.elapsed else ""))
        if r.message:
            text += f"\n{r.message}"
        self.detail.setText(text)

    def play_selected(self) -> None:
        r = self.selected()
        if r is not None and Path(r.output).is_file():
            self.open_file(Path(r.output))

    def show_folder(self) -> None:
        r = self.selected()
        if r is not None:
            self.open_file(Path(r.output).parent)

    def remove_selected(self) -> None:
        r = self.selected()
        if r is not None:
            self.history.remove(r.id)
            self.refresh()

    def open_file(self, path: Path) -> None:          # replaced in tests
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
