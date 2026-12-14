# Implementation Status

_Last updated: 2026-12-14_

## Current phase

**Phase 8 — AI-assisted editing workflow: complete.** Waiting for the user's Phase 9
brief and approval (the user writes every phase; no next phase is proposed).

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

### Phase 5 — Text, graphics, branding & audio
| Feature | Module | Tested |
|---|---|---|
| Overlay model: text / image / shape, 9 anchors + X/Y (fractions of the frame, 5 % safe margin), start/duration, fades, opacity; text styles (font, size, bold/italic, colour, alignment, outline, shadow, background panel with opacity/padding/corners, wrap width, default placement); built-in Title/Subtitle/Caption/Lower third; all values validated and clamped | `core/overlays.py` | ✅ unit |
| Audio model: music clips (start, part of the file, volume 0–200 %, fades), per-clip volume, audio mix (video sound vs. music) | `core/audio.py`, `core/timeline.py` | ✅ unit |
| Brand profiles: name, logo, five colour roles, heading/body font; adapt the built-in styles | `core/brand.py` | ✅ unit |
| Timeline item lists (overlays, music), undoable commands (add/remove/replace items, clip volume, audio mix); project format **v4** (`overlays`, `music`, `mix`, clip `volume`, `brand_id`) with v3 migration; music with unknown media refused | `core/timeline.py`, `core/commands.py`, `core/project.py` | ✅ unit |
| Brand and style libraries: JSON files next to the settings (atomic writes, damaged file set aside), logo **copied** into the brand folder (PNG/JPEG/WebP/BMP only) | `storage/library_files.py` | ✅ unit |
| `BrandService`: create/edit/delete brands, choose per project or none (deleting the project's brand clears the choice), styles = built-ins (brand-adapted) + user styles; `TimelineService`: add/edit/remove overlays and music (music by default fits the file and the video), clip volume, mix | `services/brand_service.py`, `services/timeline_service.py` | ✅ unit |
| Rasterizer: text shaped by Qt/HarfBuzz into glyph outlines (Bangla conjuncts such as ক্ষ become one glyph; winding fill so outlined Bangla has no gaps), automatic Bangla font fallback (Nirmala UI preferred) when the chosen font has no Bangla, wrapping, alignment, outline, shadow, panel; images with EXIF orientation and transparency; shapes; sizes relative to a 1080-px short side | `graphics/overlay_renderer.py` | ✅ UI (Qt) + ✅ integration |
| Render: overlay PNGs written to the job's working folder, looped still inputs, alpha fades, placed at their time with `overlay` (`eof_action=pass`); music inputs trimmed with `-ss/-t`, resampled, volume, `afade`, `adelay`, mixed with `amix normalize=0` + peak limiter; muted clips use silence; missing music files block the render with their names; everything cut at the video end, timings on whole frames | `media/render_layers.py`, `media/render.py`, `services/render_service.py` | ✅ unit + ✅ integration |
| UI: overlay and music lanes under the video track (overlapping items stacked in rows; click/Ctrl+click select, double-click edit, Delete, context menu); second toolbar row (Add Text ▾ styles, Add Logo, Add Image…, Add Shape ▾, Add Music…); Edit menu actions (Ctrl+Shift+T, Ctrl+M); overlay editor with live preview over a video still (decoded in the background); music editor; **Properties** panel (clip volume/mute, item summary + Edit/Remove, audio mix, brand choice, Apply Brand to Text); **Tools → Brand Profiles…** (list, new, edit, delete, use in this project) | `ui/overlay_controller.py`, `ui/dialogs/overlay_dialog.py`, `ui/dialogs/music_dialog.py`, `ui/dialogs/brand_dialog.py`, `ui/panels/properties_panel.py`, `ui/panels/timeline_panel.py`, `ui/widgets/timeline_view.py`, `ui/main_window.py` | ✅ UI |

### Phase 8 — AI-assisted editing workflow
| Feature | Module | Tested |
|---|---|---|
| Structured editing recipe: strict JSON Schema; footage notes (description, category, seen), sequence (footage, source range, role opening/middle/closing, transition cut/crossfade + length, reason), texts and captions (text, start, duration, style), music (start, position in file, volume, fades), summary, notes | `core/recipe.py` | ✅ unit |
| Validation of all AI data: JSON extraction with size cap, NaN/Infinity refused, references only to selected footage of the right type, finite numbers clamped to the real media, photo 0.5–30 s, crossfade 0.2–2 s, texts inside the video and ≤ 200 chars, control/direction characters removed, enums enforced, unknown fields ignored, "seen" and accept marks decided by the app, visible warnings for every fix/drop; re-validation of the user's edited recipe | `core/recipe.py` | ✅ unit (incl. command/filter/path injection attempts) |
| Recipe → timeline (accepted items only; replace keeps logos/shapes; append shifts texts/music), applied with the new `ReplaceTimeline` command as one undo step; media existence checked | `core/recipe.py`, `core/commands.py`, `services/timeline_service.py` | ✅ unit |
| Structured outputs per provider: OpenAI/compatible `response_format` json_schema strict, Anthropic `output_config.format`, Gemini `responseMimeType` + `responseJsonSchema`; schema included in the digest the user approves | `ai/base.py`, `ai/adapters/*`, `ai/consent.py` | ✅ unit (fake server) |
| Recipe prompt (rules, goal, target length, output format, footage list F1…, schema; revisions with previous recipe + decisions + feedback) | `ai/edit_prompt.py` | ✅ unit |
| `AIService.prepare_structured` (shared key check, limits, stills, consent object) and `AIEditService` (session, prepare, send, parse incl. truncation, preview, apply incl. accepted categories) | `services/ai_service.py`, `services/ai_edit_service.py` | ✅ unit + integration |
| UI: **AI Edit Assistant** window (footage checklist, library selection, goal, length, file names/stills options, provider/model, Review & Send… with consent, progress/Cancel); complete proposal with Overview (summary, checks, recipe JSON), Footage, Sequence (Move Up/Down), Text & Captions and Music tables with Use checkboxes and editors; Apply Accepted… (replace/append, confirmation summary), Request Revision…, Reject Proposal; AI menu *AI Edit Assistant…* (Ctrl+Alt+A); Media Library *AI Edit with Selected…*; Settings *Ask for confirmation before applying an AI edit proposal* (default on) | `ui/dialogs/ai_edit_window.py`, `ui/widgets/ai_proposal_view.py`, `ui/ai_controller.py`, `ui/panels/media_library_panel.py`, `ui/main_window.py`, `storage/settings.py`, `ui/dialogs/settings_dialog.py` | ✅ UI + scripted real app + screenshots |

### Test results (executed 2026-12-14)
`.venv\Scripts\python -m pytest` → **558 passed, 1 skipped in ~115 s**
(unit 404, UI 103, integration 52 incl. the skipped opt-in Credential Manager test).
`python -m creative_studio --smoke-test` → exit code 0.

Phase 8 tests (41 new):
- Unit `test_recipe` (19): schema is strict-compatible; valid recipe round trip and
  planned length; JSON in fences/preamble; empty, broken, NaN/Infinity, oversized and
  non-object answers; unknown footage (F9, `../../windows/system32`, `C:\secret.mp4`)
  and wrong types (audio in the sequence, video as music) dropped; times clamped to the
  real footage; non-numbers drop the item; injection-looking transitions/styles/roles
  replaced by safe values, shell/FFmpeg-looking text kept as plain on-screen text;
  the AI cannot pre-accept or claim to have seen footage; texts outside the video;
  limits; empty sequence; re-validation keeps decisions and requires an accepted clip;
  timeline building (replace keeps logos, only accepted items; append shifts).
- Unit `test_ai_edit_service` (11): request lists only selected footage, no names/paths
  unless allowed, schema attached, nothing sent at prepare; structured request + validated
  proposal, nothing applied by itself; apply with modifications/rejections/categories as
  one undo step (undo restores exactly); append mode; nothing changes when no clip is
  accepted; unusable, wrong-footage and truncated answers; revision contains decisions
  and feedback; stills labelled F1/F2 (middle frame, no audio); needs visual footage and
  an enabled provider; missing files not offered; unknown media refused.
- Unit adapters (+1): structured-output parameters for all four provider types. Settings (+1).
- UI `test_ai_edit_ui` (7) + settings dialog (+1): menu/shortcut, library selection, AI
  optional and manual editing unaffected; consent declined → nothing sent; the complete
  proposal (all tabs), modify/reject/reorder/category, confirmation declined → nothing
  applied, accepted → applied, undo; confirmation off + append; revision (decisions and
  feedback sent) and reject; unusable answer and provider quota error shown.
- Integration `test_ai_edit_real` (1): **real project, real FFmpeg**: footage imported,
  selected (one item left out), real still images (sent only to the local fake
  provider, bytes compared), recipe with a hostile extra entry (dropped), user edits,
  applied, Phase 6 preview → approval → **final MP4** (H.264 + AAC, length 3.6 s =
  planned), the title verified in the picture by comparing with a render without texts
  (3,579 sampled pixels differ), originals unchanged.
- Scripted real-app demo (assistant): five generated clips/photo/music in a new project
  through the real main window and AI Edit window → consent → proposal with two dropped
  entries shown in the checks → three user changes → apply (confirmation summary) →
  preview 2.0 s → final 1920×1080 MP4 of 12.1 s rendered in 13.3 s; frames checked
  (title over the first clip, lower third over the photo with black bars).

**Not verified against live services:** as in Phase 7, no real provider was called. The
structured-output parameters follow the providers' documentation; for **Gemini the
documentation is inconsistent** about `responseJsonSchema` vs `responseSchema` on
`generateContent`, so the Gemini structured request is the least certain — the user's
check with a real key is in `docs/MANUAL_TESTS.md` (Phase 8).

### Phase 7 — AI & external API integration
| Feature | Module | Tested |
|---|---|---|
| Provider-neutral interface (`AIProvider`: `list_models`, `complete`), config without keys, clamped usage limits, request/response types | `ai/base.py` | ✅ unit |
| Adapters over plain HTTPS (standard library): **OpenAI**, **Anthropic**, **Google Gemini**, **OpenAI-compatible endpoints** (key optional, base URL required); images; usage; truncation; refusals/safety blocks; HTTP errors mapped to clear categories (auth, permission, not found, rate limit, quota/billing, bad request, server, network, timeout, blocked) with the provider's own message, key redacted | `ai/http.py`, `ai/adapters/*` | ✅ unit against a local fake server (no real provider) |
| Registries: provider types (`register_kind`) and tasks (`register_task`) — new providers/tasks without touching the editor | `ai/registry.py`, `ai/tasks.py` | ✅ unit |
| Seven tasks: creative suggestions, video structure, captions, titles, scene descriptions, editing recommendations, social media ideas; prompt contains only ticked information (file names without folders) | `ai/tasks.py` | ✅ unit |
| API keys in **Windows Credential Manager** via `keyring`; insecure/missing backends refused with an explanation, **no plaintext fallback**; keys registered for log redaction | `storage/credentials.py` | ✅ unit (in-memory backend) + read-only check of the real backend (WinVaultKeyring) + optional real round trip (opt-in) |
| Provider settings (`ai_providers.json`, no keys) and daily usage (`ai_usage.json`) | `storage/ai_config.py` | ✅ unit |
| `AIService`: add/edit/remove/enable/disable/default, model per task, test connection, project snapshot, **prepare (no network) → approve → send exactly that request once**, daily request/token limits, input-size limit, usage recording, missing-key and disabled-provider errors | `services/ai_service.py` | ✅ unit |
| Still images (≤ 512 px JPEG, one per clip) by FFmpeg, only when ticked; working files removed | `media/stills.py` | ✅ integration (real FFmpeg) |
| UI: **AI** menu (AI Assistant… Ctrl+Shift+A, AI Providers…); providers dialog with Task Models tab and credential status; provider editor (password key field, keep/remove key, limits, Test Connection filling the model list); non-modal AI Assistant (task, provider/model, notes, include checkboxes, Review & Send…, progress + Cancel, answer, Copy, Add Selected as Text… through the normal text editor); **consent dialog** (destination local/external, model, included items, exact text, image thumbnails, size, usage, cost warning, Cancel default) | `ui/ai_controller.py`, `ui/dialogs/ai_providers_dialog.py`, `ui/dialogs/ai_assistant_dialog.py`, `ui/main_window.py` | ✅ UI + screenshots |

### Phase 7 test results (executed 2026-12-11)
`.venv\Scripts\python -m pytest` → **517 passed, 1 skipped in ~90 s**
(unit 372, UI 95, integration 51 incl. the skipped opt-in test).
`python -m creative_studio --smoke-test` → exit code 0.

Phase 7 tests (54 new):
- Unit `test_ai_adapters` (20): exact request format of each API (URL, headers, body,
  images, token parameter), answers and usage, model lists, HTTP 401/403/404/429
  rate-limit/429 quota/402/400/500/529, key never in error messages, connection refused,
  timeout, refusal/safety blocks for all three APIs, truncation, empty answers, bad
  JSON, registry extension.
- Unit `test_ai_storage` (9): limits clamping, config round trip, settings file without
  key, damaged settings, usage per day, credential round trip, insecure backends
  refused with nothing written anywhere, backend errors explained.
- Unit `test_ai_service` (16): works with no provider, add/edit/disable/default/remove
  (key deleted, task choices cleared), task choices, **key never in any file or log
  record**, save refused when secure storage is unavailable, missing key reported
  before anything is sent, local endpoint without key, connection test success/401/
  unreachable, **prepare sends nothing and includes only ticked information**, **send
  needs the approved digest and sends exactly that request once**, provider disabled or
  removed after approval, daily request/token limits, input-size limit, provider
  errors shown and not counted, FFmpeg needed for stills.
- UI `test_ai_ui` (7): AI menu, assistant explains AI is optional and editing still works
  with no provider; providers dialog add (compatible endpoint, URL validation, password
  field) → edit keeps the key → disable/enable → test connection → task model →
  remove (confirm No / Yes, key deleted); editor test fills models and shows 401 and
  missing-key errors; unavailable secure storage explained and nothing saved; assistant
  consent declined → nothing sent; approved → answer, lines, copy, Add as Text through
  the editor; provider error, daily limit and removed key shown; consent dialog content
  and Cancel default.
- Integration `test_ai_stills_real` (2): real FFmpeg stills (photo and video, ≤ 512 px,
  no files left), full flow with images shown in the consent dialog and exactly those
  bytes received by the fake server, originals unchanged.
- `test_credentials_real` (1, **skipped** unless `CREATIVE_STUDIO_TEST_REAL_KEYRING=1`):
  real Credential Manager round trip with a dummy entry. **Not executed** in this phase.
- Bug found by the real-FFmpeg test and fixed: `-ss 0` on a still image made FFmpeg 9.1
  encode nothing (exit code 0, no file); stills at time 0 no longer pass `-ss`.

**Not verified against live services:** no real OpenAI, Anthropic or Gemini request was
made (no paid calls without approval). The request formats follow the providers' current
public API documentation and are tested against a local fake server; the user's own
check with a real key is in `docs/MANUAL_TESTS.md` (Phase 7).

### Phase 6 — Approval & export workflow
| Feature | Module | Tested |
|---|---|---|
| Export presets: aspect ratio 9:16 / 16:9 / 1:1 / 4:5 + shorter-side resolution (240–2160, even; long side rounded to the nearest even number, e.g. 480 → 854) + frame rate (1–120) + Fit/Fill + default quality; six read-only built-ins; user presets saved in `export_presets.json` (damaged entries skipped) | `core/export_presets.py`, `storage/library_files.py` | ✅ unit |
| Review state in the project (schema **v5**, v4 migration): last preview (fingerprint, file, time, format, size, length), approval, "changes requested" marker, change-request checklist; status computed from a **content fingerprint** (timeline + used media + output format; numbers normalised; quality/encoder excluded) | `core/review.py`, `core/project.py`, `services/project_service.py` | ✅ unit |
| `ReviewService`: presets (built-ins protected), preview in the chosen format, approve (only a current preview), request changes (withdraws approval), resolve/remove requests, `final_blocker` / `render_final` (refused without approval when the setting is on), records previews and final exports via render-completion listeners | `services/review_service.py` | ✅ unit |
| Previews: unique files in `cache\previews\` (older ones removed), ≤ 540 px high, fastest settings, "PREVIEW · low resolution · not the final video" watermark; final renders have none | `services/render_service.py` | ✅ unit + ✅ integration (pixels checked) |
| Export history per project (`export_history.json`, written at once, shared lock across instances/threads): completed / failed / cancelled finals with format, quality, encoder, length, size, render time, approval, reason | `storage/export_history.py` | ✅ unit |
| Storage safety: free-space check before submitting a render (clear refusal), again in the job, and every 2 s while FFmpeg runs (stop below 64 MB); FFmpeg "No space left" and `ENOSPC` while moving the file → one disk-full message; unfinished file removed | `services/render_service.py` | ✅ unit |
| Setting **Require approval of a preview before the final export** (default on); last preset remembered | `storage/settings.py`, `ui/dialogs/settings_dialog.py` | ✅ unit + UI |
| UI: non-modal **Review & Export** window (format/preset + Manage Presets, Make Preview, in-app player with PREVIEW banner, coloured status, Approve, Request Changes, checklist, Back to Editing, separate final-export section with path/quality/encoder and *Render Final Video*, progress + Cancel, Export History); preset manager/editor; export history dialog (Play, Show Folder, Remove from History, missing files marked); File menu: Review & Export… (Ctrl+E), Make Preview (Ctrl+Shift+E), Cancel Render, Export History…; overwrite confirmation; the old Export dialog was replaced | `ui/dialogs/review_window.py`, `ui/widgets/review_player.py`, `ui/dialogs/preset_dialog.py`, `ui/dialogs/export_history_dialog.py`, `ui/render_controller.py`, `ui/main_window.py` | ✅ UI |

### Phase 6 test results (executed 2026-12-10)
`.venv\Scripts\python -m pytest` → **463 passed in ~60 s**
(unit 327, UI 88, integration 48). `python -m creative_studio --smoke-test` → exit code 0.

Phase 6 tests:
- Unit (`test_export_presets`, `test_review_model`, `test_review_service`): sizes of all
  four aspect ratios at several resolutions, validation/clamping, preset file; status
  transitions, fingerprint sensitivity (trim, format, media file) and insensitivity
  (4 vs 4.0), review-state round trip and damaged data, v4 → v5 migration; history file
  (two instances, 4 threads × 10 records, damaged file); the whole service workflow with
  a fake FFmpeg: preview size/watermark/recording/clean-up, approval required, edit →
  outdated → undo → approved again, approval per format, change requests, state saved
  and reopened, setting off, failed + cancelled finals in the history, overwrite refused
  without permission, **render stopped when the disk fills up during rendering**,
  FFmpeg "No space left" and `ENOSPC` on delivery explained.
- UI (`test_render_ui`, `test_settings_dialog`): full window flow (final blocked → Make
  Preview → played in the app, not opened externally → Approve → Render Final Video at
  full size → result + history), preset switch needs its own approval and gives a square
  final, request changes → Back to Editing → edit → outdated → tick/remove requests,
  approval setting off, overwrite prompt (No keeps the file), failed + cancelled finals
  and progress label "FINAL", empty timeline explained, preview replaced, history dialog
  (play, folder, missing file), preset manager (new, edit, duplicate built-in, delete),
  approval checkbox.
- Real FFmpeg (`test_review_workflow_real`): media **imported through the real
  AppContext**, timeline built, final refused before approval, real preview 304×540 H.264
  in `cache\previews`, change request → trim → outdated → new preview (old one removed)
  → approve → save → **final 720×1280 H.264/yuv420p + AAC MP4** with the timeline's length
  (FFprobe), preview watermark present (pixel count) and absent in the final, history
  record, existing final not replaced; **all four aspect presets render 1080×1920,
  1920×1080, 1080×1080 and 1080×1350**. Originals byte-identical.

Real-environment check for Phase 6 (actual app, real FFmpeg 9.1, scripted through the
real window and controller; screenshots reviewed):
- Three imported files (1080p video, photo, portrait phone video) on the timeline, preset
  *Vertical 9:16 1080×1920*. Before a preview *Render Final Video* was disabled.
- Preview: 304×540, rendered in 2–4.5 s, played in the window with the PREVIEW banner and
  the watermark; progress bar and Cancel shown while rendering.
- Request Changes → checklist item; Back to Editing hid the window; trimming the photo
  made the status "Preview outdated"; new preview → item ticked → Approve.
- Final: **1080×1920 H.264 + AAC, 11.5 s, rendered in 12–16 s** with "Rendering FINAL
  video… 24 %" shown; result message says nothing was uploaded. The next default name
  became "… (2).mp4"; choosing the existing file asked before replacing, and *No* kept
  it byte-identical. History: one completed, approved record. Original files
  byte-identical.
- Not verified by the assistant: watching/listening to the result yourself and judging
  the window on your screen (manual checks 6.x).

Issues found and fixed during Phase 6:
- The fingerprint treated `4` and `4.0` as different, so an approved project could look
  "outdated" after saving and reopening (found by a unit test) → numbers are normalised.
- Each `ExportHistory` object had its own lock, so two objects could write the same
  file at once → one shared lock.
- The 9:16 size at 480 px was 480×852 (rounded down) → nearest even, 480×854.
- The review window refreshed before it was shown and kept default-enabled buttons
  (found by a UI test) → it refreshes when shown.
- "Last preview" showed the target format rather than the preview size, in UTC → shows
  "304×540 preview of 1080×1920 …" in local time.
- A built-in preset name (and a Phase 4 format name) mentioned specific platforms →
  generic wording ("phone / short-form video"), as the rules require.

### Phase 5 test results (executed 2026-12-03)
`.venv\Scripts\python -m pytest` → 418 passed (unit 293, UI 82, integration 43).

Phase 5 tests:
- Unit: overlay/style/music/mix/brand models and validation, item commands and undo,
  v3 → v4 migration, brand/style files (logo copy, damaged file), `BrandService`,
  `TimelineService` overlay/music/volume/mix edits and saving, render plan/graph/arguments
  for overlays and music (`test_layers_model`, `test_brands_and_layers_service`,
  `test_render_layers`).
- Qt: Bangla conjunct ক্ষ shaped to a single glyph with Nirmala UI, no missing-glyph
  boxes, a Latin-only font falls back to a Bangla font for the Bangla part of a mixed
  line, wrapping, scaling, panel transparency, logo size/position/transparency/opacity,
  unreadable image → error, bar shape, preview composition by time
  (`test_overlay_rendering`).
- Real FFmpeg (`test_layers_real`): a Bangla title rendered into an MP4 matches the
  Qt drawing (mean pixel difference < 12/255 at the title, clearly visible) and is absent
  before/after its time window; a logo lands top-right at exactly 25 % width with
  nothing around it; music is silent (< −80 dB) before and after where it is placed;
  50 % music volume measures −6 dB (±1); fades are audible as lower levels; video sound
  + music of equal level measures +3 dB, and setting either level to 0 removes it.
  Originals are byte-identical afterwards.
- UI (`test_layers_ui`): adding Bangla text from the toolbar, styles menu and every
  editor control, saving a reusable style, cancel = no change, logo from brand vs. file,
  missing image refused, brand-coloured shape, music add/edit, music without audio
  files, lane selection → Properties → edit/remove, clip volume/mute + undo, audio mix,
  brand choice, Apply Brand to Text + undo, brand manager create/edit/use/delete,
  actions disabled without a project, overlapping lane items stacked, video still behind
  the editor preview.

Real-environment check for Phase 5 (actual app, real FFmpeg 9.1, scripted through the
real controller/dialogs; screenshots and a frame sheet reviewed):
- Brand "Demo Bakery" created in the brand manager (logo copied to the brand folder,
  Georgia/Nirmala UI, own colours) and chosen for the project; Bangla title
  "আমার সোনার বাংলা" (Title style, brand colour, Georgia → Bangla drawn with Nirmala UI —
  the editor said so), mixed English/Bangla subtitle on a brand-coloured panel, brand
  logo, bottom bar, background music (fade in 1 s, out 2 s, 80 %), video sound at 50 %.
- **1080×1920 export of the 7.5 s timeline: 6.7–7.8 s**; FFprobe: h264 1080×1920, aac,
  7.500 s. Frame sheet: title only during 0.5–4.5 s, subtitle from 1 s, logo top-right
  and bar throughout; Bangla conjuncts and vowel signs correct.
- Loudness: 0–0.3 s (music fading in) −29.9 dB, 2–4 s −24.9 dB, 5.5–5.95 s (fading out)
  −42.7 dB, 6.2–7.4 s (music file ended, photo has no sound) −91 dB.
- Saved, closed and reopened: 4 overlays, 1 music clip, mix and brand restored. All
  original files byte-identical.
- Not verified by the assistant: listening to the result and judging the look on a
  phone (manual checks 5.9–5.10).

Issues found and fixed during Phase 5:
- Outlined Bangla text showed dark notches where glyph parts overlap (even-odd fill) →
  glyph outlines use winding fill.
- `skipif` conditions calling Qt's font database before a QApplication existed crashed
  the test process → the check moved into a fixture.
- Overlays that overlap in time hid each other on the timeline lane (found in the demo
  screenshot) → items are stacked in rows and the lane grows.
- Selecting a lane item cleared or confused clip-only actions → the panel uses clip ids
  for clip actions and routes edit/remove for lane items.
- The overlay editor dropped the name of the style the text was based on, so "Apply
  Brand to Text" could not recognise built-in styles → the style name is kept.
- An attribute named `size` in the editor shadowed `QWidget.size()` → renamed.
- Test expectations corrected (colours are stored upper-case; an argument slice offset).

Phase 4 results (unchanged and still passing): see below.

### Phase 4 test results (executed 2026-12-03)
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

Not scheduled (the user defines later phases): transition types beyond cut/crossfade,
fades from/to black, overlay motion, overlays and music in the preview monitor, dragging
layers; voice-over, ducking, loudness normalisation, waveforms; proxies, render queue;
templates; frame-accurate footage analysis, transcription, beat detection and image generation. No publishing or uploading feature exists, by rule.

## Known limitations

- **AI edit proposals see one still per video/photo** (the middle frame of each video,
  ≤ 512 px) — not the whole clip, not its sound. Choices about which part of a video to
  use are based on that and on the lengths; check them in the preview. Up to the
  provider's *Max still images* limit (default 6); further footage is described as
  "not seen".
- The AI cannot hear music, so music timing suggestions are not beat-aligned. Only one
  music suggestion is used.
- A proposal can use each clip's range, order, cut/crossfade and four text styles; it
  cannot set overlay positions, fonts, colours, clip volumes or the audio mix (edit those
  by hand after applying).
- *Replace the timeline* replaces all text overlays (not only AI ones); logos, images and
  shapes stay. Undo restores everything.
- Gemini structured output is unverified against the live API (see test results).
- **AI requests are not verified against the live providers** (no real API calls were
  made during development); see the manual checks. Provider APIs change: an adapter may
  need an update when a provider changes its format. Answers are not streamed (the
  window shows a busy indicator until the whole answer arrives).
- AI token counts and limits use the provider's reported usage when available, otherwise
  a rough estimate (~4 characters per token, ~1,000 tokens per image). The app does not
  know prices; limits are in requests and tokens, not money.
- The AI Assistant sees only the information you tick, plus optional still frames: it
  does not watch the video or hear the audio. "Scene descriptions" are only as good as
  those stills.
- Cancel during an AI request stops waiting; the request may still be processed (and
  billed) by the provider. It is then counted in the daily usage.
- Provider *Test Connection* lists models; it does not prove the key may use a given
  model (that shows on the first request).
- **The preview monitor plays the video track only**: overlays, music, clip volume and
  the audio mix are not shown/heard there. The overlay editor previews each overlay over
  a still; **Make Preview** (Ctrl+Shift+E) shows and plays everything in the Review &
  Export window.
- Overlay and music items cannot be dragged or trimmed on their lanes yet; their timing
  is edited in their dialogs.
- Overlays are fixed images during their time (fades only, no motion). Overlay times are
  absolute timeline times: they do not move when clips are reordered or trimmed.
- Text is drawn as a solid image per overlay; very large numbers of overlays (dozens)
  add one FFmpeg input each and slow the render.
- Bangla font fallback picks the first installed Bangla font (Nirmala UI preferred). If
  no Bangla font is installed, Bangla text shows missing-glyph boxes; the editor warns
  ("(none installed)").
- The brand's **accent** colour is stored but not used by anything yet (reserved for
  templates). Brand profiles cannot be exported/imported yet (Phase 9).
- Music is mixed without automatic ducking or loudness normalisation; the limiter only
  prevents clipping. The volume range is 0–200 %.
- **The preview shows crossfades as cuts** (the incoming clip starts where the
  crossfade starts). The export and the preview render contain the real crossfade.
- **Preview sound** comes from a separate `ffplay` process per clip: it starts ~0.2–0.3 s
  after Play and at each cut, and volume changes restart it. Preview only — exports do
  not depend on it. No `ffplay` → silent preview with a tooltip.
- **Preview is not frame-exact during playback** (frames are shown when due, late frames
  are skipped). Paused frames and frame-stepping are exact.
- Very heavy footage (4K, HEVC, high bit rate) may preview with dropped frames on the
  reference PC; use a lower preview size. There are no proxies yet.
- The timeline has a **single video track** plus one overlay lane and one music lane
  (items stacked when they overlap). No gaps or split/razor tool yet. Transitions: cut
  and crossfade only.
- **Rendering is one FFmpeg pass** with all clips as inputs. Fine for typical social
  videos (tens of clips); very long timelines (≈100+ clips) may need a lot of memory and
  could hit FFmpeg input limits; there is no chunked rendering.
- Durations are rounded to whole output frames (≤ half a frame per clip), so a render
  can differ from the timeline length by a frame or two.
- **Hardware encoders are untested in practice**: none works on the reference PC (GT 730
  NVENC needs a newer driver; no QSV/AMF). Their arguments are unit-tested; they are only
  offered after passing the test encode.
- Only one render at a time (preview or final); no render queue, no batch export of
  several presets. The last preset is remembered; quality follows the preset, and the
  encoder and folder are not remembered between sessions.
- **Approval is tied to exact content and format.** Any change, including a change that
  does not affect the picture much (e.g. a 1-frame trim) or picking another preset, needs
  a new preview and approval. Only the latest preview is kept; previewing another format
  replaces it.
- The in-app preview player plays the preview file with the same lightweight engine as
  the editor preview (separate `ffplay` sound, frames skipped when late). It is meant for
  review, not frame-exact checking.
- Change requests are plain notes for the user; they are not linked to timeline items
  or times.
- The low-space watch checks every 2 s and stops below 64 MB; a drive that fills faster
  than that (e.g. another program writing gigabytes) can still hit "disk full" — that is
  then reported clearly and the partial file removed. A render cancelled before it
  actually started is not recorded in the history.
- Free-space estimate is rough (based on resolution, frame rate and quality).
- Variable-frame-rate phone footage is converted to the constant project frame rate
  (frames duplicated/dropped as needed); sound and picture stay aligned.
- Trimming is done in the preview (In/Out); clip edges cannot be dragged on the timeline yet.
- Undo/redo covers **timeline edits only**, for the current session; library actions
  (import, remove, categories, relink) are not undoable. Removing library media that the
  timeline uses removes those clips without undo (the user is warned first).
- The preview monitor still shows footage letterboxed in its own shape, not in the
  project's output frame; use Make Preview to see the exact framing.
- HEIC/HEIF photos are not supported; the same project opened in two windows is not
  detected; window layout is not remembered (unchanged from Phase 2).
- Code size: `ui/panels/preview_panel.py` (~600 lines), `ui/widgets/timeline_view.py`
  (~560, now with the lanes), `ui/panels/media_library_panel.py` (~540, Phase 2),
  `ui/main_window.py` (~450), `ui/dialogs/overlay_dialog.py` (~435) and
  `ui/panels/timeline_panel.py` (~405) are above the ~400-line guideline (overlay/music
  actions were kept in a separate `OverlayController`, like rendering in
  `RenderController`). Layout was already moved into
  `TransportBar`/`TrimControls` and the playback engine split into three modules; further
  splitting (e.g. a separate trim-state class) is a candidate when these panels next grow.
  New in Phase 6: `ui/dialogs/review_window.py` (~460 lines, layout + refresh logic of
  the window) and `services/render_service.py` (~490) are also above the guideline.
  New in Phase 7: `ui/dialogs/ai_providers_dialog.py` (~490 lines: the providers dialog
  and the provider editor) and `ui/dialogs/ai_assistant_dialog.py` (~420: the assistant
  and the consent dialog); each could be split into two modules.
  New in Phase 8: `core/recipe.py` (~500 lines: schema, validation and timeline building)
  and `ui/dialogs/ai_edit_window.py` (~425).

## Next recommended tasks

None proposed: waiting for the user's Phase 9 brief and approval.
