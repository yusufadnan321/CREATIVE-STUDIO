# Manual Test Checklist

Record the date, result and tester for each run. Automated tests cover most logic;
these checks cover what needs a human eye.

## Phase 0 — Foundation

| # | Step | Expected | Result |
|---|---|---|---|
| 0.1 | `.\.venv\Scripts\python -m creative_studio --smoke-test` | Exit code 0; log contains "Smoke test passed" | ✅ 2026-11-30 (assistant) |
| 0.2 | `.\.venv\Scripts\python -m creative_studio` | Window "Creative Studio 0.0.1" opens | ✅ 2026-11-30 screenshot (assistant); ☐ user check |
| 0.3 | Help → Open Log Folder | Explorer opens `%LOCALAPPDATA%\CreativeStudio\logs` | ☐ pending user check |
| 0.4 | Help → About | Dialog shows name, version and FFmpeg version | ☐ pending user check |
| 0.5 | File → Exit (or Ctrl+Q) | Application closes; log ends with "exited with code 0" | ☐ pending user check |
| 0.6 | Put `{ broken` into `%APPDATA%\CreativeStudio\settings.json`, launch | App starts; file renamed to `settings.json.corrupt-<timestamp>` | ☐ optional |

## Phase 1 — Environment integration & app shell

| # | Step | Expected | Result |
|---|---|---|---|
| 1.1 | Launch the app | Status bar (bottom right) shows "FFmpeg: checking…" briefly, then green "FFmpeg 9.1 · Encoder: libx264 (CPU)"; window stays responsive | ✅ 2026-11-30 screenshot + smoke test (assistant); ☐ user check |
| 1.2 | Hover the FFmpeg status | Tooltip lists FFmpeg/FFprobe paths, version, encoder summary | ☐ pending user check |
| 1.3 | Placeholder panels | Preview, Media Library, Properties, Timeline each say "Not yet implemented (planned for Phase N)" | ✅ 2026-11-30 screenshot (assistant) |
| 1.4 | View → untick Timeline, then View → Reset Layout | Timeline hides, then returns to the bottom | ☐ pending user check |
| 1.5 | Tools → Settings → Test FFmpeg (empty paths) | "OK — FFmpeg 9.1-full_build…" with both paths | ☐ pending user check |
| 1.6 | Settings → FFmpeg executable = `C:\nope\ffmpeg.exe` → Test | Red message "ffmpeg was not found at: …" | ☐ pending user check |
| 1.7 | Same invalid path → OK | Status bar turns red "FFmpeg: not available"; message explains; app keeps working. Clear the path → OK → returns to green | ☐ pending user check |
| 1.8 | Tools → Re-check FFmpeg and Encoders | Status shows checking, then green again (~1 s); log lists each encoder's failure reason | ☐ pending user check |
| 1.9 | Settings → Log level DEBUG → OK, then restart | Setting persists; log shows DEBUG lines | ☐ optional |

## Phase 2 — Media import & management

Use a few of **your own** files (phone videos, photos, an MP3) — keep a note of their
sizes/dates to confirm nothing changes.

