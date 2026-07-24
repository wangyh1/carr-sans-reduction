"""Correct normalized detector data for measured beam transmission."""

import math
from dataclasses import dataclass
from numbers import Real

import numpy as np


@dataclass(frozen=True, eq=False)
class TransmissionCorrectionResult:
    """Immutable detector data produced by one transmission correction.

    The configured transmission is treated as an exact scalar.  Consequently,
    pixel intensity is divided by ``T`` and pixel variance by ``T**2``.
    """

    intensity: np.ndarray
    variance: np.ndarray
    transmission: float
    correction_factor: float

    def __post_init__(self) -> None:
        intensity = _as_detector_array("intensity", self.intensity)
        variance = _as_detector_array("variance", self.variance)
        if variance.shape != intensity.shape:
            raise ValueError(
                "variance must have the same shape as intensity."
            )
        if np.any(variance < 0):
            raise ValueError("variance values must be non-negative.")

        transmission = _as_positive_finite_real(
            "transmission", self.transmission
        )
        correction_factor = _as_positive_finite_real(
            "correction_factor", self.correction_factor
        )
        expected_factor = 1.0 / transmission
        if not math.isclose(
            correction_factor,
            expected_factor,
            rel_tol=1e-12,
            abs_tol=0.0,
        ):
            raise ValueError(
                "correction_factor must equal 1 / transmission."
            )

        intensity.setflags(write=False)
        variance.setflags(write=False)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)
        object.__setattr__(self, "transmission", transmission)
        object.__setattr__(
            self,
            "correction_factor",
            correction_factor,
        )


def apply_transmission_correction(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        transmission: Real,
) -> TransmissionCorrectionResult:
    """Divide intensity by transmission and propagate pixel variance.

    Transmission uncertainty is not accepted by the current reduction
    configuration, so the supplied scalar is treated as exact.  Any shared
    monitor-normalization uncertainty remains separate and retains the same
    relative magnitude after this deterministic scaling.
    """

    working_intensity = _as_detector_array("intensity", intensity)
    working_variance = _as_detector_array("variance", variance)
    if working_variance.shape != working_intensity.shape:
        raise ValueError(
            "variance must have the same shape as intensity."
        )
    if np.any(working_variance < 0):
        raise ValueError("variance values must be non-negative.")

    transmission_value = _as_positive_finite_real(
        "transmission", transmission
    )
    correction_factor = 1.0 / transmission_value
    if not math.isfinite(correction_factor):
        raise ValueError(
            "transmission is too small to produce a finite correction factor."
        )

    with np.errstate(over="ignore", invalid="ignore"):
        corrected_intensity = working_intensity * correction_factor
        corrected_variance = (
            working_variance * correction_factor ** 2
        )
    if not np.all(np.isfinite(corrected_intensity)) or not np.all(
            np.isfinite(corrected_variance)
    ):
        raise ValueError(
            "transmission correction produced non-finite values."
        )

    return TransmissionCorrectionResult(
        intensity=corrected_intensity,
        variance=corrected_variance,
        transmission=transmission_value,
        correction_factor=correction_factor,
    )


def _as_detector_array(name: str, values: np.ndarray) -> np.ndarray:
    """Return a finite two-dimensional float64 copy."""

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


def _as_positive_finite_real(name: str, value: Real) -> float:
    """Return a finite positive scalar."""

    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


__all__ = [
    "TransmissionCorrectionResult",
    "apply_transmission_correction",
]
