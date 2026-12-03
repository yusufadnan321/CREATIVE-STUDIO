"""Brand profiles: a manager (list, new, edit, delete) and an editor for one profile.

Profiles are app-wide and user-created; nothing brand-specific is built in. The logo
the user picks is copied into the app's brand folder when the profile is saved, so the
original file is never modified or depended on.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from creative_studio.core.brand import COLOR_LABELS, COLOR_ROLES, BrandProfile
from creative_studio.errors import CreativeStudioError
from creative_studio.services.brand_service import BrandService
from creative_studio.ui.dialogs.overlay_dialog import IMAGE_FILTER
from creative_studio.ui.widgets.color_button import ColorButton

LOGO_PREVIEW = 96


class BrandEditor(QDialog):
    """Edit one profile. ``logo_source`` is set when the user picked a new logo file."""

    def __init__(self, brand: BrandProfile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Brand Profile")
        self.setMinimumWidth(460)
        self.brand = brand
        self.logo_source: Path | None = None

        self.name = QLineEdit(brand.name, self)
        self.name.setObjectName("brandName")
        self.logo_preview = QLabel(self)
        self.logo_preview.setObjectName("brandLogoPreview")
        self.logo_preview.setFixedSize(LOGO_PREVIEW, LOGO_PREVIEW)
        self.logo_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_preview.setStyleSheet("QLabel { border: 1px solid palette(mid); }")
        choose_logo = QPushButton("Choose Logo…", self)
        choose_logo.clicked.connect(self.choose_logo)
        clear_logo = QPushButton("No Logo", self)
        clear_logo.clicked.connect(self.clear_logo)
        self._logo_path = brand.logo_path
        self.colors = {role: ColorButton(brand.colors[role], self) for role in COLOR_ROLES}
        for role, button in self.colors.items():
            button.setObjectName(f"brandColor_{role}")
        self.heading_font = QFontComboBox(self)
        self.heading_font.setObjectName("brandHeadingFont")
        self.heading_font.setCurrentFont(QFont(brand.heading_font))
        self.body_font = QFontComboBox(self)
        self.body_font.setObjectName("brandBodyFont")
        self.body_font.setCurrentFont(QFont(brand.body_font))

        form = QFormLayout()
        form.addRow("Name:", self.name)
        logo_row = QHBoxLayout()
        logo_row.addWidget(self.logo_preview)
        logo_buttons = QVBoxLayout()
        logo_buttons.addWidget(choose_logo)
        logo_buttons.addWidget(clear_logo)
        logo_buttons.addStretch(1)
        logo_row.addLayout(logo_buttons)
        logo_row.addStretch(1)
        form.addRow("Logo:", logo_row)
        for role in COLOR_ROLES:
            form.addRow(COLOR_LABELS[role] + ":", self.colors[role])
        form.addRow("Heading font:", self.heading_font)
        form.addRow("Body font:", self.body_font)
        note = QLabel("A transparent PNG works best for logos. The logo is copied into the app's "
                      "brand folder; your original file is not changed.", self)
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
                                   self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self._show_logo(self._logo_path)

    def _show_logo(self, path: str) -> None:
        self.logo_preview.clear()
        if not path:
            self.logo_preview.setText("No logo")
            return
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            self.logo_preview.setText("Can't read")
            return
        self.logo_preview.setPixmap(QPixmap.fromImage(image).scaled(
            LOGO_PREVIEW - 4, LOGO_PREVIEW - 4, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def choose_logo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose Logo", "", IMAGE_FILTER)
        if path:
            self.set_logo_source(Path(path))

    def set_logo_source(self, path: Path) -> None:
        self.logo_source = path
        self._logo_path = str(path)
        self._show_logo(self._logo_path)

    def clear_logo(self) -> None:
        self.logo_source = None
        self._logo_path = ""
        self._show_logo("")

    def result_brand(self) -> BrandProfile:
        # A newly picked logo is copied by BrandService.save_brand(..., logo_source).
        return BrandProfile(name=self.name.text(),
                            logo_path=self.brand.logo_path if self.logo_source else self._logo_path,
                            colors={role: b.color() for role, b in self.colors.items()},
                            heading_font=self.heading_font.currentFont().family(),
                            body_font=self.body_font.currentFont().family(), id=self.brand.id)


class BrandManagerDialog(QDialog):
    def __init__(self, brands: BrandService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Brand Profiles")
        self.setMinimumSize(520, 360)
        self.service = brands

        self.list = QListWidget(self)
        self.list.setObjectName("brandList")
        self.list.itemDoubleClicked.connect(lambda _item: self.edit_selected())
        self.list.currentRowChanged.connect(lambda _row: self._update_buttons())
        self.new_button = QPushButton("New…", self)
        self.edit_button = QPushButton("Edit…", self)
        self.delete_button = QPushButton("Delete", self)
        self.use_button = QPushButton("Use in This Project", self)
        self.new_button.clicked.connect(self.new_brand)
        self.edit_button.clicked.connect(self.edit_selected)
        self.delete_button.clicked.connect(self.delete_selected)
        self.use_button.clicked.connect(self.use_selected)
        side = QVBoxLayout()
        for b in (self.new_button, self.edit_button, self.delete_button, self.use_button):
            side.addWidget(b)
        side.addStretch(1)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        row.addLayout(side)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        close.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Brand profiles are shared by all your projects. Each project can use one "
                                "brand, or none.", self))
        layout.addLayout(row, 1)
        layout.addWidget(self.status)
        layout.addWidget(close)
        self.refresh()

    # Hooks tests can replace.
    def exec_editor(self, editor: BrandEditor) -> bool:
        return editor.exec() == QDialog.DialogCode.Accepted

    def confirm_delete(self, name: str) -> bool:
        return QMessageBox.question(self, "Delete Brand", f'Delete the brand profile "{name}"?\n\n'
                                    "Overlays already placed in projects keep their fonts, colours and logo.") \
            == QMessageBox.StandardButton.Yes

    def show_error(self, message: str) -> None:
        QMessageBox.warning(self, "Brand Profiles", message)

    def refresh(self, select_id: str | None = None) -> None:
        current = select_id or self.selected_id()
        in_use = self.service.project_brand()
        self.list.clear()
        for brand in self.service.brands():
            label = brand.name + ("   (this project)" if in_use and in_use.id == brand.id else "")
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, brand.id)
            self.list.addItem(item)
            if brand.id == current:
                self.list.setCurrentItem(item)
        if self.list.currentRow() < 0 and self.list.count():
            self.list.setCurrentRow(0)
        self.status.setText("" if self.list.count() else "No brand profiles yet. Click New… to create one.")
        self._update_buttons()

    def selected_id(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _update_buttons(self) -> None:
        has = self.selected_id() is not None
        for b in (self.edit_button, self.delete_button):
            b.setEnabled(has)
        self.use_button.setEnabled(has and self.service.has_project())

    def _edit(self, brand: BrandProfile) -> None:
        editor = BrandEditor(brand, self)
        if not self.exec_editor(editor):
            return
        try:
            saved = self.service.save_brand(editor.result_brand(), editor.logo_source)
        except CreativeStudioError as exc:
            self.show_error(exc.user_message)
            return
        self.refresh(saved.id)

    def new_brand(self) -> None:
        self._edit(BrandProfile(name="New brand"))

    def edit_selected(self) -> None:
        brand = self.service.get(self.selected_id())
        if brand is not None:
            self._edit(brand)

    def delete_selected(self) -> None:
        brand = self.service.get(self.selected_id())
        if brand is None or not self.confirm_delete(brand.name):
            return
        try:
            self.service.delete_brand(brand.id)
        except CreativeStudioError as exc:
            self.show_error(exc.user_message)
        self.refresh()

    def use_selected(self) -> None:
        brand_id = self.selected_id()
        if brand_id is None:
            return
        try:
            self.service.set_project_brand(brand_id)
        except CreativeStudioError as exc:
            self.show_error(exc.user_message)
        self.refresh(brand_id)
