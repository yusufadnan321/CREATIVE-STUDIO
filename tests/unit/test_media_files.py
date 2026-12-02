"""Fingerprints, thumbnails (command construction and failure handling), disk space."""

from pathlib import Path

import pytest

from creative_studio.core.media import MediaInfo, MediaType
from creative_studio.errors import MediaError
from creative_studio.media.fingerprint import CHUNK, file_fingerprint
from creative_studio.media.process import ToolResult
from creative_studio.media.thumbnails import generate_thumbnail, seek_time, thumbnail_args
from creative_studio.storage.disk_space import GB, check_disk_space, format_size


# ------------------------------------------------------------------ fingerprints
@pytest.mark.parametrize("size", [0, 10, CHUNK + 5, 3 * CHUNK + 7])
def test_fingerprint_stable_and_independent_of_name(tmp_path, size):
    data = bytes(i % 251 for i in range(size))
    a, b = tmp_path / "a.mp4", tmp_path / "renamed copy.mp4"
    a.write_bytes(data)
    b.write_bytes(data)
    assert file_fingerprint(a) == file_fingerprint(b)
    assert file_fingerprint(a).startswith(f"{size}:")


def test_fingerprint_detects_changes_at_start_and_end(tmp_path):
    data = bytearray(3 * CHUNK)
    path = tmp_path / "v.mp4"
    path.write_bytes(data)
    original = file_fingerprint(path)
    data[-1] = 1
    path.write_bytes(data)
    end_changed = file_fingerprint(path)
    data[0] = 1
    path.write_bytes(data)
    assert len({original, end_changed, file_fingerprint(path)}) == 3


def test_fingerprint_reads_without_modifying(tmp_path):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"x" * 1000)
    before = path.stat().st_mtime_ns
    file_fingerprint(path)
    assert path.stat().st_mtime_ns == before


# -------------------------------------------------------------------- thumbnails
def test_seek_time():
    assert seek_time(MediaInfo(duration=None)) == 0.0
    assert seek_time(MediaInfo(duration=5)) == 0.5
    assert seek_time(MediaInfo(duration=600)) == 3.0


def test_thumbnail_args_per_type(tmp_path):
    ffmpeg, src, out = Path("ffmpeg"), Path(r"C:\in put\v.mp4"), tmp_path / "t.jpg"
    video = [str(a) for a in thumbnail_args(ffmpeg, src, out, MediaType.VIDEO, MediaInfo(duration=20))]
    assert video[video.index("-ss") + 1] == "2.000" and video.index("-ss") < video.index("-i")
    assert "-frames:v" in video and video[-1] == str(out)
    image = [str(a) for a in thumbnail_args(ffmpeg, src, out, MediaType.IMAGE, MediaInfo())]
    assert "-ss" not in image
    audio = [str(a) for a in thumbnail_args(ffmpeg, src, out, MediaType.AUDIO, MediaInfo(duration=3))]
    assert any("showwavespic" in a for a in audio)


def test_generate_thumbnail_writes_atomically(tmp_path):
    def run(args, **kwargs):
        Path(args[-1]).write_bytes(b"jpeg")       # ffmpeg writes the temp file
        return ToolResult(tuple(map(str, args)), 0, "", "")

    target = tmp_path / "thumbs" / "x.jpg"
    generate_thumbnail(Path("ffmpeg"), Path("v.mp4"), target, MediaType.VIDEO, MediaInfo(duration=4), runner=run)
    assert target.read_bytes() == b"jpeg"
    assert [p.name for p in target.parent.iterdir()] == ["x.jpg"]   # no temp file left


def test_generate_thumbnail_retries_at_start_then_fails_cleanly(tmp_path):
    calls = []

    def run(args, **kwargs):
        calls.append([str(a) for a in args])
        return ToolResult(tuple(map(str, args)), 1, "", "decode error")

    target = tmp_path / "x.jpg"
    with pytest.raises(MediaError):
        generate_thumbnail(Path("ffmpeg"), Path("v.mp4"), target, MediaType.VIDEO, MediaInfo(duration=4), runner=run)
    assert len(calls) == 2 and "-ss" in calls[0] and "-ss" not in calls[1]
    assert not target.exists() and list(tmp_path.iterdir()) == []


# -------------------------------------------------------------------- disk space
def test_disk_space_low_detection(tmp_path):
    space = check_disk_space(tmp_path, usage=lambda p: (100 * GB, 99 * GB, int(1.5 * GB)))
    assert space.is_low(2.0) and not space.is_low(1.0)
    assert "1.5 GB free" in space.describe()


def test_disk_space_uses_nearest_existing_parent(tmp_path):
    seen = []
    check_disk_space(tmp_path / "not" / "yet" / "created", usage=lambda p: seen.append(p) or (1, 0, 1))
    assert seen == [tmp_path]


def test_disk_space_error_returns_none(tmp_path):
    def broken(path):
        raise OSError("nope")
    assert check_disk_space(tmp_path, usage=broken) is None


@pytest.mark.parametrize("size,text", [(None, ""), (512, "512 B"), (2048, "2.0 KB"),
                                       (5 * 1024 ** 2, "5.0 MB"), (3 * GB, "3.0 GB")])
def test_format_size(size, text):
    assert format_size(size) == text
