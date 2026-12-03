"""Brand profiles, text styles, and which brand the open project uses.

Brand profiles and saved styles are app-wide (shared by all projects); each project
chooses one brand or none (``Project.brand_id``). Choosing a brand only changes the
defaults for *new* overlays (fonts, colours, logo) — existing overlays change only when
the user applies the brand to them (an undoable timeline edit).

Called from the GUI thread.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from creative_studio.core.brand import BrandProfile
from creative_studio.core.overlays import BUILTIN_STYLES, TextStyle
from creative_studio.errors import ProjectError, StorageError
from creative_studio.services.project_service import ProjectService
from creative_studio.storage.library_files import BrandStore, StyleStore

log = logging.getLogger(__name__)


class BrandService:
    def __init__(self, projects: ProjectService, brands: BrandStore, styles: StyleStore) -> None:
        self._projects = projects
        self._brand_store = brands
        self._style_store = styles
        self._brands = brands.load()
        self._styles = styles.load()
        self._listeners: list[Callable[[], None]] = []

    def add_listener(self, listener: Callable[[], None]) -> None:
        """Called when brands or styles change, or the project's brand is switched."""
        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("Brand listener failed")

    # -------------------------------------------------------------- brands
    def brands(self) -> list[BrandProfile]:
        return [replace(b, colors=dict(b.colors)) for b in self._brands]

    def get(self, brand_id: str | None) -> BrandProfile | None:
        found = next((b for b in self._brands if b.id == brand_id), None)
        return replace(found, colors=dict(found.colors)) if found else None

    def save_brand(self, brand: BrandProfile, logo_source: Path | None = None) -> BrandProfile:
        """Create or update a brand. ``logo_source`` (optional) is copied into the brand folder."""
        brand = replace(brand, colors=dict(brand.colors))
        if logo_source is not None:
            brand.logo_path = str(self._brand_store.import_logo(brand.id, logo_source))
        others = [b for b in self._brands if b.id != brand.id]
        index = next((i for i, b in enumerate(self._brands) if b.id == brand.id), len(others))
        updated = others[:index] + [brand] + others[index:]
        self._brand_store.save(updated)
        self._brands = updated
        log.info("Brand profile saved: %s", brand.name)
        self._notify()
        return brand

    def delete_brand(self, brand_id: str) -> None:
        remaining = [b for b in self._brands if b.id != brand_id]
        if len(remaining) == len(self._brands):
            return
        self._brand_store.save(remaining)
        self._brands = remaining
        self._brand_store.delete_files(brand_id)
        project = self._projects.project
        if project is not None and project.brand_id == brand_id:
            self._projects.set_brand(None)
        log.info("Brand profile deleted")
        self._notify()

    # ------------------------------------------------------ project brand
    def has_project(self) -> bool:
        return self._projects.project is not None

    def project_brand(self) -> BrandProfile | None:
        project = self._projects.project
        return self.get(project.brand_id) if project else None

    def set_project_brand(self, brand_id: str | None) -> None:
        if brand_id is not None and self.get(brand_id) is None:
            raise ProjectError(f"unknown brand {brand_id}", user_message="That brand profile no longer exists.")
        self._projects.set_brand(brand_id)
        self._notify()

    # -------------------------------------------------------------- styles
    def styles(self) -> list[TextStyle]:
        """Built-in styles (adapted to the project's brand, if any), then the user's styles."""
        brand = self.project_brand()
        builtin = brand.styles() if brand else [replace(s) for s in BUILTIN_STYLES]
        return builtin + [replace(s) for s in self._styles]

    def style(self, name: str) -> TextStyle | None:
        return next((s for s in self.styles() if s.name == name), None)

    def user_style_names(self) -> list[str]:
        return [s.name for s in self._styles]

    def save_style(self, style: TextStyle) -> None:
        name = style.name.strip()
        if not name:
            raise StorageError("empty style name", user_message="Give the style a name.")
        if name in {s.name for s in BUILTIN_STYLES}:
            raise StorageError("built-in name", user_message=f'"{name}" is a built-in style; choose another name.')
        styles = [s for s in self._styles if s.name != name] + [style.renamed(name)]
        self._style_store.save(styles)
        self._styles = styles
        self._notify()

    def delete_style(self, name: str) -> None:
        styles = [s for s in self._styles if s.name != name]
        if len(styles) != len(self._styles):
            self._style_store.save(styles)
            self._styles = styles
            self._notify()
