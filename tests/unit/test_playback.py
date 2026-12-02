import time
from pathlib import Path

import pytest
from conftest import FakePreviewBackend

from creative_studio.core.media import MediaInfo, MediaItem, MediaStatus, MediaType
from creative_studio.core.timeline import Clip
from creative_studio.services.playback import (
    PlaybackEngine,
    StillGrabber,
    segment_for_media,
    segments_for_timeline,
)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def media(media_type=MediaType.VIDEO, duration=10.0, name="v.mp4", fps=25.0, has_audio=True,
          status=MediaStatus.OK):
    item = MediaItem(path=rf"C:\m\{name}", media_type=media_type, file_size=1, modified_time=0.0,
                     fingerprint=name, info=MediaInfo(duration=duration, width=1920, height=1080, fps=fps,
                                                      has_audio=has_audio))
    item.status = status
    return item


def wait_idle(engine, timeout=2.0):
    deadline = time.monotonic() + timeout
    while engine.needs_ticks and not engine.playing:
        engine.tick()
        if time.monotonic() > deadline:
            raise TimeoutError
        time.sleep(0.002)


@pytest.fixture
def make_engine():
    engines = []

    def build(backend=None, max_height=540):
        backend = backend if backend is not None else FakePreviewBackend()
        clock = Clock()
        engine = PlaybackEngine(lambda: backend, clock=clock, max_height=max_height)
        engines.append(engine)
        return engine, backend, clock
    yield build
    for engine in engines:
        engine.close()


# ---------------------------------------------------------------- playlist
def test_segments_for_timeline_positions_and_availability():
    video, image = media(), media(MediaType.IMAGE, None, "p.jpg", fps=None, has_audio=False)
    missing = media(name="gone.mp4", status=MediaStatus.MISSING)
    lookup = {m.id: m for m in (video, image, missing)}.get
    clips = [Clip(video.id, 2, 5, id="a"), Clip(image.id, 0, 3, id="b"), Clip(missing.id, 0, 1, id="c"),
             Clip("deleted", 0, 9, id="d")]
    segments = segments_for_timeline(clips, lookup)
    assert [(s.clip_id, s.start, s.duration, s.source_in) for s in segments] == [
        ("a", 0, 3, 2), ("b", 3, 3, 0), ("c", 6, 1, 0)]
    assert [s.available for s in segments] == [True, True, False]
    assert not segments[1].has_audio and segments[0].has_audio


def test_segment_for_media():
    assert segment_for_media(media(), 3.0).duration == 10.0
    assert segment_for_media(media(MediaType.IMAGE, None, "p.jpg"), 4.5).duration == 4.5
    assert segment_for_media(media(duration=None), 3.0) is None


# ---------------------------------------------------------------- playback
def test_play_shows_frames_in_time_and_starts_audio(make_engine):
    engine, backend, clock = make_engine()
    engine.set_segments([segment_for_media(media(), 3.0)], position=2.0)
    wait_idle(engine)
    engine.play()
    engine.tick()
    stream = backend.streams[-1]
    assert (stream.start, stream.duration) == (2.0, 8.0)
    assert [(a.start, a.duration, a.volume) for a in backend.audio] == [(2.0, 8.0, 80)]
    clock.now += 0.5
    engine.tick()
    changed, frame = engine.take_frame()
    assert changed and abs(frame.time - 2.5) <= 0.02 + 1e-9   # the frame nearest to now (half a frame)
    assert engine.position == pytest.approx(2.5)
    clock.now += 0.02
    engine.tick()
    assert engine.take_frame() == (False, frame)               # next frame not due yet


def test_pause_stops_stream_and_audio_and_resume_restarts(make_engine):
    engine, backend, clock = make_engine()
    engine.set_segments([segment_for_media(media(), 3.0)])
    engine.play()
    engine.tick()
    clock.now += 1.0
    engine.tick()
    engine.pause()
    assert backend.streams[-1].stopped and backend.audio[-1].stopped
    assert engine.position == pytest.approx(1.0) and not engine.playing
    clock.now += 5
    engine.tick()
    assert engine.position == pytest.approx(1.0)              # clock does not run while paused
    engine.play()
    engine.tick()
    assert backend.streams[-1].start == pytest.approx(1.0)


def test_playback_ends_at_duration(make_engine):
    engine, backend, clock = make_engine()
    engine.set_segments([segment_for_media(media(duration=2.0), 3.0)])
    engine.play()
    engine.tick()
    clock.now += 5
    assert engine.tick() is True
    assert not engine.playing and engine.position == 2.0
    assert backend.streams[-1].stopped
    engine.play()                                              # play at the end restarts from 0
    assert engine.position == 0.0


def test_timeline_cut_uses_prefetched_stream_and_new_audio(make_engine):
    engine, backend, clock = make_engine()
    a, b = media(name="a.mp4"), media(name="b.mp4")
    segments = segments_for_timeline([Clip(a.id, 0, 2, id="x"), Clip(b.id, 4, 6, id="y")], {a.id: a, b.id: b}.get)
    engine.set_segments(segments)
    engine.play()
    engine.tick()
    clock.now += 1.5                       # within PREFETCH_S of the cut
    engine.tick()
    assert len(backend.streams) == 2
    prefetched = backend.streams[1]
    assert (Path(prefetched.source).name, prefetched.start) == ("b.mp4", 4.0)
    clock.now += 0.6                       # past the cut (2.1 s)
    engine.tick()
    assert engine.current_segment.clip_id == "y"
    assert len(backend.streams) == 2 and not prefetched.stopped     # reused, not reopened
    assert backend.streams[0].stopped
    assert Path(backend.audio[-1].source).name == "b.mp4" and backend.audio[-1].start == pytest.approx(4.1)
    _, frame = engine.take_frame()
    assert abs(frame.time - 4.1) <= 0.02 + 1e-9


