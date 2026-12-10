"""User libraries kept next to the settings: brand profiles and saved text styles.

* ``<settings>/brands/brands.json`` — list of brand profiles;
  ``<settings>/brands/<brand id>/logo.<ext>`` — a *copy* of each brand's logo, so the
  profile keeps working when the original file moves. The user's original logo file is
  only read.
* ``<settings>/text_styles.json`` — the user's named text styles.
* ``<settings>/export_presets.json`` — the user's own export presets.

Writes are atomic (temporary file + replace). A damaged file is kept aside as
``*.corrupt-<time>`` and an empty library is used, so a bad file never stops the app.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any

from creative_studio.core.brand import BrandProfile
from creative_studio.core.export_presets import ExportPreset
from creative_studio.core.overlays import TextStyle
from creative_studio.errors import StorageError

log = logging.getLogger(__name__)

LIBRARY_SCHEMA_VERSION = 1
LOGO_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _read(path: Path, key: str) -> list[Any]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data[key]
        if not isinstance(items, list):
            raise ValueError(f"{key} is not a list")
        return items
    except (OSError, ValueError, KeyError, TypeError) as exc:
        backup = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        log.warning("Library file %s is damaged (%s); kept as %s", path, exc, backup.name)
        try:
            os.replace(path, backup)
        except OSError:
            pass
        return []


def _write(path: Path, key: str, items: list[dict[str, Any]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"schema_version": LIBRARY_SCHEMA_VERSION, key: items}, indent=2,
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        raise StorageError(f"cannot write {path}: {exc}", user_message=f"Could not save:\n{path}") from exc


def _read_raw(path: Path) -> dict[str, Any]:
    """A whole JSON object file ({} if missing; a damaged file is kept aside)."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data
    except (OSError, ValueError) as exc:
        backup = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        log.warning("File %s is damaged (%s); kept as %s", path, exc, backup.name)
        try:
            os.replace(path, backup)
        except OSError:
            pass
        return {}


def _write_raw(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        raise StorageError(f"cannot write {path}: {exc}", user_message=f"Could not save:\n{path}") from exc


class BrandStore:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.file = self.folder / "brands.json"

    def load(self) -> list[BrandProfile]:
        brands = []
        for data in _read(self.file, "brands"):
            try:
                brands.append(BrandProfile.from_dict(data))
            except ValueError as exc:
                log.warning("Skipping invalid brand profile: %s", exc)
        return brands

    def save(self, brands: list[BrandProfile]) -> None:
        _write(self.file, "brands", [b.to_dict() for b in brands])

    def import_logo(self, brand_id: str, source: Path) -> Path:
        """Copy a logo into the brand's folder (the original is only read)."""
        source = Path(source)
        if source.suffix.lower() not in LOGO_EXTENSIONS:
            raise StorageError(f"unsupported logo type {source.suffix}",
                               user_message="Choose a PNG, JPEG, WebP or BMP image as the logo.")
        target_dir = self.folder / brand_id
        target = target_dir / f"logo{source.suffix.lower()}"
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            for old in target_dir.glob("logo.*"):
                old.unlink()
            shutil.copyfile(source, target)
        except OSError as exc:
            raise StorageError(f"cannot copy logo {source}: {exc}",
                               user_message=f"The logo could not be copied:\n{source}") from exc
        return target

    def delete_files(self, brand_id: str) -> None:
        """Remove the brand's own folder (only copies made by the app live there)."""
        folder = self.folder / brand_id
        if folder.parent == self.folder and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)


class StyleStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> list[TextStyle]:
        return [TextStyle.from_dict(d) for d in _read(self.path, "styles") if isinstance(d, dict)]

    def save(self, styles: list[TextStyle]) -> None:
        _write(self.path, "styles", [s.to_dict() for s in styles])


class PresetStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> list[ExportPreset]:
        presets = []
        for data in _read(self.path, "presets"):
            try:
                presets.append(ExportPreset.from_dict(data))
            except ValueError as exc:
                log.warning("Skipping invalid export preset: %s", exc)
        return presets

    def save(self, presets: list[ExportPreset]) -> None:
        _write(self.path, "presets", [p.to_dict() for p in presets if not p.builtin])
