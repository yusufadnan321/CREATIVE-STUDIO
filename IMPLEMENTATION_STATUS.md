# Implementation Status

_Last updated: 2026-11-30_

## Current phase

**Phase 1 — Environment integration & app shell: complete.** Awaiting approval to start
Phase 2 (Projects — see `PROJECT_PLAN.md` §7).

## Completed

### Phase 0 — Planning & foundation
| Feature | Module | Tested |
|---|---|---|
| Modular package skeleton (src layout) | `src/creative_studio/*` | — |
| Exception hierarchy with user-safe messages | `errors.py` | ✅ unit |
| Per-user directories, `CREATIVE_STUDIO_HOME` override, custom cache dir | `storage/paths.py` | ✅ unit |
| JSON settings: defaults, atomic save, corrupt-file backup, validation | `storage/settings.py` | ✅ unit |
| Logging: rotating file + console, secret redaction incl. tracebacks | `app/logging_setup.py` | ✅ unit |
| Uncaught-exception hooks (main + threads) with error dialog | `app/exception_hook.py` | ✅ unit |
| Entry point with `--smoke-test`, `--log-level`, `--version` | `app/main.py` | ✅ integration |

### Phase 1 — Environment integration & app shell
| Feature | Module | Tested |
|---|---|---|
| Safe subprocess runner: no shell, no console window, timeout, cancellation, tolerant decoding | `media/process.py` | ✅ unit (real processes) |
| FFmpeg/FFprobe locator: Settings path → `tools\ffmpeg\bin` → PATH → registry PATH → well-known folders; validated with `-version`; FFprobe preferred next to FFmpeg | `media/ffmpeg_locator.py` | ✅ unit + ✅ integration (real FFmpeg 9.1) |
| Encoder detection by real 1-second test encode (libx264, h264_nvenc, h264_qsv, h264_amf), first-line failure reasons, disk cache keyed by FFmpeg fingerprint | `media/encoders.py` | ✅ unit + ✅ integration |
| Background jobs: thread pool (2 workers), progress, cooperative cancel, user-safe errors, bounded history | `services/jobs.py` | ✅ unit |
| Environment service: FFmpeg status + encoder capabilities as a background check; newer checks supersede older | `services/environment.py` | ✅ unit |
| AppContext wiring; settings apply at runtime (log level, cache dir, re-check FFmpeg on path change) | `app/context.py` | ✅ unit |
| Worker-thread → Qt signal bridges | `ui/signals.py` | ✅ via UI tests |
| Settings dialog: FFmpeg/FFprobe pickers + background **Test**, cache folder, log level | `ui/dialogs/settings_dialog.py` | ✅ UI |
| Main window: Preview (centre), Media Library / Properties / Timeline docks — all labelled "Not yet implemented (planned for Phase N)"; View menu toggles + Reset Layout; Tools → Settings, Re-check FFmpeg; FFmpeg status in status bar | `ui/main_window.py`, `ui/panels/placeholder.py`, `ui/widgets/ffmpeg_status.py` | ✅ UI |
| Git repository, pushed to GitHub (`main`) | `.gitignore`, `.gitattributes` | — |

### Test results (executed 2026-11-30)
`.venv\Scripts\python -m pytest` → **80 passed in ~5 s** (unit 60, UI 14, integration 6),
including 2 tests against the real FFmpeg 9.1 installation.
During development one test failed because of a bug in the test's fake runner (the
temp directory name contained the marker word "broken"); the marker was changed and the
full suite re-run.

Real-environment checks:
- `python -m creative_studio --smoke-test` from `C:\` → exit 0 in ~2 s; FFmpeg found via
  the registry PATH (no shell restart needed after winget install).
- Encoder results on this machine: **libx264 works**; `h264_nvenc` fails ("minimum
  required Nvidia driver for nvenc is 610.00", GT 730 is limited to 471.41);
  `h264_qsv` fails ("Error creating a MFX session", Intel iGPU not available);
  `h264_amf` fails (no AMD driver). This matches expectations.
- Screenshot of the main window reviewed: layout and status indicator correct.

### Environment
- Windows 11 Pro 10.0.22621; Python 3.12.6; git 2.47.1
- `.venv`: PySide6-Essentials 6.12.0, pytest 9.2.0, pytest-qt 4.5.0
- FFmpeg 9.1 full build (Gyan.FFmpeg via winget, user-level install; user PATH updated)
- GPU: GeForce GT 730 — no usable hardware encoder (confirmed)

## In progress

Nothing.

## Not yet implemented (intentionally)

Projects, media import, preview, timeline, rendering, text, audio, templates, AI.
The corresponding panels are visibly labelled as placeholders.

## Known limitations

- Encoder detection tests H.264 only; HEVC/AV1 can be added when export presets need them.
- The encoder cache is invalidated when FFmpeg changes, but not when GPU drivers change;
  use **Tools → Re-check FFmpeg and Encoders** after a driver update.
- Window size/dock layout is not yet remembered between sessions.
- Interactive dialogs (file pickers, About) were verified by automated tests and a
  screenshot, not by clicking through manually — see `docs/MANUAL_TESTS.md`.
- Intel Quick Sync may become available if the Intel iGPU is enabled in BIOS
  (optional; not required).

## Next recommended tasks

Phase 2 — Projects (`PROJECT_PLAN.md` §7).
