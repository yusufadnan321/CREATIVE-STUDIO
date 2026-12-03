# Implementation Status

_Last updated: 2026-12-03_

## Current phase

**Phase 4 — Video editing & rendering engine: complete.** Awaiting instructions/approval
for Phase 5 (proposal: Text overlays, more transitions & Properties panel — see
`PROJECT_PLAN.md` §7).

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

Phase 3 real-environment checks (actual app, real FFmpeg 9.1, scripted, screenshots reviewed):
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

Issues found and fixed during Phase 3:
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

### Phase 4 — Video editing & rendering engine
| Feature | Module | Tested |
|---|---|---|
| Output profile: frame size (even, 16–7680), frame rate (1–120, fractional allowed), Fit (bars) / Fill (crop), orientation, presets (9:16, 16:9 1080p/720p, 1:1, 4:5, 9:16 720p), scaled copy for previews; project settings incl. default image duration; damaged values clamped | `core/output.py` | ✅ unit |
| Transitions: per clip "cut" or "crossfade" into the next clip with a length (0.1–5 s, never more than half of either clip); timeline positions/duration account for overlaps; undoable `SetTransition` (several clips = one step) | `core/timeline.py`, `core/commands.py`, `services/timeline_service.py` | ✅ unit + UI |
| Project format **v3**: `settings` (output profile, image duration) and clip transitions; v1/v2 projects migrated on open | `core/project.py` | ✅ unit |
| Render plan: clips → frame-exact durations/overlaps, trim points, images, audio presence; empty timeline, missing originals and audio-only media refused with clear messages | `media/render.py` (`build_plan`) | ✅ unit |
| FFmpeg filter graph: per clip `fps` → scale + pad (Fit) or scale + crop (Fill) → `setsar`, `yuv420p`, limited (TV) range → exact length (`tpad`/`trim`) → common time base; audio resampled to 48 kHz stereo and padded, silence (`anullsrc`) for photos/silent clips; joins with `concat` (cut) or `xfade` + `acrossfade` (crossfade) | `media/render.py` (`build_filter_graph`) | ✅ unit + ✅ integration |
| Safe command: argument list, `file:` prefix on every path, images read with `-pattern_type none`, filter graph (numbers and labels only) passed as a file (`-/filter_complex`, or `-filter_complex_script` for FFmpeg < 7), H.264 + AAC MP4, `+faststart`, `-progress pipe:1` | `media/render.py` (`build_args`) | ✅ unit |
| Encoders: libx264 by default; NVENC/QSV/AMF only when detected as working (otherwise libx264 is used); quality presets Draft/Standard/High + Preview | `media/render.py` | ✅ unit (hardware paths not executable on this PC) |
| Runner: background reader for progress, cancellation kills FFmpeg within ~0.2 s, stall watchdog (5 min), FFmpeg messages to a log file, first error lines shown to the user, FFmpeg at below-normal priority | `media/render.py` (`run_render`) | ✅ unit (fake process) + ✅ integration |
| Render service: one render at a time as a background job; plan from a snapshot (editing during a render is safe); working files in `<project>/cache/render_tmp/<job>/`; free-space check; output verified with FFprobe (duration ± max(0.5 s, 2 frames), frame size, video stream) then moved into place (copy + atomic replace across drives); never overwrites without approval; never writes over original media; failed/cancelled renders leave no files; preview render (≤540p, ultrafast) into `<project>/cache/previews/preview.mp4` | `services/render_service.py` | ✅ unit (fake runner) + ✅ integration (real FFmpeg) |
| UI: File → Project Settings…, Export Video… (Ctrl+E), Preview Render (Ctrl+Shift+E), Cancel Render; Project Settings and Export dialogs; overwrite confirmation; result dialog (Play / Show Folder); errors with the FFmpeg reason; actions disabled while rendering; closing/switching projects during a render asks first; transition combo + length in the timeline toolbar and context menu; crossfade overlaps drawn on the timeline | `ui/render_controller.py`, `ui/dialogs/project_settings_dialog.py`, `ui/dialogs/export_dialog.py`, `ui/main_window.py`, `ui/panels/timeline_panel.py`, `ui/widgets/timeline_view.py` | ✅ UI |

### Test results (executed 2026-12-03)
`.venv\Scripts\python -m pytest` → **345 passed in ~31 s**
(unit 253, UI 54, integration 38). `python -m creative_studio --smoke-test` → exit code 0.

The integration tests render a real test project — trimmed video with sound → crossfade →
JPEG photo → cut → phone video stored with 90° rotation and no sound → crossfade → PNG
photo — as vertical (Fit, 30 fps) and horizontal (Fill, 25 fps) MP4s, then check with
FFprobe (H.264 `yuv420p`, AAC 48 kHz stereo, exact size/frame rate, length = clips minus
crossfades), decode every frame with `-xerror` (no errors), sample a frame inside a
crossfade, and check that the originals are byte-identical afterwards. Also: preview
render size, cancelling a real long render (no output, no working files), and a damaged
input failing with FFmpeg's reason.