def test_seek_while_playing_restarts_decoding(make_engine):
    engine, backend, clock = make_engine()
    engine.set_segments([segment_for_media(media(), 3.0)])
    engine.play()
    engine.tick()
    engine.seek(7.0)
    engine.tick()
    assert backend.streams[0].stopped and backend.streams[-1].start == pytest.approx(7.0)
    assert engine.playing


def test_paused_seek_grabs_one_frame_and_caches_it(make_engine):
    engine, backend, _ = make_engine()
    engine.set_segments([segment_for_media(media(), 3.0)])
    wait_idle(engine)
    engine.seek(4.25)
    wait_idle(engine)
    changed, frame = engine.take_frame()
    assert changed and frame.time == pytest.approx(4.25)
    grabs = len(backend.grabs)
    engine.seek(0.0)
    wait_idle(engine)
    engine.seek(4.25)                     # cached: shown immediately, no new decode
    assert engine.take_frame()[1].time == pytest.approx(4.25)
    assert len(backend.grabs) == grabs    # 0.0 was cached from loading, 4.25 from the first seek


def test_step_moves_whole_frames_and_pauses(make_engine):
    engine, _, _ = make_engine()
    engine.set_segments([segment_for_media(media(fps=25.0), 3.0)], position=1.0)
    engine.play()
    engine.step(1)
    assert not engine.playing and engine.position == pytest.approx(1.04)
    engine.step(-2)
    assert engine.position == pytest.approx(0.96)
    engine.step(-1000)
    assert engine.position == 0.0


def test_image_segment_uses_still_frame_and_no_audio(make_engine):
    engine, backend, clock = make_engine()
    image = media(MediaType.IMAGE, None, "p.jpg", fps=None, has_audio=False)
    engine.set_segments([segment_for_media(image, 3.0)])
    engine.play()
    deadline = time.monotonic() + 2
    while engine.take_frame()[1] is None and time.monotonic() < deadline:
        engine.tick()
        time.sleep(0.002)
    assert engine.take_frame()[1] is not None
    assert backend.streams == [] and backend.audio == []
    assert backend.grabs[-1][1] == 0.0


def test_missing_media_shows_nothing_and_keeps_clock(make_engine):
    engine, backend, clock = make_engine()
    gone = media(status=MediaStatus.MISSING)
    engine.set_segments([segment_for_media(gone, 3.0)])
    engine.play()
    engine.tick()
    clock.now += 1
    engine.tick()
    assert backend.streams == [] and backend.audio == []
    assert engine.position == pytest.approx(1.0) and engine.take_frame()[1] is None


def test_mute_volume_and_no_audio_backend(make_engine):
    engine, backend, _ = make_engine()
    engine.set_segments([segment_for_media(media(), 3.0)])
    engine.set_volume(0, False)
    engine.play()
    engine.tick()
    assert backend.audio == []
    engine.set_volume(55, False)                     # changing volume while playing restarts audio
    assert [a.volume for a in backend.audio] == [55]
    engine.set_volume(55, True)
    assert backend.audio[-1].stopped and len(backend.audio) == 1

    silent_engine, silent, _ = make_engine(FakePreviewBackend(audio_available=False))
    silent_engine.set_segments([segment_for_media(media(), 3.0)])
    silent_engine.play()
    silent_engine.tick()
    assert silent.audio == [] and not silent_engine.audio_available


def test_without_backend_nothing_plays():
    engine = PlaybackEngine(lambda: None, clock=Clock())
    engine.set_segments([segment_for_media(media(), 3.0)])
    engine.play()
    assert not engine.playing
    engine.close()


def test_set_segments_clamps_position(make_engine):
    engine, _, _ = make_engine()
    engine.set_segments([segment_for_media(media(duration=10), 3.0)], position=8.0)
    engine.set_segments([segment_for_media(media(duration=4), 3.0)])
    assert engine.position == 4.0
    engine.set_segments([])
    assert engine.position == 0.0 and engine.current_segment is None


def test_still_grabber_only_reports_latest_request():
    calls = []

    def slow_grab(path, t, size):
        calls.append(t)
        time.sleep(0.05)
        return t

    grabber = StillGrabber(slow_grab)
    try:
        grabber.request(Path("x"), 1.0, (4, 4))
        time.sleep(0.01)
        grabber.request(Path("x"), 2.0, (4, 4))
        grabber.request(Path("x"), 3.0, (4, 4))
        deadline = time.monotonic() + 2
        result = None
        while result is None and time.monotonic() < deadline:
            result = grabber.poll()
            time.sleep(0.005)
        assert result[1] == 3.0
        assert 2.0 not in calls                 # superseded before it started
        assert grabber.request(Path("x"), 3.0, (4, 4)) == (True, 3.0)
    finally:
        grabber.close()
