"""Tests against the real FFmpeg installation. Skipped when FFmpeg is not installed."""

import pytest

from creative_studio.errors import ExternalToolError
from creative_studio.media.encoders import EncoderDetector
from creative_studio.media.ffmpeg_locator import FFmpegLocator

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def ffmpeg_info():
    try:
        return FFmpegLocator().locate()
    except ExternalToolError as exc:
        pytest.skip(f"FFmpeg not installed: {exc.user_message}")


def test_real_ffmpeg_and_ffprobe_found(ffmpeg_info):
    assert ffmpeg_info.ffmpeg.path.is_file()
    assert ffmpeg_info.ffprobe.path.is_file()
    assert ffmpeg_info.ffmpeg.version


def test_cpu_h264_encoding_works(ffmpeg_info):
    caps = EncoderDetector(ffmpeg_info.ffmpeg).detect()
    assert caps.cpu_h264_works, caps.failures
    assert caps.default_h264 == "libx264"
    for encoder, reason in caps.failures.items():  # informative in -rA output
        print(f"{encoder}: {reason}")