Real-environment checks (actual app, real FFmpeg 9.1 on the reference-class PC, scripted
through the real menus/dialogs; screenshots and frame sheets reviewed):
- 4-clip timeline (1080p clip trimmed 1–5 s → 0.8 s crossfade → photo 2.5 s → 0.5 s
  crossfade → 1080×1920 phone clip trimmed 0.5–4 s → cut → 1080p clip 5–7 s), 10.7 s:
  - **1080×1920 30 fps, Standard: rendered in 13 s** (≈1.2× real time), 6.1 MB,
    FFprobe: h264 yuv420p 1080×1920 30/1, aac 48 kHz stereo, 10.700 s.
  - **1920×1080 25 fps Fill, High: 17 s**, 10.3 MB, 10.720 s (frame rounding at 25 fps).
  - Preview render 960×540: 3.4 s, opened via the system player hook.
- UI stayed responsive during rendering: a 20 ms UI timer never waited more than
  ~125 ms (that includes taking screenshots during the render).
- Exporting again to an existing file asked first; answering No started nothing and
  left the file untouched.
- Cancel during a long High-quality render: stopped in 0.7 s, no output file, no working
  files, status "Render cancelled — no file was written".
- Frame sheets show Fit bars / Fill crop, both crossfades blending, the photo and the
  portrait clip correctly placed.
- No `ffmpeg` processes left after exit; all original files byte-identical (SHA-256).
- Not verified by the assistant: watching/listening to the exports in a media player
  (manual checks 4.6–4.7), hardware encoders (none work on this PC).

Issues found and fixed during Phase 4:
- A crossfade *after a cut* failed: `concat` outputs a different time base than the clip
  chains and `xfade` refuses mismatched inputs → every clip is put on a common time base
  (`settb=AVTB`). Found by the integration test, not by the first manual prototype.
- JPEG photos made the output "full range" (`yuvj420p`), which some players show with
  wrong brightness → output is converted to standard limited range.
- Python's `round()` rounds halves to even, giving surprising frame counts → half-up
  rounding for durations.
- A UI-test helper reported the full export size for a preview render; one test
  assertion was vacuous (`or True`) → both corrected; no product bug behind them.

## In progress

Nothing.

## Not yet implemented (intentionally)

Text and logo overlays, transition types beyond cut/crossfade, fades from/to black,
Properties panel (Phase 5); audio tracks, music, voice-over and mixing (Phase 6);
proxies, render queue (Phase 7); templates, AI and the later phases.

## Known limitations

- **The preview shows crossfades as cuts** (the incoming clip starts where the
  crossfade starts). The export and the Preview Render contain the real crossfade.
- **Preview sound** comes from a separate `ffplay` process per clip: it starts ~0.2–0.3 s
  after Play and at each cut, and volume changes restart it. Preview only — exports do
  not depend on it. No `ffplay` → silent preview with a tooltip.
- **Preview is not frame-exact during playback** (frames are shown when due, late frames
  are skipped). Paused frames and frame-stepping are exact.
- Very heavy footage (4K, HEVC, high bit rate) may preview with dropped frames on the
  reference PC; use a lower preview size. Proxies are planned (Phase 7).
- The timeline has a **single video track**; audio files can be previewed but not placed
  (audio tracks: Phase 6). No gaps or split/razor tool yet. Transitions: cut and
  crossfade only.
- **Rendering is one FFmpeg pass** with all clips as inputs. Fine for typical social
  videos (tens of clips); very long timelines (≈100+ clips) may need a lot of memory and
  could hit FFmpeg input limits — chunked rendering is a Phase 7 candidate.
- Durations are rounded to whole output frames (≤ half a frame per clip), so a render
  can differ from the timeline length by a frame or two.
- **Hardware encoders are untested in practice**: none works on the reference PC (GT 730
  NVENC needs a newer driver; no QSV/AMF). Their arguments are unit-tested; they are only
  offered after passing the test encode.
- Only one render at a time; no render queue. Export settings (quality, encoder, folder)
  are not remembered between exports.
- Free-space estimate is rough (based on resolution, frame rate and quality).
- Variable-frame-rate phone footage is converted to the constant project frame rate
  (frames duplicated/dropped as needed); sound and picture stay aligned.
- Trimming is done in the preview (In/Out); clip edges cannot be dragged on the timeline yet.
- Undo/redo covers **timeline edits only**, for the current session; library actions
  (import, remove, categories, relink) are not undoable. Removing library media that the
  timeline uses removes those clips without undo (the user is warned first).
- The preview monitor still shows footage letterboxed in its own shape, not in the
  project's output frame; use Preview Render to see the exact framing.
- HEIC/HEIF photos are not supported; the same project opened in two windows is not
  detected; window layout is not remembered (unchanged from Phase 2).
- Code size: `ui/panels/preview_panel.py` (~590 lines), `ui/panels/media_library_panel.py`
  (~540, Phase 2) and `ui/main_window.py` (~420; render actions were kept in a separate
  `RenderController`) are above the ~400-line guideline. Layout was already moved into
  `TransportBar`/`TrimControls` and the playback engine split into three modules; further
  splitting (e.g. a separate trim-state class) is a candidate when these panels next grow.

## Next recommended tasks

Phase 5 — Text overlays, more transitions & Properties panel (`PROJECT_PLAN.md` §7),
after user instructions/approval.
