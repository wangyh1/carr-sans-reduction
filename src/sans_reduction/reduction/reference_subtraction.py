"""Subtract independently measured reference detector signals.

Empty-cell subtraction is implemented now.  Blocked-beam subtraction can be
added here later without creating correction-specific orchestration modules.
"""

from dataclasses import dataclass

import numpy as np

from .normalization import NormalizationResult


@dataclass(frozen=True, eq=False)
class EmptyCellSubtractionResult:
    """Immutable detector data produced by empty-cell subtraction."""

    intensity: np.ndarray
    variance: np.ndarray
    sample_normalization: NormalizationResult
    empty_cell_normalization: NormalizationResult

    def __post_init__(self) -> None:
        if not isinstance(self.sample_normalization, NormalizationResult):
            raise TypeError(
                "sample_normalization must be a NormalizationResult."
            )
        if not isinstance(self.empty_cell_normalization, NormalizationResult):
            raise TypeError(
                "empty_cell_normalization must be a NormalizationResult."
            )
        if (
            self.sample_normalization.mode
            != self.empty_cell_normalization.mode
        ):
            raise ValueError(
                "sample and empty-cell normalization modes must match."
            )
        if (
            self.sample_normalization.intensity_unit
            != self.empty_cell_normalization.intensity_unit
        ):
            raise ValueError(
                "sample and empty-cell intensity units must match."
            )

        intensity = _as_detector_array("intensity", self.intensity)
        variance = _as_detector_array("variance", self.variance)
        if variance.shape != intensity.shape:
            raise ValueError(
                "variance must have the same shape as intensity."
            )
        if np.any(variance < 0):
            raise ValueError("variance values must be non-negative.")
        if self.sample_normalization.intensity.shape != intensity.shape:
            raise ValueError(
                "sample normalization arrays must match intensity shape."
            )
        if self.empty_cell_normalization.intensity.shape != intensity.shape:
            raise ValueError(
                "empty-cell normalization arrays must match intensity shape."
            )

        intensity.setflags(write=False)
        variance.setflags(write=False)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)


def subtract_empty_cell(
        sample_normalization: NormalizationResult,
        empty_cell_normalization: NormalizationResult,
) -> EmptyCellSubtractionResult:
    """Subtract normalized empty-cell intensity and propagate variance.

    The sample and empty-cell scans are independent measurements, so their
    pixel-wise variances add.  Shared normalization-denominator uncertainty
    is deliberately not folded into these arrays; the radial-average stage
    propagates each scan's correlated scale contribution separately.
    """

    if not isinstance(sample_normalization, NormalizationResult):
        raise TypeError(
            "sample_normalization must be a NormalizationResult."
        )
    if not isinstance(empty_cell_normalization, NormalizationResult):
        raise TypeError(
            "empty_cell_normalization must be a NormalizationResult."
        )
    if sample_normalization.mode != empty_cell_normalization.mode:
        raise ValueError(
            "sample and empty-cell normalization modes must match."
        )
    if (
        sample_normalization.intensity_unit
        != empty_cell_normalization.intensity_unit
    ):
        raise ValueError(
            "sample and empty-cell intensity units must match."
        )
    if (
        sample_normalization.intensity.shape
        != empty_cell_normalization.intensity.shape
    ):
        raise ValueError(
            "sample and empty-cell detector shapes must match."
        )

    with np.errstate(over="ignore", invalid="ignore"):
        intensity = (
            sample_normalization.intensity
            - empty_cell_normalization.intensity
        )
        variance = (
            sample_normalization.variance
            + empty_cell_normalization.variance
        )
    if not np.all(np.isfinite(intensity)) or not np.all(
            np.isfinite(variance)
    ):
        raise ValueError("empty-cell subtraction produced non-finite values.")

    return EmptyCellSubtractionResult(
        intensity=intensity,
        variance=variance,
        sample_normalization=sample_normalization,
        empty_cell_normalization=empty_cell_normalization,
    )


def _as_detector_array(name: str, values: np.ndarray) -> np.ndarray:
    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != 2:
        raise ValueError(f"{name} must be a two-dimensional array.")
    if values.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype, np.complexfloating
    ):
        raise TypeError(f"{name} must contain real numeric values.")
    result = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values.")
    return result


__all__ = [
    "EmptyCellSubtractionResult",
    "subtract_empty_cell",
]
