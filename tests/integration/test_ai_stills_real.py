"""Still images for AI requests made by the real FFmpeg; sent only to a local fake server.

Checks: one small JPEG per clip (≤512 px), originals untouched, the consent dialog shows
the images, and what reaches the (fake) provider is exactly the approved request.
"""

import base64
import hashlib

import pytest
from fake_ai_server import OPENAI_CHAT, FakeAIServer

from creative_studio.ai.base import ProviderConfig, ProviderKind
from creative_studio.ai.tasks import INCLUDE_CLIPS, INCLUDE_FRAMES
from creative_studio.media.stills import extract_jpeg
from creative_studio.services.ai_service import AIService
from creative_studio.services.jobs import JobManager, JobState
from creative_studio.services.media_library import MediaLibraryService
from creative_studio.services.project_service import ProjectService
from creative_studio.storage.ai_config import AIConfigStore, UsageStore
from creative_studio.storage.credentials import CredentialStore, MemoryKeyring

pytestmark = pytest.mark.integration


def test_extract_jpeg_is_small_and_leaves_no_files(real_ffmpeg, sample_media, tmp_path):
    from PySide6.QtGui import QImage
    data = extract_jpeg(real_ffmpeg.ffmpeg.path, sample_media / "photo.jpg", 0.0, tmp_path / "work")
    image = QImage.fromData(data)
    assert data[:2] == b"\xff\xd8" and max(image.width(), image.height()) <= 512
    data = extract_jpeg(real_ffmpeg.ffmpeg.path, sample_media / "clip.mp4", 1.0, tmp_path / "work")
    assert data and data[:2] == b"\xff\xd8"
    assert list((tmp_path / "work").iterdir()) == []
    assert extract_jpeg(real_ffmpeg.ffmpeg.path, tmp_path / "missing.mp4", 0.0, tmp_path / "work") is None


def test_frames_flow_with_real_ffmpeg(real_ffmpeg, sample_media, tmp_path, qtbot):
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sample_media.iterdir()}
    server = FakeAIServer()
    server.route("POST", "/chat/completions", 200, OPENAI_CHAT)
    jobs = JobManager()
    try:
        projects = ProjectService()
        projects.create(tmp_path / "projects", "Stills")
        media = MediaLibraryService(projects, jobs, lambda: real_ffmpeg)
        assert jobs.wait(media.import_paths([sample_media / "clip.mp4", sample_media / "photo.png",
                                             sample_media / "song.mp3"]).id, timeout=120).state is JobState.SUCCEEDED
        from creative_studio.core.timeline import Clip
        for item in projects.project.media:
            if item.info.duration or item.info.width:
                if item.media_type.value != "audio":
                    projects.project.timeline.clips.append(Clip(media_id=item.id, start=0, end=1))
        ai = AIService(AIConfigStore(tmp_path / "ai.json"), UsageStore(tmp_path / "usage.json"),
                       CredentialStore(MemoryKeyring()), jobs, projects, lambda: real_ffmpeg)
        ai.save_provider(ProviderConfig("Fake", ProviderKind.OPENAI, model="m", base_url=server.url), "sk-x")
        snap = jobs.wait(ai.prepare("scenes", "", {INCLUDE_CLIPS, INCLUDE_FRAMES}).id, timeout=60)
        assert snap.state is JobState.SUCCEEDED, snap.error_message
        prepared = snap.result
        assert len(prepared.request.images) == 2 and server.requests == []
        assert "Image 1: clip 1" in prepared.request.text and "2 still image(s)" in prepared.included[-1]

        from creative_studio.ui.dialogs.ai_assistant_dialog import ConsentDialog
        from PySide6.QtWidgets import QLabel
        dialog = ConsentDialog(prepared, (0, 0))
        qtbot.addWidget(dialog)
        thumbs = [w for w in dialog.findChildren(QLabel) if w.objectName() == "consentImage"]
        assert len(thumbs) == 2 and all(t.pixmap() is not None and not t.pixmap().isNull() for t in thumbs)

        assert jobs.wait(ai.send(prepared, prepared.digest).id, timeout=30).state is JobState.SUCCEEDED
        sent = server.last()["body"]["messages"][1]["content"]
        urls = [part["image_url"]["url"] for part in sent if part["type"] == "image_url"]
        assert [base64.b64decode(u.split(",", 1)[1]) for u in urls] == [i.data for i in prepared.request.images]
        assert not (projects.cache_dir / "ai_stills").exists() or not any((projects.cache_dir / "ai_stills").iterdir())
    finally:
        jobs.shutdown(wait=True)
        server.close()
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sample_media.iterdir()}
    assert before == after
