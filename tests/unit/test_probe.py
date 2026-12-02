import json
from pathlib import Path

import pytest

from creative_studio.core.media import MediaType
from creative_studio.errors import MediaError
from creative_studio.media.probe import parse_probe, probe_file
from creative_studio.media.process import ToolResult


def video_stream(**kw):
    base = {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080,
            "avg_frame_rate": "30/1", "r_frame_rate": "30/1", "disposition": {"attached_pic": 0}}
    return {**base, **kw}


AUDIO = {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2}


def test_video_with_audio():
    kind, info = parse_probe({"format": {"format_name": "mov,mp4", "duration": "12.48", "bit_rate": "8000000"},
                              "streams": [video_stream(), AUDIO]})
    assert kind is MediaType.VIDEO
    assert (info.width, info.height, info.fps, info.duration) == (1920, 1080, 30.0, 12.48)
    assert info.has_audio and info.audio_codec == "aac" and info.sample_rate == 48000 and info.channels == 2
    assert info.video_codec == "h264" and info.bit_rate == 8_000_000


def test_ntsc_frame_rate():
    _, info = parse_probe({"format": {"format_name": "mov", "duration": "1"},
                           "streams": [video_stream(avg_frame_rate="30000/1001")]})
    assert info.fps == 29.97


def test_frame_rate_falls_back_to_r_frame_rate():
    _, info = parse_probe({"format": {"format_name": "matroska"},
                           "streams": [video_stream(avg_frame_rate="0/0", r_frame_rate="25/1", duration="3.0")]})
    assert info.fps == 25.0 and info.duration == 3.0


def test_phone_rotation_swaps_display_dimensions():
    rotated = video_stream(side_data_list=[{"side_data_type": "Display Matrix", "rotation": -90}])
    _, info = parse_probe({"format": {"format_name": "mov", "duration": "5"}, "streams": [rotated]})
    assert (info.width, info.height, info.rotation) == (1080, 1920, -90)


def test_legacy_rotate_tag():
    _, info = parse_probe({"format": {"format_name": "mov", "duration": "5"},
                           "streams": [video_stream(tags={"rotate": "270"})]})
    assert (info.width, info.height) == (1080, 1920)


@pytest.mark.parametrize("fmt", ["png_pipe", "jpeg_pipe", "webp_pipe", "image2"])
def test_still_images(fmt):
    kind, info = parse_probe({"format": {"format_name": fmt},
                              "streams": [video_stream(codec_name="png", width=800, height=600, avg_frame_rate="25/1")]})
    assert kind is MediaType.IMAGE
    assert info.resolution == "800×600" and info.duration is None and info.fps is None


def test_animated_gif_is_video_single_frame_gif_is_image():
    anim = parse_probe({"format": {"format_name": "gif", "duration": "0.3"},
                        "streams": [video_stream(codec_name="gif", nb_frames="3")]})
    still = parse_probe({"format": {"format_name": "gif"},
                         "streams": [video_stream(codec_name="gif", nb_frames="1")]})
    assert anim[0] is MediaType.VIDEO and still[0] is MediaType.IMAGE


def test_mp3_cover_art_is_ignored():
    cover = video_stream(codec_name="mjpeg", disposition={"attached_pic": 1})
    kind, info = parse_probe({"format": {"format_name": "mp3", "duration": "180.5"},
                              "streams": [{**AUDIO, "codec_name": "mp3"}, cover]})
    assert kind is MediaType.AUDIO
    assert info.duration == 180.5 and info.width is None


def test_audio_only_and_na_values():
    kind, info = parse_probe({"format": {"format_name": "wav", "duration": "N/A", "bit_rate": "N/A"},
                              "streams": [{**AUDIO, "duration": "2.5"}]})
    assert kind is MediaType.AUDIO and info.duration == 2.5 and info.bit_rate is None


def test_no_streams_is_an_error():
    with pytest.raises(MediaError, match="no audio or video"):
        parse_probe({"format": {"format_name": "srt"}, "streams": [{"codec_type": "subtitle"}]})


def runner_returning(code, stdout="", stderr=""):
    def run(args, **kwargs):
        return ToolResult(tuple(map(str, args)), code, stdout, stderr)
    return run


def test_probe_file_reports_unreadable_file():
    with pytest.raises(MediaError) as info:
        probe_file(Path("ffprobe"), Path("x.mp4"), runner=runner_returning(1, stderr="Invalid data found"))
    assert "not a supported or readable" in info.value.user_message


def test_probe_file_invalid_json():
    with pytest.raises(MediaError):
        probe_file(Path("ffprobe"), Path("x.mp4"), runner=runner_returning(0, stdout="{oops"))


def test_probe_file_passes_path_as_single_argument():
    seen = {}

    def run(args, **kwargs):
        seen["args"] = [str(a) for a in args]
        return ToolResult(tuple(seen["args"]), 0, json.dumps(
            {"format": {"format_name": "wav"}, "streams": [AUDIO]}), "")

    probe_file(Path("ffprobe"), Path(r"C:\My Media\clip (1).wav"), runner=run)
    assert seen["args"][-1] == r"C:\My Media\clip (1).wav"
