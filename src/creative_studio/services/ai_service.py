"""AI providers and requests — optional; the editor never depends on it.

* **Providers**: add / edit / remove / enable / disable, a default provider and a
  provider + model per task. Settings go to ``ai_providers.json``; API keys only to
  the OS credential store (``storage.credentials``).
* **Test connection**: lists the provider's models (a background job, started by the
  user; no project data is sent).
* **Requests** happen in two steps. :meth:`prepare` builds the exact request (text and
  optional still images) *without* any network access. The UI shows it, with the
  provider, endpoint and model, and only when the user approves does :meth:`send`
  submit it — and only that exact request (checked by its digest). Nothing is ever
  sent automatically, and every send is counted against the user's limits.

Called from the GUI thread; network work runs in JobManager jobs (tag "ai").
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from creative_studio.ai import registry
from creative_studio.ai.base import AIImage, AIRequest, AIResponse, ProviderConfig
from creative_studio.ai.consent import PreparedRequest
from creative_studio.ai.tasks import (
    INCLUDE_FRAMES,
    INCLUDE_LABELS,
    ProjectSnapshot,
    build_prompt,
    task,
)
from creative_studio.core.media import MediaStatus, MediaType
from creative_studio.core.overlays import KIND_TEXT
from creative_studio.core.timeline import TRANSITION_CROSSFADE
from creative_studio.errors import AIError, CredentialError
from creative_studio.media.ffmpeg_locator import FFmpegInfo
from creative_studio.media.stills import extract_jpeg
from creative_studio.services.jobs import JobContext, JobManager, JobSnapshot
from creative_studio.services.project_service import ProjectService
from creative_studio.storage.ai_config import AIConfig, AIConfigStore, TaskChoice, UsageStore
from creative_studio.storage.credentials import CredentialStore

log = logging.getLogger(__name__)

JOB_TAG = "ai"
STILLS_DIR_NAME = "ai_stills"


class AIService:
    def __init__(self, config_store: AIConfigStore, usage: UsageStore, credentials: CredentialStore,
                 jobs: JobManager, projects: ProjectService, tools: Callable[[], FFmpegInfo | None],
                 *, opener=None) -> None:
        self._store = config_store
        self._usage = usage
        self._credentials = credentials
        self._jobs = jobs
        self._projects = projects
        self._tools = tools
        self._opener = opener
        self._config = config_store.load()
        self._sent: set[str] = set()
        self._listeners: list[Callable[[], None]] = []

    def add_listener(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("AI listener failed")

    # ============================================================ providers
    def config(self) -> AIConfig:
        return copy.deepcopy(self._config)

    def providers(self) -> list[ProviderConfig]:
        return copy.deepcopy(self._config.providers)

    def provider(self, provider_id: str | None) -> ProviderConfig | None:
        return next((copy.deepcopy(p) for p in self._config.providers if p.id == provider_id), None)

    def enabled_providers(self) -> list[ProviderConfig]:
        return [p for p in self.providers() if p.enabled]

    @property
    def any_enabled(self) -> bool:
        return any(p.enabled for p in self._config.providers)

    def default_provider(self) -> ProviderConfig | None:
        chosen = self.provider(self._config.default_provider)
        if chosen is not None and chosen.enabled:
            return chosen
        return next(iter(self.enabled_providers()), None)

    def credential_status(self) -> str:
        return self._credentials.describe()

    @property
    def credentials_available(self) -> bool:
        return self._credentials.available

    def has_key(self, provider_id: str) -> bool:
        return self._credentials.has(provider_id)

    def save_provider(self, provider: ProviderConfig, api_key: str | None = None, *, remove_key: bool = False
                      ) -> ProviderConfig:
        """Add or update a provider. A new key goes to the credential store first; if that
        fails the provider settings are not changed either (CredentialError)."""
        provider = copy.deepcopy(provider)
        if api_key and api_key.strip():
            self._credentials.set(provider.id, api_key)
        elif remove_key:
            self._credentials.delete(provider.id)
        others = [p for p in self._config.providers if p.id != provider.id]
        index = next((i for i, p in enumerate(self._config.providers) if p.id == provider.id), len(others))
        config = copy.deepcopy(self._config)
        config.providers = others[:index] + [provider] + others[index:]
        if config.default_provider is None:
            config.default_provider = provider.id
        self._save(config)
        log.info("AI provider saved: %s (%s, model %s)", provider.name, provider.kind.value, provider.model or "-")
        return copy.deepcopy(provider)

    def remove_provider(self, provider_id: str) -> None:
        """Remove a provider and its key. Raises CredentialError (after removing the
        settings) if the key could not be deleted from the credential store."""
        config = copy.deepcopy(self._config)
        config.providers = [p for p in config.providers if p.id != provider_id]
        if config.default_provider == provider_id:
            config.default_provider = config.providers[0].id if config.providers else None
        for choice in config.task_choices.values():
            if choice.provider_id == provider_id:
                choice.provider_id, choice.model = None, ""
        self._save(config)
        self._credentials.delete(provider_id)

    def set_enabled(self, provider_id: str, enabled: bool) -> None:
        config = copy.deepcopy(self._config)
        for p in config.providers:
            if p.id == provider_id:
                p.enabled = bool(enabled)
        self._save(config)

    def set_default(self, provider_id: str) -> None:
        if self.provider(provider_id) is None:
            raise AIError("unknown provider", category="config", user_message="That provider no longer exists.")
        config = copy.deepcopy(self._config)
        config.default_provider = provider_id
        self._save(config)

    def set_task_choice(self, task_id: str, provider_id: str | None, model: str = "") -> None:
        task(task_id)                                     # KeyError for unknown tasks
        config = copy.deepcopy(self._config)
        config.task_choices[task_id] = TaskChoice(provider_id if self.provider(provider_id) else None,
                                                  model.strip())
        self._save(config)

    def task_choice(self, task_id: str) -> TaskChoice:
        return copy.deepcopy(self._config.task_choices.get(task_id, TaskChoice()))

    def provider_for(self, task_id: str) -> tuple[ProviderConfig | None, str]:
        """(provider, model) used for a task: its own choice, else the default provider."""
        choice = self._config.task_choices.get(task_id, TaskChoice())
        provider = self.provider(choice.provider_id) if choice.provider_id else None
        if provider is None or not provider.enabled:
            provider = self.default_provider()
            model = provider.model if provider else ""
            if provider is not None and choice.provider_id is None and choice.model:
                model = choice.model
        else:
            model = choice.model or provider.model
        return provider, model

    def _save(self, config: AIConfig) -> None:
        self._store.save(config)
        self._config = config
        self._notify()

    # ============================================================ connection
    def _key_for(self, provider: ProviderConfig, override: str | None = None) -> str | None:
        if override and override.strip():
            return override.strip()
        try:
            key = self._credentials.get(provider.id)
        except CredentialError as exc:
            raise AIError("credential store", category="missing_key", user_message=exc.user_message) from exc
        if not key and registry.kind_info(provider.kind).key_required:
            raise AIError("no key", category="missing_key",
                          user_message=f"No API key is saved for “{provider.name}”. Add it in "
                                       "AI → AI Providers…")
        return key

    def _adapter(self, provider: ProviderConfig, key: str | None):
        extra = {"opener": self._opener} if self._opener else {}
        return registry.create_provider(provider, key, **extra)

    def test_connection(self, provider: ProviderConfig, api_key: str | None = None) -> JobSnapshot:
        """Ask the provider for its model list (no project data). Result: list of model ids."""
        provider = copy.deepcopy(provider)
        key = self._key_for(provider, api_key)
        adapter = self._adapter(provider, key)

        def work(ctx: JobContext) -> list[str]:
            ctx.report(None, f"Connecting to {provider.name}…")
            models = adapter.list_models()
            log.info("AI connection test OK: %s (%d models)", provider.name, len(models))
            return models
        return self._jobs.submit(f"Test {provider.name}", work, tag=JOB_TAG)

    # ============================================================ requests
    def project_snapshot(self) -> ProjectSnapshot:
        with self._projects.lock:
            project = self._projects.project
            if project is None:
                return ProjectSnapshot()
            media = {m.id: m for m in project.media}
            timeline = project.timeline
            clips, position = [], 0.0
            for i, clip in enumerate(timeline.clips):
                item = media.get(clip.media_id)
                kind = "photo" if item is not None and item.media_type is MediaType.IMAGE else "video clip"
                transition = (f"crossfade ({clip.transition_duration:g} s)"
                              if clip.transition == TRANSITION_CROSSFADE and i < len(timeline.clips) - 1 else "")
                clips.append({"index": i + 1, "kind": kind, "file": item.filename if item else "",
                              "start": round(position, 2), "length": round(clip.duration, 2),
                              "transition": transition, "media_id": clip.media_id,
                              "source_time": clip.start + clip.duration / 2})
                position += clip.duration - timeline.overlap(i)
            texts = [{"text": o.text, "start": round(o.start, 2), "duration": round(o.duration, 2)}
                     for o in timeline.overlays if o.kind == KIND_TEXT and o.text.strip()]
            music = [{"file": media[m.media_id].filename if m.media_id in media else "", "start": round(m.start, 2),
                      "length": round(m.source_out - m.source_in, 2)} for m in timeline.music]
            notes = [r.text for r in project.review.open_requests]
            return ProjectSnapshot(project.name, project.settings.output.describe(), round(timeline.duration, 2),
                                   clips, texts, music, notes)

    def _resolve(self, task_id: str, provider_id: str | None, model: str | None) -> ProviderConfig:
        if provider_id:
            provider = self.provider(provider_id)
            if provider is None:
                raise AIError("unknown provider", category="config", user_message="That provider no longer exists.")
            chosen_model = model or provider.model
        else:
            provider, chosen_model = self.provider_for(task_id)
            chosen_model = model or chosen_model
        if provider is None:
            raise AIError("no provider", category="config",
                          user_message="No AI provider is enabled. AI features are optional — add one in "
                                       "AI → AI Providers… if you want to use them.")
        if not provider.enabled:
            raise AIError("disabled", category="config",
                          user_message=f"“{provider.name}” is disabled. Enable it in AI Providers.")
        if not chosen_model:
            raise AIError("no model", category="config",
                          user_message=f"Choose a model for “{provider.name}” (AI Providers → Edit, "
                                       "or Test Connection to list the models).")
        return replace(provider, model=chosen_model)

    def prepare(self, task_id: str, user_text: str, includes: set[str], *, provider_id: str | None = None,
                model: str | None = None) -> JobSnapshot:
        """Build the exact request in the background (still images need FFmpeg). Sends nothing.
        Result: a :class:`PreparedRequest` to show to the user."""
        t = task(task_id)
        provider = self._resolve(task_id, provider_id, model)
        self._key_for(provider)                           # missing key: say so before any work
        includes = set(includes)
        snapshot = self.project_snapshot()
        endpoint = provider.base_url or registry.kind_info(provider.kind).default_base_url
        limits = provider.limits
        cache = self._projects.cache_dir
        tools = self._tools() if INCLUDE_FRAMES in includes else None
        if INCLUDE_FRAMES in includes and tools is None:
            raise AIError("no ffmpeg", category="config",
                          user_message="Still images need FFmpeg (see the FFmpeg status in the status bar).")

        def work(ctx: JobContext) -> PreparedRequest:
            images: list[AIImage] = []
            if INCLUDE_FRAMES in includes and limits.max_images > 0:
                images = self._stills(ctx, snapshot, tools, cache, limits.max_images)
            system, text = build_prompt(t, user_text, snapshot, includes, [i.label for i in images])
            self._check_size(provider, system, text)
            included = [INCLUDE_LABELS[k] for k in INCLUDE_LABELS if k in includes and k != INCLUDE_FRAMES]
            if images:
                included.append(f"{len(images)} still image(s), up to 512 px, JPEG")
            if user_text.strip():
                included.insert(0, "Your notes")
            request = AIRequest(system, text, tuple(images), limits.max_output_tokens)
            return PreparedRequest(provider, t.id, t.name, endpoint, request, tuple(included))
        return self._jobs.submit(f"Prepare {t.name}", work, tag=JOB_TAG)

    def prepare_structured(self, task_id: str, build: Callable[[set[str]], tuple[str, str, list[str]]], *,
                           stills: list[tuple[str, str, float, str]] = (), schema_json: str = "",
                           schema_name: str = "", provider_id: str | None = None,
                           model: str | None = None) -> JobSnapshot:
        """Like :meth:`prepare`, for callers that build their own prompt (e.g. the AI edit
        recipe). ``stills``: (key, media id, source time, label) — at most the provider's
        image limit are made. ``build(keys of stills actually made)`` returns
        (system, text, list of what is included). Sends nothing."""
        t = task(task_id)
        provider = self._resolve(task_id, provider_id, model)
        self._key_for(provider)
        endpoint = provider.base_url or registry.kind_info(provider.kind).default_base_url
        limits = provider.limits
        cache = self._projects.cache_dir
        stills = list(stills)
        tools = self._tools() if stills else None
        if stills and tools is None:
            raise AIError("no ffmpeg", category="config",
                          user_message="Still images need FFmpeg (see the FFmpeg status in the status bar).")
        with self._projects.lock:
            project = self._projects.project
            media = {m.id: m for m in project.media} if project else {}

        def work(ctx: JobContext) -> PreparedRequest:
            images: list[AIImage] = []
            made: set[str] = set()
            work_dir = (cache or Path.cwd()) / STILLS_DIR_NAME
            for key, media_id, time, label in stills[:limits.max_images]:
                ctx.check_cancelled()
                item = media.get(media_id)
                if item is None or item.status is MediaStatus.MISSING or item.media_type is MediaType.AUDIO:
                    continue
                ctx.report(len(images) / max(len(stills), 1), f"Making still image {len(images) + 1}…")
                data = extract_jpeg(tools.ffmpeg.path, Path(item.path), time, work_dir)
                if data:
                    images.append(AIImage(data, label))
                    made.add(key)
            system, text, included = build(made)
            self._check_size(provider, system, text)
            if images:
                included = [*included, f"{len(images)} still image(s), up to 512 px, JPEG"]
            request = AIRequest(system, text, tuple(images), limits.max_output_tokens, schema_json, schema_name)
            return PreparedRequest(provider, t.id, t.name, endpoint, request, tuple(included))
        return self._jobs.submit(f"Prepare {t.name}", work, tag=JOB_TAG)

    @staticmethod
    def _check_size(provider: ProviderConfig, system: str, text: str) -> None:
        limit = provider.limits.max_input_chars
        if len(system) + len(text) > limit:
            raise AIError("too long", category="limit",
                          user_message=f"The request would have {len(system) + len(text):,} characters; the "
                                       f"limit for “{provider.name}” is {limit:,}. "
                                       "Include less, or raise the limit in AI Providers.")

    def _stills(self, ctx: JobContext, snapshot: ProjectSnapshot, tools: FFmpegInfo, cache: Path | None,
                limit: int) -> list[AIImage]:
        with self._projects.lock:
            project = self._projects.project
            media = {m.id: m for m in project.media} if project else {}
        work_dir = (cache or Path.cwd()) / STILLS_DIR_NAME
        images = []
        for clip in snapshot.clips[:limit]:
            ctx.check_cancelled()
            item = media.get(clip["media_id"])
            if item is None or item.status is MediaStatus.MISSING or item.media_type is MediaType.AUDIO:
                continue
            ctx.report(len(images) / max(limit, 1), f"Making still image {len(images) + 1}…")
            time = 0.0 if item.media_type is MediaType.IMAGE else clip["source_time"]
            data = extract_jpeg(tools.ffmpeg.path, Path(item.path), time, work_dir)
            if data:
                images.append(AIImage(data, f"clip {clip['index']} ({clip['kind']})"))
        return images

    def check_limits(self, prepared: PreparedRequest) -> None:
        limits = prepared.provider.limits
        requests, tokens = self._usage.today(prepared.provider.id)
        if limits.requests_per_day and requests >= limits.requests_per_day:
            raise AIError("daily requests", category="limit",
                          user_message=f"The daily limit of {limits.requests_per_day} request(s) for "
                                       f"“{prepared.provider.name}” is reached. Change it in AI Providers "
                                       "or try again tomorrow.")
        needed = prepared.estimated_input_tokens + limits.max_output_tokens
        if limits.tokens_per_day and tokens + needed > limits.tokens_per_day:
            raise AIError("daily tokens", category="limit",
                          user_message=f"This request could use up to about {needed:,} tokens, but only "
                                       f"{max(limits.tokens_per_day - tokens, 0):,} of today's limit of "
                                       f"{limits.tokens_per_day:,} for “{prepared.provider.name}” remain.")

    def usage_today(self, provider_id: str) -> tuple[int, int]:
        return self._usage.today(provider_id)

    def send(self, prepared: PreparedRequest, approved_digest: str) -> JobSnapshot:
        """Send a prepared request the user approved (exactly that one, once). Result: AIResponse."""
        if not approved_digest or approved_digest != prepared.digest:
            raise AIError("not approved", category="consent",
                          user_message="This request was not approved, so nothing was sent.")
        if prepared.digest in self._sent:
            raise AIError("already sent", category="consent",
                          user_message="This request was already sent. Review it again to send it once more.")
        current = self.provider(prepared.provider.id)
        if current is None or not current.enabled:
            raise AIError("provider changed", category="config",
                          user_message=f"“{prepared.provider.name}” was removed or disabled; nothing "
                                       "was sent.")
        self.check_limits(prepared)
        key = self._key_for(prepared.provider)
        adapter = self._adapter(prepared.provider, key)
        self._sent.add(prepared.digest)

        def work(ctx: JobContext) -> AIResponse:
            ctx.report(None, f"Waiting for {prepared.provider.name}…")
            response = adapter.complete(prepared.request)
            # Count the request even if the user pressed Cancel meanwhile: the provider
            # has already processed (and may charge for) it.
            used = response.total_tokens
            if used is None:
                used = prepared.estimated_input_tokens + len(response.text) // 4
            self._usage.add(prepared.provider.id, used)
            log.info("AI %s answered by %s (%s): %s tokens", prepared.task_name, prepared.provider.name,
                     response.model, used)
            ctx.check_cancelled()
            return response
        return self._jobs.submit(f"AI: {prepared.task_name}", work, tag=JOB_TAG)

    def cancel(self, job_id: int) -> None:
        self._jobs.cancel(job_id)
