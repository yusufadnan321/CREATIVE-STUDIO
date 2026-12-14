"""The complete AI edit proposal, editable: one tab per kind of suggestion.

Every suggestion has a *Use* checkbox (accept / reject) and editable values (times,
durations, transitions, text, style, volume). Edits change the shown
:class:`EditRecipe` directly; it is validated again before anything is applied.
"""

from __future__ import annotations

import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from creative_studio.core.media import MediaType
from creative_studio.core.recipe import (
    CATEGORIES,
    MAX_CROSSFADE,
    MAX_IMAGE_SECONDS,
    MAX_MUSIC_VOLUME,
    MAX_TEXT_CHARS,
    RECIPE_TRANSITIONS,
    ROLES,
    TEXT_STYLES,
    EditRecipe,
    FootageRef,
    RecipeResult,
    planned_duration,
)


def _spin(value: float, low: float, high: float, on_change, step: float = 0.1, suffix: str = " s") -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setDecimals(2)
    box.setRange(low, max(high, low))
    box.setSingleStep(step)
    box.setSuffix(suffix)
    box.setValue(value)
    box.valueChanged.connect(on_change)
    return box


def _combo(values, current: str, on_change) -> QComboBox:
    box = QComboBox()
    box.addItems(list(values))
    box.setCurrentText(current)
    box.currentTextChanged.connect(on_change)
    return box


def _check(value: bool, on_change) -> QWidget:
    holder = QWidget()
    box = QCheckBox(holder)
    box.setChecked(value)
    box.toggled.connect(on_change)
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(6, 0, 0, 0)
    layout.addWidget(box)
    holder.check = box
    return holder


def _text(value: str) -> QTableWidgetItem:
    item = QTableWidgetItem(value)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    item.setToolTip(value)
    return item


