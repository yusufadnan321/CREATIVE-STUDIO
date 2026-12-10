"""Shared test fixtures.

Every test runs with ``CREATIVE_STUDIO_HOME`` pointing at a temporary directory, so
tests never touch the real user settings, logs or caches.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest

from creative_studio.storage.paths import HOME_ENV_VAR, AppPaths


@pytest.fixture(autouse=True)
def no_real_credential_store(monkeypatch: pytest.MonkeyPatch):
    """Tests must never read or write the real Windows Credential Manager."""
    from creative_studio.storage.credentials import MemoryKeyring

    backend = MemoryKeyring()
    try:
        import keyring
    except ImportError:
        return backend
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    return backend


@pytest.fixture(autouse=True)
def isolated_app_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # A space and non-ASCII characters mirror real Windows paths (the repo itself has a space).
    home = tmp_path / "app home ✓"
    monkeypatch.setenv(HOME_ENV_VAR, str(home))
    return home


@pytest.fixture
def app_paths(isolated_app_home: Path) -> AppPaths:
    return AppPaths.under(isolated_app_home)


def make_tool_info(name: str = "ffmpeg", path: str | Path | None = None, version: str = "9.1-test"):
    from creative_studio.media.ffmpeg_locator import ToolInfo

    return ToolInfo(name, Path(path or rf"C:\fake\{name}.exe"), version)


class FakeLocator:
    """Stands in for FFmpegLocator: returns fixed info or raises a fixed error."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str | None, str | None]] = []

    def locate(self, ffmpeg_path=None, ffprobe_path=None):
        from creative_studio.media.ffmpeg_locator import FFmpegInfo

        self.calls.append((ffmpeg_path, ffprobe_path))
        if self.error:
            raise self.error
        return FFmpegInfo(make_tool_info("ffmpeg"), make_tool_info("ffprobe"))


class FakeDetector:
    """Stands in for EncoderDetector: CPU works, no hardware."""

    instances = 0

    def __init__(self, ffmpeg) -> None:
        FakeDetector.instances += 1
        self.ffmpeg = ffmpeg

    def detect(self, is_cancelled=None):
        from creative_studio.media.encoders import EncoderCapabilities, ffmpeg_fingerprint

        return EncoderCapabilities(fingerprint=ffmpeg_fingerprint(self.ffmpeg),
                                   listed=["libx264"], cpu_h264_works=True)


@pytest.fixture
def job_manager():
    from creative_studio.services.jobs import JobManager

    manager = JobManager()
    yield manager
    manager.shutdown(wait=True)


def fake_probe(ffprobe, path, *, is_cancelled=None):
    """Classifies by extension like FFprobe would; files containing b'BROKEN' fail."""
    from creative_studio.core.media import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MediaInfo, MediaType
    from creative_studio.errors import MediaError

    if b"BROKEN" in Path(path).read_bytes()[:64]:
        raise MediaError("bad file", user_message="The file is not a supported or readable media file.")
    suffix = Path(path).suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        return MediaType.VIDEO, MediaInfo(format_name="mov", duration=12.5, width=1920, height=1080,
                                          fps=30.0, video_codec="h264", audio_codec="aac", has_audio=True)
    if suffix in IMAGE_EXTENSIONS:
        return MediaType.IMAGE, MediaInfo(format_name="png_pipe", width=800, height=600, video_codec="png")
    return MediaType.AUDIO, MediaInfo(format_name="mp3", duration=95.0, audio_codec="mp3", has_audio=True)


def fake_thumbnailer(ffmpeg, source, target, media_type, info, *, is_cancelled=None):
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_bytes(b"\xff\xd8 fake jpeg")
    return Path(target)


