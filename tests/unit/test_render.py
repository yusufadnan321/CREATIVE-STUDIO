"""Render plan, filter graph, FFmpeg arguments, encoder choice, progress and the runner."""

import sys
import threading
import time
from pathlib import Path

import pytest

from creative_studio.core.media import MediaInfo, MediaItem, MediaStatus, MediaType
from creative_studio.core.output import FitMode, OutputProfile
from creative_studio.core.timeline import TRANSITION_CROSSFADE, Clip
from creative_studio.errors import OperationCancelled, RenderError
from creative_studio.media import render
from creative_studio.media.render import (
    PREVIEW_QUALITY,
    ProgressParser,
    build_args,
    build_filter_graph,
    build_plan,
    choose_encoder,
    quality_by_key,
    run_render,
    video_codec_args,
)

STANDARD = quality_by_key("standard")


def media(name, media_type=MediaType.VIDEO, duration=10.0, audio=True, status=MediaStatus.OK):
    return MediaItem(path=f"C:/footage/{name}", media_type=media_type, file_size=1, modified_time=0,
                     fingerprint="f", info=MediaInfo(duration=duration, has_audio=audio), status=status)


@pytest.fixture
def library():
    items = [media("a.mp4"), media("photo.jpg", MediaType.IMAGE, None, False), media("silent.mp4", audio=False),
             media("anim.gif", MediaType.IMAGE, None, False)]
    return {i.id: i for i in items}, items


def plan_for(clips, lookup, profile=OutputProfile(1080, 1920, 30), quality=STANDARD, encoder="libx264"):
    return build_plan(clips, lookup, profile, quality, encoder, exists=lambda p: True)


# -------------------------------------------------------------------- plan
def test_empty_timeline_is_refused():
    with pytest.raises(RenderError, match="empty") as info:
        plan_for([], {}.get)
    assert "timeline is empty" in info.value.user_message


def test_missing_original_files_are_listed(library):
    lookup, (a, photo, *_rest) = library
    clips = [Clip(media_id=a.id, start=0, end=2), Clip(media_id=photo.id, start=0, end=2)]
    with pytest.raises(RenderError) as info:
        build_plan(clips, lookup.get, OutputProfile(), STANDARD, "libx264", exists=lambda p: p.name != "a.mp4")
    assert "a.mp4" in info.value.user_message and "photo.jpg" not in info.value.user_message
    a.status = MediaStatus.MISSING
    with pytest.raises(RenderError):
        plan_for(clips, lookup.get)


def test_audio_media_on_timeline_is_refused():
    song = media("s.mp3", MediaType.AUDIO)
    with pytest.raises(RenderError):
        plan_for([Clip(media_id=song.id, start=0, end=1)], {song.id: song}.get)


def test_plan_uses_trim_points_and_whole_frames(library):
    lookup, (a, photo, *_rest) = library
    clips = [Clip(media_id=a.id, start=1.25, end=3.26, transition=TRANSITION_CROSSFADE, transition_duration=0.51),
             Clip(media_id=photo.id, start=0, end=2.5)]
    plan = plan_for(clips, lookup.get, OutputProfile(1080, 1920, 25))
    first, second = plan.clips
    assert first.source_in == 1.25 and first.duration == pytest.approx(50 / 25)     # 2.01 s → 50 frames
    assert first.overlap_next == pytest.approx(13 / 25)                             # 0.51 s → 13 frames
    assert second.source_in == 0 and not second.has_audio and second.media_type is MediaType.IMAGE
    assert second.duration == pytest.approx(63 / 25)                                 # 62.5 frames → 63
    assert plan.duration == pytest.approx(2.0 + 2.52 - 0.52)
    assert plan.source_paths == {Path(a.path), Path(photo.path)}


