"""Progress reporting types shared by every workflow caller."""

from dataclasses import dataclass
from enum import Enum


class BatchStage(str, Enum):
    """Ordered preparation and execution phases of one batch reduction."""

    PREPARE = "prepare"
    TRANSMIT = "transmit"
    CALIBRATE = "calibrate"
    REDUCE = "reduce"
    WRITE = "write"


@dataclass(frozen=True)
class BatchEvent:
    """One observable step of a batch reduction.

    ``index`` is the zero-based measurement index used by
    ``--measurement-index``; ``total`` is the number of measurements in the
    batch.  ``WRITE`` events are emitted only after both output files of that
    measurement have been written, so a consumer can treat them as the set of
    completed results.
    """

    stage: BatchStage
    index: int
    total: int
    sample_name: str
    output_stem: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.stage, BatchStage):
            raise TypeError("stage must be a BatchStage.")
        for name in ("index", "total"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer.")
            if value < 0:
                raise ValueError(f"{name} must be non-negative.")
        if self.total and self.index >= self.total:
            raise ValueError("index must be smaller than total.")
        if not isinstance(self.sample_name, str):
            raise TypeError("sample_name must be a string.")
        if not isinstance(self.output_stem, str):
            raise TypeError("output_stem must be a string.")

    @property
    def completed(self) -> int:
        """Return the number of measurements finished before this event."""

        return self.index if self.stage is not BatchStage.WRITE else (
            self.index + 1
        )


__all__ = [
    "BatchEvent",
    "BatchStage",
]
