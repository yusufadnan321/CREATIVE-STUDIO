# Creative Studio

A Windows-first desktop application for turning your own photos, videos and audio into
finished creative outputs — promotional videos, social reels/shorts, product ads,
educational clips and personal projects. Local-first, non-destructive, with optional
AI assistance that you control.

> **Status:** Phase 2 complete. You can create projects, import and organise video,
> image and audio files, and find moved media. Preview, editing and export are
> **not yet implemented** (those panels say so).
> See `IMPLEMENTATION_STATUS.md` and `PROJECT_PLAN.md`.

## Requirements

- Windows 10/11 (64-bit)
- Python 3.12 (3.13 should work; 3.12 is what is tested)
- FFmpeg and FFprobe (64-bit) — see below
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

### Installing FFmpeg

Recommended (user-level install, adds FFmpeg to your PATH):

```powershell
winget install --id Gyan.FFmpeg -e
```

Alternatives:
- Portable: download a 64-bit build from https://www.gyan.dev/ffmpeg/builds/ and extract
  it so that `tools\ffmpeg\bin\ffmpeg.exe` and `ffprobe.exe` exist in the project folder.
- Anywhere else: choose the files in **Tools → Settings** and press **Test FFmpeg**.

The app looks for FFmpeg in this order: Settings → `tools\ffmpeg\bin` → `PATH` →
the current PATH stored in the Windows registry (so a fresh winget install is found
without restarting) → common install folders. The status bar shows the result.

On start-up the app also tests which H.264 encoders actually work (CPU `libx264`,
NVIDIA NVENC, Intel Quick Sync, AMD AMF) with a one-second test encode, and caches the
result. Use **Tools → Re-check FFmpeg and Encoders** after changing drivers.

### Dependencies

| Package | Purpose | File |
|---|---|---|
| PySide6-Essentials 6.12.0 | Desktop UI | `requirements.txt` |
| pytest 9.2.0 | Tests | `requirements-dev.txt` |
| pytest-qt 4.5.0 | UI tests | `requirements-dev.txt` |

`pyproject.toml` holds package metadata and pytest configuration.

## Using projects and media

1. **File → New Project…** — choose a name and location. A project is a folder containing
   `project.json` (references and settings), `cache\` (thumbnails) and `exports\`.
2. **Import Files…**, **Import Folder…** (includes subfolders) or drag files onto the
   Media Library. Supported: MP4, MOV, MKV, AVI, WEBM, M4V, MTS, WMV, FLV, 3GP, MPG ·
   JPG, PNG, WEBP, BMP, TIFF, GIF · MP3, WAV, M4A, AAC, FLAC, OGG, OPUS, WMA — as far as
   the installed FFmpeg can read them. Files that cannot be read are listed afterwards.
3. Browse in **grid** or **list** view; search, filter by type/category, sort, and
   right-click to set categories, relink, show in Explorer or remove.
4. **File → Save** (Ctrl+S). The title shows `*` while there are unsaved changes.

Your files are never copied, moved, changed or deleted. "Remove from Project" only
removes the reference. If a file is moved or renamed, it is marked **MISSING**:
- use **Find Missing…** and pick the folder it is now in (renamed files are recognised
  by content), or right-click → **Relink…** to choose it directly;
- if you move the project folder together with media stored inside it, links are
  repaired automatically when the project is opened.

A warning appears when the drive holding the project has less than 2 GB free
(`low_disk_space_gb` in settings).

## Launch

```powershell
.\.venv\Scripts\Activate.ps1
python -m creative_studio
```

Options:

| Option | Meaning |
|---|---|
| `--log-level DEBUG` | Override the log level for this run |
| `--smoke-test` | Start, show the window, wait for the FFmpeg check, exit (0 = OK, 3 = timeout) |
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
| App cache (encoder test results) | `%LOCALAPPDATA%\CreativeStudio\cache\` — changeable in Tools → Settings |
| Projects | Folders you choose; default `Documents\Creative Studio Projects` |
| Thumbnails and other generated data | `<project>\cache\` — Tools → Clean Project Cache |
| API keys (from Phase 11) | Windows Credential Manager only — never in files |

Set `CREATIVE_STUDIO_HOME` to keep all of the above (except projects) in one folder.
Original media files are never modified.

## Project layout

```
src/creative_studio/   app, core, media, services, ai, storage, templates, ui, resources
tests/                 unit, ui, integration
docs/                  manual test checklist and design notes
tools/                 developer scripts; optional portable FFmpeg in tools\ffmpeg\bin (not committed)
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
- **A file shows "Changed"** — its content differs from when it was imported (edited or
  re-exported). Re-import it, or right-click → Relink… to accept the new version.
- **Thumbnails missing or wrong** — Tools → Clean Project Cache… → Remove all; they are
  recreated automatically.
- **Status bar says "FFmpeg: not available"** — install FFmpeg (above), or set its path
  in Tools → Settings and press **Test FFmpeg**. If you set a path that is wrong, the app
  reports it rather than silently using another FFmpeg; clear the field to auto-detect.
- **Only `libx264 (CPU)` is listed** — normal on PCs without a supported GPU encoder.
  The log (`Help → Open Log Folder`) records why each hardware encoder failed, e.g.
  "minimum required Nvidia driver for nvenc is 610.00" on older NVIDIA cards.
- **`ffmpeg` works in a new terminal but not in an already-open one** — that terminal has
  the old PATH; open a new one. The app itself reads the current PATH from the registry.
