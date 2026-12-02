"""End-to-end launch check: runs the real application in a separate process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"


@pytest.mark.integration
def test_application_launches_in_smoke_test_mode(isolated_app_home):
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    result = subprocess.run(
        [sys.executable, "-m", "creative_studio", "--smoke-test"],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=180,  # generous: first start after a reboot can be slow (DLL scanning)
    )
    assert result.returncode == 0, result.stderr
    log_file = isolated_app_home / "logs" / "creative_studio.log"
    assert "Smoke test passed" in log_file.read_text(encoding="utf-8")
    assert (isolated_app_home / "settings").is_dir()
    assert (isolated_app_home / "cache").is_dir()


@pytest.mark.integration
def test_version_flag(isolated_app_home):
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    result = subprocess.run(
        [sys.executable, "-m", "creative_studio", "--version"],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0
    assert "Creative Studio" in result.stdout
