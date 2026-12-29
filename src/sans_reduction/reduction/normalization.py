"""Normalize detector data by monitor counts, counting time, or neither."""

import math
from dataclasses import dataclass
from numbers import Integral, Real
from typing import Optional

import numpy as np

from .sensitivity_correction import (
    SensitivityCorrectionResult, SensitivityMap, apply_sensitivity_correction,
)


MONITOR_REFERENCE_COUNTS = 1_000_000
TIME_REFERENCE_SECONDS = 3_600

_NORMALIZATION_MODES = frozenset({"monitor", "time", "none"})
_INTENSITY_UNITS = {
    "monitor": "counts_per_million_monitor",
    "time": "counts_per_hour",
    "none": "counts",
}


@dataclass(frozen=True, eq=False)
class NormalizationResult:
    """Immutable detector data and provenance from one normalization step.

    ``variance`` contains scaled pixel-wise variance only.  In monitor mode,
    the monitor denominator is shared by all pixels, so its Poisson uncertainty
    is retained separately as ``relative_scale_uncertainty`` instead of being
    incorrectly treated as independent pixel noise.
    """

    intensity: np.ndarray
    variance: np.ndarray
    mode: str
    scale_factor: float
    reference_value: Optional[int]
    reference_target: Optional[int]
    intensity_unit: str
    relative_scale_uncertainty: float

    def __post_init__(self) -> None:
        """Copy arrays, normalize scalar types, and enforce result invariants."""

        intensity = _as_detector_array("intensity", self.intensity)
        variance = _as_detector_array("variance", self.variance)
        if variance.shape != intensity.shape:
            raise ValueError(
                "variance must have the same shape as intensity."
            )
        if np.any(variance < 0):
            raise ValueError("variance values must be non-negative.")

        mode = _normalize_mode(self.mode)
        scale_factor = _as_positive_finite_real(
            "scale_factor", self.scale_factor
        )
        relative_scale_uncertainty = _as_non_negative_finite_real(
            "relative_scale_uncertainty",
            self.relative_scale_uncertainty,
        )

        if not isinstance(self.intensity_unit, str):
            raise TypeError("intensity_unit must be a string.")
        intensity_unit = self.intensity_unit.strip()
        if not intensity_unit:
            raise ValueError("intensity_unit must not be empty.")
        if intensity_unit != _INTENSITY_UNITS[mode]:
            raise ValueError(
                "intensity_unit is inconsistent with normalization mode."
            )

        reference_value = _as_optional_positive_integer(
            "reference_value", self.reference_value
        )
        reference_target = _as_optional_positive_integer(
            "reference_target", self.reference_target
        )
        _validate_result_scalars(
            mode=mode,
            scale_factor=scale_factor,
            reference_value=reference_value,
            reference_target=reference_target,
            relative_scale_uncertainty=relative_scale_uncertainty,
        )

        intensity.setflags(write=False)
        variance.setflags(write=False)

        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "scale_factor", scale_factor)
        object.__setattr__(self, "reference_value", reference_value)
        object.__setattr__(self, "reference_target", reference_target)
        object.__setattr__(self, "intensity_unit", intensity_unit)
        object.__setattr__(
            self,
            "relative_scale_uncertainty",
            relative_scale_uncertainty,
        )


def normalize_scan_counts(
        raw_counts: np.ndarray,
        *,
        sensitivity_map: Optional[SensitivityMap],
        normalization_mode: str,
        monitor_counts: Optional[int],
        count_time_seconds: Optional[int],
) -> tuple[Optional[SensitivityCorrectionResult], NormalizationResult]:
    """Correct detector response before applying a shared normalization."""

    correction = None
    intensity = variance = raw_counts
    if sensitivity_map is not None:
        correction = apply_sensitivity_correction(
            raw_counts, sensitivity_map=sensitivity_map,
        )
        intensity, variance = correction.intensity, correction.variance
    normalized = normalize_detector_data(
        intensity, variance,
        normalization_mode=normalization_mode,
        monitor_counts=monitor_counts,
        count_time_seconds=count_time_seconds,
    )
    return correction, normalized


