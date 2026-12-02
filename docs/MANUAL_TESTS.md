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
