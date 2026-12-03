"""Overlay compositing and music mixing in the render plan, filter graph and FFmpeg arguments."""

from pathlib import Path

import pytest

from creative_studio.core.audio import AudioMix, MusicClip
from creative_studio.core.media import MediaInfo, MediaItem, MediaStatus, MediaType
from creative_studio.core.output import OutputProfile
from creative_studio.core.timeline import Clip
from creative_studio.errors import RenderError
from creative_studio.media.render import build_args, build_filter_graph, build_plan, quality_by_key
from creative_studio.media.render_layers import RenderMusic, RenderOverlay, fit_overlays, music_filters, plan_music

STANDARD = quality_by_key("standard")
PROFILE = OutputProfile(1080, 1920, 30)


def media(name, media_type=MediaType.VIDEO, duration=10.0, audio=True, status=MediaStatus.OK):
    return MediaItem(path=f"C:/footage/{name}", media_type=media_type, file_size=1, modified_time=0,
                     fingerprint=name, info=MediaInfo(duration=duration, has_audio=audio), status=status)


@pytest.fixture
def library():
    video, song, song2 = media("a.mp4"), media("song.mp3", MediaType.AUDIO, 60.0), \
        media("intro.wav", MediaType.AUDIO, 5.0)
    return {i.id: i for i in (video, song, song2)}, video, song, song2


def overlay(start=0.0, duration=2.0, fade_in=0.0, fade_out=0.0, x=10, y=20):
    return RenderOverlay(b"\x89PNG", x, y, start, duration, fade_in, fade_out)


# ---------------------------------------------------------------- fitting
def test_overlays_are_cut_to_the_video_and_snapped_to_frames():
    fitted = fit_overlays([overlay(0.01, 2.0), overlay(3.5, 5.0, 2, 2), overlay(4.99, 1.0)], total=5.0, fps=30)
    assert len(fitted) == 2                                     # the last starts at the very end
    assert fitted[0].start == 0.0 and fitted[0].duration == 2.0
    assert fitted[1].duration == pytest.approx(1.5) and fitted[1].fade_in == fitted[1].fade_out == 0.75


def test_music_plan_cuts_mutes_and_reports_missing(library):
    lookup, video, song, song2 = library
    mix = AudioMix(1.0, 0.5)
    clips = [MusicClip(song.id, start=2, source_in=10, source_out=30, volume=0.8, fade_out=3),
             MusicClip(song2.id, start=0, source_out=5, volume=0)]
    planned, missing = plan_music(clips, lookup.get, mix, total=8.0, exists=lambda p: True)
    assert missing == [] and len(planned) == 1                 # volume 0 is left out entirely
    m = planned[0]
    assert (m.source_in, m.duration, m.start, m.volume) == (10, 6.0, 2, 0.4)
    assert m.fade_out == 3
    song.status = MediaStatus.MISSING
    _, missing = plan_music(clips[:1], lookup.get, mix, 8.0, exists=lambda p: True)
    assert missing == ["song.mp3"]
    _, missing = plan_music([MusicClip("gone", source_out=3)], lookup.get, mix, 8.0, exists=lambda p: True)
    assert missing and "removed" in missing[0]


def test_missing_music_blocks_the_render(library):
    lookup, video, song, _ = library
    with pytest.raises(RenderError) as info:
        build_plan([Clip(media_id=video.id, start=0, end=4)], lookup.get, PROFILE, STANDARD, "libx264",
                   music=[MusicClip(song.id, source_out=4)], exists=lambda p: p.name != "song.mp3")
    assert "song.mp3" in info.value.user_message


