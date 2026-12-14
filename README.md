# Creative Studio

A Windows-first desktop application for turning your own photos, videos and audio into
finished creative outputs — promotional videos, social reels/shorts, product ads,
educational clips and personal projects. Local-first, non-destructive, with optional
AI assistance that you control.

> **Status:** Phase 6 complete. You can create projects, import and organise media,
> preview and trim videos, arrange clips and photos on a timeline with cuts and
> crossfades, add **text (Bangla and English), logos, images and shapes**, add
> **background music** mixed with the video's own sound, keep reusable **brand
> profiles** and text styles, and go through a **review and approval workflow**: make a
> low-resolution preview, watch it inside the app, approve it or note change requests,
> then **render the final H.264 MP4** in a 9:16, 16:9, 1:1 or 4:5 export preset, with
> progress, Cancel and an export history. Nothing is ever uploaded or published. See
> `IMPLEMENTATION_STATUS.md` and `PROJECT_PLAN.md`.

## Requirements

- Windows 10/11 (64-bit)
- Python 3.12 (3.13 should work; 3.12 is what is tested)
- FFmpeg and FFprobe (64-bit) — see below. `ffplay` (included in the usual Windows FFmpeg
  builds) is used for preview sound; without it, preview is silent
- ~300 MB disk for the virtual environment, plus space for caches and exports

GPU acceleration is optional and will be detected automatically. CPU rendering always works.

## Setup

Run in PowerShell from the project folder (the path contains a space, so keep the quotes):

```powershell
cd "d:\video editing"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt     # runtime + test dependencies
pip install -e . --no-deps              # makes `creative_studio` importable anywhere
```

Runtime only (no test tools): `pip install -r requirements.txt` instead of
`requirements-dev.txt`.

### Installing FFmpeg

Recommended (user-level install, adds FFmpeg to your PATH):

```powershell
winget install --id Gyan.FFmpeg -e
```

Alternatives:
- Portable: download a 64-bit build from https://www.gyan.dev/ffmpeg/builds/ and extract
  it so that `tools\ffmpeg\bin\ffmpeg.exe` and `ffprobe.exe` exist in the project folder.
- Anywhere else: choose the files in **Tools → Settings** and press **Test FFmpeg**.

The app looks for FFmpeg in this order: Settings → `tools\ffmpeg\bin` → `PATH` →
the current PATH stored in the Windows registry (so a fresh winget install is found
without restarting) → common install folders. The status bar shows the result.

On start-up the app also tests which H.264 encoders actually work (CPU `libx264`,
NVIDIA NVENC, Intel Quick Sync, AMD AMF) with a one-second test encode, and caches the
result. Use **Tools → Re-check FFmpeg and Encoders** after changing drivers.

### Dependencies

| Package | Purpose | File |
|---|---|---|
| PySide6-Essentials 6.12.0 | Desktop UI | `requirements.txt` |
| keyring 25.7.0 | API keys in Windows Credential Manager (AI providers) | `requirements.txt` |
| pytest 9.2.0 | Tests | `requirements-dev.txt` |
| pytest-qt 4.5.0 | UI tests | `requirements-dev.txt` |

`pyproject.toml` holds package metadata and pytest configuration.

## Using projects and media

