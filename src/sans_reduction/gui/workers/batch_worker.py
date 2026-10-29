"""Run one batch reduction outside the GUI thread."""

import logging
import traceback
from typing import Optional

from PySide6.QtCore import QObject, Signal, Slot

from sans_reduction.app import (
    BatchCancelled,
    BatchEvent,
    BatchRequest,
    BatchRunner,
    BatchReport,
)
from sans_reduction.app.errors import describe_exception


logger = logging.getLogger(__name__)


class BatchWorker(QObject):
    """Reduce a batch and report progress through Qt signals."""

    progressed = Signal(object)
    finished = Signal(object)
    failed = Signal(str, str)
    cancelled = Signal()

    def __init__(
            self,
            request: BatchRequest,
            parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._request = request
        self._cancelled = False
        self._runner: Optional[BatchRunner] = None

    def request_cancel(self) -> None:
        """Ask the runner to stop between measurements."""

        self._cancelled = True

    @property
    def outcomes(self):
        """Return measurements written so far, even after a failure."""

        return () if self._runner is None else self._runner.outcomes

    @Slot()
    def run(self) -> None:
        """Execute the batch; never raises across the thread boundary."""

        self._runner = BatchRunner(
            self._request,
            on_event=self._on_event,
            should_cancel=self._should_cancel,
        )
        try:
            report: BatchReport = self._runner.run()
        except BatchCancelled:
            logger.info("Batch reduction cancelled by the user.")
            self.cancelled.emit()
        except Exception as error:  # noqa: BLE001 - reported to the GUI
            logger.error("Batch reduction failed: %s", error)
            self.failed.emit(
                describe_exception(error),
                traceback.format_exc(),
            )
        else:
            self.finished.emit(report)

    def _should_cancel(self) -> bool:
        return self._cancelled

    def _on_event(self, event: BatchEvent) -> None:
        self.progressed.emit(event)


__all__ = [
    "BatchWorker",
]
