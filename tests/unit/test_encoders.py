import json

from conftest import make_tool_info

from creative_studio.media.encoders import (
    CACHE_FILE_NAME,
    EncoderCache,
    EncoderCapabilities,
    EncoderDetector,
    failure_reason,
    ffmpeg_fingerprint,
    parse_encoder_list,
)
from creative_studio.media.process import ToolResult

ENCODERS_OUTPUT = """Encoders:
 V..... = Video
 A..... = Audio
 ------
 V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC (codec h264)
 V....D h264_nvenc           NVIDIA NVENC H.264 encoder (codec h264)
 V..... h264_qsv             H.264 / AVC (Intel Quick Sync Video acceleration) (codec h264)
 A....D aac                  AAC (Advanced Audio Coding)
 S..... srt                  SubRip subtitle
"""

NVENC_STDERR = """[h264_nvenc @ 0000024d03278b80] Driver does not support the required nvenc API version. Required: 13.1 Found: 11.1
[h264_nvenc @ 0000024d03278b80] The minimum required Nvidia driver for nvenc is 610.00 or newer
[out#0/null @ 0000024d03277980] Nothing was written into output file, because at least one of its streams received no packets.
"""


def test_parse_encoder_list():
    encoders = parse_encoder_list(ENCODERS_OUTPUT)
    assert encoders["libx264"] == "V"
    assert encoders["h264_qsv"] == "V"
    assert encoders["aac"] == "A"
    assert encoders["srt"] == "S"
    assert "=" not in encoders  # legend lines above ------ are ignored


def test_failure_reason_uses_first_lines_without_prefixes():
    reason = failure_reason(NVENC_STDERR)
    assert reason.startswith("Driver does not support the required nvenc API version")
    assert "610.00" in reason
    assert "[" not in reason.split(".")[0]


class ScriptedRunner:
    """libx264 succeeds; every hardware test fails like a GT 730 does."""

    def __init__(self):
        self.calls = []

    def __call__(self, args, **kwargs):
        args = [str(a) for a in args]
        self.calls.append(args)
        if "-encoders" in args:
            return ToolResult(tuple(args), 0, ENCODERS_OUTPUT, "")
        encoder = args[args.index("-c:v") + 1]
        if encoder == "libx264":
            return ToolResult(tuple(args), 0, "", "")
        return ToolResult(tuple(args), 1, "", NVENC_STDERR)


def test_detector_tests_each_listed_encoder_and_prefers_cpu():
    runner = ScriptedRunner()
    caps = EncoderDetector(make_tool_info(), runner=runner).detect()
    tested = [c[c.index("-c:v") + 1] for c in runner.calls if "-c:v" in c]
    assert tested == ["libx264", "h264_nvenc", "h264_qsv"]
    assert caps.cpu_h264_works
    assert caps.working_hardware == []
    assert caps.default_h264 == "libx264"
    assert "610.00" in caps.failures["h264_nvenc"]
    assert caps.failures["h264_amf"] == "not built into this FFmpeg"


def test_test_encode_writes_no_file():
    runner = ScriptedRunner()
    EncoderDetector(make_tool_info(), runner=runner).detect()
    for call in runner.calls:
        if "-c:v" in call:
            assert call[-3:] == ["-f", "null", "-"]


def test_default_falls_back_to_hardware_when_cpu_fails():
    caps = EncoderCapabilities("fp", working_hardware=["h264_qsv"], cpu_h264_works=False)
    assert caps.default_h264 == "h264_qsv"
    assert EncoderCapabilities("fp").default_h264 is None


def test_cache_round_trip_and_invalidation(tmp_path):
    cache = EncoderCache(tmp_path)
    caps = EncoderCapabilities("fp-1", listed=["libx264"], cpu_h264_works=True)
    cache.save(caps)
    assert cache.load("fp-1") == caps
    assert cache.load("fp-2") is None  # different FFmpeg -> re-detect


def test_corrupt_or_old_cache_is_ignored(tmp_path):
    (tmp_path / CACHE_FILE_NAME).write_text("garbage", encoding="utf-8")
    assert EncoderCache(tmp_path).load("fp") is None
    (tmp_path / CACHE_FILE_NAME).write_text(json.dumps({"fingerprint": "fp", "schema_version": 0}),
                                            encoding="utf-8")
    assert EncoderCache(tmp_path).load("fp") is None


def test_fingerprint_changes_with_file(tmp_path):
    exe = tmp_path / "ffmpeg.exe"
    exe.write_bytes(b"a")
    first = ffmpeg_fingerprint(make_tool_info(path=exe))
    exe.write_bytes(b"abc")
    assert ffmpeg_fingerprint(make_tool_info(path=exe)) != first