| # | Step | Expected | Result |
|---|---|---|---|
| 2.1 | File → New Project…, name "Test", default location | Title shows "Test — Creative Studio"; library says "This project has no media yet" | ☐ pending user check |
| 2.2 | Import Files… → pick several videos, photos, an MP3/WAV | Progress + Cancel appear in the status bar; window stays responsive; thumbnails appear one by one; title gets `*` | ✅ 2026-12-02 scripted real import + screenshot (assistant); ☐ user check |
| 2.3 | Import Folder… on a folder with subfolders | All supported files found; unsupported files ignored; duplicates reported as "already in project" | ☐ pending user check |
| 2.4 | Drag files from Explorer onto the library | Same as import | ☐ pending user check |
| 2.5 | Phone video recorded in portrait | Thumbnail is upright; Resolution shows e.g. 1080×1920 | ✅ synthetic rotated clip (assistant); ☐ real phone clip |
| 2.6 | List view (button top right); click column headers | Name, Status, Type, Duration, Resolution, Frame rate, Size, Category shown; clicking sorts, clicking again reverses | ✅ 2026-12-02 screenshot (assistant); ☐ user check |
| 2.7 | Search box, type and category filters, "Missing/changed only" | List narrows; footer shows "N of M items" | ☐ pending user check |
| 2.8 | Select items → right-click → Set Category → New Category… "Promo" | Category column filled; "Promo" appears in category filter | ☐ pending user check |
| 2.9 | Select an item → Delete key → Yes | Item leaves the project; message says original kept; **the file still exists in Explorer** | ☐ pending user check |
| 2.10 | File → Save; close and reopen via File → Open Recent | All items, categories and thumbnails come back | ☐ pending user check |
| 2.11 | Close app, rename/move one imported file in Explorer, reopen project | Item shows red MISSING badge; footer "⚠ 1 missing"; "Find Missing…" button appears | ✅ 2026-12-02 scripted (assistant); ☐ user check |
| 2.12 | Find Missing… → choose the folder it was moved to | "Relinked 1 file(s)"; badge disappears (works even if renamed) | ☐ pending user check |
| 2.13 | Right-click a missing item → Relink… → choose a *different* file | Asked to confirm "not the same as the original"; Yes relinks | ☐ pending user check |
| 2.14 | Tools → Clean Project Cache… → Remove all | Freed size shown; thumbnails reappear shortly; original files untouched | ☐ pending user check |
| 2.15 | Edit something, then close the window | Prompt Save / Discard / Cancel; Cancel keeps the app open | ☐ pending user check |
| 2.16 | Compare your original files' size and "Date modified" with your notes | Unchanged | ☐ pending user check |

## Phase 3 — Preview, trimming & timeline

Use a project with a few of **your own** phone videos, a photo and an MP3.

| # | Step | Expected | Result |
|---|---|---|---|
| 3.1 | Click a video in the Media Library | Preview (Source) shows its picture, name and resolution; time "0:00.00 / length" | ✅ 2026-12-02 scripted real app + screenshot (assistant); ☐ user check |
| 3.2 | Press Play (or Space), then Pause | Video plays smoothly, position and position bar move; pause stops immediately | ✅ frame rate measured ~29 fps on 1080p (assistant); ☐ user check by eye |
| 3.3 | Drag along the position bar; press **,** and **.** | Picture follows the drag (short delay is normal); one-frame steps | ☐ pending user check |
| 3.4 | Play a clip with sound; change the volume; mute | **Sound is heard** and roughly in sync (may start ~0.2 s late); volume/mute work | ☐ **pending user check — not verifiable by the assistant** |
| 3.5 | Portrait phone video | Shown upright with black bars at the sides | ✅ synthetic portrait clip (assistant); ☐ real phone clip |
| 3.6 | Move to 0:02, press **I**; move to 0:06, press **O**; Play In→Out | Yellow band shows 2–6 s; "Clip length 0:04.00"; plays only that part | ☐ pending user check |
| 3.7 | Add to Timeline | Clip appears at the end of the timeline with thumbnail, name, length; title gets `*` | ✅ scripted (assistant); ☐ user check |
| 3.8 | Select a photo, set "Show for" 5 s, Add to Timeline | 5-second photo clip on the timeline | ☐ pending user check |
| 3.9 | Drag a library item onto the timeline between two clips | Inserted where the yellow marker was | ☐ pending user check |
| 3.10 | Drag a timeline clip to another position; use Move ◀ / Move ▶ | Order changes; Ctrl+Z undoes, Ctrl+Y redoes; Edit menu names the action | ☐ pending user check |
| 3.11 | Double-click a clip, change In/Out, Update Clip | Clip length on the timeline changes; Ctrl+Z restores it | ☐ pending user check |
| 3.12 | Select a clip, press Delete; then Ctrl+Z | Clip removed (media stays in library); undo brings it back in place | ☐ pending user check |
| 3.13 | Click the timeline ruler, press Play | Preview switches to Timeline and plays the clips in order across the cuts; red playhead follows | ✅ scripted (assistant); ☐ user check |
| 3.14 | Save, close the project, reopen | Same clips, order and trims; preview opens on Timeline | ✅ scripted (assistant); ☐ user check |
| 3.15 | Remove from the library a video that is used on the timeline | Warning names how many clips will be removed; Yes removes item and its clips | ☐ pending user check |
| 3.16 | Rename an original file used on the timeline, Tools → Re-check Media Files | Timeline clip turns red "MISSING"; preview at that clip says "Media file missing" | ☐ pending user check |
| 3.17 | Change "Preview 540p" to 360p and 720p while playing | Playback continues at the new size; choice remembered after restart | ☐ pending user check |
| 3.18 | Open Task Manager while playing, then close the app | One `ffmpeg.exe` (+ `ffplay.exe`) while playing; none left after closing | ✅ scripted process count (assistant); ☐ optional |

