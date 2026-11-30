# Changelog

All notable changes are recorded here, grouped by phase.

## Phase 1 — Environment integration & app shell (2026-11-30)

### Added
- `media/process.py`: subprocess runner (argument lists only, `CREATE_NO_WINDOW`,
  timeout, cancellation, UTF-8 decoding with replacement).
- `media/ffmpeg_locator.py`: FFmpeg/FFprobe discovery and validation. Also reads the
  current PATH from the Windows registry so FFmpeg installed while the app (or the
  editor) is running is found without a restart.
- `media/encoders.py`: encoder listing, real test encodes, readable failure reasons,
  capability cache (`<cache>\encoder_capabilities.json`).
- `services/jobs.py`: `JobManager` background job framework.
- `services/environment.py`: FFmpeg/encoder status service.
- `app/context.py`: `AppContext` service wiring and runtime settings application.
- `ui/signals.py`, `ui/dialogs/settings_dialog.py`, `ui/panels/placeholder.py`,
  `ui/widgets/ffmpeg_status.py`.
- `errors.OperationCancelled`.
- Tests: `test_process`, `test_ffmpeg_locator`, `test_encoders`, `test_jobs`,
  `test_environment`, `test_context`, `test_settings_dialog`, `test_ffmpeg_real`;
  shared fakes in `tests/conftest.py`. Total 80 tests.
- `.gitattributes` (consistent line endings).

### Changed
- `ui/main_window.py`: now takes an `AppContext`; adds View/Tools menus, placeholder
  docks, FFmpeg status indicator.
- `app/main.py`: builds `AppContext`; `--smoke-test` now waits for the start-up FFmpeg
  check (exit code 3 on a 120 s timeout); services shut down cleanly on exit.
- `pyproject.toml`: `tests` added to pytest `pythonpath` (shared test helpers).
- `PROJECT_PLAN.md`: hardware table updated with confirmed encoder results; Phase 2 plan.

### System changes
- Installed FFmpeg 9.1 full build with `winget install Gyan.FFmpeg` (approved by user);
  winget added its `bin` folder to the user PATH.
- Git repository initialised; Phase 0 pushed to
  https://github.com/yusufadnan321/CREATIVE-STUDIO (`main`).

### Dependencies
- No new Python packages.

## Phase 0 — Planning & foundation (2026-11-30)

### Added — documentation
- `PROJECT_PLAN.md`: vision, architecture, technology choices, folder structure,
  roadmap, Phase 1 plan.
- `PROJECT_RULES.md`: product, hardware, security, process and coding rules;
  §7 error-handling conventions; logging conventions.
- `IMPLEMENTATION_STATUS.md`, `README.md`, `docs/MANUAL_TESTS.md`.

### Added — code
- Package skeleton under `src/creative_studio/` (`app`, `core`, `media`, `services`,
  `ai`, `ai/adapters`, `storage`, `templates`, `ui/{dialogs,panels,widgets}`,
  `resources`). Empty layers contain only a docstring stating which phase fills them.
- `errors.py`: `CreativeStudioError` hierarchy with separate `user_message`.
- `storage/paths.py`: per-user directories, `CREATIVE_STUDIO_HOME` override.
- `storage/settings.py`: `AppSettings` + `SettingsStore` (atomic save, corrupt-file
  backup, validation). Contains no secret fields by design.
- `app/logging_setup.py`: rotating log file, secret-redacting formatter,
  `register_secret()`.
- `app/exception_hook.py`: global and thread exception hooks.
- `app/main.py`, `__main__.py`: bootstrap and CLI (`--smoke-test`, `--log-level`,
  `--version`).
- `ui/main_window.py`: minimal main window.
- Tests: `tests/unit`, `tests/ui`, `tests/integration`, shared `conftest.py` isolating
  all tests from real user directories. 26 tests.

### Added — dependencies
- `PySide6-Essentials 6.12.0` — UI toolkit (smaller than full PySide6; includes
  QtWidgets and QtMultimedia).
- `pytest 9.2.0`, `pytest-qt 4.5.0` — test framework and Qt test helpers (dev only).
- Deliberately **not** added yet: `keyring` (Phase 11), `opencv-python-headless`
  (Phase 12), `httpx` (Phase 11).

### Decisions
- PySide6-Essentials instead of full PySide6.
- `opencv-python-headless` (when needed) instead of `opencv-python`, to avoid Qt plugin
  conflicts.
- Text overlays will be rendered with Qt into PNG overlays rather than FFmpeg
  `drawtext`, for reliable complex-script shaping.
- The JSON edit recipe is the single source of truth; AI proposals are diffs to it.
- GT 730 treated as having no usable hardware encoder; runtime detection decides.
- Roadmap: foundation work moved into Phase 0 (per user instruction); Phase 1 re-scoped
  to "Environment integration & app shell".

### System changes
- Created `.venv` in the project folder. No system-wide installs, no PATH changes.
- First launch created `%APPDATA%\CreativeStudio` and `%LOCALAPPDATA%\CreativeStudio\{logs,cache}`.