def _table(name: str, headers: list[str], parent: QWidget) -> QTableWidget:
    table = QTableWidget(0, len(headers), parent)
    table.setObjectName(name)
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class ProposalView(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.recipe: EditRecipe | None = None
        self.refs: dict[str, FootageRef] = {}
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("proposalTabs")

        overview = QWidget(self)
        self.summary = QLabel(overview)
        self.summary.setObjectName("proposalSummary")
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.checks = QListWidget(overview)
        self.checks.setObjectName("proposalChecks")
        self.recipe_json = QPlainTextEdit(overview)
        self.recipe_json.setObjectName("recipeJson")
        self.recipe_json.setReadOnly(True)
        o = QVBoxLayout(overview)
        o.addWidget(self.summary)
        o.addWidget(QLabel("Checks (the app validated every value of the proposal):", overview))
        o.addWidget(self.checks, 1)
        o.addWidget(QLabel("Structured editing recipe (as received, after validation):", overview))
        o.addWidget(self.recipe_json, 1)
        self.tabs.addTab(overview, "Overview")

        self.footage = _table("footageTable", ["Apply category", "Footage", "Category", "Seen by AI",
                                               "Description", "Suggested use"], self)
        self.tabs.addTab(self.footage, "Footage")

        sequence_page = QWidget(self)
        self.sequence = _table("sequenceTable", ["Use", "#", "Footage", "Role", "From", "To", "Length",
                                                 "Transition to next", "Crossfade", "Reason"], sequence_page)
        self.up = QPushButton("Move Up", sequence_page)
        self.up.setObjectName("moveUpButton")
        self.down = QPushButton("Move Down", sequence_page)
        self.down.setObjectName("moveDownButton")
        self.up.clicked.connect(lambda: self.move_selected(-1))
        self.down.clicked.connect(lambda: self.move_selected(1))
        row = QHBoxLayout()
        row.addWidget(self.up)
        row.addWidget(self.down)
        row.addStretch(1)
        s = QVBoxLayout(sequence_page)
        s.addWidget(self.sequence, 1)
        s.addLayout(row)
        self.tabs.addTab(sequence_page, "Sequence")

        self.texts = _table("textsTable", ["Use", "Text", "Start", "Duration", "Style", "Reason"], self)
        self.tabs.addTab(self.texts, "Text && Captions")
        self.music = _table("musicTable", ["Use", "Music", "Start", "From (in file)", "Volume", "Fade in",
                                           "Fade out", "Reason"], self)
        self.tabs.addTab(self.music, "Music")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)
        self.clear()

    # ---------------------------------------------------------- content
    def clear(self) -> None:
        self.recipe = None
        self.summary.setText("No proposal yet. Select footage, describe the video you want and press "
                             "Review & Send….")
        self.checks.clear()
        self.recipe_json.clear()
        for table in (self.footage, self.sequence, self.texts, self.music):
            table.setRowCount(0)
        self._update_tabs()
        self.changed.emit()

    def set_result(self, result: RecipeResult, refs: list[FootageRef]) -> None:
        self.refs = {r.ref: r for r in refs}
        self.recipe = result.recipe
        self.checks.clear()
        for error in result.errors:
            item = QListWidgetItem(f"✖ {error}")
            item.setForeground(Qt.GlobalColor.red)
            self.checks.addItem(item)
        for warning in result.warnings:
            self.checks.addItem(QListWidgetItem(f"⚠ {warning}"))
        if not result.errors and not result.warnings:
            self.checks.addItem("✔ All values are valid for your footage.")
        unseen = [r for r in refs if r.visual and not r.seen]
        if unseen:
            self.checks.addItem("ℹ The AI did not see " + ", ".join(f"{r.ref} ({r.filename})" for r in unseen)
                                + " — it only knows type and length of these.")
        if self.recipe is None:
            self.summary.setText("The answer could not be used as an editing recipe. Nothing was changed.")
            self.recipe_json.clear()
            for table in (self.footage, self.sequence, self.texts, self.music):
                table.setRowCount(0)
        else:
            self.summary.setText(self._summary_text())
            self.recipe_json.setPlainText(json.dumps(self.recipe.to_dict(), ensure_ascii=False, indent=2))
            self._fill_footage()
            self._fill_sequence()
            self._fill_texts()
            self._fill_music()
        self._update_tabs()
        self.changed.emit()

    def _summary_text(self) -> str:
        r = self.recipe
        parts = [r.summary or "(no summary)"]
        if r.notes:
            parts.append("Notes: " + r.notes)
        parts.append("The AI only arranges and trims your own footage and suggests text; it cannot add or change "
                     "pictures. Review each suggestion, change what you like, then apply what you accept.")
        return "\n\n".join(parts)

    def _update_tabs(self) -> None:
        r = self.recipe
        counts = (len(r.footage), len(r.sequence), len(r.texts), len(r.music)) if r else (0, 0, 0, 0)
        for index, (name, count) in enumerate(zip(("Footage", "Sequence", "Text && Captions", "Music"), counts,
                                                  strict=True), start=1):
            self.tabs.setTabText(index, f"{name} ({count})")

    def _label(self, ref: str) -> str:
        r = self.refs.get(ref)
        return f"{ref} · {r.filename}" if r else ref

    def _edited(self) -> None:
        self.changed.emit()

    # ---------------------------------------------------------- tables
    def _fill_footage(self) -> None:
        notes = self.recipe.footage
        self.footage.setRowCount(len(notes))
        for row, n in enumerate(notes):
            self.footage.setCellWidget(row, 0, _check(n.accepted, lambda v, n=n: setattr(n, "accepted", v)))
            self.footage.setItem(row, 1, _text(self._label(n.ref)))
            self.footage.setCellWidget(row, 2, _combo(CATEGORIES, n.category, lambda v, n=n: setattr(n, "category", v)))
            self.footage.setItem(row, 3, _text("yes (still image)" if n.seen else "no — guess from file info"))
            self.footage.setItem(row, 4, _text(n.description or "—"))
            self.footage.setItem(row, 5, _text(n.suggested_use))

    def _fill_sequence(self) -> None:
        items = self.recipe.sequence
        self.sequence.setRowCount(len(items))
        for row, s in enumerate(items):
            ref = self.refs.get(s.ref)
            photo = ref is not None and ref.media_type is MediaType.IMAGE
            length = _text(f"{s.duration:.2f} s")

            def set_value(name, value, s=s, length=length):
                setattr(s, name, round(value, 3))
                if s.source_end <= s.source_start:
                    s.source_end = s.source_start + 0.1
                length.setText(f"{s.duration:.2f} s")
                self._edited()
            self.sequence.setCellWidget(row, 0, _check(s.accepted, lambda v, s=s: (setattr(s, "accepted", v),
                                                                                  self._edited())))
            self.sequence.setItem(row, 1, _text(str(row + 1)))
            self.sequence.setItem(row, 2, _text(self._label(s.ref)))
            self.sequence.setCellWidget(row, 3, _combo(ROLES, s.role, lambda v, s=s: setattr(s, "role", v)))
            limit = MAX_IMAGE_SECONDS if photo else (ref.duration if ref and ref.duration else 3600.0)
            start = _spin(s.source_start, 0.0, limit, lambda v, f=set_value: f("source_start", v))
            start.setEnabled(not photo)
            if photo:
                start.setToolTip("Photos always start at 0; “To” is how long the photo is shown.")
            self.sequence.setCellWidget(row, 4, start)
            self.sequence.setCellWidget(row, 5, _spin(s.source_end, 0.1 if not photo else 0.5, limit,
                                                      lambda v, f=set_value: f("source_end", v)))
            self.sequence.setItem(row, 6, length)
            fade = _spin(s.transition_seconds, 0.2, MAX_CROSSFADE, lambda v, f=set_value: f("transition_seconds", v))
            last = row == len(items) - 1
            fade.setEnabled(s.transition != "cut" and not last)

            def set_transition(value, s=s, fade=fade, last=last):
                s.transition = value
                fade.setEnabled(value != "cut" and not last)
                self._edited()
            transition = _combo(RECIPE_TRANSITIONS, s.transition, set_transition)
            transition.setEnabled(not last)
            if last:
                transition.setToolTip("The last clip has no next clip.")
            self.sequence.setCellWidget(row, 7, transition)
            self.sequence.setCellWidget(row, 8, fade)
            self.sequence.setItem(row, 9, _text(s.reason))

    def _fill_texts(self) -> None:
        items = self.recipe.texts
        self.texts.setRowCount(len(items))
        for row, t in enumerate(items):
            edit = QLineEdit(t.text)
            edit.setMaxLength(MAX_TEXT_CHARS)
            edit.textChanged.connect(lambda v, t=t: setattr(t, "text", v))
            self.texts.setCellWidget(row, 0, _check(t.accepted, lambda v, t=t: setattr(t, "accepted", v)))
            self.texts.setCellWidget(row, 1, edit)
            self.texts.setCellWidget(row, 2, _spin(t.start, 0.0, 3600.0, lambda v, t=t: setattr(t, "start", v)))
            self.texts.setCellWidget(row, 3, _spin(t.duration, 0.5, 3600.0, lambda v, t=t: setattr(t, "duration", v)))
            self.texts.setCellWidget(row, 4, _combo(TEXT_STYLES, t.style, lambda v, t=t: setattr(t, "style", v)))
            self.texts.setItem(row, 5, _text(t.reason))

    def _fill_music(self) -> None:
        items = self.recipe.music
        self.music.setRowCount(len(items))
        for row, m in enumerate(items):
            ref = self.refs.get(m.ref)
            self.music.setCellWidget(row, 0, _check(m.accepted, lambda v, m=m: setattr(m, "accepted", v)))
            self.music.setItem(row, 1, _text(self._label(m.ref)))
            self.music.setCellWidget(row, 2, _spin(m.start, 0.0, 3600.0, lambda v, m=m: setattr(m, "start", v)))
            self.music.setCellWidget(row, 3, _spin(m.source_start, 0.0, (ref.duration if ref and ref.duration
                                                                          else 3600.0),
                                                   lambda v, m=m: setattr(m, "source_start", v)))
            self.music.setCellWidget(row, 4, _spin(m.volume, 0.1, MAX_MUSIC_VOLUME,
                                                   lambda v, m=m: setattr(m, "volume", v), 0.05, ""))
            self.music.setCellWidget(row, 5, _spin(m.fade_in, 0.0, 10.0, lambda v, m=m: setattr(m, "fade_in", v)))
            self.music.setCellWidget(row, 6, _spin(m.fade_out, 0.0, 10.0, lambda v, m=m: setattr(m, "fade_out", v)))
            self.music.setItem(row, 7, _text(m.reason))

    def move_selected(self, delta: int) -> None:
        if self.recipe is None:
            return
        row = self.sequence.currentRow()
        target = row + delta
        items = self.recipe.sequence
        if row < 0 or not 0 <= target < len(items):
            return
        items[row], items[target] = items[target], items[row]
        self._fill_sequence()
        self.sequence.selectRow(target)
        self._edited()

    # ---------------------------------------------------------- figures
    def planned_seconds(self) -> float:
        return planned_duration(self.recipe.accepted_sequence()) if self.recipe else 0.0