## Phase 4 — Rendering & export

| # | Step | Expected | Result |
|---|---|---|---|
| 4.1 | File → Project Settings…, choose "Vertical 9:16", Fit, OK | Status bar shows "Output: 1080×1920 · 30 fps · vertical · Fit (black bars)"; title gets `*` | ✅ 2026-12-03 scripted real app + screenshot (assistant); ☐ user check |
| 4.2 | Select a clip, Transition → Crossfade, length 0.8 s | Yellow ✕ marker between the clip and the next; total length shrinks by 0.8 s; Ctrl+Z restores the cut | ✅ scripted + screenshot (assistant); ☐ user check |
| 4.3 | File → Export Video… → Standard → Export | Progress and Cancel in the status bar; app stays usable; result dialog with size, length, encoder; Play opens the video | ✅ scripted, 10.7 s video in 13 s (assistant); ☐ user check |
| 4.4 | Export again to the same file name | "Replace file?" question; No keeps the old file; Yes replaces it | ✅ No path scripted (assistant); ☐ user check of Yes |
| 4.5 | Start a High-quality export of a long timeline, press Cancel | Stops within about a second; "Render cancelled — no file was written"; no file in the folder | ✅ scripted, 0.7 s (assistant); ☐ user check |
| 4.6 | **Watch the exported vertical video** in a normal player (Films & TV, VLC) and on a phone | Plays; correct order and trims; crossfades smooth; photo shown for its duration; portrait clip upright; black bars where shapes differ | ☐ **pending user check — the assistant only checked frames and FFprobe data** |
| 4.7 | **Listen** to an export with sound | Sound present, in sync, crossfades between clip sounds; silent during photos | ☐ **pending user check — not verifiable by the assistant** |
| 4.8 | Project Settings → Horizontal 16:9, Fill → export | 1920×1080 video, frame filled, edges cropped | ✅ scripted + frame sheet (assistant); ☐ user check |
| 4.9 | File → Preview Render | Low-resolution video opens in the default player within seconds | ✅ file produced (960×540, 3.4 s) (assistant); ☐ user check that the player opens |
| 4.10 | Rename an original used on the timeline, re-check media, Export | Export refused with the missing file name; nothing rendered | ✅ unit-tested (assistant); ☐ optional |
| 4.11 | Close the app while rendering | Asked whether to cancel the render; No keeps the app open | ✅ UI test (assistant); ☐ optional |
| 4.12 | On a PC with a working NVIDIA/Intel/AMD encoder: Re-check encoders, export with it | Encoder listed; export plays correctly | ☐ **not possible on the reference PC** |

## Phase 5 — Text, graphics, branding & audio