1. **File → New Project…** — choose a name and location. A project is a folder containing
   `project.json` (references and settings), `cache\` (thumbnails) and `exports\`.
2. **Import Files…**, **Import Folder…** (includes subfolders) or drag files onto the
   Media Library. Supported: MP4, MOV, MKV, AVI, WEBM, M4V, MTS, WMV, FLV, 3GP, MPG ·
   JPG, PNG, WEBP, BMP, TIFF, GIF · MP3, WAV, M4A, AAC, FLAC, OGG, OPUS, WMA — as far as
   the installed FFmpeg can read them. Files that cannot be read are listed afterwards.
3. Browse in **grid** or **list** view; search, filter by type/category, sort, and
   right-click to set categories, relink, show in Explorer or remove.
4. **File → Save** (Ctrl+S). The title shows `*` while there are unsaved changes.

Your files are never copied, moved, changed or deleted. "Remove from Project" only
removes the reference. If a file is moved or renamed, it is marked **MISSING**:
- use **Find Missing…** and pick the folder it is now in (renamed files are recognised
  by content), or right-click → **Relink…** to choose it directly;
- if you move the project folder together with media stored inside it, links are
  repaired automatically when the project is opened.

A warning appears when the drive holding the project has less than 2 GB free
(`low_disk_space_gb` in settings).

## Preview, trimming and the timeline

**Preview (centre)** has two modes:

- **Source** — click a library item to preview it. Play/pause (**Space**), step one frame
  (**,** / **.**, or **←** / **→** when the preview has focus), drag the position bar to scrub.
  Choose the part to use with **Set In (I)** / **Set Out (O)** or by typing the times;
  the yellow band shows the selection and **Play In→Out** checks it. **Add to Timeline**
  appends that part as a clip. Photos get a **Show for** duration instead (default 3 s).
- **Timeline** — plays all clips one after another. Click the timeline ruler (or a clip)
  to jump there.

**Timeline (bottom)**:

| Action | How |
|---|---|
| Add media | Drag items from the library onto the timeline (drop where you want them), right-click → **Add to Timeline**, **Add Selected Media**, or **Edit → Add Selected Media to Timeline** (Ctrl+T) |
| Reorder | Drag a clip left/right, or **◀ Move** / **Move ▶** (Alt+←/→) |
| Trim an existing clip | Double-click it (or **Edit…** / Enter) → change In/Out in the preview → **Update Clip** |
| Remove | Select and press **Delete** (Ctrl+click selects several). The media stays in the library |
| Undo / Redo | **Ctrl+Z** / **Ctrl+Y** (also in the Edit menu and the timeline toolbar) |
| Zoom | Zoom slider, **Fit** |

The timeline is saved in `project.json` and restored when the project is opened. Undo
history covers timeline edits in the current session; it is cleared when another project
is opened. Audio files go on the music lane (see *Text, graphics, branding and audio*
below), not on the video track. Removing a library item that is used on the timeline asks first and
removes its clips too (this cannot be undone).

**How preview works (lightweight by design):** FFmpeg decodes frames already scaled down
to the preview size (360p / 540p / 720p, chosen next to the volume slider) and streams
them to the app; sound is played by `ffplay` without a window. Nothing is written to
disk and originals are only read. On the reference PC (i5-7500) 1080p footage previews
at full frame rate. Very heavy footage (4K, HEVC) may play with dropped frames — lower
the preview size; proxies are planned for a later phase.

## Output format and exporting

**File → Project Settings…** chooses the output format, saved with the project:

| Setting | Options |
|---|---|
| Format | Vertical 9:16 (1080×1920, phone / short-form video), Horizontal 16:9 (1920×1080 or 1280×720), Square 1:1, Portrait 4:5, Vertical 720×1280, or any custom size (even numbers, 16–7680 px) |
| Frame rate | Any rate 1–120 fps; common rates (24, 25, 30, 50, 60, 29.97, 23.976) in a list |
| Fit footage | **Fit** — the whole picture is visible, with black bars where the shape differs; **Fill** — the frame is filled and the edges are cropped |
| New image duration | How long photos are shown when added (default 3 s); existing clips keep their length |

**Transitions:** select one or more clips on the timeline and choose **Transition → Cut**
or **Crossfade** (and its length, 0.1–5 s) in the timeline toolbar, or right-click →
**Crossfade into Next Clip**. The transition applies between the selected clip and the
*next* one; the clips overlap on the timeline (yellow ✕ marker) and the video becomes
shorter by the crossfade length. A crossfade never uses more than half of either clip.
Undo works as for other edits. *The preview shows a crossfade as a cut; the exported
video has the real crossfade (picture and sound).*

### Review, approval and final export

**File → Review & Export…** (Ctrl+E) opens the Review & Export window. It is not modal:
the editor stays usable next to it. Work through it top to bottom:

1. **Export format.** Choose an export preset, or **Project format** (the Project
   Settings above). Built-in presets: Vertical 9:16 (1080×1920 and 720×1280), Landscape
   16:9 (1920×1080 and 1280×720), Square 1:1 (1080×1080), Portrait 4:5 (1080×1350), all
   30 fps. **Manage Presets…** creates your own: aspect ratio (9:16, 16:9, 1:1 or 4:5),
   resolution (the length of the shorter side, 240–2160 px; common sizes 480/720/1080/
   1440/2160 in a list), frame rate (1–120 fps), Fit or Fill, and default quality.
   Built-in presets cannot be changed; **Duplicate** one to make your own version. The
   last preset used is remembered.
2. **Make Preview** (also **File → Make Preview**, Ctrl+Shift+E). Renders a quick
   low-resolution version (at most 540 px high) with a **"PREVIEW · low resolution · not
   the final video"** watermark. It plays in the window: play/pause, frame steps,
   scrubbing and volume. A **PREVIEW** banner above the picture makes clear it is not the
   final video.
3. **Approve Preview** when it looks right, or **Request Changes…** to write a note
   ("logo smaller", "title later"). Change requests stay with the project as a checklist:
   tick an item when it is done, or remove it. **Back to Editing** hides the window and
   returns to the editor.
4. **Render Final Video** — a separate, clearly labelled section. Choose where to save
   (default `<project>\exports\<project name>.mp4`; a number is added if that name
   exists), the quality (**Draft**, **Standard** or **High**) and the encoder. The encoder
   is **libx264 (CPU)**, which always works; a hardware encoder (NVIDIA, Intel, AMD)
   appears only if it passed the test encode on this PC. The final video has no
   watermark.

**Approval rule.** By default (**Tools → Settings → Require approval of a preview before
the final export**), *Render Final Video* is only possible after you approved a preview
of **exactly the current project in the chosen format**. Any edit after the preview
(trim, transition, text, music, mix, replaced media) or a different format makes the
preview "outdated", and it must be made and approved again. Undoing back to the approved
version restores the approval. Requesting changes withdraws an approval. Turn the setting
off to render the final video without a preview.

Status shown in the window: *No preview yet* → *Preview ready — watch it, then approve or
request changes* → *Approved for final export*, or *Changes requested* / *Preview
outdated*.

Rendering runs in the background. Progress and **Cancel** are shown in the Review & Export
window (labelled "Making preview" or "Rendering FINAL video") and in the status bar (also
**File → Cancel Render**). When the final render finishes you can play the video or open
its folder. If it fails, the reason is shown and the full FFmpeg messages are in the log
(Help → Open Log Folder).

**Existing files are never overwritten without asking.** If the chosen file already
exists you are asked whether to replace it; *No* keeps the old file untouched.

**Export history** (**File → Export History…**, or the button in the window) lists every
final export of the project: date and time, result (completed, failed, cancelled), file,
size and frame rate, length, file size and whether it was approved. **Play** and **Show
Folder** open the file with your system's player or file manager. **Remove from History**
only forgets the entry and never deletes the video. Files that were moved or deleted
are marked. Previews are not listed. The history is kept in
`<project>\export_history.json` and is written immediately, even if you close without
saving.

**Nothing is published or uploaded.** Final videos are only saved on this computer;
the app has no upload or social-media publishing feature.

**Low disk space.** Before a preview or final render starts, the free space on the
output and cache drives is compared with an estimate of the file size plus a safety
margin, and the render is refused with a clear message if it is too low. While FFmpeg
runs, free space is checked every 2 seconds; below 64 MB the render is stopped. If the disk
fills up anyway, the message says so ("The disk ran out of space…"), the unfinished file
is removed, and nothing else is changed.

What the export contains: every timeline clip with its In/Out trim, photos shown for
their duration, all scaled to the project format (Fit or Fill), constant frame rate,
H.264 video (`yuv420p`, plays everywhere) and AAC stereo audio at 48 kHz. Clips without
sound and photos get silence so the sound stays in sync. Phone videos are turned
upright automatically. The file is optimised for streaming (`faststart`).

Safety: original media is only read. Working files (filter description, FFmpeg log, the
video being written) are kept in `<project>\cache\render_tmp\` and removed afterwards;
the finished file is checked with FFprobe (length, size, streams) before it is moved to
its destination, so a failed or cancelled export never leaves a half-written file. An
export can never be saved over one of the project's original media files. Free disk
space is checked before rendering starts.

## Text, graphics, branding and audio

Below the video track the timeline has two lanes: **Overlays** (text, logos, images,
shapes) and **Music**. Items that overlap in time are stacked in rows. Click an item to
select it, double-click (or **Edit…**) to change it, **Delete** to remove it. All of it
is undoable and saved with the project.

| To… | Do this |
|---|---|
| Add text | **Add Text** (or Edit → Add Text, Ctrl+Shift+T). The arrow next to it lists the styles: **Title**, **Subtitle**, **Caption**, **Lower third** and your own saved styles. New text starts at the playhead |
| Style text | In the text editor: font, size, bold/italic, colour, alignment, outline, shadow, a background panel (colour, opacity, padding, rounded corners) and the wrap width. **Save Style…** keeps the look as a reusable named style |
| Bangla text | Type or paste it — Bangla and English can be mixed in one line. If the chosen font has no Bangla letters, the editor says so and the Bangla part is drawn with an installed Bangla font (Nirmala UI on Windows 10/11) |
| Position | Nine standard positions (inside a 5 % safe margin) plus exact X/Y percentages |
| Timing | Start, duration (**Whole video** button), fade in/out, opacity |
| Add a logo | **Add Logo** uses the project brand's logo; without one you choose an image. Transparent PNGs keep their transparency. Logos start at the top-right for the whole video |
| Add an image | **Add Image…** — any PNG, JPEG, WebP or BMP, sized as a percentage of the frame width |
| Add a shape | **Add Shape** — a full-width bar at the bottom (handy behind subtitles); the arrow offers a rectangle or an ellipse. Colour, size, rounded corners, opacity |
| Add music | **Add Music…** (Ctrl+M) — choose an audio file from the Media Library, where it starts on the timeline, which part of the file (from/to), volume (0–200 %) and fade in/out. **Fit to video** uses as much music as fits |
| Change a clip's own sound | Select the clip → **Properties**: volume 0–200 % or **Mute** |
| Balance music and video sound | Select nothing → **Properties → Audio mix**: *Video sound* and *Music* levels |

The overlay editor shows a live preview in the project's output shape, drawn by the same
code as the export, on top of a still from the video.

**Brand profiles** (Tools → Brand Profiles…): create as many as you like — name, logo,
five colours (primary for titles, secondary for panels and shapes, accent, text,
background) and a heading and a body font. Profiles are shared by all projects; each
project uses one brand or **none** (Properties → Brand). With a brand chosen, the text
styles, new shapes and **Add Logo** use its fonts, colours and logo; **Apply Brand to
Text** restyles existing text (undoable). Changing or deleting a brand never changes
existing overlays by itself. The logo is copied into the app's brand folder; your
original file is not touched.

**Music and rights:** the app contains no music and never adds any by itself. Only use
audio you have the right to use.

How it is exported: text and graphics are drawn by Qt into transparent PNG images in the
render's working folder (this gives correct shaping of Bangla conjuncts and any
installed font) and composited by FFmpeg at their exact time and position, with fades.
Music is cut to its part, resampled, given its volume and fades, placed at its start and
mixed with the video's own sound without automatic level changes (a limiter only
catches peaks). Everything is cut at the end of the video.

*The preview monitor plays the video track only — no overlays, music or volume changes.
Use **File → Make Preview** to see and hear the complete result.*

## AI suggestions (optional)

AI features are **optional**. Nothing in the editor needs them, and with no provider set
up (or all providers disabled) everything else works as before.

**Set up a provider** — **AI → AI Providers…**:

| Provider type | What you need | Notes |
|---|---|---|
| OpenAI | An API key from your OpenAI account | Optional organization and project IDs |
| Anthropic (Claude) | An API key from the Anthropic Console | Suggested model `claude-opus-5-5` |
| Google Gemini | A Gemini API key from Google AI Studio | |
| OpenAI-compatible endpoint | The endpoint's base URL (e.g. `http://localhost:11434/v1` for a local server) | API key optional |

