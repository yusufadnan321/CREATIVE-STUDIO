"""Media Library panel: import, browse, search, filter, sort, categorise, relink, remove.

Pages: "no project" → "empty project (drop files here)" → grid / list of media.
All long operations run as background jobs; results arrive via JobSignals.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QSize, Qt, Signal
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from creative_studio.app.context import AppContext
from creative_studio.core.media import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    MediaItem,
    MediaStatus,
    MediaType,
)
from creative_studio.core.media_query import UNCATEGORIZED, MediaFilter, SortKey, query
from creative_studio.errors import CreativeStudioError
from creative_studio.services.jobs import JobSnapshot, JobState
from creative_studio.services.media_library import ImportReport, RelinkFolderReport, RelinkOutcome, StatusReport
from creative_studio.storage.disk_space import format_size
from creative_studio.ui.models.media_model import ID_ROLE, THUMB_SIZE, MediaTableModel
from creative_studio.ui.signals import JobSignals, MediaSignals, ProjectSignals

log = logging.getLogger(__name__)

PAGE_NO_PROJECT, PAGE_EMPTY, PAGE_GRID, PAGE_LIST = range(4)


def file_dialog_filter() -> str:
    def pattern(exts):
        return " ".join(f"*{e}" for e in sorted(exts))
    every = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS | AUDIO_EXTENSIONS
    return ";;".join([
        f"All media ({pattern(every)})",
        f"Video ({pattern(VIDEO_EXTENSIONS)})",
        f"Images ({pattern(IMAGE_EXTENSIONS)})",
        f"Audio ({pattern(AUDIO_EXTENSIONS)})",
        "All files (*)",
    ])


class MediaLibraryPanel(QWidget):
    new_project_requested = Signal()
    open_project_requested = Signal()
    status_message = Signal(str)
    import_finished = Signal()
    current_media_changed = Signal(str)        # exactly one item selected (or activated)
    add_to_timeline_requested = Signal(list)   # media ids
    ai_edit_requested = Signal(list)           # media ids for the AI Edit Assistant

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("mediaLibraryPanel")
        self.context = context
        self._media = context.media
        self._my_jobs: set[int] = set()
        self._relink_paths: dict[int, Path] = {}   # relink job id -> chosen file
        self._last_dir = str(Path.home())
        self.setAcceptDrops(True)

        self.model = MediaTableModel(self._media.thumbnail_path, self)
        self._build_ui()

        self._project_signals = ProjectSignals(context.projects, self)
        self._project_signals.changed.connect(self.refresh)
        self._media_signals = MediaSignals(self._media, self)
        self._media_signals.changed.connect(self.refresh)
        self._job_signals = JobSignals(context.jobs, self)
        self._job_signals.job_changed.connect(self._on_job_changed)
        self.refresh()

    def detach(self) -> None:
        self._job_signals.detach()

    # ================================================================ layout
    def _build_ui(self) -> None:
        self.import_files_button = QPushButton("Import Files…", self)
        self.import_files_button.clicked.connect(self.import_files_dialog)
        self.import_folder_button = QPushButton("Import Folder…", self)
        self.import_folder_button.clicked.connect(self.import_folder_dialog)
        self.find_missing_button = QPushButton("Find Missing…", self)
        self.find_missing_button.setToolTip("Search a folder for files that were moved or renamed")
        self.find_missing_button.clicked.connect(self.find_missing_dialog)
        self.view_toggle = QToolButton(self)
        self.view_toggle.setCheckable(True)
        self.view_toggle.setText("List view")
        self.view_toggle.setToolTip("Switch between thumbnail grid and detailed list")
        self.view_toggle.toggled.connect(self._on_view_toggled)
        top = QHBoxLayout()
        for w in (self.import_files_button, self.import_folder_button, self.find_missing_button):
            top.addWidget(w)
        top.addStretch(1)
        top.addWidget(self.view_toggle)

        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search name or category…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        self.type_filter = QComboBox(self)
        self.type_filter.addItem("All types", None)
        for media_type in MediaType:
            self.type_filter.addItem(media_type.label, media_type)
        self.type_filter.currentIndexChanged.connect(self.apply_filter)
        self.category_filter = QComboBox(self)
        self.category_filter.currentIndexChanged.connect(self.apply_filter)
        self.problems_only = QCheckBox("Missing/changed only", self)
        self.problems_only.toggled.connect(self.apply_filter)
        filters = QHBoxLayout()
        filters.addWidget(self.search, 2)
        filters.addWidget(self.type_filter)
        filters.addWidget(self.category_filter)

        self.sort_key = QComboBox(self)
        for key in SortKey:
            self.sort_key.addItem(f"Sort: {key.value}", key)
        self.sort_key.currentIndexChanged.connect(self.apply_filter)
        self.sort_desc = QToolButton(self)
        self.sort_desc.setCheckable(True)
        self.sort_desc.setText("↑")
        self.sort_desc.setToolTip("Ascending / descending")
        self.sort_desc.toggled.connect(lambda on: (self.sort_desc.setText("↓" if on else "↑"), self.apply_filter()))
        sort_row = QHBoxLayout()
        sort_row.addWidget(self.sort_key)
        sort_row.addWidget(self.sort_desc)
        sort_row.addWidget(self.problems_only)
        sort_row.addStretch(1)

        self.grid = QListView(self)
        self.grid.setObjectName("mediaGrid")
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setIconSize(THUMB_SIZE)
        self.grid.setGridSize(QSize(THUMB_SIZE.width() + 16, THUMB_SIZE.height() + 40))
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.grid.setModel(self.model)
        self.grid.setModelColumn(0)

        self.table = QTableView(self)
        self.table.setObjectName("mediaTable")
        self.table.setModel(self.model)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setIconSize(QSize(48, 27))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionsClickable(True)
        self.table.horizontalHeader().sectionClicked.connect(self._on_header_clicked)

        for view in (self.grid, self.table):
            view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(self._show_context_menu)
            view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            view.setDragEnabled(True)   # drag onto the timeline
            view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
            view.selectionModel().selectionChanged.connect(self._on_selection_changed)
            view.activated.connect(self._on_activated)

        self.no_project_page = self._message_page(
            "No project is open.\nCreate or open a project to import media.",
            [("New Project…", self.new_project_requested.emit), ("Open Project…", self.open_project_requested.emit)])
        self.empty_page = self._message_page(
            "This project has no media yet.\n\nClick Import Files… or drag files and folders here.\n"
            "Originals stay where they are — nothing is copied or changed.", [])

        self.pages = QStackedWidget(self)
        for page in (self.no_project_page, self.empty_page, self.grid, self.table):
            self.pages.addWidget(page)

        self.footer = QLabel(self)
        self.footer.setObjectName("mediaFooter")

        self.controls = QWidget(self)
        controls_layout = QVBoxLayout(self.controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.addLayout(top)
        controls_layout.addLayout(filters)
        controls_layout.addLayout(sort_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.controls)
        layout.addWidget(self.pages, 1)
        layout.addWidget(self.footer)

        self.remove_action = QAction("Remove from Project…", self)
        self.remove_action.setShortcut(QKeySequence.StandardKey.Delete)
        self.remove_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.remove_action.triggered.connect(self.remove_selected)
        self.addAction(self.remove_action)

    def _message_page(self, text: str, buttons: list) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.addStretch(1)
        label = QLabel(text, page)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        layout.addWidget(label)
        row = QHBoxLayout()
        row.addStretch(1)
        for caption, slot in buttons:
            button = QPushButton(caption, page)
            button.clicked.connect(slot)
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    # ============================================================== refresh
    def refresh(self) -> None:
        is_open = self.context.projects.is_open
        self.controls.setEnabled(is_open)
        self._reload_categories()
        self.apply_filter()

    def _reload_categories(self) -> None:
        current = self.category_filter.currentData()
        self.category_filter.blockSignals(True)
        self.category_filter.clear()
        self.category_filter.addItem("All categories", None)
        self.category_filter.addItem("Uncategorized", UNCATEGORIZED)
        for category in self._media.categories():
            self.category_filter.addItem(category, category)
        index = self.category_filter.findData(current)
        self.category_filter.setCurrentIndex(max(index, 0))
        self.category_filter.blockSignals(False)

    def current_filter(self) -> MediaFilter:
        return MediaFilter(
            text=self.search.text().strip(),
            media_type=self.type_filter.currentData(),
            category=self.category_filter.currentData(),
            problems_only=self.problems_only.isChecked(),
        )

    def apply_filter(self, *_args) -> None:
        all_items = self._media.items()
        selected_ids = self.selected_ids()
        shown = query(all_items, self.current_filter(), self.sort_key.currentData(), self.sort_desc.isChecked())
        self.model.set_items(shown)
        self._restore_selection(selected_ids)

        if not self.context.projects.is_open:
            page = PAGE_NO_PROJECT
        elif not all_items:
            page = PAGE_EMPTY
        else:
            page = PAGE_LIST if self.view_toggle.isChecked() else PAGE_GRID
        self.pages.setCurrentIndex(page)

        missing = sum(i.status is MediaStatus.MISSING for i in all_items)
        changed = sum(i.status is MediaStatus.CHANGED for i in all_items)
        self.find_missing_button.setVisible(missing > 0)
        parts = [f"{len(shown)} of {len(all_items)} items" if len(shown) != len(all_items)
                 else f"{len(all_items)} items",
                 format_size(sum(i.file_size for i in all_items))]
        if missing:
            parts.append(f"⚠ {missing} missing")
        if changed:
            parts.append(f"⚠ {changed} changed")
        self.footer.setText(" · ".join(parts) if self.context.projects.is_open else "")

    def _on_view_toggled(self, list_view: bool) -> None:
        self.view_toggle.setText("Grid view" if list_view else "List view")
        self.apply_filter()

    def _on_header_clicked(self, column: int) -> None:
        mapping = {0: SortKey.NAME, 2: SortKey.TYPE, 3: SortKey.DURATION, 4: SortKey.RESOLUTION, 6: SortKey.SIZE}
        key = mapping.get(column)
        if key is None:
            return
        index = self.sort_key.findData(key)
        if index == self.sort_key.currentIndex():
            self.sort_desc.toggle()
        else:
            self.sort_key.setCurrentIndex(index)

    # ============================================================ selection
    def _active_view(self) -> QAbstractItemView:
        return self.table if self.view_toggle.isChecked() else self.grid

    def selected_ids(self) -> list[str]:
        rows = {i.row() for i in self._active_view().selectionModel().selectedIndexes()} \
            if self._active_view().selectionModel() else set()
        return [self.model.item_at(r).id for r in sorted(rows) if self.model.item_at(r)]

    def selected_items(self) -> list[MediaItem]:
        ids = set(self.selected_ids())
        return [i for i in self.model.items() if i.id in ids]

    def select_ids(self, ids: list[str]) -> None:
        self._restore_selection(ids)

    def _on_selection_changed(self, *_args) -> None:
        ids = self.selected_ids()
        if len(ids) == 1:
            self.current_media_changed.emit(ids[0])

    def _on_activated(self, index) -> None:
        item = self.model.item_at(index.row())
        if item is not None:
            self.current_media_changed.emit(item.id)

    def _restore_selection(self, ids: list[str]) -> None:
        wanted = set(ids)
        for view in (self.grid, self.table):
            selection = view.selectionModel()
            selection.clearSelection()
            for row, item in enumerate(self.model.items()):
                if item.id in wanted:
                    selection.select(self.model.index(row, 0),
                                     QItemSelectionModel.SelectionFlag.Select
                                     | QItemSelectionModel.SelectionFlag.Rows)

    # =============================================================== import
    def import_files_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Import media", self._last_dir, file_dialog_filter())
        if files:
            self.import_paths([Path(f) for f in files])

    def import_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Import folder (including subfolders)", self._last_dir)
        if folder:
            self.import_paths([Path(folder)])

    def import_paths(self, paths: list[Path]) -> None:
        if not paths:
            return
        self._last_dir = str(paths[0] if paths[0].is_dir() else paths[0].parent)
        if not self._confirm_disk_space():
            return
        try:
            snapshot = self._media.import_paths(paths)
        except CreativeStudioError as exc:
            self._warn("Import", exc.user_message)
            return
        self._my_jobs.add(snapshot.id)

    def _confirm_disk_space(self) -> bool:
        space = self._media.disk_space()
        threshold = self.context.settings.low_disk_space_gb
        if space is None or not space.is_low(threshold):
            return True
        return self._ask(
            "Low disk space",
            f"Only {space.describe()}.\n\nImporting creates small preview images in the project "
            f"folder, but later editing and exporting need much more space.\n\nImport anyway?")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if self.context.projects.is_open and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.import_paths(paths)

    # ======================================================= context menu
    def _show_context_menu(self, pos) -> None:
        view = self._active_view()
        if not view.indexAt(pos).isValid():
            return
        items = self.selected_items()
        if not items:
            return
        menu = QMenu(self)
        menu.addAction("Add to Timeline", lambda: self.add_to_timeline_requested.emit([i.id for i in items]))
        menu.addAction("AI Edit with Selected…", lambda: self.ai_edit_requested.emit([i.id for i in items]))
        menu.addSeparator()
        category_menu = menu.addMenu("Set Category")
        category_menu.addAction("(None)", lambda: self.set_category(""))
        for category in self._media.categories():
            category_menu.addAction(category, lambda c=category: self.set_category(c))
        category_menu.addSeparator()
        category_menu.addAction("New Category…", self.new_category_for_selection)
        menu.addSeparator()
        relink = menu.addAction("Relink…", self.relink_selected)
        relink.setEnabled(len(items) == 1)
        menu.addAction("Re-check Files", self.recheck)
        reveal = menu.addAction("Show in Explorer", lambda: self.reveal(items[0]))
        reveal.setEnabled(len(items) == 1 and items[0].status is not MediaStatus.MISSING)
        menu.addAction("Copy Path", lambda: QGuiApplication.clipboard().setText(
            "\n".join(i.path for i in items)))
        menu.addSeparator()
        menu.addAction(self.remove_action)
        menu.exec(view.viewport().mapToGlobal(pos))

    def set_category(self, category: str) -> None:
        ids = self.selected_ids()
        if ids:
            self._media.set_category(ids, category)

    def new_category_for_selection(self) -> None:
        name, ok = QInputDialog.getText(self, "New Category", "Category name:")
        if ok and name.strip():
            self.set_category(name.strip())

    def remove_selected(self) -> None:
        items = self.selected_items()
        if not items:
            return
        names = "\n".join(i.filename for i in items[:10]) + ("\n…" if len(items) > 10 else "")
        ids = [i.id for i in items]
        used = self.context.timeline.clips_using(ids)
        timeline_note = (f"\n\n{used} clip(s) on the timeline use these items and will be removed from "
                         "the timeline too. This cannot be undone.") if used else ""
        if self._ask("Remove from project",
                     f"Remove {len(items)} item(s) from this project?\n\n{names}\n\n"
                     f"The original files will NOT be deleted from your computer.{timeline_note}"):
            self.context.timeline.purge_media(ids)
            count = self._media.remove(ids)
            self.status_message.emit(f"Removed {count} item(s) from the project (original files kept)")

    def recheck(self) -> None:
        try:
            self._my_jobs.add(self._media.check_status().id)
        except CreativeStudioError as exc:
            self._warn("Check files", exc.user_message)

    def reveal(self, item: MediaItem) -> None:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(item.path)])  # noqa: S603,S607

    # =============================================================== relink
    def relink_selected(self) -> None:
        items = self.selected_items()
        if len(items) != 1:
            return
        item = items[0]
        start = str(Path(item.path).parent) if Path(item.path).parent.exists() else self._last_dir
        path, _ = QFileDialog.getOpenFileName(self, f"Locate {item.filename}", start, file_dialog_filter())
        if path:
            self.relink(item.id, Path(path))

    def relink(self, item_id: str, path: Path, *, accept_different: bool = False) -> None:
        try:
            snapshot = self._media.relink(item_id, path, accept_different=accept_different)
        except CreativeStudioError as exc:
            self._warn("Relink", exc.user_message)
            return
        self._my_jobs.add(snapshot.id)
        self._relink_paths[snapshot.id] = path

    def find_missing_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Search this folder for missing media", self._last_dir)
        if folder:
            try:
                self._my_jobs.add(self._media.relink_from_folder(Path(folder)).id)
            except CreativeStudioError as exc:
                self._warn("Find missing media", exc.user_message)

    # =========================================================== job results
    def _on_job_changed(self, snapshot: JobSnapshot) -> None:
        if snapshot.id not in self._my_jobs or not snapshot.state.finished:
            return
        self._my_jobs.discard(snapshot.id)
        if snapshot.state is JobState.FAILED:
            self._warn(snapshot.name, snapshot.error_message)
            return
        result = snapshot.result
        if isinstance(result, ImportReport):
            self._show_import_report(result)
            self.import_finished.emit()
        elif isinstance(result, RelinkOutcome):
            self._handle_relink(result, self._relink_paths.pop(snapshot.id, None))
        elif isinstance(result, RelinkFolderReport):
            text = f"Relinked {len(result.relinked)} file(s)."
            if result.still_missing:
                text += f"\n\nStill missing ({len(result.still_missing)}):\n" + "\n".join(result.still_missing[:15])
            self._info("Find missing media", text)
        elif isinstance(result, StatusReport):
            self.status_message.emit(
                f"Media check: {result.ok} OK, {result.missing} missing, {result.changed} changed"
                + (f", {result.relocated} found in new location" if result.relocated else ""))
        elif snapshot.state is JobState.CANCELLED:
            self.status_message.emit(f"{snapshot.name}: cancelled")

    def _show_import_report(self, report: ImportReport) -> None:
        self.status_message.emit(f"Import: {report.summary()}")
        if report.failed:
            details = "\n".join(f"• {name}: {reason}" for name, reason in report.failed[:20])
            more = f"\n…and {len(report.failed) - 20} more (see log)" if len(report.failed) > 20 else ""
            self._warn("Import", f"{report.summary()}.\n\nThese files could not be imported:\n{details}{more}")

    def _handle_relink(self, outcome: RelinkOutcome, path: Path | None) -> None:
        if outcome.relinked:
            self.status_message.emit("Media relinked")
            return
        if outcome.needs_confirmation and path is not None and self._ask(
                "Different file",
                "The chosen file is not the same as the original (its content or type differs).\n\n"
                "Use it anyway? The project will use the new file from now on."):
            self.relink(outcome.item_id, path, accept_different=True)

    # ======================================================== dialog helpers
    # Small wrappers so tests can replace modal dialogs.
    def _ask(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes

    def _warn(self, title: str, text: str) -> None:
        QMessageBox.warning(self, title, text)

    def _info(self, title: str, text: str) -> None:
        QMessageBox.information(self, title, text)