| # | Step | Expected | Result |
|---|---|---|---|
| 5.1 | Tools → Brand Profiles… → New…: name, logo (transparent PNG), colours, heading/body font → Save → Use in This Project | Brand listed with "(this project)"; logo copied (original untouched); Properties → Brand shows it | ✅ 2026-12-03 scripted real app + screenshots (assistant); ☐ user check |
| 5.2 | Add Text ▾ → Add Title, type Bangla text (e.g. আমার সোনার বাংলা) | Preview shows correctly joined letters (conjuncts, vowel signs); if the font has no Bangla, the editor names the fallback font | ✅ scripted + screenshot (assistant); ☐ **user check that the Bangla looks right to a reader** |
| 5.3 | In the text editor change font, size, colour, alignment, outline, shadow, panel; Save Style… "Promo" | Preview updates live; "Add Promo" appears under Add Text ▾ | ✅ UI tests (assistant); ☐ user check |
| 5.4 | Add Logo, Add Image… (transparent PNG), Add Shape (bar) | Logo top-right for the whole video; transparency kept; bar at the bottom; each on the Overlays lane (stacked when overlapping) | ✅ scripted + screenshot (assistant); ☐ user check |
| 5.5 | Click an overlay on the lane, Properties → Edit…; change start/duration/position; Delete; Ctrl+Z | Changes applied; Delete removes it; Undo restores it | ✅ UI tests (assistant); ☐ user check |
| 5.6 | Add Music…: choose an audio file, start, from/to, volume 80 %, fades | Music item on the Music lane; summary shows its time range | ✅ scripted (assistant); ☐ user check |
| 5.7 | Select a video clip → Properties: volume 40 %, then Mute | Volume stored; Mute sets 0; Ctrl+Z restores | ✅ UI tests (assistant); ☐ user check |
| 5.8 | Select nothing → Properties → Audio mix: Video sound 50 %, Music 100 % → Export | Export succeeds | ✅ scripted, 7.5 s vertical video in ~7 s (assistant); ☐ user check |
| 5.9 | **Watch the export** on a PC player and a phone | Text sharp and correctly shaped (Bangla + English), shown only in its time window with fades; logo and bar where placed | ☐ **pending user check — the assistant only checked frames** |
| 5.10 | **Listen to the export** | Music starts/ends where placed, fades in/out, balance with the video sound as set; no distortion | ☐ **pending user check — the assistant only measured levels** |
| 5.11 | Choose another brand (or "No brand") in Properties, Apply Brand to Text | New text uses the new brand's fonts/colours; Apply restyles existing text; Undo reverts; switching brands alone changes nothing existing | ✅ UI tests (assistant); ☐ user check |
| 5.12 | Delete a brand in use | Project's brand becomes "No brand"; existing overlays unchanged | ✅ UI test (assistant); ☐ optional |
| 5.13 | Save, close and reopen the project | Overlays, music, mix and brand choice restored | ✅ scripted (assistant); ☐ user check |
| 5.14 | Rename the music file, re-check media, Export | Export refused naming the missing music file | ✅ unit-tested (assistant); ☐ optional |

_Phase 6 renamed two menu items used above: **File → Export Video…** is now **File →
Review & Export…**, and **File → Preview Render** is now **File → Make Preview** (it
plays in the app)._

## Phase 6 — Approval & export workflow

| # | Step | Expected | Result |
|---|---|---|---|
| 6.1 | Open a project with clips, File → Review & Export… (Ctrl+E) | Review & Export window opens next to the editor; status "No preview yet"; *Render Final Video* disabled with "Make a preview and approve it first" | ✅ 2026-12-10 scripted real app + screenshot (assistant); ☐ user check |
| 6.2 | Choose the preset "Vertical 9:16 — 1080×1920", Make Preview | Progress bar "Making preview…" + Cancel; within seconds the preview plays in the window with the orange PREVIEW banner and the watermark at the top | ✅ scripted, 304×540 in 2–4.5 s (assistant); ☐ **user check that it plays smoothly on your screen** |
| 6.3 | Play, pause, scrub, step frames, change the volume in the player | Controls work; no external player opens | ✅ UI tests + screenshot (assistant); ☐ user check |
| 6.4 | Request Changes…, type a note, OK | Status "Changes requested"; the note appears in the checklist; final render still disabled | ✅ scripted + screenshot (assistant); ☐ user check |
| 6.5 | Back to Editing, change something (e.g. trim a clip), Ctrl+E again | Window hidden, then shown again with "Preview outdated" (orange) | ✅ scripted + screenshot (assistant); ☐ user check |
| 6.6 | Make Preview again, tick the change request, Approve Preview | Status "Approved for final export" (green); *Render Final Video* enabled | ✅ scripted + screenshot (assistant); ☐ user check |
| 6.7 | Render Final Video (Standard) | Progress "Rendering FINAL video… n %" + Cancel; result message (no upload); file 1080×1920 without watermark | ✅ scripted, 11.5 s video in 12–16 s (assistant); ☐ **user: watch the final video on a PC player and a phone** |
| 6.8 | Render Final Video again to the same file name (type it back into Save as) | "Replace file?" — No keeps the old file unchanged | ✅ scripted, file byte-identical (assistant); ☐ user check of Yes |
| 6.9 | Start a final render and press Cancel | Stops; "Render cancelled — no file was written"; history shows "Cancelled" | ✅ UI test (assistant); ☐ user check |
| 6.10 | Export History… | Table with date, result, file, format, length, size, approved; Play / Show Folder open the system player / Explorer; Remove from History keeps the video file | ✅ scripted + screenshot (assistant); ☐ user check |
| 6.11 | Manage Presets… → New…: 4:5, 720 px, 25 fps → OK; then Duplicate a built-in, Edit, Delete | Preset listed with "Portrait 4:5 · 720×900 · 25 fps"; built-ins cannot be edited or deleted | ✅ UI test + screenshot (assistant); ☐ user check |
| 6.12 | Render each built-in shape (9:16, 16:9, 1:1, 4:5) | 1080×1920, 1920×1080, 1080×1080, 1080×1350 files | ✅ integration test with real FFmpeg (assistant); ☐ optional |
| 6.13 | Tools → Settings → untick "Require approval…" → OK; Review & Export | *Render Final Video* enabled without a preview ("Approval is turned off") | ✅ UI test (assistant); ☐ user check |
| 6.14 | Save, close and reopen an approved project | Still "Approved"; change requests kept; the preview plays again | ✅ unit test (assistant); ☐ user check |
| 6.15 | Export to a nearly full drive (e.g. a small USB stick) | Refused before starting with "Not enough free disk space…", or stopped with "The disk ran out of space…"; no partial file; nothing else changed | ✅ unit tests with simulated free space (assistant); ☐ **user check on a real full drive (optional)** |
| 6.16 | Look for any upload / publish option | None exists; result messages say the video was saved on this computer only | ✅ code review (assistant) |

