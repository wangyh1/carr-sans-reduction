"""Correct normalized detector data for measured beam transmission."""

import math
from dataclasses import dataclass
from numbers import Integral, Real
from typing import Tuple

import numpy as np

from .config import ReductionConfig


@dataclass(frozen=True, eq=False)
class TransmissionCorrectionResult:
    """Immutable detector data produced by one transmission correction.

    For a beam perpendicular to a flat sample, the scattered path inside the
    sample is longer than the incident path by ``sec(2θ)``.  Taking the mean of
    both paths gives a per-pixel exponent ``(1 + sec(2θ)) / 2`` stored in
    ``exponent_map``: pixel intensity is divided by ``T**exponent`` and pixel
    variance by its square.  ``correction_factor`` is the axial value ``1/T``;
    ``correction_factor_min`` and ``correction_factor_max`` bracket the
    per-pixel factors actually applied.

    ``relative_scale_uncertainty`` carries the relative standard uncertainty
    of ``T`` that is independent of every other correction.  It is not folded
    into the pixel variance; the radial-averaging stage propagates it as a
    correlated scale term together with the other scale components.
    """

    intensity: np.ndarray
    variance: np.ndarray
    transmission: float
    correction_factor: float
    exponent_map: np.ndarray
    relative_scale_uncertainty: float

    def __post_init__(self) -> None:
        intensity = _as_detector_array("intensity", self.intensity)
        variance = _as_detector_array("variance", self.variance)
        if variance.shape != intensity.shape:
            raise ValueError(
                "variance must have the same shape as intensity."
            )
        if np.any(variance < 0):
            raise ValueError("variance values must be non-negative.")
        exponent_map = _as_exponent_map(
            "exponent_map",
            self.exponent_map,
            intensity.shape,
        )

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
        relative_scale_uncertainty = _as_non_negative_finite_real(
            "relative_scale_uncertainty",
            self.relative_scale_uncertainty,
        )

        intensity.setflags(write=False)
        variance.setflags(write=False)
        exponent_map.setflags(write=False)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)
        object.__setattr__(self, "transmission", transmission)
        object.__setattr__(
            self,
            "correction_factor",
            correction_factor,
        )
        object.__setattr__(self, "exponent_map", exponent_map)
        object.__setattr__(
            self,
            "relative_scale_uncertainty",
            relative_scale_uncertainty,
        )

    def _pixel_factors(self) -> np.ndarray:
        """Return the per-pixel correction factors actually applied."""

        return np.power(self.transmission, -self.exponent_map)

    @property
    def correction_factor_min(self) -> float:
        """Return the smallest per-pixel correction factor."""

        return float(np.min(self._pixel_factors()))

    @property
    def correction_factor_max(self) -> float:
        """Return the largest per-pixel correction factor."""

        return float(np.max(self._pixel_factors()))



def calculate_exit_path_exponent_map(
        detector_shape: Tuple[int, int],
        config: ReductionConfig,
) -> np.ndarray:
    """Return the flat-sample exit-path exponent of every detector pixel.

    The sample is perpendicular to the incident beam, so the scattered path
    inside the sample is longer than the incident path by ``sec(2θ)``.  The
    mean of both paths gives

    ``exponent = (1 + sec(2θ)) / 2``, ``sec(2θ) = sqrt(L**2 + x**2 + y**2) / L``

    where ``L`` is the sample-to-detector distance and ``x``/``y`` are the
    pixel-centre offsets from the beam centre.  The array is read-only and
    holds dimensionless values of at least one.
    """

    if not isinstance(config, ReductionConfig):
        raise TypeError("config must be a ReductionConfig.")
    height, width = _validate_detector_shape(detector_shape)

    y_pixel, x_pixel = np.indices((height, width), dtype=np.float64)
    x_mm = (
        x_pixel - config.beam_center_x_pixel
    ) * config.pixel_size_x_mm
    y_mm = (
        y_pixel - config.beam_center_y_pixel
    ) * config.pixel_size_y_mm
    secant = (
        np.sqrt(
            config.detector_distance_mm ** 2 + x_mm ** 2 + y_mm ** 2
        )
        / config.detector_distance_mm
    )
    exponent_map = 0.5 * (1.0 + secant)
    if not np.all(np.isfinite(exponent_map)):
        raise ValueError(
            "detector geometry produced non-finite exit-path exponents."
        )
    exponent_map.setflags(write=False)
    return exponent_map


