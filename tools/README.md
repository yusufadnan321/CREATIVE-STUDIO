# tools/

Developer scripts (e.g. generating sample media for tests). Empty in Phase 0.

From Phase 1, a portable FFmpeg may optionally be placed in `tools\ffmpeg\bin\`
(`ffmpeg.exe`, `ffprobe.exe`); the application will look there before `PATH`.
FFmpeg binaries must not be committed to source control.
