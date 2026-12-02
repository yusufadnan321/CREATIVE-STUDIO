# Implementation Status

_Last updated: 2026-12-02_

## Current phase

**Phase 3 — Preview, trimming & timeline: complete.** Awaiting instructions/approval for
Phase 4 (proposal: Render engine v1 & output profiles — see `PROJECT_PLAN.md` §7).

## Completed

### Phase 0 — Planning & foundation
Package skeleton, settings, logging with secret redaction, error conventions, exception
hooks, entry point (`--smoke-test`, `--log-level`, `--version`), test structure.

### Phase 1 — Environment integration & app shell
FFmpeg/FFprobe locator (incl. registry PATH), encoder detection by test encode (cached),
background `JobManager`, `EnvironmentService`, settings dialog, main window with docks and
FFmpeg status.

### Phase 2 — Media import & management
Minimal projects (new/open/recent/save/close, `project.json` + `.bak`), import of
files/folders/drag-drop, FFprobe inspection, thumbnails in the project cache, grid/list
library with search/filter/sort and categories, remove references, missing/changed
detection with automatic relocation, relink and find-missing, cache cleanup, low-disk
warnings.

### Phase 3 — Preview, trimming & timeline
| Feature | Module | Tested |
|---|---|---|
| Timeline model: ordered clips (media id + source range), derived positions, lookup by time, range clamping (min 0.1 s, inside the file), image durations (default 3 s), validation | `core/timeline.py` | ✅ unit |
| Undo/redo: `AddClips`, `RemoveClips`, `MoveClip`, `SetClipRange` commands; `UndoStack` (linear, limit 200, failed commands not recorded) | `core/commands.py` | ✅ unit |
| Project format v2: timeline saved in `project.json`; v1 projects migrated automatically; clips pointing to unknown media rejected as damaged | `core/project.py` | ✅ unit |
| Timeline service: add whole media / add a range / insert at index, move, remove, trim, undo/redo with descriptive names, dirty flag, history reset on project switch, purge clips of removed media | `services/timeline_service.py` | ✅ unit |
| Preview decoding: `ffmpeg` streams frames scaled to the preview size (raw RGB pipe, bounded queue); single-frame grabs for pause/scrub/images; sound via `ffplay -nodisp`; all processes killed on stop | `media/preview.py` | ✅ unit (arguments) + ✅ integration (real decoding, stop/kill, rotated clip, images, ffplay start/stop) |
| Playback engine: play/pause/seek/frame-step, wall-clock timing with frame dropping, seamless cuts (next clip's decoder started 1 s early), audio restarted per clip, latest-request-wins still grabber with cache, missing media handled, end of playback | `services/playback.py`, `services/playlist.py`, `services/still_grabber.py` | ✅ unit (fake clock/backend) + ✅ integration (real two-clip timeline played across the cut) |
| Preview panel: Source/Timeline modes, transport (start/prev frame/play/next frame/end), scrub bar with In/Out band and cut markers, time display, volume/mute, preview size 360/540/720p (saved), In/Out buttons and fields, Play In→Out, image duration, Add to Timeline, edit an existing clip (Update Clip / Add as New Clip), clear messages (no project, no FFmpeg, missing media, audio-only) | `ui/panels/preview_panel.py`, `ui/widgets/video_view.py`, `ui/widgets/scrub_bar.py`, `ui/widgets/transport_bar.py`, `ui/widgets/trim_controls.py` | ✅ UI |
| Timeline panel: clips drawn to scale with thumbnails/names/durations, ruler, playhead (follows playback, click/drag to seek), selection (Ctrl+click), drag to reorder, drop from library at a position, double-click/Enter to edit, Delete to remove, Move ◀/▶ buttons (Alt+←/→), context menu, zoom + Fit, totals | `ui/panels/timeline_panel.py`, `ui/widgets/timeline_view.py` | ✅ UI |
| Main window: Edit menu (Undo/Redo with action names, Add Selected Media to Timeline Ctrl+T, Play/Pause), library → preview selection, library drag source, removing library items used on the timeline asks and removes their clips | `ui/main_window.py`, `ui/panels/media_library_panel.py`, `ui/models/media_model.py` | ✅ UI |
| Settings: `preview_height` (360/540/720), `preview_volume` | `storage/settings.py` | ✅ unit |

### Test results (executed 2026-12-02)
`.venv\Scripts\python -m pytest` → **280 passed in ~22 s**
(unit 204, UI 43, integration 33). `python -m creative_studio --smoke-test` → exit code 0.

Real-environment checks (actual app, real FFmpeg 9.1, scripted, screenshots reviewed):
- 1080p 30 fps H.264 source previewed **in the app at 29 fps (540p and 720p preview
  sizes)**, app process ~24 % of one core including painting; decoding runs in the
  separate `ffmpeg` process. (Engine alone, without painting: ~29 fps at 360/540/720p,
  ~1–2 % of a core.)
- Paused seek in 1080p footage: ~0.3 s to show the exact frame.
- A three-clip timeline (trimmed 1080p clip, photo, portrait phone clip) played across
  both cuts; one decoder process while playing, none after pause; portrait clip shown
  upright (304×540 at 540p).
- Trim → Add → reorder → undo → save → close → reopen restored the exact clip order and
  ranges; no `ffmpeg`/`ffplay` processes left after exit; original files unchanged.
- `ffplay` audio: process start/stop verified at volume 0. **Audible sound and A/V sync
  were not judged by ear** (automated session) — see manual check 3.4.

Issues found and fixed during this phase:
- Phase 0/1 docs claimed `PySide6-Essentials` contains QtMultimedia; it does not. The
  preview was built on FFmpeg instead (no new dependency) and the docs corrected.
- `ffplay` writes a status line continuously; an unread stderr pipe could fill up and
  stall audio → stderr discarded, `-nostats` added. Same protection for the frame stream.
- Single-frame decode retry could loop many times near the end of a file → bounded to
  one retry.
- Timeline clip labels were hard to read over thumbnails → dark backing added.
- Scrub-bar key handling was unreachable (the panel's shortcuts take precedence) → removed.
- Three new test assertions were too loose or had wrong expectations (an `or` that could
  never fail, frame-timing tolerance, cache count) → corrected; no product bug behind them.

## In progress

Nothing.

## Not yet implemented (intentionally)

Rendering/export, output profiles (9:16 etc.) and Project Settings (Phase 4); text,
transitions, Properties panel (Phase 5); audio tracks and mixing (Phase 6); proxies
(Phase 7); templates, AI and the later phases.

## Known limitations

- **Preview sound** comes from a separate `ffplay` process per clip: it starts ~0.2–0.3 s
  after Play and at each cut, and volume changes restart it. Preview only — the export
  pipeline (Phase 4) does not depend on it. No `ffplay` → silent preview with a tooltip.
- **Preview is not frame-exact during playback** (frames are shown when due, late frames
  are skipped). Paused frames and frame-stepping are exact.
- Very heavy footage (4K, HEVC, high bit rate) may preview with dropped frames on the
  reference PC; use a lower preview size. Proxies are planned (Phase 7).
- The timeline has a **single video track**; audio files can be previewed but not placed
  (audio tracks: Phase 6). No gaps, overlaps, transitions or split/razor tool yet.
- Trimming is done in the preview (In/Out); clip edges cannot be dragged on the timeline yet.
- Undo/redo covers **timeline edits only**, for the current session; library actions
  (import, remove, categories, relink) are not undoable. Removing library media that the
  timeline uses removes those clips without undo (the user is warned first).
- Images are shown letterboxed in the preview; how they fill the output frame is decided
  by the output profile in Phase 4.
- HEIC/HEIF photos are not supported; the same project opened in two windows is not
  detected; window layout is not remembered (unchanged from Phase 2).
- Code size: `ui/panels/preview_panel.py` (~590 lines) and `ui/panels/media_library_panel.py`
  (~540, Phase 2) are above the ~400-line guideline. Layout was already moved into
  `TransportBar`/`TrimControls` and the playback engine split into three modules; further
  splitting (e.g. a separate trim-state class) is a candidate when these panels next grow.

## Next recommended tasks

Phase 4 — Render engine v1 & output profiles (`PROJECT_PLAN.md` §7), after user
instructions/approval.
