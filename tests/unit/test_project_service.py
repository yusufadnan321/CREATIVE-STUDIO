import json

import pytest

from creative_studio.core.project import PROJECT_FILE_NAME
from creative_studio.errors import ProjectError
from creative_studio.services.project_service import ProjectService, validate_project_name


@pytest.fixture
def service():
    return ProjectService()


def test_create_makes_folder_layout_and_opens(service, tmp_path):
    events = []
    service.add_listener(lambda: events.append(service.is_dirty))
    folder = service.create(tmp_path / "Projects ✓", "Summer Promo")
    assert folder == tmp_path / "Projects ✓" / "Summer Promo"
    assert (folder / PROJECT_FILE_NAME).is_file()
    assert (folder / "cache").is_dir() and (folder / "exports").is_dir()
    assert service.is_open and not service.is_dirty and service.project.name == "Summer Promo"
    assert events == [False]


def test_create_refuses_existing_project_or_non_empty_folder(service, tmp_path):
    service.create(tmp_path, "A")
    with pytest.raises(ProjectError) as exists:
        service.create(tmp_path, "A")
    assert "already exists" in exists.value.user_message
    (tmp_path / "B").mkdir()
    (tmp_path / "B" / "notes.txt").write_text("keep me")
    with pytest.raises(ProjectError) as not_empty:
        service.create(tmp_path, "B")
    assert "not empty" in not_empty.value.user_message
    assert (tmp_path / "B" / "notes.txt").read_text() == "keep me"


@pytest.mark.parametrize("bad", ["", "   ", "a/b", "what?", "CON", "x" * 200])
def test_invalid_names(bad):
    with pytest.raises(ProjectError):
        validate_project_name(bad)


def test_name_is_trimmed():
    assert validate_project_name("  Café Promo 2026.  ") == "Café Promo 2026"


def test_save_writes_backup_and_reopen(service, tmp_path):
    folder = service.create(tmp_path, "P")
    service.project.categories.append("Food")
    service.mark_dirty()
    assert service.is_dirty
    service.save()
    assert not service.is_dirty
    assert (folder / "project.json.bak").is_file()
    assert not (folder / "project.json.tmp").exists()

    other = ProjectService()
    other.open(folder)                         # folder accepted
    assert other.project.categories == ["Food"]
    other.open(folder / PROJECT_FILE_NAME)     # file accepted too
    assert other.project.id == service.project.id


def test_project_file_is_readable_json_without_secrets(service, tmp_path):
    folder = service.create(tmp_path, "P")
    data = json.loads((folder / PROJECT_FILE_NAME).read_text(encoding="utf-8"))
    assert data["format"] == "creative-studio-project" and data["schema_version"] == 4
    assert data["timeline"]["clips"] == [] and data["timeline"]["overlays"] == [] and data["brand_id"] is None
    text = json.dumps(data).lower()
    assert not any(word in text for word in ("api_key", "password", "token"))


def test_open_missing_and_damaged(service, tmp_path):
    with pytest.raises(ProjectError) as missing:
        service.open(tmp_path / "nothing")
    assert "No project was found" in missing.value.user_message
    folder = service.create(tmp_path, "P")
    service.save()                              # creates .bak
    (folder / PROJECT_FILE_NAME).write_text("{ damaged", encoding="utf-8")
    with pytest.raises(ProjectError) as info:
        ProjectService().open(folder)
    assert "damaged" in info.value.user_message and "backup" in info.value.user_message


def test_open_newer_version_refused(service, tmp_path):
    folder = service.create(tmp_path, "P")
    data = json.loads((folder / PROJECT_FILE_NAME).read_text(encoding="utf-8"))
    data["schema_version"] = 99
    (folder / PROJECT_FILE_NAME).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProjectError) as info:
        ProjectService().open(folder)
    assert "newer version" in info.value.user_message


def test_failed_open_keeps_current_project(service, tmp_path):
    service.create(tmp_path, "Current")
    with pytest.raises(ProjectError):
        service.open(tmp_path / "missing")
    assert service.project.name == "Current"


def test_close(service, tmp_path):
    service.create(tmp_path, "P")
    service.close()
    assert not service.is_open and service.folder is None and service.cache_dir is None
