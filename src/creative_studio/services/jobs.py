"""Background job execution.

A *job* is a callable ``fn(ctx) -> result`` run on a worker thread. It reports
progress through its :class:`JobContext` and checks ``ctx.is_cancelled`` (or passes
it to :func:`run_tool`) to stop early. Cancellation is cooperative.

Listeners registered with :meth:`JobManager.add_listener` are called on the *worker*
thread whenever a job changes; the UI layer re-emits these as Qt signals so widgets
are only touched on the GUI thread (see ``ui/job_bridge.py``).

This module has no Qt dependency and is fully unit-testable.
"""

from __future__ import annotations

import enum
import itertools
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from creative_studio.errors import CreativeStudioError, OperationCancelled

log = logging.getLogger(__name__)

DEFAULT_MAX_WORKERS = 2  # 4-core target machine; rendering will use its own queue of 1
MAX_FINISHED_HISTORY = 50


class JobState(enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        return self in (JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED)


@dataclass(frozen=True)
class JobSnapshot:
    """Immutable view of a job, safe to pass between threads."""

    id: int
    name: str
    state: JobState = JobState.PENDING
    progress: float | None = None  # 0..1, or None when indeterminate
    message: str = ""
    result: Any = None
    error_message: str = ""        # user-safe message when FAILED
    tag: str = ""                  # free-form grouping key, e.g. "environment"


class JobContext:
    """Handed to the running job function."""

    def __init__(self, job: _Job) -> None:
        self._job = job

    @property
    def job_id(self) -> int:
        return self._job.snapshot.id

    @property
    def is_cancelled(self) -> bool:
        return self._job.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.is_cancelled:
            raise OperationCancelled(f"Job {self._job.snapshot.name} cancelled")

    def report(self, progress: float | None = None, message: str | None = None) -> None:
        changes: dict[str, Any] = {}
        if progress is not None:
            changes["progress"] = min(max(progress, 0.0), 1.0)
        if message is not None:
            changes["message"] = message
        if changes:
            self._job.update(**changes)


@dataclass
class _Job:
    snapshot: JobSnapshot
    fn: Callable[[JobContext], Any]
    notify: Callable[[JobSnapshot], None]
    cancel_event: threading.Event = field(default_factory=threading.Event)
    future: Future[Any] | None = None

    def update(self, **changes: Any) -> None:
        self.snapshot = replace(self.snapshot, **changes)
        self.notify(self.snapshot)


class JobManager:
    def __init__(self, max_workers: int = DEFAULT_MAX_WORKERS) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="job")
        self._jobs: dict[int, _Job] = {}
        self._ids = itertools.count(1)
        self._listeners: list[Callable[[JobSnapshot], None]] = []
        self._lock = threading.Lock()
        self._shut_down = False

    # ---------------------------------------------------------------- listeners
    def add_listener(self, listener: Callable[[JobSnapshot], None]) -> None:
        with self._lock:
            self._listeners.append(listener)

    def remove_listener(self, listener: Callable[[JobSnapshot], None]) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def _notify(self, snapshot: JobSnapshot) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(snapshot)
            except Exception:
                log.exception("Job listener failed")

    # --------------------------------------------------------------------- jobs
    def submit(self, name: str, fn: Callable[[JobContext], Any], *, tag: str = "") -> JobSnapshot:
        with self._lock:
            if self._shut_down:
                raise RuntimeError("JobManager has been shut down")
            job = _Job(JobSnapshot(id=next(self._ids), name=name, tag=tag), fn, self._notify)
            self._jobs[job.snapshot.id] = job
            job.future = self._executor.submit(self._execute, job)
        log.debug("Job %s submitted: %s", job.snapshot.id, name)
        return job.snapshot

    def get(self, job_id: int) -> JobSnapshot | None:
        job = self._jobs.get(job_id)
        return job.snapshot if job else None

    def active_jobs(self) -> list[JobSnapshot]:
        return [j.snapshot for j in list(self._jobs.values()) if not j.snapshot.state.finished]

    def cancel(self, job_id: int) -> None:
        job = self._jobs.get(job_id)
        if job is None or job.snapshot.state.finished:
            return
        job.cancel_event.set()
        if job.future is not None and job.future.cancel():  # never started
            job.update(state=JobState.CANCELLED, message="Cancelled")
            self._forget(job)

    def cancel_tag(self, tag: str) -> None:
        for job_id, job in list(self._jobs.items()):
            if job.snapshot.tag == tag:
                self.cancel(job_id)

    def cancel_all(self) -> None:
        for job_id in list(self._jobs):
            self.cancel(job_id)

    def wait(self, job_id: int, timeout: float | None = None) -> JobSnapshot:
        """Block until a job finishes (for tests and shutdown; never on the GUI thread)."""
        job = self._jobs.get(job_id)
        if job is not None and job.future is not None:
            try:
                job.future.result(timeout=timeout)
            except Exception:
                pass  # outcome is recorded on the snapshot
            return job.snapshot
        raise KeyError(job_id)

    def shutdown(self, *, wait: bool = True) -> None:
        with self._lock:
            self._shut_down = True
        self.cancel_all()
        self._executor.shutdown(wait=wait, cancel_futures=True)

    # ---------------------------------------------------------------- execution
    def _execute(self, job: _Job) -> None:
        if job.cancel_event.is_set():
            job.update(state=JobState.CANCELLED, message="Cancelled")
            return
        job.update(state=JobState.RUNNING)
        try:
            result = job.fn(JobContext(job))
            if job.cancel_event.is_set():
                # The job returned despite a cancel request: keep any partial result
                # (e.g. "7 of 10 files imported") but report the job as cancelled.
                job.update(state=JobState.CANCELLED, message="Cancelled", result=result)
                return
        except OperationCancelled:
            log.info("Job %s cancelled: %s", job.snapshot.id, job.snapshot.name)
            job.update(state=JobState.CANCELLED, message="Cancelled")
        except CreativeStudioError as exc:
            log.warning("Job %s failed: %s (%s)", job.snapshot.id, job.snapshot.name, exc)
            job.update(state=JobState.FAILED, error_message=exc.user_message)
        except Exception:
            log.exception("Job %s crashed: %s", job.snapshot.id, job.snapshot.name)
            job.update(state=JobState.FAILED,
                       error_message="An unexpected error occurred. See the log file for details.")
        else:
            job.update(state=JobState.SUCCEEDED, progress=1.0, result=result)
        finally:
            self._forget(job)

    def _forget(self, job: _Job) -> None:
        """Keep only the most recent finished jobs so memory stays bounded."""
        with self._lock:
            finished = [jid for jid, j in self._jobs.items() if j.snapshot.state.finished]
            for jid in finished[: max(0, len(finished) - MAX_FINISHED_HISTORY)]:
                self._jobs.pop(jid, None)
