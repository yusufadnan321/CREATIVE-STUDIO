"""Phase 5 end to end with the real FFmpeg: Bangla text, logo placement and audio mixing.

Every check decodes the exported MP4 independently (frames via FFmpeg, loudness via
``volumedetect``), so it tests what a viewer would actually see and hear."""

import re

import pytest
from PySide6.QtGui import QColor, QImage, QPainter

from creative_studio.core.audio import AudioMix, MusicClip
from creative_studio.core.media import MediaItem
from creative_studio.core.output import FitMode, OutputProfile, ProjectSettings
from creative_studio.core.overlays import KIND_IMAGE, TextStyle, text_overlay
from creative_studio.core.overlays import Overlay as OverlayModel
from creative_studio.core.timeline import Clip
from creative_studio.graphics.overlay_renderer import bengali_font_families, compose, rasterize
from creative_studio.media.encoders import EncoderCapabilities
from creative_studio.media.preview import grab_frame
from creative_studio.media.probe import probe_file
from creative_studio.media.process import run_tool
from creative_studio.services.jobs import JobManager, JobState
from creative_studio.services.project_service import ProjectService
from creative_studio.services.render_service import RenderRequest, RenderService

pytestmark = pytest.mark.integration

CPU_ONLY = EncoderCapabilities("test", cpu_h264_works=True)
W, H = 640, 360


@pytest.fixture
def jobs():
    manager = JobManager()
    yield manager
    manager.shutdown(wait=True)


def make(real_ffmpeg, folder, name, args):
    path = folder / name
    result = run_tool([real_ffmpeg.ffmpeg.path, "-hide_banner", "-loglevel", "error", "-y", *args, path],
                      timeout=60)
    assert result.ok, result.stderr
    return path