## Phase 7 — AI & external API integration

No real provider was contacted during development. Steps marked **real key** send a
small request to your provider and **may cost money** — only do them if you agree.

| # | Step | Expected | Result |
|---|---|---|---|
| 7.1 | With no provider set up, open AI → AI Assistant… (Ctrl+Shift+A) | Message that AI is optional; *Review & Send…* disabled; editing, preview and export work as before | ✅ UI test + screenshot (assistant); ☐ user check |
| 7.2 | AI → AI Providers… | The status line says "API keys are stored in Windows Credential Manager." | ✅ read-only check of the real backend (assistant); ☐ user check |
| 7.3 | Add… → OpenAI-compatible endpoint without a base URL; then type `abc` | *Save* disabled with an explanation in both cases | ✅ UI test (assistant); ☐ user check |
| 7.4 | Add a provider with your **real key**, Save; open Windows *Credential Manager* → Windows Credentials | An entry "CreativeStudio AI" exists; the key appears nowhere in `%APPDATA%\CreativeStudio\ai_providers.json`, the project folder or the log | ✅ with a fake store (assistant); ☐ **user check with the real store** |
| 7.5 | Edit the provider: key field empty, change the model, Save | The key is kept (still "default", no "no key" flag) | ✅ UI test (assistant); ☐ user check |
| 7.6 | **Real key:** Test Connection (list and editor) | "Connected. N model(s)…"; in the editor the model list fills. Only the model list is requested | ✅ fake server (assistant); ☐ **user check per provider you use** |
| 7.7 | Test Connection with a wrong key | "connection failed" with the provider's message (e.g. invalid API key) | ✅ fake server (assistant); ☐ user check |
| 7.8 | Unplug the network / disable Wi-Fi, Test Connection | "Could not reach … Check the internet connection…" message; the app keeps working | ✅ unit test (assistant); ☐ user check |
| 7.9 | AI Assistant → Title generation, notes "test", Review & Send… → **Cancel** | Consent dialog shows provider, host, "external service — the data leaves this computer", model, included items, exact text, size, usage and the cost warning; after Cancel: "Not sent." | ✅ UI test + screenshot (assistant); ☐ user check |
| 7.10 | **Real key:** the same, but **Send** | Answer appears (titles one per line); "Answer from …; N tokens reported"; *Copy Answer* works | ☐ **user check per provider you use** |
| 7.11 | Select a title → Add Selected as Text… | The normal text editor opens pre-filled; OK adds it to the timeline, Cancel adds nothing | ✅ UI test (assistant); ☐ user check |
| 7.12 | Scene descriptions with *Still images* ticked | Consent dialog shows one small image per clip; **real key:** the answer describes them | ✅ real FFmpeg + fake server (assistant); ☐ **user check with a vision-capable model** |
| 7.13 | Set *Requests per day* to 1, send twice | The second request is refused with "daily limit … reached"; nothing sent | ✅ UI test (assistant); ☐ user check |
| 7.14 | Disable the provider (or all providers) | Assistant says no provider is enabled; editing unaffected | ✅ unit + UI tests (assistant); ☐ user check |
| 7.15 | Remove the provider (confirm) | Gone from the list; the "CreativeStudio AI" entry for it is gone from Credential Manager | ✅ fake store (assistant); ☐ **user check with the real store** |
| 7.16 | Task Models tab: choose another provider/model for Captions | The assistant shows that provider/model for Captions | ✅ UI test (assistant); ☐ user check |
| 7.17 | Optional: `$env:CREATIVE_STUDIO_TEST_REAL_KEYRING = "1"; .\.venv\Scripts\python -m pytest tests\integration\test_credentials_real.py` | 1 passed (writes and deletes one dummy entry "CreativeStudio AI test") | ☐ not run (needs your approval) |

