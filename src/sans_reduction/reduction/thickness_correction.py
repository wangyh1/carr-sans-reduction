"""Normalize reduced sample intensity by sample thickness in millimetres."""

from dataclasses import dataclass
import math
from numbers import Real

import numpy as np


@dataclass(frozen=True, eq=False)
class ThicknessCorrectionResult:
    """Immutable intensity and variance normalized per millimetre."""

    intensity: np.ndarray
    variance: np.ndarray
    sample_thickness_mm: float
    correction_factor_per_mm: float
    input_intensity_unit: str
    intensity_unit: str

    def __post_init__(self) -> None:
        intensity = _as_detector_array("intensity", self.intensity)
        variance = _as_detector_array("variance", self.variance)
        if variance.shape != intensity.shape:
            raise ValueError(
                "variance must have the same shape as intensity."
            )
        if np.any(variance < 0):
            raise ValueError("variance values must be non-negative.")
        thickness = _as_positive_float(
            "sample_thickness_mm",
            self.sample_thickness_mm,
        )
        factor = _as_positive_float(
            "correction_factor_per_mm",
            self.correction_factor_per_mm,
        )
        if not math.isclose(
            factor,
            1.0 / thickness,
            rel_tol=1e-12,
            abs_tol=0.0,
        ):
            raise ValueError(
                "correction_factor_per_mm must equal "
                "1 / sample_thickness_mm."
            )
        input_unit = _as_unit(
            "input_intensity_unit",
            self.input_intensity_unit,
        )
        output_unit = _as_unit("intensity_unit", self.intensity_unit)
        if output_unit != f"{input_unit}_per_mm":
            raise ValueError(
                "intensity_unit must be input_intensity_unit with "
                "'_per_mm' appended."
            )

        intensity.setflags(write=False)
        variance.setflags(write=False)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)
        object.__setattr__(self, "sample_thickness_mm", thickness)
        object.__setattr__(
            self,
            "correction_factor_per_mm",
            factor,
        )
        object.__setattr__(self, "input_intensity_unit", input_unit)
        object.__setattr__(self, "intensity_unit", output_unit)


def apply_thickness_correction(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        sample_thickness_mm: Real,
        intensity_unit: str,
) -> ThicknessCorrectionResult:
    """Divide intensity by thickness and variance by thickness squared."""

    input_intensity = _as_detector_array("intensity", intensity)
    input_variance = _as_detector_array("variance", variance)
    if input_variance.shape != input_intensity.shape:
        raise ValueError(
            "variance must have the same shape as intensity."
        )
    if np.any(input_variance < 0):
        raise ValueError("variance values must be non-negative.")
    thickness = _as_positive_float(
        "sample_thickness_mm",
        sample_thickness_mm,
    )
    unit = _as_unit("intensity_unit", intensity_unit)
    if unit.endswith("_per_mm"):
        raise ValueError(
            "intensity_unit already denotes values per millimetre."
        )
    factor = 1.0 / thickness
    with np.errstate(over="ignore", invalid="ignore"):
        corrected_intensity = input_intensity * factor
        corrected_variance = input_variance * factor ** 2
    if not np.all(np.isfinite(corrected_intensity)):
        raise ValueError(
            "thickness correction produced non-finite intensity."
        )
    if not np.all(np.isfinite(corrected_variance)):
        raise ValueError(
            "thickness correction produced non-finite variance."
        )
    return ThicknessCorrectionResult(
        intensity=corrected_intensity,
        variance=corrected_variance,
        sample_thickness_mm=thickness,
        correction_factor_per_mm=factor,
        input_intensity_unit=unit,
        intensity_unit=f"{unit}_per_mm",
    )


def _as_detector_array(name: str, values: np.ndarray) -> np.ndarray:
    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != 2:
        raise ValueError(f"{name} must be two-dimensional.")
    if values.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype,
            np.complexfloating,
    ):
        raise TypeError(f"{name} must contain real numeric values.")
    result = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values.")
    return result


def _as_positive_float(name: str, value: Real) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_unit(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")
    return value.strip()


__all__ = [
    "ThicknessCorrectionResult",
    "apply_thickness_correction",
]
