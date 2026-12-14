# Creative Studio — Project Rules

These rules are permanent and apply to every phase.

## 1. Product rules

1. The application is general-purpose. Never hard-code a business name, logo, menu,
   product, brand colour, social account, fixed template, language or AI provider.
   Identity-specific values belong in user projects, brand profiles or templates.
2. The application must be fully useful offline. Import, inspection, thumbnails,
   trimming, sequencing, overlays, audio mixing, transitions, rendering and project
   save/load must never require the internet or an API key.
3. FFmpeg performs real processing. Features must produce real, playable output — not
   instructions for another tool.
4. Original media is never modified, overwritten, moved or deleted. Temporary files,
   thumbnails, proxies and exports are written to separate directories, and the user
   can choose those directories.
5. Exports never silently overwrite an existing file; the user is asked first.
6. Important editing decisions are reviewable. AI output is always a proposal the user
   can preview, accept, reject or revise.
7. Never publish content automatically.
8. No music, sound effects, fonts, images or other content is bundled with the app or
   added to a project automatically. Users bring their own media and are reminded to use
   only content they have the right to use.
9. Brand profiles are created by the user, are optional and are chosen per project
   (a project may use none). No brand is assumed, and changing or deleting a profile
   never silently changes existing overlays.
10. Text must render correctly in any script the installed fonts support (shaping via
    Qt/HarfBuzz); Bangla and English, including mixed lines, are tested.
11. Preview and final export are always clearly distinguished: previews are low
    resolution, watermarked "PREVIEW", labelled in the player and never listed as
    exports. When the "require approval" setting is on (the default), the final render is
    only possible after the user approved a preview of exactly the current content in the
    chosen format; an edit or a different format requires a new preview and approval.
12. Rendering handles insufficient storage safely: free space is checked before a render
    starts and while it runs; a full disk stops the render with a clear message, removes
    the unfinished file and changes nothing else.

## 2. Hardware rules

1. CPU rendering (`libx264` / `aac`) must always work.
2. Never assume GPU acceleration. Detect hardware encoders at runtime with a real test
   encode and fall back silently to CPU if they fail.
3. Do not require large local AI models.
4. Long-running work (probing, thumbnails, analysis, rendering, network calls) runs in
   background workers. The UI thread must never block on it.
5. Keep memory bounded: stream through FFmpeg, never load whole videos into memory;
   caches have size limits.
6. Keep disk usage controlled: caches are cleanable from inside the app.

## 3. Security and privacy rules

1. API keys are never hard-coded, never committed, never written to project JSON or
   settings JSON, and never printed in logs or error messages.
2. API keys are stored in the OS credential store (Windows Credential Manager via
   `keyring`). If secure storage is unavailable, explain the problem and **ask the user**
   before using any alternative.
3. Keys are entered and managed by the user inside the application.
4. Never upload media or project information to an external service without explicit
   user consent. Before each cloud operation, show what data will be sent and to which
   provider.
5. Never make paid API calls or purchase services without explicit permission.
   Respect user-configured usage limits.
6. The app must keep working when no key exists, the network is down, a provider fails
   or a quota is exhausted — degrade gracefully with a clear message.
7. External processes are launched with argument lists (`subprocess` without
   `shell=True`). User-supplied paths are never interpolated into shell strings.
8. Logging uses a redaction filter for registered secrets and key-like patterns.
9. FFmpeg commands: file paths only as separate arguments with a `file:` prefix (never
   inside filter strings); filter graphs contain only generated numbers and labels and
   are passed as a file; image inputs disable pattern expansion. User text (e.g. titles)
   is never placed in a filter string — it is rendered to an image first.
10. Renders write to a working folder inside the project cache, are verified with
    FFprobe, and only then move to the destination. Cancelled or failed renders leave no
    partial files. An output path may never be one of the project's original media files.
11. User-chosen files that the app keeps (e.g. brand logos) are **copied** into the app's
    own folders; the user's original file is only read. Overlay images for a render are
    written to that render's working folder and removed with it.
12. **AI requests are two-step.** A request is first built locally (no network) and shown
    in full — provider, host (local or external), model, included information, exact
    text, images, estimated size, usage. Only the user's *Send* submits **that** request
    (checked by its digest), once. Nothing is sent automatically, in the background or on
    start-up; *Test Connection* sends no project data. Each kind of project information
    is included only when ticked; file names never include folders.
13. If secure key storage is unavailable, the app explains it and refuses to save the
    key — it never falls back to a plain file. Changing that needs the user's approval.
14. The app never assumes an API is free: the consent dialog warns that a request may
    cost money, user limits are checked before each send, and usage is counted even when
    the user cancels while waiting. AI answers are suggestions and never change the
    project without the user's own action.
15. Tests never call a real AI provider (a local fake server is used) and never use the
    real credential store unless explicitly enabled.
16. **AI output is data, never code.** AI answers are parsed as JSON against a fixed
    schema and validated value by value (references to selected footage only, finite
    numbers within the real media, fixed enums, plain text); anything else is dropped
    with a visible warning. AI text is never executed, never placed in a filter string
    or command line, and never used as a file path. Only the render engine creates FFmpeg
    arguments, from the ordinary timeline model.
