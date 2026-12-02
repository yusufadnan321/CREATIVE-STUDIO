"""Status-bar widget showing the most recent running job, with progress and Cancel."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QToolButton, QWidget

from creative_studio.services.jobs import JobManager, JobSnapshot, JobState
from creative_studio.ui.signals import JobSignals

# Background checks the user did not start are not shown here.
HIDDEN_TAGS = {"environment"}


class JobProgressWidget(QWidget):
    def __init__(self, jobs: JobManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._jobs = jobs
        self._running: dict[int, JobSnapshot] = {}
        self.label = QLabel(self)
        self.bar = QProgressBar(self)
        self.bar.setFixedWidth(160)
        self.bar.setTextVisible(False)
        self.cancel_button = QToolButton(self)
        self.cancel_button.setText("Cancel")
        self.cancel_button.clicked.connect(self.cancel_current)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        layout.addWidget(self.cancel_button)
        self.signals = JobSignals(jobs, self)
        self.signals.job_changed.connect(self.on_job_changed)
        self.hide()

    def detach(self) -> None:
        self.signals.detach()

    def on_job_changed(self, snapshot: JobSnapshot) -> None:
        if snapshot.tag in HIDDEN_TAGS:
            return
        if snapshot.state.finished:
            self._running.pop(snapshot.id, None)
        elif snapshot.state is JobState.RUNNING:
            self._running[snapshot.id] = snapshot
        self._refresh()

    def _current(self) -> JobSnapshot | None:
        return self._running[max(self._running)] if self._running else None

    def _refresh(self) -> None:
        current = self._current()
        if current is None:
            self.hide()
            return
        extra = f" (+{len(self._running) - 1} more)" if len(self._running) > 1 else ""
        self.label.setText((current.message or current.name) + extra)
        if current.progress is None:
            self.bar.setRange(0, 0)              # indeterminate
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(current.progress * 1000))
        self.show()

    def cancel_current(self) -> None:
        current = self._current()
        if current is not None:
            self._jobs.cancel(current.id)
