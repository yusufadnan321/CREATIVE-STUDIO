"""Dialog for creating a new project: name + parent folder."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from creative_studio.errors import ProjectError
from creative_studio.services.project_service import validate_project_name


def default_projects_dir() -> Path:
    return Path.home() / "Documents" / "Creative Studio Projects"


class NewProjectDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, *, location: Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.setMinimumWidth(520)

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("e.g. Summer Promo")
        self.location_edit = QLineEdit(str(location or default_projects_dir()), self)
        browse = QPushButton("Browse…", self)
        browse.clicked.connect(self._browse)
        location_row = QHBoxLayout()
        location_row.addWidget(self.location_edit, 1)
        location_row.addWidget(browse)

        self.preview = QLabel(self)
        self.preview.setWordWrap(True)
        self.error = QLabel(self)
        self.error.setStyleSheet("color: #e57373;")
        self.error.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Project name:", self.name_edit)
        form.addRow("Location:", location_row)

        note = QLabel("Your media files stay where they are; the project only stores "
                      "references to them. Previews are kept in the project's cache folder.", self)
        note.setWordWrap(True)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.preview)
        layout.addWidget(note)
        layout.addWidget(self.error)
        layout.addWidget(self.buttons)

        self.name_edit.textChanged.connect(self._update)
        self.location_edit.textChanged.connect(self._update)
        self._update()

    def project_name(self) -> str:
        return self.name_edit.text().strip()

    def location(self) -> Path:
        return Path(self.location_edit.text().strip().strip('"'))

    def _update(self) -> None:
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        try:
            name = validate_project_name(self.name_edit.text())
        except ProjectError as exc:
            self.preview.setText("")
            self.error.setText(exc.user_message if self.name_edit.text() else "")
            ok_button.setEnabled(False)
            return
        if not self.location_edit.text().strip():
            self.error.setText("Please choose a location.")
            ok_button.setEnabled(False)
            return
        self.error.setText("")
        self.preview.setText(f"The project will be created in:\n{self.location() / name}")
        ok_button.setEnabled(True)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Project location", self.location_edit.text())
        if folder:
            self.location_edit.setText(str(Path(folder)))