def normalize_detector_data(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        normalization_mode: str,
        monitor_counts: Optional[int] = None,
        count_time_seconds: Optional[int] = None,
) -> NormalizationResult:
    """Normalize a detector matrix and propagate its pixel-wise variance.

    Monitor mode scales data to one million monitor counts.  Time mode scales
    data to one hour using counting time in seconds.  None mode applies an
    identity scale but still returns defensive array copies.
    """

    working_intensity = _as_detector_array("intensity", intensity)
    working_variance = _as_detector_array("variance", variance)
    if working_variance.shape != working_intensity.shape:
        raise ValueError(
            "variance must have the same shape as intensity."
        )
    if np.any(working_variance < 0):
        raise ValueError("variance values must be non-negative.")

    mode = _normalize_mode(normalization_mode)

    if mode == "monitor":
        reference_value = _as_positive_integer(
            "monitor_counts", monitor_counts
        )
        reference_target = MONITOR_REFERENCE_COUNTS
        scale_factor = reference_target / reference_value
        intensity_unit = _INTENSITY_UNITS[mode]
        relative_scale_uncertainty = 1.0 / math.sqrt(reference_value)
    elif mode == "time":
        reference_value = _as_positive_integer(
            "count_time_seconds", count_time_seconds
        )
        reference_target = TIME_REFERENCE_SECONDS
        scale_factor = reference_target / reference_value
        intensity_unit = _INTENSITY_UNITS[mode]
        relative_scale_uncertainty = 0.0
    else:
        reference_value = None
        reference_target = None
        scale_factor = 1.0
        intensity_unit = _INTENSITY_UNITS[mode]
        relative_scale_uncertainty = 0.0

    with np.errstate(over="ignore", invalid="ignore"):
        normalized_intensity = working_intensity * scale_factor
        normalized_variance = working_variance * scale_factor ** 2
    if not np.all(np.isfinite(normalized_intensity)) or not np.all(
            np.isfinite(normalized_variance)
    ):
        raise ValueError("normalization produced non-finite values.")

    return NormalizationResult(
        intensity=normalized_intensity,
        variance=normalized_variance,
        mode=mode,
        scale_factor=scale_factor,
        reference_value=reference_value,
        reference_target=reference_target,
        intensity_unit=intensity_unit,
        relative_scale_uncertainty=relative_scale_uncertainty,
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

    array = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must contain only finite values.")
    return array


def _normalize_mode(value: str) -> str:
    """Return a canonical normalization mode."""

    if not isinstance(value, str):
        raise TypeError("normalization_mode must be a string.")
    mode = value.strip().casefold()
    if mode not in _NORMALIZATION_MODES:
        choices = ", ".join(sorted(_NORMALIZATION_MODES))
        raise ValueError(
            f"normalization_mode must be one of: {choices}."
        )
    return mode


def _as_positive_integer(name: str, value: Optional[int]) -> int:
    """Return a positive integer normalization reference."""

    if value is None:
        raise ValueError(f"{name} is required for this normalization mode.")
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be an integer.")
    value = int(value)
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return value


def _as_optional_positive_integer(
        name: str,
        value: Optional[int],
) -> Optional[int]:
    """Validate an optional positive integer result field."""

    if value is None:
        return None
    return _as_positive_integer(name, value)


def _as_positive_finite_real(name: str, value: Real) -> float:
    """Return a finite positive float."""

    result = _as_non_negative_finite_real(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_non_negative_finite_real(name: str, value: Real) -> float:
    """Return a finite non-negative float."""

    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    if result < 0:
        raise ValueError(f"{name} must be non-negative.")
    return result


def _validate_result_scalars(
        *,
        mode: str,
        scale_factor: float,
        reference_value: Optional[int],
        reference_target: Optional[int],
        relative_scale_uncertainty: float,
) -> None:
    """Ensure provenance scalars agree with the declared mode."""

    if mode == "none":
        if reference_value is not None or reference_target is not None:
            raise ValueError(
                "none normalization must not have a reference value."
            )
        if scale_factor != 1.0 or relative_scale_uncertainty != 0.0:
            raise ValueError(
                "none normalization must use an exact identity scale."
            )
        return

    if reference_value is None or reference_target is None:
        raise ValueError(
            f"{mode} normalization requires reference values."
        )

    expected_target = (
        MONITOR_REFERENCE_COUNTS
        if mode == "monitor"
        else TIME_REFERENCE_SECONDS
    )
    if reference_target != expected_target:
        raise ValueError(
            "reference_target is inconsistent with normalization mode."
        )

    expected_scale = reference_target / reference_value
    if not math.isclose(scale_factor, expected_scale, rel_tol=1e-12):
        raise ValueError(
            "scale_factor is inconsistent with normalization reference."
        )

    expected_uncertainty = (
        1.0 / math.sqrt(reference_value)
        if mode == "monitor"
        else 0.0
    )
    if not math.isclose(
            relative_scale_uncertainty,
            expected_uncertainty,
            rel_tol=1e-12,
            abs_tol=0.0,
    ):
        raise ValueError(
            "relative_scale_uncertainty is inconsistent with "
            "normalization mode."
        )


__all__ = [
    "MONITOR_REFERENCE_COUNTS",
    "NormalizationResult",
    "TIME_REFERENCE_SECONDS",
    "normalize_detector_data",
    "normalize_scan_counts",
]
