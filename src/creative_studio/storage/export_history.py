"""Export history of a project: one record per final export attempt.

Kept in ``<project>/export_history.json`` (written at once, not with the project save,
so the history is never lost when the user closes without saving). Records describe
completed, failed and cancelled final exports; previews are not recorded. Removing a
record never deletes the exported video.

Thread-safe: render jobs add records from worker threads.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from creative_studio.core.review import now_iso
from creative_studio.storage.library_files import _read, _write

log = logging.getLogger(__name__)

HISTORY_FILE_NAME = "export_history.json"
MAX_RECORDS = 500
STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED = "completed", "failed", "cancelled"
STATUSES = (STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED)
_LOCK = threading.Lock()          # shared: several ExportHistory objects may use one file


@dataclass
class ExportRecord:
    status: str
    output: str
    preset: str = ""                 # export preset name ("Project format" if none)
    width: int = 0
    height: int = 0
    fps: float = 0.0
    quality: str = ""
    encoder: str = ""
    duration: float = 0.0            # seconds of video
    size_bytes: int = 0
    elapsed: float = 0.0             # rendering time in seconds
    approved: bool = False           # exported from an approved preview
    message: str = ""                # reason for a failure
    finished_at: str = field(default_factory=now_iso)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        self.status = self.status if self.status in STATUSES else STATUS_FAILED
        self.output = str(self.output)
        self.message = str(self.message)[:500]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> ExportRecord:
        if not isinstance(data, dict) or "output" not in data:
            raise ValueError("export record must be an object with an output")
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


class ExportHistory:
    """Records for the project in ``folder`` (newest last)."""

    def __init__(self, folder: Path) -> None:
        self.path = Path(folder) / HISTORY_FILE_NAME

    def records(self) -> list[ExportRecord]:
        with _LOCK:
            return self._load()

    def add(self, record: ExportRecord) -> None:
        with _LOCK:
            records = (self._load() + [record])[-MAX_RECORDS:]
            _write(self.path, "exports", [r.to_dict() for r in records])

    def remove(self, record_id: str) -> None:
        """Forget a record (the exported file is not touched)."""
        with _LOCK:
            records = self._load()
            kept = [r for r in records if r.id != record_id]
            if len(kept) != len(records):
                _write(self.path, "exports", [r.to_dict() for r in kept])

    def _load(self) -> list[ExportRecord]:
        records = []
        for data in _read(self.path, "exports"):
            try:
                records.append(ExportRecord.from_dict(data))
            except (TypeError, ValueError) as exc:
                log.warning("Skipping invalid export record: %s", exc)
        return records