def write_media(folder: Path, name: str, content: bytes | None = None) -> Path:
    """A fake media file with unique content (so fingerprints differ)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content if content is not None else f"media:{name}".encode() * 50)
    return path


class FakeStream:
    """Pre-decoded tiny frames (4×4) for the requested range; no process."""

    def __init__(self, source, start, duration, fps):
        import queue

        from creative_studio.media.preview import Frame

        self.source, self.start, self.duration = source, start, duration
        self.frames = queue.Queue()
        self.error = None
        self.stopped = False
        for n in range(int(duration * fps)):
            self.frames.put(Frame(bytes(48), 4, 4, start + n / fps))
        self.frames.put(None)

    def stop(self):
        self.stopped = True


class FakeAudio:
    def __init__(self, source, start, duration, volume):
        self.source, self.start, self.duration, self.volume = source, start, duration, volume
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakePreviewBackend:
    """Stands in for FFmpegPreviewBackend: instant synthetic frames, recorded calls."""

    def __init__(self, audio_available=True):
        self.audio_available = audio_available
        self.streams: list[FakeStream] = []
        self.grabs: list[tuple] = []
        self.audio: list[FakeAudio] = []

    def open_stream(self, source, start, duration, size, fps):
        stream = FakeStream(source, start, duration, fps)
        self.streams.append(stream)
        return stream

    def grab(self, source, time, size):
        from creative_studio.media.preview import Frame

        self.grabs.append((str(source), round(time, 3), size))
        return Frame(bytes(48), 4, 4, time)

    def start_audio(self, source, start, duration, volume):
        audio = FakeAudio(source, start, duration, volume)
        self.audio.append(audio)
        return audio


@pytest.fixture
def make_context(app_paths, job_manager):
    """Build an AppContext with fake FFmpeg tools, probe, thumbnailer and preview (no real processes)."""
    from creative_studio.app.context import AppContext, tools_from
    from creative_studio.services.environment import EnvironmentService
    from creative_studio.services.media_library import MediaLibraryService
    from creative_studio.services.project_service import ProjectService
    from creative_studio.storage.settings import AppSettings, SettingsStore

    def factory(locator=None, *, probe=fake_probe, thumbnailer=fake_thumbnailer, tools=None,
                preview_backend=None):
        locator = locator or FakeLocator()
        env = EnvironmentService(job_manager, locator=locator, detector_factory=FakeDetector)
        projects = ProjectService()
        media = MediaLibraryService(projects, job_manager, tools or tools_from(env),
                                    probe=probe, thumbnailer=thumbnailer)
        app_paths.ensure()
        backend = preview_backend if preview_backend is not None else FakePreviewBackend()
        return AppContext(app_paths, SettingsStore(app_paths.settings_file), AppSettings(),
                          job_manager, locator, env, projects, media, preview_backend=lambda: backend)

    return factory


def wait_for_environment(ctx, timeout: float = 5.0) -> None:
    """Run the FFmpeg check synchronously so media operations have tools."""
    from creative_studio.services.environment import FFmpegState

    ctx.check_environment()
    deadline = time.monotonic() + timeout
    while ctx.environment.status.state in (FFmpegState.CHECKING, FFmpegState.NOT_CHECKED):
        if time.monotonic() > deadline:
            raise TimeoutError("environment check did not finish")
        time.sleep(0.01)


@pytest.fixture(scope="session")
def real_ffmpeg():
    """Real FFmpeg/FFprobe, or skip the test when FFmpeg is not installed."""
    from creative_studio.errors import ExternalToolError
    from creative_studio.media.ffmpeg_locator import FFmpegLocator

    try:
        return FFmpegLocator().locate()
    except ExternalToolError as exc:
        pytest.skip(f"FFmpeg not installed: {exc.user_message}")


# name -> ffmpeg arguments after the common prefix; output written to <dir>/<name>
SAMPLE_MEDIA = {
    "clip.mp4": ["-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=2", "-f", "lavfi", "-i", "sine=d=2",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"],
    "clip.mov": ["-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p"],
    "clip.mkv": ["-f", "lavfi", "-i", "testsrc2=s=320x240:r=24:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p"],
    "clip.avi": ["-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=1", "-c:v", "mpeg4"],
    "photo.jpg": ["-f", "lavfi", "-i", "testsrc2=s=640x480", "-frames:v", "1"],
    "photo.png": ["-f", "lavfi", "-i", "testsrc2=s=400x300", "-frames:v", "1"],
    "photo.webp": ["-f", "lavfi", "-i", "testsrc2=s=300x300", "-frames:v", "1"],
    "song.mp3": ["-f", "lavfi", "-i", "sine=f=440:d=2", "-c:a", "libmp3lame"],
    "voice.wav": ["-f", "lavfi", "-i", "sine=f=220:d=1"],
}


@pytest.fixture(scope="session")
def sample_media(real_ffmpeg, tmp_path_factory):
    """Small real media files in every supported test format, generated once per session."""
    from creative_studio.media.process import run_tool

    folder = tmp_path_factory.mktemp("sample media ✓")
    for name, args in SAMPLE_MEDIA.items():
        result = run_tool([real_ffmpeg.ffmpeg.path, "-hide_banner", "-loglevel", "error", "-y", *args,
                           folder / name], timeout=60)
        if not result.ok:
            pytest.skip(f"This FFmpeg build cannot create {name}: {result.stderr_tail(2)}")
    # Phone-style portrait recording: 320x240 stored with 90° rotation metadata.
    run_tool([real_ffmpeg.ffmpeg.path, "-hide_banner", "-loglevel", "error", "-y",
              "-display_rotation", "90", "-i", folder / "clip.mov", "-c", "copy", folder / "rotated.mp4"])
    return folder


@pytest.fixture(autouse=True)
def _restore_root_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)