## Phase 8 — AI-assisted editing workflow

No real provider was contacted during development. Steps marked **real key** send
footage information (and, if ticked, small still images) to your provider and **may cost
money** — only do them if you agree.

| # | Step | Expected | Result |
|---|---|---|---|
| 8.1 | With no provider enabled: AI → AI Edit Assistant… (Ctrl+Alt+A) | Window says AI editing is optional; *Review & Send…* disabled; all manual editing works | ✅ UI test (assistant); ☐ user check |
| 8.2 | Select 3–5 items in the Media Library → right-click → AI Edit with Selected… | The window opens with exactly those items ticked | ✅ UI test (assistant); ☐ user check |
| 8.3 | Describe the video, Review & Send… → Cancel in the consent dialog | Consent shows the footage list (F1…), what is included and the stills; "Not sent. Nothing was changed." | ✅ UI test + screenshot (assistant); ☐ user check |
| 8.4 | **Real key** (OpenAI, Anthropic, Gemini or a local endpoint): Review & Send… → Send | A proposal appears: Overview with checks and the structured recipe; Footage, Sequence, Text & Captions and Music tabs filled. If the provider rejects the structured-output option, its error is shown | ✅ fake server (assistant); ☐ **user check per provider you use — Gemini especially** |
| 8.5 | Check the footage descriptions against your footage | Descriptions match what the stills show; items without a still say "no — guess from file info" | ☐ **user check with a real key** |
| 8.6 | Change a clip's From/To, move a clip up, untick a caption, edit a title text | The planned length and counts update | ✅ UI test (assistant); ☐ user check |
| 8.7 | Apply Accepted… → No; then Apply Accepted… → Yes | No: nothing changes. Yes: the timeline shows the accepted clips, texts and music | ✅ UI test (assistant); ☐ user check |
| 8.8 | Edit → Undo (Ctrl+Z) | The timeline is exactly as before the AI edit | ✅ unit + UI tests (assistant); ☐ user check |
| 8.9 | Request Revision… "make it shorter" → Send | Consent again; the request contains the previous proposal with your decisions; a revised proposal appears | ✅ UI test (assistant); ☐ user check with a real key |
| 8.10 | Reject Proposal | Proposal cleared, nothing changed | ✅ UI test (assistant); ☐ user check |
| 8.11 | After applying: Review & Export → Make Preview → Approve → Render Final Video | A normal MP4 with the AI-proposed order, trims, crossfades, texts and music | ✅ integration test + scripted real app, 12.1 s 1920×1080 MP4 (assistant); ☐ **user: watch the result** |
| 8.12 | Tools → Settings → untick "Ask for confirmation before applying…" → Apply Accepted… | Applied without the summary dialog (still only when you press the button) | ✅ UI test (assistant); ☐ user check |
| 8.13 | Add after the current clips (instead of Replace) | Existing clips stay; the AI clips follow them | ✅ unit + UI tests (assistant); ☐ user check |
