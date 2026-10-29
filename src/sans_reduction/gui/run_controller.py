"""Own the worker thread of one batch reduction."""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from sans_reduction.app import BatchEvent, BatchRequest, BatchReport
from sans_reduction.gui.workers.batch_worker import BatchWorker


class RunController(QObject):
    """Start, cancel and join the batch-reduction worker thread."""

    started = Signal()
    progressed = Signal(object)
    written = Signal(object)
    finished = Signal(object)
    failed = Signal(str, str)
    cancelled = Signal()
    idle = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._thread: Optional[QThread] = None
        self._worker: Optional[BatchWorker] = None
        self._writes_enabled = True

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    @property
    def worker(self) -> Optional[BatchWorker]:
        return self._worker

    def start(self, request: BatchRequest) -> None:
        """Run one batch on a fresh thread."""

        if self.is_running:
            raise RuntimeError("A batch reduction is already running.")
        thread = QThread(self)
        worker = BatchWorker(request)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progressed.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        thread.finished.connect(self._on_thread_finished)
        self._thread = thread
        self._worker = worker
        self.started.emit()
        thread.start()

    def request_cancel(self) -> None:
        """Ask the running worker to stop between measurements."""

        if self._worker is not None:
            self._worker.request_cancel()

    def shutdown(self) -> None:
        """Cancel and join the thread; called when the window closes."""

        if self._worker is not None:
            self._worker.request_cancel()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.quit()
            thread.wait(10_000)

    def _on_progress(self, event: BatchEvent) -> None:
        self.progressed.emit(event)
        if event.stage.value == "write":
            self.written.emit(event)

    def _on_finished(self, report: BatchReport) -> None:
        self.finished.emit(report)
        self._release()

    def _on_failed(self, summary: str, detail: str) -> None:
        self.failed.emit(summary, detail)
        self._release()

    def _on_cancelled(self) -> None:
        self.cancelled.emit()
        self._release()

    def _on_thread_finished(self) -> None:
        worker = self._worker
        if worker is not None:
            worker.deleteLater()
        thread = self._thread
        if thread is not None:
            thread.deleteLater()
        self._worker = None
        self._thread = None
        self.idle.emit()

    def _release(self) -> None:
        thread = self._thread
        if thread is not None:
            thread.quit()


def default_output_directory() -> Path:
    """Return the default output directory of the current process."""

    return Path.cwd() / "output"


__all__ = [
    "RunController",
    "default_output_directory",
]