def apply_transmission_correction(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        transmission: Real,
        exponent_map: np.ndarray,
        relative_scale_uncertainty: Real,
) -> TransmissionCorrectionResult:
    """Divide intensity by transmission and propagate pixel variance.

    ``exponent_map`` holds the per-pixel exit-path exponent; a uniform map of
    one reproduces a pure ``1/T`` division.  ``relative_scale_uncertainty`` is
    the relative standard uncertainty of the supplied ``transmission`` that is
    statistically independent of every other correction.  It is stored for
    correlated propagation at the I(Q) stage and does not change the pixel
    variance, which only follows the deterministic per-pixel scaling.
    """

    working_intensity = _as_detector_array("intensity", intensity)
    working_variance = _as_detector_array("variance", variance)
    if working_variance.shape != working_intensity.shape:
        raise ValueError(
            "variance must have the same shape as intensity."
        )
    if np.any(working_variance < 0):
        raise ValueError("variance values must be non-negative.")
    exponents = _as_exponent_map(
        "exponent_map",
        exponent_map,
        working_intensity.shape,
    )

    transmission_value = _as_positive_finite_real(
        "transmission", transmission
    )
    scale_uncertainty = _as_non_negative_finite_real(
        "relative_scale_uncertainty",
        relative_scale_uncertainty,
    )
    correction_factor = 1.0 / transmission_value
    if not math.isfinite(correction_factor):
        raise ValueError(
            "transmission is too small to produce a finite correction factor."
        )

    with np.errstate(over="ignore", invalid="ignore"):
        pixel_factors = np.power(transmission_value, -exponents)
        corrected_intensity = working_intensity * pixel_factors
        corrected_variance = (
            working_variance * pixel_factors ** 2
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
        exponent_map=exponents,
        relative_scale_uncertainty=scale_uncertainty,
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


def _as_exponent_map(
        name: str,
        values: np.ndarray,
        detector_shape: tuple,
) -> np.ndarray:
    """Return a validated, detached exit-path exponent map."""

    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != 2:
        raise ValueError(f"{name} must be a two-dimensional array.")
    if values.shape != detector_shape:
        raise ValueError(
            f"{name} must have the same shape as intensity."
        )
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype, np.complexfloating
    ):
        raise TypeError(f"{name} must contain real numeric values.")

    result = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values.")
    if np.any(result < 1.0):
        raise ValueError(
            f"{name} values must be at least one: the flat-sample exit path "
            "is never shorter than the incident path."
        )
    return result


def _validate_detector_shape(
        detector_shape: Tuple[int, int],
) -> Tuple[int, int]:
    """Return a validated two-dimensional detector shape."""

    if not isinstance(detector_shape, tuple):
        raise TypeError("detector_shape must be a tuple.")
    if len(detector_shape) != 2:
        raise ValueError(
            "detector_shape must contain exactly two values."
        )
    normalized = []
    for dimension in detector_shape:
        if (
            isinstance(dimension, bool)
            or not isinstance(dimension, Integral)
        ):
            raise TypeError(
                "detector_shape dimensions must be integers."
            )
        value = int(dimension)
        if value <= 0:
            raise ValueError(
                "detector_shape dimensions must be greater than zero."
            )
        normalized.append(value)
    return normalized[0], normalized[1]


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


def _as_non_negative_finite_real(name: str, value: Real) -> float:
    """Return a finite non-negative scalar."""

    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    if result < 0:
        raise ValueError(f"{name} must be non-negative.")
    return result


__all__ = [
    "TransmissionCorrectionResult",
    "apply_transmission_correction",
    "calculate_exit_path_exponent_map",
]
