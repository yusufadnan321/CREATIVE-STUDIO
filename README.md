# Creative Studio

A Windows-first desktop application for turning your own photos, videos and audio into
finished creative outputs — promotional videos, social reels/shorts, product ads,
educational clips and personal projects. Local-first, non-destructive, with optional
AI assistance that you control.

> **Status:** Phase 0 (foundation) complete. The application launches and shows its
> main window; media and editing features are **not yet implemented**.
> See `IMPLEMENTATION_STATUS.md` and `PROJECT_PLAN.md`.

## Requirements

- Windows 10/11 (64-bit)
- Python 3.12 (3.13 should work; 3.12 is what is tested)
- FFmpeg and FFprobe — not needed yet; required from Phase 1/3 for media features
- ~300 MB disk for the virtual environment, plus space for caches and exports

GPU acceleration is optional and will be detected automatically. CPU rendering always works.

## Setup

Run in PowerShell from the project folder (the path contains a space, so keep the quotes):

```powershell
cd "d:\video editing"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt     # runtime + test dependencies
pip install -e . --no-deps              # makes `creative_studio` importable anywhere
```

Runtime only (no test tools): `pip install -r requirements.txt` instead of
`requirements-dev.txt`.

### Dependencies

| Package | Purpose | File |
|---|---|---|
| PySide6-Essentials 6.12.0 | Desktop UI | `requirements.txt` |
| pytest 9.2.0 | Tests | `requirements-dev.txt` |
| pytest-qt 4.5.0 | UI tests | `requirements-dev.txt` |

`pyproject.toml` holds package metadata and pytest configuration.

## Launch

```powershell
.\.venv\Scripts\Activate.ps1
python -m creative_studio
```

Options:

| Option | Meaning |
|---|---|
| `--log-level DEBUG` | Override the log level for this run |
| `--smoke-test` | Start, show the window, exit immediately (exit code 0 = OK) |
| `--version` | Print the version |

## Tests

```powershell
.\.venv\Scripts\python -m pytest              # everything
.\.venv\Scripts\python -m pytest tests\unit   # fast unit tests only
.\.venv\Scripts\python -m pytest -m "not integration"
```

Tests never touch your real settings or logs: each test uses a temporary
`CREATIVE_STUDIO_HOME`. Manual checks are listed in `docs/MANUAL_TESTS.md`.

## Where data is stored

| What | Location |
|---|---|
| Settings | `%APPDATA%\CreativeStudio\settings.json` |
| Logs | `%LOCALAPPDATA%\CreativeStudio\logs\creative_studio.log` (rotated, 5 × 1 MB) |
| Caches (thumbnails, proxies, temp) | `%LOCALAPPDATA%\CreativeStudio\cache\` — changeable in settings |
| Projects and exports | Folders you choose (from Phase 2) |
| API keys (from Phase 11) | Windows Credential Manager only — never in files |

Set `CREATIVE_STUDIO_HOME` to keep all of the above (except projects) in one folder.
Original media files are never modified.

## Project layout

```
src/creative_studio/   app, core, media, services, ai, storage, templates, ui, resources
tests/                 unit, ui, integration
docs/                  manual test checklist and design notes
tools/                 developer scripts (optional portable FFmpeg from Phase 1)
```

## Troubleshooting

- **`Activate.ps1` cannot be loaded** — run
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or call
  `.\.venv\Scripts\python.exe` directly without activating.
- **`No module named creative_studio`** — run `pip install -e . --no-deps` inside the venv.
- **Qt platform plugin "windows" errors** — do not install `opencv-python` (non-headless)
  or a second Qt binding in the same environment.
- **App does not start / closes immediately** — check the log file (location above);
  run with `--log-level DEBUG`.
- **Settings seem reset** — a corrupt settings file is renamed to
  `settings.json.corrupt-<timestamp>` and defaults are used; the log says why.
- **`ffmpeg` not found** (from Phase 1) — install FFmpeg (`winget install Gyan.FFmpeg`, or
  a portable build from https://www.gyan.dev/ffmpeg/builds/) and/or set its path in Settings.
