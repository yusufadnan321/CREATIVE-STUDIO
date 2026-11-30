from pathlib import Path

import pytest

from creative_studio.errors import ExternalToolError
from creative_studio.media.ffmpeg_locator import (
    EXE_SUFFIX,
    FFmpegLocator,
    ToolInfo,
    parse_version_output,
)
from creative_studio.media.process import ToolResult

FFMPEG_OUTPUT = """ffmpeg version 9.1-full_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers
built with gcc 15.2.0 (Rev8, Built by MSYS2 project)
configuration: --enable-gpl --enable-version3 --enable-libx264 --enable-nvenc
libavutil      60. 10.100 / 60. 10.100
"""
FFPROBE_OUTPUT = FFMPEG_OUTPUT.replace("ffmpeg version", "ffprobe version", 1)


def test_parse_version_output():
    version, config = parse_version_output("ffmpeg", FFMPEG_OUTPUT)
    assert version == "9.1-full_build-www.gyan.dev"
    assert "--enable-libx264" in config


def test_parse_rejects_wrong_tool():
    with pytest.raises(ValueError):
        parse_version_output("ffprobe", FFMPEG_OUTPUT)
    with pytest.raises(ValueError):
        parse_version_output("ffmpeg", "something else")


@pytest.mark.parametrize("version,short", [("9.1-full_build", "9.1"), ("n7.0.2-6-g7e69", "7.0.2"),
                                           ("N-118000-gabc", "N-118000-gabc")])
def test_short_version(version, short):
    assert ToolInfo("ffmpeg", Path("x"), version).short_version == short


def fake_runner(args, **kwargs):
    """Pretends any file named ffmpeg*/ffprobe* is the real tool; files under NOT_FFMPEG fail."""
    path = Path(args[0])
    if "NOT_FFMPEG" in str(path):
        return ToolResult(tuple(map(str, args)), 1, "", "boom")
    output = FFPROBE_OUTPUT if path.stem == "ffprobe" else FFMPEG_OUTPUT
    return ToolResult(tuple(map(str, args)), 0, output, "")


def make_exe(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / (name + EXE_SUFFIX)
    exe.write_bytes(b"")
    return exe


def locator(tmp_path, *, which=None, extra=()):
    return FFmpegLocator(app_root=tmp_path / "app", runner=fake_runner,
                         path_lookup=which or (lambda name: None), extra_dirs=lambda: list(extra))


def test_configured_paths_are_used(tmp_path):
    ffmpeg = make_exe(tmp_path / "custom bin", "ffmpeg")
    ffprobe = make_exe(tmp_path / "other", "ffprobe")
    info = locator(tmp_path).locate(str(ffmpeg), str(ffprobe))
    assert info.ffmpeg.path == ffmpeg and info.ffprobe.path == ffprobe


def test_configured_but_missing_path_is_an_error_not_a_fallback(tmp_path):
    make_exe(tmp_path / "app" / "tools" / "ffmpeg" / "bin", "ffmpeg")
    with pytest.raises(ExternalToolError) as info:
        locator(tmp_path).locate(str(tmp_path / "nope" / "ffmpeg.exe"))
    assert "not found at" in info.value.user_message


def test_configured_path_that_is_not_ffmpeg_is_rejected(tmp_path):
    bad = make_exe(tmp_path / "NOT_FFMPEG", "ffmpeg")
    with pytest.raises(ExternalToolError, match="not a working"):
        locator(tmp_path).locate(str(bad))


def test_tools_folder_then_ffprobe_next_to_ffmpeg(tmp_path):
    bundled = tmp_path / "app" / "tools" / "ffmpeg" / "bin"
    make_exe(bundled, "ffmpeg")
    make_exe(bundled, "ffprobe")
    elsewhere = make_exe(tmp_path / "path dir", "ffprobe")
    info = locator(tmp_path, which=lambda name: str(elsewhere)).locate()
    assert info.ffmpeg.path.parent == bundled
    assert info.ffprobe.path.parent == bundled


def test_falls_back_to_path_then_extra_dirs(tmp_path):
    on_path = make_exe(tmp_path / "on path", "ffmpeg")
    extra_dir = tmp_path / "registry path"
    make_exe(extra_dir, "ffprobe")
    info = locator(tmp_path, which=lambda n: str(on_path) if n == "ffmpeg" else None,
                   extra=[extra_dir]).locate()
    assert info.ffmpeg.path == on_path
    assert info.ffprobe.path.parent == extra_dir


def test_broken_candidate_is_skipped(tmp_path):
    broken = make_exe(tmp_path / "NOT_FFMPEG", "ffmpeg")
    good_dir = tmp_path / "good"
    make_exe(good_dir, "ffmpeg")
    make_exe(good_dir, "ffprobe")
    info = locator(tmp_path, which=lambda n: str(broken) if n == "ffmpeg" else None,
                   extra=[good_dir]).locate()
    assert info.ffmpeg.path.parent == good_dir


def test_nothing_found_gives_helpful_message(tmp_path):
    with pytest.raises(ExternalToolError) as info:
        locator(tmp_path).locate()
    assert "Install FFmpeg" in info.value.user_message
    assert "Settings" in info.value.user_message
