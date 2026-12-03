# Changelog

All notable changes are recorded here, grouped by phase.

## Phase 4 — Video editing & rendering engine (2026-12-03)

### Added
- `core/output.py`: `OutputProfile` (size, frame rate, Fit/Fill), presets,
  `ProjectSettings` (output profile, default image duration).
- Transitions: `Clip.transition` / `transition_duration` (cut, crossfade),
  `Timeline.overlap()` / `positions()`, `SetTransition` command,
  `TimelineService.set_transition()` / `positions()` / `timeline_copy()`.
- `media/render.py`: render plan, filter-graph and argument builders, quality presets
  (Draft/Standard/High/Preview), encoder choice and per-encoder arguments, progress
  parser, cancellable FFmpeg runner.
- `services/render_service.py`: export and preview render jobs, working folder,
  disk-space check, FFprobe verification, safe delivery, overwrite protection.
- `ProjectService.update_settings()`; `AppContext.render`; `errors.RenderError`.
- UI: `ui/render_controller.py`, `ui/dialogs/project_settings_dialog.py`,
  `ui/dialogs/export_dialog.py`; File menu: Project Settings…, Export Video… (Ctrl+E),
  Preview Render (Ctrl+Shift+E), Cancel Render; transition controls and context-menu
  items in the timeline; crossfade markers on the timeline.
- Tests: `test_output_and_transitions`, `test_render`, `test_render_service`,
  `test_render_real` (real end-to-end renders verified with FFprobe), `test_render_ui`;
  transition tests in `test_timeline_service`. Total 345 tests.
- `docs/MANUAL_TESTS.md`: Phase 4 checklist.

### Changed
- Project format **schema version 3** (adds `settings` and clip transitions); v1/v2
  projects are migrated on open. Older app versions refuse v3 projects with a clear
  "newer version" message.
- Timeline duration and clip positions account for crossfade overlaps (timeline view,
  preview playlist, playback prefetch).
- Photos added to the timeline use the project's default image duration.
- Closing the app, opening/creating/closing a project while a render runs asks first
  and cancels the render.

### Decisions
- One FFmpeg pass with a generated filter graph (file), frame-exact durations, common
  time base; render into the project cache, verify with FFprobe, then move — see
  `PROJECT_RULES.md` §3.9–3.10.
- libx264 is always the default; hardware encoders are offered only after a successful
  test encode and are never chosen automatically.
- The preview monitor shows crossfades as cuts (lightweight preview); Preview Render
  gives the exact result.

### Dependencies
- None added.

## Phase 3 — Preview, trimming & timeline (2026-12-02)

### Added
- `core/timeline.py` (clips, timeline, range rules), `core/commands.py` (undo/redo
  commands, `UndoStack`).
- `media/preview.py`: FFmpeg frame streaming and single-frame decoding scaled to the
  preview size; `ffplay` audio; `FFmpegPreviewBackend`.
- `services/playback.py` (playback engine: timing, prefetch at cuts),
  `services/playlist.py` (segments), `services/still_grabber.py` (single-frame decoding
  with cache); `services/timeline_service.py` (undoable timeline edits).
- UI: `ui/panels/preview_panel.py` (Source/Timeline preview, In/Out trimming, image
  durations, add/update clips), `ui/panels/timeline_panel.py`,
  `ui/widgets/timeline_view.py`, `ui/widgets/video_view.py`, `ui/widgets/scrub_bar.py`,
  `ui/widgets/transport_bar.py`, `ui/widgets/trim_controls.py`;
  Edit menu with Undo/Redo and Add Selected Media to Timeline; `TimelineSignals`.
- `errors.EditError`; `ui.formatting.format_timecode`.
- Settings: `preview_height` (360/540/720, default 540), `preview_volume` (default 80);
  `AppContext.save_preferences()`.
- Tests: `test_timeline`, `test_timeline_service`, `test_playback`, `test_preview_args`,
  `test_preview_real`, `test_editing_workspace`; `FakePreviewBackend` in `conftest.py`.
  Total 280 tests.