- **Add… / Edit… / Remove / Enable–Disable / Set as Default / Test Connection.** *Test
  Connection* only asks the provider for its list of models (no project information is
  sent); in the editor it fills the model list.
- The **API key** is typed into a password field and saved **only in Windows Credential
  Manager** (entry "CreativeStudio AI"). It is never written to a project, a settings
  file or the log. When editing, leave the field empty to keep the saved key. If the
  credential store cannot be used, the app says so and does **not** save the key
  anywhere else.
- **Limits** per provider (checked before every request): maximum answer length,
  maximum request text, maximum still images, requests per day, tokens per day, timeout.
  Usage per day is counted locally.
- **Task Models** tab: choose a provider and model for each task (empty = the default
  provider and its model).

**Ask for suggestions** — **AI → AI Assistant…** (Ctrl+Shift+A):

1. Choose a task: *Creative suggestions, Video structure suggestions, Caption writing,
   Title generation, Scene descriptions, Editing recommendations, Social media content
   ideas*.
2. Optionally choose another provider/model and type your own notes.
3. Tick what may be included: project name/format/length; list of clips and music
   timing; file names (never folders); text shown in the video; your open change
   requests; still images (one small JPEG frame per clip, made by FFmpeg).
4. **Review & Send…** builds the request on this computer — nothing is sent yet — and
   shows **exactly** what will be sent: the provider, the host it goes to (and whether
   that is this computer or an external service), the model, the list of included
   information, the full text, the images, the estimated size and your usage today.
   The app does not know your provider's prices or free allowance, so it warns that the
   request **may cost money**. Only **Send** sends it (Cancel is the default button).
