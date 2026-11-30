# Manual Test Checklist

Record the date, result and tester for each run. Automated tests cover most logic;
these checks cover what needs a human eye.

## Phase 0 — Foundation

| # | Step | Expected | Result |
|---|---|---|---|
| 0.1 | `.\.venv\Scripts\python -m creative_studio --smoke-test` | Exit code 0; log contains "Smoke test passed" | ✅ 2026-11-30 (automated run by assistant) |
| 0.2 | `.\.venv\Scripts\python -m creative_studio` | Window "Creative Studio 0.0.1" opens, text says features are not yet implemented, status bar "Ready" | ☐ pending user check |
| 0.3 | Help → Open Log Folder | Explorer opens `%LOCALAPPDATA%\CreativeStudio\logs` | ☐ pending user check |
| 0.4 | Help → About | Dialog shows name and version | ☐ pending user check |
| 0.5 | File → Exit (or Ctrl+Q) | Application closes; log ends with "exited with code 0" | ☐ pending user check |
| 0.6 | Put `{ broken` into `%APPDATA%\CreativeStudio\settings.json`, launch | App starts normally; file renamed to `settings.json.corrupt-<timestamp>`; warning in log | ☐ optional |
