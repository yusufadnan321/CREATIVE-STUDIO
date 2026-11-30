import threading

from conftest import FakeDetector, FakeLocator

from creative_studio.errors import ExternalToolError
from creative_studio.services.environment import EnvironmentService, FFmpegState


def run_check(service, jobs, cache_dir, **kwargs):
    done = threading.Event()
    states = []

    def listener(status):
        states.append(status)
        if status.state in (FFmpegState.AVAILABLE, FFmpegState.UNAVAILABLE):
            done.set()

    service.add_listener(listener)
    snapshot = service.check(None, None, cache_dir, **kwargs)
    jobs.wait(snapshot.id, timeout=5)
    assert done.wait(5)
    return states


def test_available_status_with_encoders(job_manager, tmp_path):
    service = EnvironmentService(job_manager, locator=FakeLocator(), detector_factory=FakeDetector)
    states = run_check(service, job_manager, tmp_path)
    assert states[0].state is FFmpegState.CHECKING
    final = service.status
    assert final.available
    assert final.encoders.default_h264 == "libx264"
    assert final.message == "FFmpeg 9.1"


def test_unavailable_status_carries_user_message(job_manager, tmp_path):
    error = ExternalToolError("nope", user_message="ffmpeg was not found. Install FFmpeg.")
    service = EnvironmentService(job_manager, locator=FakeLocator(error), detector_factory=FakeDetector)
    run_check(service, job_manager, tmp_path)
    assert service.status.state is FFmpegState.UNAVAILABLE
    assert service.status.message == "ffmpeg was not found. Install FFmpeg."


def test_encoder_results_are_cached_unless_forced(job_manager, tmp_path):
    service = EnvironmentService(job_manager, locator=FakeLocator(), detector_factory=FakeDetector)
    FakeDetector.instances = 0
    run_check(service, job_manager, tmp_path)
    run_check(service, job_manager, tmp_path)
    assert FakeDetector.instances == 1
    run_check(service, job_manager, tmp_path, force_detect=True)
    assert FakeDetector.instances == 2


def test_settings_paths_are_passed_to_locator(job_manager, tmp_path):
    locator = FakeLocator()
    service = EnvironmentService(job_manager, locator=locator, detector_factory=FakeDetector)
    snapshot = service.check(r"D:\ff\ffmpeg.exe", None, tmp_path)
    job_manager.wait(snapshot.id, timeout=5)
    assert locator.calls == [(r"D:\ff\ffmpeg.exe", None)]
