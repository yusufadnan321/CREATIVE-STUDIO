import threading
import time

import pytest

from creative_studio.errors import StorageError
from creative_studio.services.jobs import JobManager, JobState


def collect(manager):
    events = []
    manager.add_listener(events.append)
    return events


def test_successful_job_reports_progress_and_result(job_manager):
    events = collect(job_manager)

    def work(ctx):
        ctx.report(0.5, "half")
        return 42

    job = job_manager.submit("answer", work)
    final = job_manager.wait(job.id, timeout=5)
    assert final.state is JobState.SUCCEEDED and final.result == 42 and final.progress == 1.0
    states = [e.state for e in events]
    assert states[0] is JobState.RUNNING and states[-1] is JobState.SUCCEEDED
    assert any(e.message == "half" and e.progress == 0.5 for e in events)


def test_expected_error_exposes_user_message(job_manager):
    def work(ctx):
        raise StorageError("disk detail", user_message="Disk is full.")

    final = job_manager.wait(job_manager.submit("x", work).id, timeout=5)
    assert final.state is JobState.FAILED
    assert final.error_message == "Disk is full."


def test_unexpected_error_gives_generic_message_and_is_logged(job_manager, caplog):
    def work(ctx):
        raise ValueError("internal secret detail")

    final = job_manager.wait(job_manager.submit("x", work).id, timeout=5)
    assert final.state is JobState.FAILED
    assert "internal" not in final.error_message
    assert "internal secret detail" in caplog.text


def test_running_job_can_be_cancelled(job_manager):
    started = threading.Event()

    def work(ctx):
        started.set()
        while True:
            ctx.check_cancelled()
            time.sleep(0.01)

    job = job_manager.submit("loop", work)
    assert started.wait(5)
    job_manager.cancel(job.id)
    assert job_manager.wait(job.id, timeout=5).state is JobState.CANCELLED


def test_pending_job_cancelled_before_start():
    manager = JobManager(max_workers=1)
    gate = threading.Event()
    try:
        blocker = manager.submit("block", lambda ctx: gate.wait(5))
        pending = manager.submit("pending", lambda ctx: "ran")
        manager.cancel(pending.id)
        gate.set()
        manager.wait(blocker.id, timeout=5)
        assert manager.get(pending.id).state is JobState.CANCELLED
        assert manager.get(pending.id).result is None
    finally:
        manager.shutdown()


def test_job_ignoring_cancel_is_still_marked_cancelled(job_manager):
    started = threading.Event()
    release = threading.Event()

    def work(ctx):
        started.set()
        release.wait(5)
        return "done anyway"

    job = job_manager.submit("stubborn", work)
    started.wait(5)
    job_manager.cancel(job.id)
    release.set()
    assert job_manager.wait(job.id, timeout=5).state is JobState.CANCELLED


def test_failing_listener_does_not_break_job(job_manager):
    job_manager.add_listener(lambda s: 1 / 0)
    assert job_manager.wait(job_manager.submit("x", lambda ctx: 1).id, 5).state is JobState.SUCCEEDED


def test_jobs_run_off_the_calling_thread(job_manager):
    caller = threading.get_ident()
    final = job_manager.wait(job_manager.submit("t", lambda ctx: threading.get_ident()).id, 5)
    assert final.result != caller


def test_active_jobs_and_shutdown():
    manager = JobManager()
    gate = threading.Event()
    manager.submit("waiting", lambda ctx: gate.wait(5))
    time.sleep(0.05)
    assert len(manager.active_jobs()) == 1
    gate.set()
    manager.shutdown(wait=True)
    with pytest.raises(RuntimeError):
        manager.submit("late", lambda ctx: None)