@pytest.fixture(scope="module")
def layer_media(real_ffmpeg, tmp_path_factory):
    """black.mp4: 4 s of black with a 220 Hz tone; tone.wav: 10 s at 880 Hz; logo.png (red, transparent)."""
    folder = tmp_path_factory.mktemp("layer media ✓")
    make(real_ffmpeg, folder, "black.mp4", ["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r=30:d=4",
                                            "-f", "lavfi", "-i", "sine=f=220:d=4:sample_rate=48000",
                                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"])
    make(real_ffmpeg, folder, "tone.wav", ["-f", "lavfi", "-i", "sine=f=880:d=10:sample_rate=48000"])
    return folder


@pytest.fixture
def logo(tmp_path, qapp):
    image = QImage(400, 200, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.fillRect(0, 0, 400, 200, QColor("#FF0000"))
    painter.end()
    path = tmp_path / "logo ✓.png"
    image.save(str(path))
    return path


def item(real_ffmpeg, path):
    media_type, info = probe_file(real_ffmpeg.ffprobe.path, path)
    return MediaItem(path=str(path), media_type=media_type, file_size=path.stat().st_size,
                     modified_time=path.stat().st_mtime, fingerprint=path.name, info=info)


@pytest.fixture
def studio(real_ffmpeg, layer_media, tmp_path, jobs, qapp):
    projects = ProjectService()
    folder = projects.create(tmp_path / "projects ✓", "Layers")
    video, tone = item(real_ffmpeg, layer_media / "black.mp4"), item(real_ffmpeg, layer_media / "tone.wav")
    projects.project.media += [video, tone]
    projects.project.settings = ProjectSettings(OutputProfile(W, H, 30, FitMode.FIT))
    projects.project.timeline.clips.append(Clip(media_id=video.id, start=0, end=4))
    originals = {p: p.read_bytes() for p in layer_media.iterdir()}
    service = RenderService(projects, jobs, lambda: real_ffmpeg, lambda: CPU_ONLY, rasterizer=rasterize)

    def render(name="out.mp4"):
        target = tmp_path / name
        snapshot = jobs.wait(service.export(RenderRequest(target, quality="standard")).id, timeout=120)
        assert snapshot.state is JobState.SUCCEEDED, snapshot.error_message
        return target

    yield projects.project.timeline, video, tone, render
    for path, data in originals.items():
        assert path.read_bytes() == data, f"original {path.name} changed"


def frame_at(real_ffmpeg, path, time) -> QImage:
    frame = grab_frame(real_ffmpeg.ffmpeg.path, path, time, (W, H))
    assert frame is not None
    return QImage(frame.data, W, H, W * 3, QImage.Format.Format_RGB888).copy()


def mean_volume(real_ffmpeg, path, start, end) -> float:
    result = run_tool([real_ffmpeg.ffmpeg.path, "-hide_banner", "-nostats", "-i", path, "-af",
                       f"atrim={start}:{end},volumedetect", "-f", "null", "-"], timeout=60)
    match = re.search(r"mean_volume: (-?[\d.]+|-inf) dB", result.stderr)
    assert match, result.stderr[-500:]
    return float(match.group(1)) if match.group(1) != "-inf" else -200.0


def difference(a: QImage, b: QImage, box) -> float:
    """Mean absolute RGB difference (0–255) inside box = (x, y, w, h), sampled every 2 px."""
    x0, y0, w, h = box
    total = count = 0
    for y in range(y0, y0 + h, 2):
        for x in range(x0, x0 + w, 2):
            ca, cb = a.pixelColor(x, y), b.pixelColor(x, y)
            total += abs(ca.red() - cb.red()) + abs(ca.green() - cb.green()) + abs(ca.blue() - cb.blue())
            count += 3
    return total / count


# ------------------------------------------------------------------- text
def test_bangla_text_is_rendered_as_drawn_and_only_while_visible(real_ffmpeg, studio):
    if not bengali_font_families():
        pytest.skip("no Bengali font installed")
    timeline, *_, render = studio
    title = text_overlay("আমার সোনার বাংলা", TextStyle(font_size=120, bold=True, color="#FFFFFF"),
                         start=1.0, duration=2.0)
    timeline.overlays.append(title)
    out = render()
    raster = rasterize(title, W, H)
    box = (raster.x, raster.y, raster.width, raster.height)
    expected = compose([title], W, H, background=_black())
    shown = frame_at(real_ffmpeg, out, 2.0)
    # The decoded frame matches what Qt drew (shaped Bangla), up to H.264 compression error.
    assert difference(shown, expected, box) < 12
    assert difference(shown, _black(), box) > 15             # and it is really there
    for time in (0.5, 3.5):                                  # before and after its time window
        assert difference(frame_at(real_ffmpeg, out, time), _black(), box) < 3


def _black() -> QImage:
    image = QImage(W, H, QImage.Format.Format_RGB888)
    image.fill(QColor("#000000"))
    return image


# ------------------------------------------------------------------- logo
def test_logo_is_placed_top_right_at_the_right_size(real_ffmpeg, studio, logo):
    timeline, *_, render = studio
    overlay = OverlayModel(KIND_IMAGE, image_path=str(logo), width=0.25, duration=4)
    overlay.place("top-right")
    timeline.overlays.append(overlay)
    out = render()
    frame = frame_at(real_ffmpeg, out, 2.0)
    # 25 % of 640 = 160 px wide, 80 px high; right edge at 95 %, top at 5 %.
    left, top = round(0.95 * W) - 160, round(0.05 * H)
    inside = frame.pixelColor(left + 80, top + 40)
    assert inside.red() > 200 and inside.green() < 60 and inside.blue() < 60
    for x, y in ((left - 6, top + 40), (left + 166, top + 40), (left + 80, top - 6), (left + 80, top + 86),
                 (20, 20), (W // 2, H // 2)):
        c = frame.pixelColor(x, y)
        assert c.red() < 50, f"unexpected colour at {x},{y}: {c.name()}"


# ------------------------------------------------------------------ audio
def test_music_plays_only_where_placed(real_ffmpeg, studio):
    timeline, video, tone, render = studio
    timeline.clips[0].volume = 0                              # mute the video's own sound
    timeline.music.append(MusicClip(tone.id, start=1.0, source_in=2.0, source_out=4.0))
    out = render()
    assert mean_volume(real_ffmpeg, out, 0.1, 0.9) < -80      # silence before
    music = mean_volume(real_ffmpeg, out, 1.2, 2.8)
    assert -25 < music < -10                                  # FFmpeg's sine source is about -21 dB mean
    assert mean_volume(real_ffmpeg, out, 3.2, 3.9) < -80      # and after


def test_music_volume_and_fades(real_ffmpeg, studio):
    timeline, video, tone, render = studio
    timeline.clips[0].volume = 0
    timeline.music.append(MusicClip(tone.id, start=0, source_out=4.0, volume=1.0, fade_in=1.0, fade_out=1.0))
    full = mean_volume(real_ffmpeg, render("full.mp4"), 1.5, 2.5)
    timeline.music[0] = MusicClip(tone.id, start=0, source_out=4.0, volume=0.5, fade_in=1.0, fade_out=1.0,
                                  id=timeline.music[0].id)
    out = render("half.mp4")
    half = mean_volume(real_ffmpeg, out, 1.5, 2.5)
    assert half == pytest.approx(full - 6.0, abs=1.0)        # volume 50 % = -6 dB
    assert mean_volume(real_ffmpeg, out, 0.0, 0.2) < half - 10      # fading in
    assert mean_volume(real_ffmpeg, out, 3.8, 4.0) < half - 10      # fading out


def test_original_sound_and_music_are_mixed(real_ffmpeg, studio):
    timeline, video, tone, render = studio
    alone = mean_volume(real_ffmpeg, render("alone.mp4"), 1.0, 3.0)          # video sound only
    timeline.music.append(MusicClip(tone.id, start=0, source_out=4.0))
    both = mean_volume(real_ffmpeg, render("both.mp4"), 1.0, 3.0)
    assert both == pytest.approx(alone + 3.0, abs=1.0)        # two equal, unrelated tones: +3 dB
    timeline.mix = AudioMix(original_volume=0.0, music_volume=1.0)
    music_only = mean_volume(real_ffmpeg, render("music.mp4"), 1.0, 3.0)
    assert music_only == pytest.approx(alone, abs=1.0)        # same level, video sound removed
    timeline.mix = AudioMix(original_volume=1.0, music_volume=0.0)
    assert mean_volume(real_ffmpeg, render("video.mp4"), 1.0, 3.0) == pytest.approx(alone, abs=1.0)