17. **AI proposals are applied only by the user** (*Apply Accepted…*), after
    re-validation and — when the setting is on, which is the default — a confirmation
    with a summary; as one undoable step. There is no automatic application. The AI may
    only arrange and trim the user's own footage and propose text; it must not invent
    visual content, and descriptions of footage it was not shown are marked as such.

## 4. Development process rules

A. Work phase by phase.
B. Never implement every planned feature in one step.
C. Before starting a phase: inspect the code, read `PROJECT_PLAN.md`,
   `PROJECT_RULES.md` and `IMPLEMENTATION_STATUS.md`, and identify working functionality.
   The user writes every phase brief; do not plan or propose phases.
D. Do not rewrite working code without a clear, stated reason.
E. Preserve existing functionality when adding features.
F. Do not delete files or modify unrelated directories.
G. Ask the user for approval before:
   - major architectural changes;
   - installing unusually large dependencies;
   - running system-level commands (e.g. system-wide installs, PATH changes);
   - destructive operations;
   - accessing external services;
   - sending user data to an API;
   - making paid API calls.
H. Use reasonable defaults for small decisions; explain important ones.
I. Do not repeatedly ask questions that have already been answered.
J. If important information is missing, ask a clear, specific question.
K. Test each completed feature.
L. Fix errors before declaring a phase complete.
M. Keep documentation updated.
N. Write clear, maintainable, well-structured code.
O. Never present a placeholder as an implemented feature. Placeholders in the UI are
   visibly labelled "Not yet implemented".
P. Never claim a test passed unless it was actually executed.
Q. Do not introduce unnecessary frameworks or dependencies.
R. Do not start the next phase automatically; wait for user approval.

## 5. Definition of done (per phase)

A phase is complete only when:

- its requested features are implemented;
- the application launches successfully;
- relevant automated tests pass (actually executed);
- important manual tests are documented;
- existing functionality still works;
- no known critical errors remain;
- `README.md`, `IMPLEMENTATION_STATUS.md` and `CHANGELOG.md` are updated;
- remaining limitations are clearly explained.

End-of-phase report: what was implemented, files created/changed, tests and results,
known limitations, setup/dependency changes; then wait for the user's next phase brief
and approval (no next phase is proposed).

## 6. Coding standards

- Python 3.12, type hints on public functions, `from __future__ import annotations`
  where useful.
- PEP 8 naming; modules small and single-purpose. No "god" files — split when a module
  grows past roughly 400 lines or gains a second responsibility.
- Layering: `core` has no Qt or I/O side effects beyond serialization helpers; `media`,
  `ai` and `storage` do not import `ui`; `ui` talks to `services`, not directly to
  FFmpeg.
- Data models are dataclasses with explicit `to_dict` / `from_dict` and a
  `schema_version` for persisted formats; migrations are explicit functions.
- Use `pathlib.Path` for paths. Support paths with spaces and non-ASCII characters
  (the project root itself contains a space).
- Errors: raise specific exception types; the UI shows user-friendly messages and logs
  the details.
- No network calls at import time; no work in module top-level code.
- Tests: unit tests for `core`/`storage`; integration tests for FFmpeg behaviour use
  tiny media generated at test time (never real user media) and are skipped with a
  clear reason when FFmpeg is unavailable; UI smoke tests via `pytest-qt`.
- Dependencies are pinned in `requirements.txt`; every new dependency is justified in
  `CHANGELOG.md`.
- Logging: each module uses `log = logging.getLogger(__name__)`. Use `%`-style
  arguments (`log.info("x=%s", x)`), not f-strings, in log calls. Never log API keys,
  request headers or full request bodies; call `register_secret()` for any secret the
  app handles so the formatter redacts it.

## 7. Error-handling conventions

1. All deliberate application errors derive from `creative_studio.errors.CreativeStudioError`.
   Use the most specific subclass (`ConfigurationError`, `StorageError`,
   `ExternalToolError`, …); add new subclasses in `errors.py` only when a phase needs them.
2. Every such error carries two messages:
   - the exception message — technical detail for the log;
   - `user_message` — short, plain-language, secret-free text safe to show in the UI.
3. Wrap low-level exceptions at layer boundaries with `raise XError(...) from exc`, so the
   original cause stays in the traceback.
4. Catch exceptions only where you can do something useful (recover, retry, or show a
   message). Never use bare `except:`; never silently swallow errors — at minimum log them.
5. Recoverable problems degrade gracefully: corrupt settings → preserved backup and
   defaults; missing FFmpeg → app still starts and shows the status; provider failure →
   local features keep working.
6. The UI layer converts errors to dialogs/status messages using `user_message`; lower
   layers never open dialogs.
7. Uncaught exceptions are handled by `app/exception_hook.py`: logged with traceback,
   and shown as a generic dialog on the GUI thread. Background-thread exceptions are
   logged; background jobs must report their failures back to the UI explicitly.
8. External processes: check return codes, capture stderr, enforce timeouts where a hang
   is possible, and include the (redacted) command and stderr tail in the log.
