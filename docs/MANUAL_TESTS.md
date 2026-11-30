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