# ----------------------------------------------------------------- graph
def test_graph_joins_with_concat_and_xfade_and_fills_silence(library):
    lookup, (a, photo, silent, _gif) = library
    clips = [Clip(media_id=a.id, start=0, end=3, transition=TRANSITION_CROSSFADE, transition_duration=1),
             Clip(media_id=photo.id, start=0, end=2),
             Clip(media_id=silent.id, start=0, end=2)]
    graph = build_filter_graph(plan_for(clips, lookup.get))
    assert "[0:a:0]aresample=48000" in graph
    assert graph.count("anullsrc") == 2                       # image + clip without audio
    assert "xfade=transition=fade:duration=1:offset=2[vj1]" in graph
    assert "acrossfade=d=1" in graph
    assert "[vj1][aj1][v2][a2]concat=n=2:v=1:a=1[vj2][aj2]" in graph
    assert "[vj2]null[vout]" in graph and "[aj2]anull[aout]" in graph
    assert "scale=1080:1920:force_original_aspect_ratio=decrease" in graph and "pad=1080:1920" in graph
    assert "C:/footage" not in graph                          # no paths inside the filter graph
    assert graph.count("settb=AVTB") == 3                     # same time base for xfade after concat


def test_xfade_offsets_accumulate_over_several_crossfades(library):
    lookup, (a, *_rest) = library
    clips = [Clip(media_id=a.id, start=0, end=4, transition=TRANSITION_CROSSFADE, transition_duration=1)
             for _ in range(3)]
    graph = build_filter_graph(plan_for(clips, lookup.get))
    assert ":offset=3[vj1]" in graph and ":offset=6[vj2]" in graph   # 4-1, then 4+3-1


def test_fill_mode_crops_and_single_clip_maps_directly(library):
    lookup, (a, *_rest) = library
    plan = plan_for([Clip(media_id=a.id, start=0, end=2)], lookup.get, OutputProfile(1280, 720, 30, FitMode.FILL))
    graph = build_filter_graph(plan)
    assert "force_original_aspect_ratio=increase:out_range=tv,crop=1280:720" in graph
    assert "[v0]null[vout]" in graph and "concat" not in graph and "xfade" not in graph


def test_fractional_frame_rate_is_written_as_a_fraction(library):
    lookup, (a, *_rest) = library
    plan = plan_for([Clip(media_id=a.id, start=0, end=2)], lookup.get, OutputProfile(1920, 1080, 29.97))
    assert "fps=2997/100" in build_filter_graph(plan)


# ------------------------------------------------------------------ args
def test_args_are_safe_and_complete(library, tmp_path):
    lookup, (a, photo, silent, gif) = library
    clips = [Clip(media_id=a.id, start=1.5, end=3), Clip(media_id=photo.id, start=0, end=2),
             Clip(media_id=gif.id, start=0, end=1)]
    plan = plan_for(clips, lookup.get)
    args = build_args(Path("C:/ff/ffmpeg.exe"), plan, tmp_path / "g.txt", tmp_path / "out.mp4", "9.1")
    assert args[args.index("-ss") + 1] == "1.5" and args[args.index("-t") + 1] == "1.5"
    inputs = [args[i + 1] for i, a in enumerate(args) if a == "-i"]
    assert inputs == [f"file:{Path(m.path)}" for m in (a, photo, gif)]     # file: prefix on every path
    jpg = args.index(f"file:{Path(photo.path)}")
    assert args[jpg - 5:jpg - 1] == ["-f", "image2", "-pattern_type", "none"]   # no %d pattern expansion
    assert args[args.index("-/filter_complex") + 1] == str(tmp_path / "g.txt")
    assert args[-1] == f"file:{tmp_path / 'out.mp4'}" and args[-3:-1] == ["-f", "mp4"]
    for expected in (["-c:v", "libx264"], ["-pix_fmt", "yuv420p"], ["-c:a", "aac"], ["-progress", "pipe:1"],
                     ["-movflags", "+faststart"]):
        assert any(args[i:i + 2] == expected for i in range(len(args))), expected
    assert args[args.index("-preset") + 1] == "faster" and args[args.index("-crf") + 1] == "21"


