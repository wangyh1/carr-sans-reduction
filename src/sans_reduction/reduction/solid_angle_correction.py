"""Correct flat-detector intensities for relative pixel solid angle."""

from dataclasses import dataclass
from typing import Tuple

import numpy as np

from .config import ReductionConfig


@dataclass(frozen=True, eq=False)
class SolidAngleCorrectionResult:
    """Immutable detector data produced by relative solid-angle correction.

    ``solid_angle_sr`` is the physical solid angle subtended by each flat
    rectangular detector pixel under the pixel-centre approximation.
    ``reference_solid_angle_sr`` is the on-axis value ``A / L**2``.
    Intensity is multiplied by ``reference_solid_angle_sr / solid_angle_sr``
    and variance by the square of that dimensionless factor, so intensity
    units do not change.
    """

    intensity: np.ndarray
    variance: np.ndarray
    solid_angle_sr: np.ndarray
    reference_solid_angle_sr: float
    relative_correction_factor: np.ndarray
    input_intensity_unit: str
    intensity_unit: str

    def __post_init__(self) -> None:
        intensity = _as_detector_array("intensity", self.intensity)
        variance = _as_detector_array("variance", self.variance)
        solid_angle = _as_detector_array(
            "solid_angle_sr",
            self.solid_angle_sr,
        )
        relative_correction_factor = _as_detector_array(
            "relative_correction_factor",
            self.relative_correction_factor,
        )
        for name, values in (
            ("variance", variance),
            ("solid_angle_sr", solid_angle),
            (
                "relative_correction_factor",
                relative_correction_factor,
            ),
        ):
            if values.shape != intensity.shape:
                raise ValueError(
                    f"{name} must have the same shape as intensity."
                )
        if np.any(variance < 0):
            raise ValueError("variance values must be non-negative.")
        if np.any(solid_angle <= 0):
            raise ValueError("solid_angle_sr values must be greater than zero.")
        reference_solid_angle = _as_positive_finite_float(
            "reference_solid_angle_sr",
            self.reference_solid_angle_sr,
        )
        if np.any(relative_correction_factor <= 0):
            raise ValueError(
                "relative_correction_factor values must be greater than zero."
            )
        if not np.allclose(
            relative_correction_factor,
            reference_solid_angle / solid_angle,
            rtol=1e-12,
            atol=0.0,
        ):
            raise ValueError(
                "relative_correction_factor must equal "
                "reference_solid_angle_sr / solid_angle_sr."
            )

        input_unit = _as_intensity_unit(
            "input_intensity_unit",
            self.input_intensity_unit,
        )
        intensity_unit = _as_intensity_unit(
            "intensity_unit",
            self.intensity_unit,
        )
        if intensity_unit != input_unit:
            raise ValueError(
                "relative solid-angle correction must preserve the input "
                "intensity unit."
            )

        for values in (
            intensity,
            variance,
            solid_angle,
            relative_correction_factor,
        ):
            values.setflags(write=False)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)
        object.__setattr__(self, "solid_angle_sr", solid_angle)
        object.__setattr__(
            self,
            "reference_solid_angle_sr",
            reference_solid_angle,
        )
        object.__setattr__(
            self,
            "relative_correction_factor",
            relative_correction_factor,
        )
        object.__setattr__(self, "input_intensity_unit", input_unit)
        object.__setattr__(self, "intensity_unit", intensity_unit)


def calculate_solid_angle_map(
        detector_shape: Tuple[int, int],
        config: ReductionConfig,
) -> np.ndarray:
    """Return the physical solid angle of every flat rectangular pixel.

    The detector plane is perpendicular to the incident beam.  For a pixel
    area ``A``, sample-to-detector distance ``L``, and pixel-centre radial
    offset ``r``, the differential-area approximation is

    ``Omega = A * L / (L**2 + r**2)**(3/2)``.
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
    distance_squared_mm2 = (
        config.detector_distance_mm ** 2 + x_mm ** 2 + y_mm ** 2
    )
    pixel_area_mm2 = config.pixel_size_x_mm * config.pixel_size_y_mm
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        solid_angle = (
            pixel_area_mm2
            * config.detector_distance_mm
            / np.power(distance_squared_mm2, 1.5)
        )
    if not np.all(np.isfinite(solid_angle)) or np.any(solid_angle <= 0):
        raise ValueError(
            "detector geometry produced non-finite or non-positive "
            "pixel solid angles."
        )
    solid_angle.setflags(write=False)
    return solid_angle


def apply_solid_angle_correction(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        config: ReductionConfig,
        intensity_unit: str,
) -> SolidAngleCorrectionResult:
    """Apply a dimensionless on-axis-relative solid-angle correction."""

    working_intensity = _as_detector_array("intensity", intensity)
    working_variance = _as_detector_array("variance", variance)
    if working_variance.shape != working_intensity.shape:
        raise ValueError(
            "variance must have the same shape as intensity."
        )
    if np.any(working_variance < 0):
        raise ValueError("variance values must be non-negative.")
    input_unit = _as_intensity_unit("intensity_unit", intensity_unit)
    if input_unit.endswith("_per_sr"):
        raise ValueError(
            "intensity_unit already denotes values per steradian."
        )

    solid_angle = calculate_solid_angle_map(
        working_intensity.shape,
        config,
    )
    reference_solid_angle = (
        config.pixel_size_x_mm
        * config.pixel_size_y_mm
        / config.detector_distance_mm ** 2
    )
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        relative_correction_factor = reference_solid_angle / solid_angle
        corrected_intensity = (
            working_intensity * relative_correction_factor
        )
        corrected_variance = (
            working_variance * relative_correction_factor ** 2
        )
    for name, values in (
        ("intensity", corrected_intensity),
        ("variance", corrected_variance),
        ("relative correction factor", relative_correction_factor),
    ):
        if not np.all(np.isfinite(values)):
            raise ValueError(
                f"solid-angle correction produced non-finite {name} values."
            )

    return SolidAngleCorrectionResult(
        intensity=corrected_intensity,
        variance=corrected_variance,
        solid_angle_sr=solid_angle,
        reference_solid_angle_sr=reference_solid_angle,
        relative_correction_factor=relative_correction_factor,
        input_intensity_unit=input_unit,
        intensity_unit=input_unit,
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
            or not isinstance(dimension, (int, np.integer))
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


def _as_intensity_unit(name: str, value: str) -> str:
    """Return a non-empty normalized intensity-unit string."""

    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string.")
    result = value.strip()
    if not result:
        raise ValueError(f"{name} must not be empty.")
    return result


def _as_positive_finite_float(name: str, value: float) -> float:
    """Return a finite positive scalar float."""

    if isinstance(value, bool) or not isinstance(
            value,
            (int, float, np.integer, np.floating),
    ):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not np.isfinite(result) or result <= 0:
        raise ValueError(f"{name} must be finite and greater than zero.")
    return result


__all__ = [
    "SolidAngleCorrectionResult",
    "apply_solid_angle_correction",
    "calculate_solid_angle_map",
]