5. The answer appears in the window. It is only a suggestion: *Copy Answer*, or for
   titles and captions select a line and *Add Selected as Text…*, which opens the normal
   text editor so you decide.

Provider errors are shown as the provider reported them (wrong key, no access, unknown
model, rate limit, quota or billing, server error, blocked by the provider's safety
filter, no connection, timeout). Cancel stops waiting, but a request that already reached
the provider may still be processed and charged.

## AI-assisted editing (optional)

**AI → AI Edit Assistant…** (Ctrl+Alt+A), or right-click footage in the Media Library →
**AI Edit with Selected…**. The AI proposes an edit of *your own* footage; it never edits
the project by itself and it cannot add or change pictures. Manual editing works exactly
as before, with or without a provider.

1. **Footage:** tick the videos, photos and music the AI may use (*Use Library Selection*
   takes the Media Library selection). Missing files are not offered.
2. **The video you want:** describe it, optionally set a target length, and choose whether
   file names (never folders) and one small still image per video/photo are included.
   Without stills the AI cannot know what the footage shows — its descriptions are then
   marked "not seen".
3. **Review & Send…** shows the exact request in the consent dialog (as for every AI
   request). The provider is asked for a **structured editing recipe** (JSON with a fixed
   schema, using the provider's structured-output feature).
4. **The proposal** is validated by the app before you see it, then shown completely:
   - *Overview*: summary, notes, every check the app made (dropped or corrected values,
     footage the AI did not see) and the structured recipe itself;
   - *Footage*: description and category per item (*Apply category* sets it in the
     library);
   - *Sequence*: order (Move Up/Down), part of each clip (From/To), length, role
     (opening/middle/closing), transition and crossfade length, reason;
   - *Text & Captions*: text (editable), start, duration, style;
   - *Music*: start, position in the file, volume, fades.
   Untick anything you reject and change any value.
5. **Apply Accepted…** checks everything again and — with the setting *Ask for
   confirmation before applying an AI edit proposal* (Tools → Settings, on by default) —
   shows a summary first. *Replace the timeline* swaps clips, text overlays and music
   (logos, images and shapes stay); *Add after the current clips* appends. It is **one
   undo step** (Ctrl+Z). Then use Review & Export as usual: the change needs a new preview
   and approval before the final export.
6. **Request Revision…** sends the proposal with your accept/reject marks, your edits and
   your feedback (after the consent dialog again). **Reject Proposal** discards it.

Safety: the recipe can only name the footage you ticked, give numbers within the
footage's real length and choose from fixed lists (transitions cut/crossfade, four text
styles, three roles, nine categories). Text is drawn as an image like any text overlay.
The AI's answer is never run as code and never reaches FFmpeg: the existing render engine
renders the resulting timeline like a manual edit.

