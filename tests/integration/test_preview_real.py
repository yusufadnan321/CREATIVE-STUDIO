"""Preview decoding with the real FFmpeg on generated sample media."""

import time

import pytest

from creative_studio.core.media import MediaInfo, MediaItem, MediaType
from creative_studio.core.timeline import Clip
from creative_studio.media.preview import FFmpegPreviewBackend, FrameStream, grab_frame
from creative_studio.services.playback import PlaybackEngine, segments_for_timeline

pytestmark = pytest.mark.integration


def is_not_black(frame):
    return max(frame.data[::97]) > 40


def test_grab_frame_from_video_image_and_rotated(real_ffmpeg, sample_media):
    ffmpeg = real_ffmpeg.ffmpeg.path
    frame = grab_frame(ffmpeg, sample_media / "clip.mp4", 1.0, (160, 120))
    assert frame is not None and (frame.width, frame.height) == (160, 120)
    assert len(frame.data) == 160 * 120 * 3 and is_not_black(frame)
    for name in ("photo.jpg", "photo.png", "photo.webp"):
        image = grab_frame(ffmpeg, sample_media / name, 0.0, (200, 150))
        assert image is not None and is_not_black(image), name
    # Rotated phone clip: decoded upright into a portrait frame (padding keeps the size exact).
    rotated = grab_frame(ffmpeg, sample_media / "rotated.mp4", 0.2, (120, 160))
    assert rotated is not None and (rotated.width, rotated.height) == (120, 160)


def test_grab_past_end_falls_back_to_last_frame(real_ffmpeg, sample_media):
    frame = grab_frame(real_ffmpeg.ffmpeg.path, sample_media / "clip.mov", 5.0, (64, 48))   # file is 1 s
    assert frame is not None


def test_grab_of_audio_or_missing_file_returns_none(real_ffmpeg, sample_media, tmp_path):
    assert grab_frame(real_ffmpeg.ffmpeg.path, sample_media / "voice.wav", 0.0, (64, 48)) is None
    assert grab_frame(real_ffmpeg.ffmpeg.path, tmp_path / "nope.mp4", 0.0, (64, 48)) is None


def drain(stream, timeout=20.0):
    frames = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        frame = stream.frames.get(timeout=timeout)
        if frame is None:
            return frames
        frames.append(frame)
    raise TimeoutError


def test_frame_stream_decodes_requested_range(real_ffmpeg, sample_media):
    stream = FrameStream(real_ffmpeg.ffmpeg.path, sample_media / "clip.mp4", 0.5, 1.0, (160, 120), 30.0)
    frames = drain(stream)
    stream.stop()
    assert 28 <= len(frames) <= 31                       # 1 s at 30 fps
    assert frames[0].time == pytest.approx(0.5) and frames[1].time == pytest.approx(0.5 + 1 / 30)
    assert all(len(f.data) == 160 * 120 * 3 for f in frames)
    assert stream.error is None and not stream.running


def test_frame_stream_stop_kills_decoder(real_ffmpeg, sample_media):
    stream = FrameStream(real_ffmpeg.ffmpeg.path, sample_media / "clip.mp4", 0.0, 2.0, (320, 240), 30.0)
    stream.frames.get(timeout=20)          # decoding has started; the bounded queue then fills up
    started = time.monotonic()
    stream.stop()
    assert time.monotonic() - started < 3
    assert not stream.running
    assert stream._proc.poll() is not None


def test_frame_stream_of_non_video_reports_error(real_ffmpeg, sample_media):
    stream = FrameStream(real_ffmpeg.ffmpeg.path, sample_media / "voice.wav", 0.0, 1.0, (64, 48), 25.0)
    assert drain(stream) == []
    assert stream.error


def test_audio_process_starts_and_stops(real_ffmpeg, sample_media):
    backend = FFmpegPreviewBackend(real_ffmpeg.ffmpeg.path)
    if not backend.audio_available:
        pytest.skip("ffplay is not installed next to ffmpeg")
    audio = backend.start_audio(sample_media / "clip.mp4", 0.0, 2.0, volume=0)   # silent
    assert audio is not None
    time.sleep(0.2)
    audio.stop()
    assert not audio.running


def test_engine_plays_timeline_across_a_cut_with_real_decoder(real_ffmpeg, sample_media):
    """Two clips (0.6 s + 0.6 s) played in real time: frames from both sources arrive."""
    backend = FFmpegPreviewBackend(real_ffmpeg.ffmpeg.path)
    clip_a = MediaItem(path=str(sample_media / "clip.mp4"), media_type=MediaType.VIDEO, file_size=1,
                       modified_time=0, fingerprint="a",
                       info=MediaInfo(duration=2.0, width=320, height=240, fps=30.0, has_audio=False))
    clip_b = MediaItem(path=str(sample_media / "clip.mkv"), media_type=MediaType.VIDEO, file_size=1,
                       modified_time=0, fingerprint="b",
                       info=MediaInfo(duration=1.0, width=320, height=240, fps=24.0, has_audio=False))
    lookup = {clip_a.id: clip_a, clip_b.id: clip_b}.get
    segments = segments_for_timeline([Clip(clip_a.id, 0.4, 1.0), Clip(clip_b.id, 0.2, 0.8)], lookup)
    engine = PlaybackEngine(lambda: backend, max_height=240)
    try:
        engine.set_segments(segments)
        engine.play()
        seen = set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            ended = engine.tick()
            changed, frame = engine.take_frame()
            if changed and frame is not None:
                seen.add(engine.current_segment.clip_id)
            if ended:
                break
            time.sleep(0.01)
        assert ended, "playback did not reach the end"
        assert seen == {segments[0].clip_id, segments[1].clip_id}
        assert engine.position == pytest.approx(1.2)
    finally:
        engine.close()