- `docs/MANUAL_TESTS.md`: Phase 3 checklist.

### Changed
- Project format **schema version 2** (adds `timeline`); version 1 projects are migrated
  on open. Older app versions will refuse v2 projects with a clear "newer version" message.
- `AppContext`: adds `timeline` (TimelineService) and `preview_backend`.
- Media Library: selecting an item previews it; items can be dragged onto the timeline;
  right-click → Add to Timeline; removing items used on the timeline asks and removes
  their clips.
- Main window: real Preview (centre) and Timeline (bottom dock); Properties placeholder
  now says Phase 5.
- `PROJECT_PLAN.md`: roadmap re-numbered — Phase 3 is "Preview, trimming & timeline"
  (former phases 3 and 4 combined, per the user's brief); output profiles and Project
  Settings moved to Phase 4 with rendering; later phases each move one number earlier
  (Text & transitions = 5 … Extensions = 14). Package docstrings updated.

### Decisions
- **Preview without Qt Multimedia.** `PySide6-Essentials` does not include QtMultimedia
  (the Phase 0 plan was wrong about this); adding `PySide6-Addons` would be a large extra
  dependency. The preview instead uses FFmpeg (frames scaled at decode time, streamed over
  a pipe) and `ffplay` for sound — no new dependency, every FFmpeg format supported,
  light on the reference CPU. Trade-off: sound starts ~0.2–0.3 s late at Play and at cuts.
- Timeline clips reference media by id and store only the source range; timeline
  positions are derived from order, so reordering can never create gaps or overlaps.
- Undo history is per session and covers timeline edits.

### Dependencies
- No new Python packages. Uses `ffplay.exe` from the existing FFmpeg install (optional).

## Phase 2 — Media import & management (2026-12-02)

### Added
- `core/media.py`, `core/project.py`, `core/media_query.py`: media reference model,
  project model with versioned JSON format, search/filter/sort.
- `media/probe.py`, `media/fingerprint.py`, `media/thumbnails.py`: FFprobe inspection,
  file fingerprints, thumbnail generation (video frame / image / audio waveform).
- `storage/disk_space.py`: free-space checks.
- `services/project_service.py`: create/open/save/close projects (atomic save + `.bak`).
- `services/media_library.py`: import, organise, status check, relink, find missing,
  cache cleanup.
- UI: `ui/panels/media_library_panel.py`, `ui/models/media_model.py`, `ui/formatting.py`,
  `ui/dialogs/new_project_dialog.py`, `ui/widgets/job_progress.py`.
- `errors.ProjectError`, `errors.MediaError`; `JobManager.cancel_tag()`.
- Settings: `low_disk_space_gb` (default 2.0); `push_recent()` helper.
- Tests: `test_core_media`, `test_probe`, `test_media_files`, `test_project_service`,
  `test_media_library`, `test_media_library_panel`, `test_media_real`; real sample media
  generated by FFmpeg in `conftest.py`. Total 200 tests.
- `docs/MANUAL_TESTS.md`: Phase 2 checklist.

### Changed
- `ui/main_window.py`: File menu project actions, Tools → Re-check Media / Clean Project
  Cache, project title with unsaved marker, unsaved-changes prompts, status-bar job progress
  and low-disk warning; real Media Library dock; placeholder phase numbers updated.
- `app/context.py`: adds `ProjectService`, `MediaLibraryService`, recent projects.
- `services/jobs.py`: a job that returns after being cancelled keeps its partial result.
- `tests/integration/test_launch.py`: timeout 60 → 180 s (cold-start flake).
- `PROJECT_PLAN.md`: roadmap re-numbered — Phase 2 is now "Media import & management"
  (includes the minimal project system); output profiles moved to Phase 3; phases 4–15
  shifted down by one.

### Scope decision
- The user's Phase 2 brief required saving media references in a project file and using a
  project cache, so a minimal project system (new/open/recent/save/close) was implemented
  in this phase. Project settings and output profiles were deferred to Phase 3.

### Dependencies
- No new Python packages.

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
