"""Review state, content fingerprints, project migration and the export history file."""

import json
import threading

from creative_studio.core.output import OutputProfile
from creative_studio.core.project import PROJECT_SCHEMA_VERSION, Project, migrate
from creative_studio.core.review import ChangeRequest, ReviewState, ReviewStatus, content_fingerprint
from creative_studio.storage.export_history import (
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    ExportHistory,
    ExportRecord,
)

TIMELINE = {"clips": [{"id": "c1", "media_id": "m1", "start": 0, "end": 2}], "overlays": [], "music": []}
MEDIA = [{"id": "m1", "path": "D:/a.mp4", "fingerprint": "abc"}]
PROFILE = OutputProfile(1080, 1920, 30).to_dict()


def test_fingerprint_changes_with_content_only():
    base = content_fingerprint(TIMELINE, PROFILE, MEDIA)
    assert base == content_fingerprint(json.loads(json.dumps(TIMELINE)), dict(PROFILE), list(MEDIA))
    trimmed = {**TIMELINE, "clips": [{**TIMELINE["clips"][0], "end": 3}]}
    assert content_fingerprint(trimmed, PROFILE, MEDIA) != base
    assert content_fingerprint(TIMELINE, OutputProfile(1080, 1080, 30).to_dict(), MEDIA) != base
    assert content_fingerprint(TIMELINE, PROFILE, [{**MEDIA[0], "fingerprint": "changed"}]) != base
    as_floats = {**TIMELINE, "clips": [{**TIMELINE["clips"][0], "start": 0.0, "end": 2.0000000001}]}
    assert content_fingerprint(as_floats, PROFILE, MEDIA) == base    # 2 == 2.0 after save/load


def test_status_transitions():
    state = ReviewState()
    assert state.status("v1") is ReviewStatus.NO_PREVIEW
    state.preview_fingerprint = "v1"
    assert state.status("v1") is ReviewStatus.AWAITING_APPROVAL
    assert state.status("v2") is ReviewStatus.PREVIEW_OUTDATED
    state.changes_requested_fingerprint = "v1"
    assert state.status("v1") is ReviewStatus.CHANGES_REQUESTED
    state.approved_fingerprint = "v1"
    assert state.status("v1") is ReviewStatus.APPROVED
    assert state.status("v2") is ReviewStatus.PREVIEW_OUTDATED       # approval is for exactly v1
    assert all(s.label for s in ReviewStatus)


def test_review_state_round_trip_and_damage_tolerance():
    state = ReviewState("v1", "D:/p.mp4", "2026-01-01T00:00:00+00:00", "540p", 4.5, 304, 540, 30.0, "v1",
                        "2026-01-01T00:01:00+00:00", None, [ChangeRequest("Bigger logo"), ChangeRequest("x", resolved=True)])
    again = ReviewState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert again == state and [r.text for r in again.open_requests] == ["Bigger logo"]
    damaged = ReviewState.from_dict({"preview_width": "wide", "preview_duration": -3,
                                     "change_requests": ["junk", {"text": "ok"}]})
    assert damaged.preview_width == 0 and damaged.preview_duration == 0 and len(damaged.change_requests) == 1
    assert ReviewState.from_dict("nonsense") == ReviewState()
    assert ChangeRequest("  " + "x" * 5000).text == "x" * 2000


def test_v4_project_migrates_with_empty_review():
    project = Project(name="Old")
    data = project.to_dict()
    data["schema_version"] = 4
    data.pop("review")
    migrated = migrate(data)
    assert migrated["schema_version"] == PROJECT_SCHEMA_VERSION == 5
    loaded = Project.from_dict(migrated)
    assert loaded.review == ReviewState() and loaded.review.status("anything") is ReviewStatus.NO_PREVIEW


def test_export_history_add_remove_and_survive_damage(tmp_path):
    history = ExportHistory(tmp_path)
    assert history.records() == []
    a = ExportRecord(STATUS_COMPLETED, "D:/out.mp4", "Vertical", 1080, 1920, 30, "standard", "libx264",
                     12.0, 2048, 3.5, True)
    b = ExportRecord(STATUS_FAILED, "D:/out2.mp4", message="disk full")
    history.add(a)
    ExportHistory(tmp_path).add(b)                       # another instance, same file
    assert [r.id for r in history.records()] == [a.id, b.id]
    assert history.records()[0] == a
    history.remove(a.id)
    assert [r.status for r in history.records()] == [STATUS_FAILED]
    assert ExportRecord("weird", "x").status == STATUS_FAILED
    (tmp_path / "export_history.json").write_text("{broken", encoding="utf-8")
    assert ExportHistory(tmp_path).records() == []


def test_export_history_is_safe_across_threads(tmp_path):
    def add(n):
        for i in range(10):
            ExportHistory(tmp_path).add(ExportRecord(STATUS_CANCELLED, f"D:/{n}-{i}.mp4"))
    threads = [threading.Thread(target=add, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(ExportHistory(tmp_path).records()) == 40