def test_older_ffmpeg_uses_filter_complex_script(library, tmp_path):
    lookup, (a, *_rest) = library
    plan = plan_for([Clip(media_id=a.id, start=0, end=1)], lookup.get)
    assert "-filter_complex_script" in build_args(Path("ff"), plan, tmp_path / "g", tmp_path / "o.mp4", "6.1.1")
    assert "-/filter_complex" in build_args(Path("ff"), plan, tmp_path / "g", tmp_path / "o.mp4", "N-1234-g")


# -------------------------------------------------------------- encoders
def test_encoder_choice_never_assumes_hardware():
    assert choose_encoder(None, True, []) == "libx264"
    assert choose_encoder("h264_nvenc", True, []) == "libx264"                 # not detected → CPU
    assert choose_encoder("h264_nvenc", True, ["h264_nvenc"]) == "h264_nvenc"
    assert choose_encoder(None, False, ["h264_qsv"]) == "h264_qsv"
    with pytest.raises(RenderError):
        choose_encoder(None, False, [])


def test_codec_args_per_encoder():
    assert video_codec_args("libx264", PREVIEW_QUALITY) == ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"]
    assert "-cq" in video_codec_args("h264_nvenc", STANDARD)
    assert "-global_quality" in video_codec_args("h264_qsv", STANDARD)
    assert "-qp_i" in video_codec_args("h264_amf", STANDARD)
    with pytest.raises(RenderError):
        video_codec_args("mystery", STANDARD)
    assert quality_by_key("nonsense").key == "standard" and quality_by_key("preview") is PREVIEW_QUALITY


# -------------------------------------------------------------- progress
def test_progress_parser():
    parser = ProgressParser()
    assert parser.feed("frame=10\n") is None
    assert parser.feed("out_time_us=N/A\n") is None
    assert parser.feed("out_time_us=1500000\n") == 1.5
    assert parser.feed("out_time_ms=1000000\n") == 1.5        # never goes backwards
    parser.feed("progress=end\n")
    assert parser.finished


# ---------------------------------------------------------------- runner
def fake_ffmpeg(script: str) -> list[str]:
    return [sys.executable, "-c", script]


def test_runner_reports_progress(tmp_path):
    script = ("import sys,time\nfor t in (500000,1000000,2000000):\n"
              "    print(f'out_time_us={t}', flush=True); time.sleep(0.05)\nprint('progress=end', flush=True)")
    seen = []
    run_render(fake_ffmpeg(script), 2.0, tmp_path / "log.txt", on_progress=lambda f, s: seen.append(f))
    assert seen[:3] == [0.25, 0.5, 1.0] and seen[-1] == 1.0


def test_runner_failure_shows_ffmpeg_error(tmp_path):
    script = "import sys\nsys.stderr.write('[in#0 @ 0x1] No such file or directory\\n')\nsys.exit(1)"
    with pytest.raises(RenderError) as info:
        run_render(fake_ffmpeg(script), 1.0, tmp_path / "log.txt")
    assert "No such file or directory" in info.value.user_message
    assert "No such file" in (tmp_path / "log.txt").read_text()


def test_runner_cancel_kills_ffmpeg_quickly(tmp_path):
    script = "import time\nprint('out_time_us=1', flush=True)\ntime.sleep(60)"
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(OperationCancelled):
        run_render(fake_ffmpeg(script), 10.0, tmp_path / "log.txt", is_cancelled=cancel.is_set)
    assert time.monotonic() - started < 10


def test_runner_stall_is_detected(tmp_path):
    with pytest.raises(RenderError, match="stopped responding"):
        run_render(fake_ffmpeg("import time\ntime.sleep(60)"), 10.0, tmp_path / "log.txt", stall_timeout=0.5)


def test_runner_missing_program(tmp_path):
    with pytest.raises(RenderError):
        run_render([str(tmp_path / "no-ffmpeg.exe")], 1.0, tmp_path / "log.txt")


def test_render_runs_ffmpeg_below_normal_priority():
    if sys.platform == "win32":
        assert render._CREATION_FLAGS & 0x00004000    # BELOW_NORMAL_PRIORITY_CLASS
