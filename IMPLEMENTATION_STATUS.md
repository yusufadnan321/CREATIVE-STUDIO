# Implementation Status

_Last updated: 2026-12-02_

## Current phase

**Phase 2 — Media import & management: complete.** Awaiting instructions/approval for
Phase 3 (proposal: Preview & trimming — see `PROJECT_PLAN.md` §7).

## Completed

### Phase 0 — Planning & foundation
Package skeleton, settings, logging with secret redaction, error conventions, exception
hooks, entry point (`--smoke-test`, `--log-level`, `--version`), test structure.

### Phase 1 — Environment integration & app shell
FFmpeg/FFprobe locator (incl. registry PATH), encoder detection by test encode (cached),
background `JobManager`, `EnvironmentService`, settings dialog, main window with docks and
FFmpeg status.

### Phase 2 — Media import & management
| Feature | Module | Tested |
|---|---|---|
| Media reference model (type, info, absolute + relative path, fingerprint, category, thumbnail) | `core/media.py` | ✅ unit |
| Project model, `project.json` with format marker + schema version, migration hook, clear errors for damaged/newer files | `core/project.py` | ✅ unit |
| Search / type / category / problems filters; sort by name, date, size, duration, type, resolution | `core/media_query.py` | ✅ unit |
| FFprobe inspection: video/image/audio classification, MP3 cover art ignored, rotation-aware display size, NTSC fps, N/A handling | `media/probe.py` | ✅ unit + ✅ integration (10 real formats) |
| Fingerprint (size + SHA-1 of first/last 1 MiB) | `media/fingerprint.py` | ✅ unit |
| Thumbnails: video frame at 10 % (≤3 s), images scaled, audio waveform; atomic write; retry at 0 s | `media/thumbnails.py` | ✅ unit + ✅ integration |
| Disk-space check and size formatting | `storage/disk_space.py` | ✅ unit |
| Projects: create (name validation incl. Windows reserved names), open (folder or file), save (atomic, `.bak` copy), close, dirty tracking | `services/project_service.py` | ✅ unit |
| Media library service: import files/folders (recursive), duplicate detection, per-file failure reports, cancel with partial result, project-switch guard; remove references; categories; status check (OK / missing / changed) with automatic relocation via relative path; relink one file (with confirmation when content differs); find missing in a folder (matches renamed files by fingerprint); cache usage and cleanup | `services/media_library.py` | ✅ unit + ✅ integration |
| Recent projects; low-disk threshold setting | `app/context.py`, `storage/settings.py` | ✅ unit / UI |
| Media Library panel: no-project / empty / grid / list pages; thumbnails with MISSING/CHANGED badges; detail columns (name, status, type, duration, resolution, fps, size, category); search, filters, sort, header-click sort; multi-select; context menu (category, relink, re-check, show in Explorer, copy path, remove); Delete key; drag & drop import; Find Missing…; footer totals | `ui/panels/media_library_panel.py`, `ui/models/media_model.py`, `ui/formatting.py` | ✅ UI |
| Main window: File → New/Open/Open Recent/Save/Close/Import; Tools → Re-check Media, Clean Project Cache; title with `*` for unsaved; unsaved-changes prompt (also on exit); job progress + Cancel in status bar; low-disk indicator | `ui/main_window.py`, `ui/widgets/job_progress.py`, `ui/dialogs/new_project_dialog.py` | ✅ UI |

### Test results (executed 2026-12-02)
`.venv\Scripts\python -m pytest` → **200 passed in ~13 s**
(unit 148, UI 31, integration 21 — the integration tests generated real MP4, MOV, MKV,
AVI, JPG, PNG, WEBP, MP3, WAV and a rotated phone-style MP4 with FFmpeg 9.1 and
probed, thumbnailed and imported them; originals verified byte-identical afterwards).

Issues found and fixed during testing:
- "Find missing" reported relinked items under their *new* filename; now reports the
  original name (real bug).
- Two test assertions checked the technical message instead of the user message (test bugs).
- At the start of this phase, one Phase 1 run took 63 s with 1 failure (launch test hit
  its 60 s timeout); immediately re-run: 80/80 passed in 5 s. Most likely a cold start
  after reboot (Defender scanning Qt DLLs). Timeout raised to 180 s.

Real-environment checks:
- Demo project created and a folder of real media imported through the actual UI code
  path; a moved file was flagged MISSING; screenshots of grid and list views reviewed.
  The list's Status column was cut off at the default width → moved next to Name.

## In progress

Nothing.

## Not yet implemented (intentionally)

Preview/playback, trimming, timeline, rendering, text, audio mixing, templates, AI,
output profiles and a Project Settings dialog (moved to Phase 3).

## Known limitations

- **Media format support** depends on the installed FFmpeg. HEIC/HEIF photos are not in the
  import filter (FFmpeg reads them as multi-tile streams; not verified). Unrecognised files
  are reported individually as "not a supported or readable media file".
- The library view is rebuilt after each imported file; with many hundreds of items the
  scroll position may jump during a large import.
- Thumbnail generation is sequential (one FFmpeg process at a time) to keep the 4-core CPU
  responsive; ~0.1–0.5 s per file.
- Missing-file detection runs when a project is opened or on **Tools → Re-check Media
  Files**, not continuously.
- Categories: one category per item; no tags, no category rename yet (delete + reassign).
- The same project opened in two app windows at once is not detected.
- Undo/redo for library actions is not available yet (planned with the timeline, Phase 4).
- Window size/layout is not remembered between sessions.

## Next recommended tasks

Phase 3 — Preview & trimming (`PROJECT_PLAN.md` §7), after user instructions/approval.