# ------------------------------------------------------------------ graph
def test_graph_composites_overlays_in_order_with_fades(library):
    lookup, video, *_ = library
    plan = build_plan([Clip(media_id=video.id, start=0, end=4)], lookup.get, PROFILE, STANDARD, "libx264",
                      overlays=[overlay(0.5, 2, 0.5, 0.25, x=100, y=200), overlay(0, 4, x=-5, y=7)],
                      exists=lambda p: True)
    graph = build_filter_graph(plan)
    assert "[1:v:0]format=rgba,fade=t=in:st=0:d=0.5:alpha=1,fade=t=out:st=1.75:d=0.25:alpha=1," \
           "setpts=PTS-STARTPTS+0.5/TB[ov0]" in graph
    assert "[v0][ov0]overlay=x=100:y=200:eof_action=pass:format=auto[vo0]" in graph
    assert "[vo0][ov1]overlay=x=-5:y=7:eof_action=pass:format=auto[vo1]" in graph
    assert "[vo1]format=yuv420p[vlayers]" in graph and "[vlayers]null[vout]" in graph
    assert "[a0]anull[aout]" in graph                          # no music: video sound as before


def test_graph_mixes_music_with_original_sound(library):
    lookup, video, song, _ = library
    plan = build_plan([Clip(media_id=video.id, start=0, end=6, volume=0.5)], lookup.get, PROFILE, STANDARD,
                      "libx264", music=[MusicClip(song.id, start=1.5, source_in=3, source_out=20, volume=0.8,
                                                  fade_in=1, fade_out=2)],
                      mix=AudioMix(0.8, 0.5), exists=lambda p: True)
    graph = build_filter_graph(plan)
    assert ",volume=0.4,apad" in graph                         # clip 0.5 × original master 0.8
    music = plan.music[0]
    assert (music.duration, music.volume) == (4.5, 0.4)        # cut at the 6 s video end; 0.8 × 0.5
    assert "[1:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS," \
           "volume=0.4,afade=t=in:st=0:d=1,afade=t=out:st=2.5:d=2,adelay=delays=1500:all=1[mu0]" in graph
    assert "[a0][mu0]amix=inputs=2:duration=first:dropout_transition=0:normalize=0," \
           "alimiter=limit=0.97:level=0[amixed]" in graph
    assert "[amixed]anull[aout]" in graph


def test_muted_clip_uses_silence(library):
    lookup, video, *_ = library
    plan = build_plan([Clip(media_id=video.id, start=0, end=2, volume=0)], lookup.get, PROFILE, STANDARD,
                      "libx264", exists=lambda p: True)
    graph = build_filter_graph(plan)
    assert "[0:a:0]" not in graph and "anullsrc" in graph


def test_music_without_delay_when_starting_at_zero():
    lines, label = music_filters("a", [RenderMusic(Path("C:/m.mp3"), 0, 3, 0, 1.0)], first_input=2)
    assert label == "amixed" and "adelay" not in lines[0] and lines[0].startswith("[2:a:0]")


# ------------------------------------------------------------------- args
def test_args_add_overlay_then_music_inputs(library, tmp_path):
    lookup, video, song, _ = library
    plan = build_plan([Clip(media_id=video.id, start=1, end=5)], lookup.get, PROFILE, STANDARD, "libx264",
                      overlays=[overlay(0, 3)], music=[MusicClip(song.id, source_in=7, source_out=10)],
                      exists=lambda p: True)
    png = tmp_path / "overlay_000.png"
    args = build_args(Path("ffmpeg.exe"), plan, tmp_path / "graph.txt", tmp_path / "out.mp4", "9.1",
                      overlay_files=[png])
    inputs = [args[i + 1] for i, a in enumerate(args) if a == "-i"]
    assert inputs == [f"file:{Path('C:/footage/a.mp4')}", f"file:{png}", f"file:{Path('C:/footage/song.mp3')}"]
    i = args.index(f"file:{png}")
    assert args[i - 11:i] == ["-loop", "1", "-framerate", "30", "-t", "3", "-f", "image2", "-pattern_type",
                              "none", "-i"]
    j = args.index(f"file:{Path('C:/footage/song.mp3')}")
    assert args[j - 5:j] == ["-ss", "7", "-t", "3", "-i"]
    assert Path("C:/footage/song.mp3") in plan.source_paths
    with pytest.raises(ValueError):
        build_args(Path("ffmpeg.exe"), plan, tmp_path / "g.txt", tmp_path / "o.mp4", "9.1", overlay_files=[])
