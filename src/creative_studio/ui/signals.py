"""Bridges from worker-thread callbacks to Qt signals.

Services notify listeners on worker threads. Emitting a Qt signal from there is safe:
because the bridge QObject lives on the GUI thread, connected slots run on the GUI
thread via a queued connection.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from creative_studio.services.environment import EnvironmentService, EnvironmentStatus
from creative_studio.services.jobs import JobManager, JobSnapshot
from creative_studio.services.media_library import MediaLibraryService
from creative_studio.services.project_service import ProjectService
from creative_studio.services.timeline_service import TimelineService


class JobSignals(QObject):
    job_changed = Signal(object)  # JobSnapshot

    def __init__(self, jobs: JobManager, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._jobs = jobs
        jobs.add_listener(self._on_job)  # owner must call detach() when done

    def _on_job(self, snapshot: JobSnapshot) -> None:
        self.job_changed.emit(snapshot)

    def detach(self) -> None:
        self._jobs.remove_listener(self._on_job)


class EnvironmentSignals(QObject):
    status_changed = Signal(object)  # EnvironmentStatus

    def __init__(self, environment: EnvironmentService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        environment.add_listener(self._on_status)

    def _on_status(self, status: EnvironmentStatus) -> None:
        self.status_changed.emit(status)


class ProjectSignals(QObject):
    changed = Signal()  # opened, closed, saved, or dirty flag changed

    def __init__(self, projects: ProjectService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        projects.add_listener(self.changed.emit)


class MediaSignals(QObject):
    changed = Signal()  # items added/removed/updated

    def __init__(self, media: MediaLibraryService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        media.add_listener(self.changed.emit)


class TimelineSignals(QObject):
    changed = Signal()  # clips added/removed/moved/trimmed, undo/redo, project switched

    def __init__(self, timeline: TimelineService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        timeline.add_listener(self.changed.emit)


class ReviewSignals(QObject):
    changed = Signal()  # review state, change requests, presets or export history changed

    def __init__(self, review, parent: QObject | None = None) -> None:
        super().__init__(parent)
        review.add_listener(self.changed.emit)


class AISignals(QObject):
    changed = Signal()  # providers, default provider or task choices changed

    def __init__(self, ai, parent: QObject | None = None) -> None:
        super().__init__(parent)
        ai.add_listener(self.changed.emit)