## Launch

```powershell
.\.venv\Scripts\Activate.ps1
python -m creative_studio
```

Options:

| Option | Meaning |
|---|---|
| `--log-level DEBUG` | Override the log level for this run |
| `--smoke-test` | Start, show the window, wait for the FFmpeg check, exit (0 = OK, 3 = timeout) |
| `--version` | Print the version |

## Tests

```powershell
.\.venv\Scripts\python -m pytest              # everything
.\.venv\Scripts\python -m pytest tests\unit   # fast unit tests only
.\.venv\Scripts\python -m pytest -m "not integration"
```

Tests never touch your real settings or logs: each test uses a temporary
`CREATIVE_STUDIO_HOME`. Tests never call a real AI provider (a local fake server on 127.0.0.1 is used)
and never use the real Credential Manager; the optional real round trip runs only with
`$env:CREATIVE_STUDIO_TEST_REAL_KEYRING = "1"`. Manual checks are listed in `docs/MANUAL_TESTS.md`.

## Where data is stored

| What | Location |
|---|---|
| Settings | `%APPDATA%\CreativeStudio\settings.json` |
| Logs | `%LOCALAPPDATA%\CreativeStudio\logs\creative_studio.log` (rotated, 5 × 1 MB) |
| App cache (encoder test results) | `%LOCALAPPDATA%\CreativeStudio\cache\` — changeable in Tools → Settings |
| Projects | Folders you choose; default `Documents\Creative Studio Projects` |
| Thumbnails, preview renders (`cache\previews\`) and other generated data | `<project>\cache\` — Tools → Clean Project Cache |
| Exported videos | `<project>\exports\` by default, or wherever you choose |
| Review state and change requests | Inside `<project>\project.json` |
| Export history | `<project>\export_history.json` |
| Your export presets | `%APPDATA%\CreativeStudio\export_presets.json` |
| Brand profiles and their logo copies | `%APPDATA%\CreativeStudio\brands\` |
| Saved text styles | `%APPDATA%\CreativeStudio\text_styles.json` |
| AI provider settings (no keys) | `%APPDATA%\CreativeStudio\ai_providers.json` |
| AI usage counter (requests and tokens per day) | `%APPDATA%\CreativeStudio\ai_usage.json` |
| API keys | Windows Credential Manager only (entry "CreativeStudio AI") — never in files |

Set `CREATIVE_STUDIO_HOME` to keep all of the above (except projects) in one folder.
Original media files are never modified.

## Project layout

```
src/creative_studio/   app, core, media, services, ai, storage, templates, ui, resources
tests/                 unit, ui, integration
docs/                  manual test checklist and design notes
tools/                 developer scripts; optional portable FFmpeg in tools\ffmpeg\bin (not committed)
```

## Troubleshooting

- **`Activate.ps1` cannot be loaded** — run
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or call
  `.\.venv\Scripts\python.exe` directly without activating.
- **`No module named creative_studio`** — run `pip install -e . --no-deps` inside the venv.
- **Qt platform plugin "windows" errors** — do not install `opencv-python` (non-headless)
  or a second Qt binding in the same environment.
- **App does not start / closes immediately** — check the log file (location above);
  run with `--log-level DEBUG`.
- **Settings seem reset** — a corrupt settings file is renamed to
  `settings.json.corrupt-<timestamp>` and defaults are used; the log says why.
- **A file shows "Changed"** — its content differs from when it was imported (edited or
  re-exported). Re-import it, or right-click → Relink… to accept the new version.
- **Thumbnails missing or wrong** — Tools → Clean Project Cache… → Remove all; they are
  recreated automatically.
- **Status bar says "FFmpeg: not available"** — install FFmpeg (above), or set its path
  in Tools → Settings and press **Test FFmpeg**. If you set a path that is wrong, the app
  reports it rather than silently using another FFmpeg; clear the field to auto-detect.
- **Only `libx264 (CPU)` is listed** — normal on PCs without a supported GPU encoder.
  The log (`Help → Open Log Folder`) records why each hardware encoder failed, e.g.
  "minimum required Nvidia driver for nvenc is 610.00" on older NVIDIA cards.
- **`ffmpeg` works in a new terminal but not in an already-open one** — that terminal has
  the old PATH; open a new one. The app itself reads the current PATH from the registry.
- **Preview has no sound / the volume control is greyed out** — `ffplay.exe` was not
  found next to `ffmpeg.exe`. Use a full FFmpeg build (e.g. the winget package above).
- **Preview is choppy** — choose a lower preview size (e.g. "Preview 360p"). This only
  affects the preview, never the exported video.
- **Sound starts a fraction of a second after the picture** (when you press Play and at
  each cut) — a known preview limitation: each clip's sound starts a new `ffplay` process,
  which took about 0.2–0.3 s to start on the reference PC. Exports are not affected.
- **Export fails with an FFmpeg message** — the message names the cause (e.g. a damaged
  or unreadable file). The full FFmpeg output is in the log. Missing originals are
  reported before rendering starts; relink them in the Media Library.
- **"Not enough free disk space"** — free space on the drive of the project (working
  files) and of the destination folder; the estimate includes a 200 MB margin.
- **Export is slow** — choose **Draft** quality, a smaller format (e.g. 1280×720 or
  720×1280) or a hardware encoder if one is listed. On the reference PC (i5-7500,
  libx264) a 1080×1920 30 fps export at Standard quality took about 1.2× the video length.
