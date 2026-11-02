"""Application layer shared by the CLI and the desktop GUI.

This package holds workflow orchestration that is independent of any user
interface: it validates task readiness and output targets, sequences the
``io``, ``reduction`` and ``calibration`` entry points and reports progress
through plain callables.  Neither this package nor the packages it imports
may depend on a GUI toolkit.
"""

from .batch import (
    BatchCancelled,
    BatchReport,
    BatchRunner,
    MeasurementOutcome,
)
from .events import BatchEvent, BatchStage
from .requests import BatchRequest


__all__ = [
    "BatchCancelled",
    "BatchEvent",
    "BatchReport",
    "BatchRequest",
    "BatchRunner",
    "BatchStage",
    "MeasurementOutcome",
]
