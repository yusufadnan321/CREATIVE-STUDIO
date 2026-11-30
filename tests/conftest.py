"""Shared test fixtures.

Every test runs with ``CREATIVE_STUDIO_HOME`` pointing at a temporary directory, so
tests never touch the real user settings, logs or caches.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from creative_studio.storage.paths import HOME_ENV_VAR, AppPaths


@pytest.fixture(autouse=True)
def isolated_app_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # A space and non-ASCII characters mirror real Windows paths (the repo itself has a space).
    home = tmp_path / "app home ✓"
    monkeypatch.setenv(HOME_ENV_VAR, str(home))
    return home


@pytest.fixture
def app_paths(isolated_app_home: Path) -> AppPaths:
    return AppPaths.under(isolated_app_home)


@pytest.fixture(autouse=True)
def _restore_root_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)
