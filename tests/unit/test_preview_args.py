from pathlib import Path

import pytest

from creative_studio.media.preview import (
    audio_args,
    find_ffplay,
    grab_args,
    preview_fps,
    preview_size,
    stream_args,
)


@pytest.mark.parametrize("w, h, max_h, expected", [
    (1920, 1080, 540, (960, 540)),
    (1080, 1920, 540, (304, 540)),       # portrait phone video
    (320, 240, 540, (320, 240)),         # never upscaled
    (4000, 1000, 360, (640, 160)),       # very wide: limited by the 16:9 box width
    (None, None, 540, (960, 540)),
    (1, 1, 360, (2, 2)),
    (1281, 721, 720, (1280, 720)),       # even sizes
])
def test_preview_size(w, h, max_h, expected):
    assert preview_size(w, h, max_h) == expected


def test_preview_fps():
    assert preview_fps(None) == 25.0
    assert preview_fps(24.0) == 24.0
    assert preview_fps(59.94) == 30.0


def test_stream_args_scale_seek_and_raw_output():
    args = stream_args(Path(r"C:\ff\ffmpeg.exe"), Path(r"C:\my media\clip ✓.mp4"), 2.5, 4.0, (960, 540), 25.0)
    assert args[0] == r"C:\ff\ffmpeg.exe"
    assert args[args.index("-ss") + 1] == "2.500" and args.index("-ss") < args.index("-i")   # fast seek
    assert args[args.index("-i") + 1] == r"C:\my media\clip ✓.mp4"                           # no quoting
    assert args[args.index("-t") + 1] == "4.000"
    assert "-an" in args and args[-1] == "pipe:1" and "rgb24" in args
    vf = args[args.index("-vf") + 1]
    assert vf.startswith("fps=25.000,scale=960:540") and "pad=960:540" in vf


def test_grab_args_seek_only_when_needed():
    with_seek = grab_args(Path("ffmpeg"), Path("a.mp4"), 1.25, (320, 180))
    assert with_seek[with_seek.index("-ss") + 1] == "1.250"
    assert "-ss" not in grab_args(Path("ffmpeg"), Path("a.jpg"), 0.0, (320, 180))
    assert with_seek[with_seek.index("-frames:v") + 1] == "1"


def test_audio_args_no_window_and_volume_clamped():
    args = audio_args(Path("ffplay"), Path("a.mp4"), 3.0, 2.0, 150)
    assert "-nodisp" in args and "-autoexit" in args and "-vn" in args and "-nostats" in args
    assert args[args.index("-volume") + 1] == "100"
    assert args[args.index("-ss") + 1] == "3.000" and args[args.index("-t") + 1] == "2.000"
    assert audio_args(Path("ffplay"), Path("a.mp4"), 0, 1, -5)[-2] == "0"


def test_find_ffplay(tmp_path):
    ffmpeg = tmp_path / "ffmpeg.exe"
    ffmpeg.write_bytes(b"")
    assert find_ffplay(ffmpeg) is None
    (tmp_path / "ffplay.exe").write_bytes(b"")
    assert find_ffplay(ffmpeg) == tmp_path / "ffplay.exe"
