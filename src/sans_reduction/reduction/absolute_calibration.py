"""Absolute-intensity calibration from the measured incident beam."""

from dataclasses import dataclass
import math
from numbers import Real
from typing import Optional

import numpy as np

from sans_reduction.calibration.transmission import (
    DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE,
    DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS,
    DEFAULT_TRANSMISSION_THRESHOLD_RATIO,
    calculate_transmission,
)
from sans_reduction.models import Scan

from .sensitivity_correction import SensitivityMap


ABSOLUTE_INTENSITY_UNIT = "1/cm"
ABSOLUTE_CALIBRATION_METHOD = "direct_beam_i0"
DEFAULT_ABSOLUTE_CALIBRATION_ROI_DILATION_ITERATIONS = 2


@dataclass(frozen=True, eq=False)
class ResolvedAbsoluteCalibration:
    """A measured incident-beam calibration ready for one reduction.

    ``statistical_relative_uncertainty`` describes the incident-beam
    measurement itself: detector Poisson counts, the monitor normalization
    term when applicable, and the configured attenuator transmission
    uncertainty.  ``relative_scale_uncertainty`` is the effective relative
    uncertainty of the scale factor that the reduction propagates.  When
    ``reference_is_shared_with_transmission`` is true, the direct-beam
    counting and monitor terms cancel against the transmission denominators,
    so only the attenuator uncertainty remains effective.
    """

    scale_factor: float
    measured_incident_intensity: float
    incident_intensity: float
    incident_intensity_standard_uncertainty: float
    relative_scale_uncertainty: float
    statistical_relative_uncertainty: float
    attenuator_transmission: float
    attenuator_relative_standard_uncertainty: float
    reference_solid_angle_sr: float
    direct_scan_id: str
    direct_source_file: Optional[str]
    normalization_mode: str
    normalization_reference_target: Optional[int]
    normalization_reference_value: Optional[int]
    normalization_scale_factor: float
    direct_raw_integral: float
    roi_mask: np.ndarray
    threshold_ratio: float
    morphology_size: int
    smoothing_sigma_pixels: float
    roi_dilation_iterations: int
    reference_is_shared_with_transmission: bool = False
    method: str = ABSOLUTE_CALIBRATION_METHOD
    sensitivity_map: Optional[SensitivityMap] = None

    def __post_init__(self) -> None:
        for name in (
            "scale_factor",
            "measured_incident_intensity",
            "incident_intensity",
            "reference_solid_angle_sr",
            "normalization_scale_factor",
            "direct_raw_integral",
        ):
            object.__setattr__(
                self,
                name,
                _as_positive_float(name, getattr(self, name)),
            )
        for name in (
            "incident_intensity_standard_uncertainty",
            "relative_scale_uncertainty",
            "statistical_relative_uncertainty",
            "attenuator_relative_standard_uncertainty",
            "smoothing_sigma_pixels",
        ):
            object.__setattr__(
                self,
                name,
                _as_non_negative_float(name, getattr(self, name)),
            )
        attenuator = _as_positive_float(
            "attenuator_transmission",
            self.attenuator_transmission,
        )
        if attenuator > 1:
            raise ValueError("attenuator_transmission must not exceed one.")
        object.__setattr__(self, "attenuator_transmission", attenuator)
        object.__setattr__(
            self,
            "direct_scan_id",
            _as_non_empty_text("direct_scan_id", self.direct_scan_id),
        )
        if self.direct_source_file is not None:
            object.__setattr__(
                self,
                "direct_source_file",
                _as_non_empty_text(
                    "direct_source_file",
                    self.direct_source_file,
                ),
            )
        mode = _as_normalization_mode(self.normalization_mode)
        object.__setattr__(self, "normalization_mode", mode)
        if mode == "none":
            if (
                self.normalization_reference_target is not None
                or self.normalization_reference_value is not None
            ):
                raise ValueError(
                    "normalization reference values must be None in none mode."
                )
        else:
            for name in (
                "normalization_reference_target",
                "normalization_reference_value",
            ):
                value = getattr(self, name)
                if isinstance(value, bool) or not isinstance(value, int):
                    raise TypeError(f"{name} must be an integer.")
                if value <= 0:
                    raise ValueError(f"{name} must be greater than zero.")
        roi = _as_roi_mask(self.roi_mask)
        if self.sensitivity_map is not None:
            if not isinstance(self.sensitivity_map, SensitivityMap):
                raise TypeError("sensitivity_map must be a SensitivityMap.")
            if not np.array_equal(self.sensitivity_map.combine_mask(roi), roi):
                raise ValueError("I0 ROI includes pixels without sensitivity calibration.")
        roi.setflags(write=False)
        object.__setattr__(self, "roi_mask", roi)
        threshold = _as_positive_float(
            "threshold_ratio",
            self.threshold_ratio,
        )
        if threshold > 1:
            raise ValueError("threshold_ratio must not exceed one.")
        object.__setattr__(self, "threshold_ratio", threshold)
        for name, allow_zero in (
            ("morphology_size", False),
            ("roi_dilation_iterations", True),
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer.")
            if value < (0 if allow_zero else 1):
                qualifier = "non-negative" if allow_zero else "positive"
                raise ValueError(f"{name} must be {qualifier}.")
        if self.method != ABSOLUTE_CALIBRATION_METHOD:
            raise ValueError(
                f"method must be {ABSOLUTE_CALIBRATION_METHOD!r}."
            )
        if not math.isclose(
            self.incident_intensity,
            self.measured_incident_intensity / self.attenuator_transmission,
            rel_tol=1e-12,
        ):
            raise ValueError(
                "incident_intensity must equal measured incident intensity "
                "divided by attenuator transmission."
            )
        expected_factor = 10.0 / (
            self.incident_intensity * self.reference_solid_angle_sr
        )
        if not math.isclose(
            self.scale_factor,
            expected_factor,
            rel_tol=1e-12,
        ):
            raise ValueError(
                "scale_factor must follow the incident intensity and "
                "reference solid angle."
            )
        if not math.isclose(
            self.incident_intensity_standard_uncertainty,
            self.incident_intensity * self.statistical_relative_uncertainty,
            rel_tol=1e-12,
            abs_tol=1e-15,
        ):
            raise ValueError(
                "incident_intensity_standard_uncertainty must equal "
                "incident_intensity times statistical_relative_uncertainty."
            )
        if not isinstance(self.reference_is_shared_with_transmission, bool):
            raise TypeError(
                "reference_is_shared_with_transmission must be a boolean."
            )
        expected_scale_uncertainty = (
            self.attenuator_relative_standard_uncertainty
            if self.reference_is_shared_with_transmission
            else self.statistical_relative_uncertainty
        )
        if not math.isclose(
            self.relative_scale_uncertainty,
            expected_scale_uncertainty,
            rel_tol=1e-12,
            abs_tol=1e-15,
        ):
            raise ValueError(
                "relative_scale_uncertainty must equal the attenuator "
                "uncertainty for a shared transmission reference and the "
                "statistical uncertainty otherwise."
            )

    @property
    def roi_pixel_count(self) -> int:
        """Return the number of pixels integrated for incident intensity."""

        return int(np.count_nonzero(self.roi_mask))

    def to_metadata(self) -> dict:
        """Return a JSON-compatible calibration record without image arrays."""

        y_pixel, x_pixel = np.nonzero(self.roi_mask)
        return {
            "status": "resolved",
            **({"sensitivity_correction": self.sensitivity_map.to_metadata()}
               if self.sensitivity_map is not None else {}),
            "method": self.method,
            "equation": (
                "scale_factor = 10 * attenuator_transmission / "
                "(measured_incident_intensity * reference_solid_angle_sr)"
            ),
            "scale_factor": self.scale_factor,
            "relative_scale_uncertainty": self.relative_scale_uncertainty,
            "statistical_relative_uncertainty": (
                self.statistical_relative_uncertainty
            ),
            "reference_is_shared_with_transmission": (
                self.reference_is_shared_with_transmission
            ),
            "measured_incident_intensity": (
                self.measured_incident_intensity
            ),
            "incident_intensity": self.incident_intensity,
            "incident_intensity_standard_uncertainty": (
                self.incident_intensity_standard_uncertainty
            ),
            "attenuator_transmission": self.attenuator_transmission,
            "attenuator_relative_standard_uncertainty": (
                self.attenuator_relative_standard_uncertainty
            ),
            "reference_solid_angle_sr": self.reference_solid_angle_sr,
            "thickness_unit_conversion_mm_per_cm": 10.0,
            "source": {
                "scan_id": self.direct_scan_id,
                "file": self.direct_source_file,
                "raw_integral": self.direct_raw_integral,
            },
            "normalization": {
                "mode": self.normalization_mode,
                "reference_target": self.normalization_reference_target,
                "reference_value": self.normalization_reference_value,
                "scale_factor": self.normalization_scale_factor,
            },
            "roi": {
                "semantics": "true_is_integrated",
                "source": "incident_beam_measurement",
                "pixel_count": self.roi_pixel_count,
                "threshold_ratio": self.threshold_ratio,
                "morphology_size": self.morphology_size,
                "smoothing_sigma_pixels": self.smoothing_sigma_pixels,
                "dilation_iterations": self.roi_dilation_iterations,
                "bounding_box": {
                    "x_min_pixel": int(np.min(x_pixel)),
                    "x_max_pixel": int(np.max(x_pixel)),
                    "y_min_pixel": int(np.min(y_pixel)),
                    "y_max_pixel": int(np.max(y_pixel)),
                },
            },
            "uncertainty_scope": (
                "incident-beam detector Poisson counts, monitor Poisson "
                "normalization when applicable, and configured attenuator "
                "transmission uncertainty; the effective "
                "relative_scale_uncertainty omits the direct-beam counting "
                "and monitor terms when the transmission measurements share "
                "this reference; geometry, thickness, ROI selection, and "
                "sample-transmission uncertainty are not included"
            ),
        }

    def apply(
            self,
            intensity: np.ndarray,
            variance: np.ndarray,
            *,
            input_intensity_unit: str,
    ) -> "AbsoluteCalibrationResult":
        """Apply this calibration to thickness-normalized detector data."""

        return apply_absolute_calibration(
            intensity,
            variance,
            calibration=self,
            input_intensity_unit=input_intensity_unit,
        )


@dataclass(frozen=True, eq=False)
class AbsoluteCalibrationResult:
    """Absolutely calibrated detector arrays and calibration provenance."""

    intensity: np.ndarray
    variance: np.ndarray
    input_intensity_unit: str
    calibration: ResolvedAbsoluteCalibration
    intensity_unit: str = ABSOLUTE_INTENSITY_UNIT

    def __post_init__(self) -> None:
        intensity = _as_detector_array("intensity", self.intensity)
        variance = _as_detector_array("variance", self.variance)
        if variance.shape != intensity.shape:
            raise ValueError("variance must match intensity shape.")
        if np.any(variance < 0):
            raise ValueError("variance must be non-negative.")
        input_unit = _as_non_empty_text(
            "input_intensity_unit",
            self.input_intensity_unit,
        )
        if not input_unit.endswith("_per_mm"):
            raise ValueError(
                "absolute calibration requires thickness-normalized input "
                "with an intensity unit ending in '_per_mm'."
            )
        if not isinstance(self.calibration, ResolvedAbsoluteCalibration):
            raise TypeError(
                "calibration must be a ResolvedAbsoluteCalibration."
            )
        if self.intensity_unit != ABSOLUTE_INTENSITY_UNIT:
            raise ValueError(
                f"intensity_unit must be {ABSOLUTE_INTENSITY_UNIT!r}."
            )
        intensity.setflags(write=False)
        variance.setflags(write=False)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)
        object.__setattr__(self, "input_intensity_unit", input_unit)

    @property
    def method(self) -> str:
        return self.calibration.method

    @property
    def scale_factor(self) -> float:
        return self.calibration.scale_factor

    @property
    def relative_scale_uncertainty(self) -> float:
        return self.calibration.relative_scale_uncertainty

    def to_metadata(self) -> dict:
        """Return the applied operation and the resolved calibration record."""

        return {
            "status": "applied",
            "method": self.method,
            "operation": "intensity_multiplied_by_absolute_scale_factor",
            "scale_factor": self.scale_factor,
            "input_intensity_unit": self.input_intensity_unit,
            "output_intensity_unit": self.intensity_unit,
            "variance_model": (
                "input_variance_multiplied_by_scale_factor_squared"
            ),
            "calibration": self.calibration.to_metadata(),
        }


def resolve_absolute_calibration(
        air_direct: Scan,
        *,
        detector_distance_mm: Real,
        pixel_size_x_mm: Real,
        pixel_size_y_mm: Real,
        attenuator_transmission: Real,
        attenuator_relative_standard_uncertainty: Real = 0.0,
        transmission_reference_is_shared: bool = False,
        normalization_mode: str = "monitor",
        valid_pixel_mask: Optional[np.ndarray] = None,
        sensitivity_map: Optional[SensitivityMap] = None,
        threshold_ratio: Real = DEFAULT_TRANSMISSION_THRESHOLD_RATIO,
        morphology_size: int = DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE,
        smoothing_sigma_pixels: Real = (
            DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS
        ),
        roi_dilation_iterations: int = (
            DEFAULT_ABSOLUTE_CALIBRATION_ROI_DILATION_ITERATIONS
        ),
) -> ResolvedAbsoluteCalibration:
    """Resolve the absolute scale from one attenuated incident-beam scan.

    The same robust beam-spot segmentation used for transmission measurements
    is applied with an independently configured ROI dilation.  The direct scan
    is supplied as both operands only to reuse that validated integration; its
    ratio and ratio uncertainty are intentionally ignored.

    ``transmission_reference_is_shared`` declares that the sample and
    empty-cell transmissions are measured against this same direct-beam scan.
    The direct-beam counting and monitor variances then cancel in the final
    intensity, so only the attenuator uncertainty remains effective in
    ``relative_scale_uncertainty``.  The full incident-beam uncertainty stays
    available as ``statistical_relative_uncertainty``.
    """

    distance = _as_positive_float(
        "detector_distance_mm",
        detector_distance_mm,
    )
    pixel_x = _as_positive_float("pixel_size_x_mm", pixel_size_x_mm)
    pixel_y = _as_positive_float("pixel_size_y_mm", pixel_size_y_mm)
    if not isinstance(transmission_reference_is_shared, bool):
        raise TypeError(
            "transmission_reference_is_shared must be a boolean."
        )
    attenuator = _as_positive_float(
        "attenuator_transmission",
        attenuator_transmission,
    )
    if attenuator > 1:
        raise ValueError("attenuator_transmission must not exceed one.")
    attenuator_uncertainty = _as_non_negative_float(
        "attenuator_relative_standard_uncertainty",
        attenuator_relative_standard_uncertainty,
    )

    integration = calculate_transmission(
        air_direct,
        air_direct,
        normalization_mode=normalization_mode,
        valid_pixel_mask=valid_pixel_mask,
        sensitivity_map=sensitivity_map,
        threshold_ratio=threshold_ratio,
        morphology_size=morphology_size,
        smoothing_sigma_pixels=smoothing_sigma_pixels,
        roi_dilation_iterations=roi_dilation_iterations,
    )
    measured_i0 = integration.direct_normalized_integral
    incident_i0 = measured_i0 / attenuator
    detector_relative_uncertainty = (
        1.0 / math.sqrt(integration.direct_raw_integral)
        if sensitivity_map is None
        else math.sqrt(integration.direct_normalized_variance) / measured_i0
    )
    monitor_relative_uncertainty = (
        0.0
        if integration.normalization_mode != "monitor"
        else 1.0 / math.sqrt(integration.direct_reference_value)
    )
    relative_uncertainty = math.sqrt(
        detector_relative_uncertainty ** 2
        + monitor_relative_uncertainty ** 2
        + attenuator_uncertainty ** 2
    )
    effective_scale_uncertainty = (
        attenuator_uncertainty
        if transmission_reference_is_shared
        else relative_uncertainty
    )
    reference_solid_angle = pixel_x * pixel_y / distance ** 2
    scale_factor = 10.0 / (incident_i0 * reference_solid_angle)

    return ResolvedAbsoluteCalibration(
        scale_factor=scale_factor,
        measured_incident_intensity=measured_i0,
        incident_intensity=incident_i0,
        incident_intensity_standard_uncertainty=(
            incident_i0 * relative_uncertainty
        ),
        relative_scale_uncertainty=effective_scale_uncertainty,
        statistical_relative_uncertainty=relative_uncertainty,
        attenuator_transmission=attenuator,
        attenuator_relative_standard_uncertainty=attenuator_uncertainty,
        reference_solid_angle_sr=reference_solid_angle,
        direct_scan_id=integration.direct_scan_id,
        direct_source_file=integration.direct_source_file,
        normalization_mode=integration.normalization_mode,
        normalization_reference_target=(
            integration.normalization_reference_target
        ),
        normalization_reference_value=integration.direct_reference_value,
        normalization_scale_factor=integration.direct_scale_factor,
        direct_raw_integral=integration.direct_raw_integral,
        sensitivity_map=sensitivity_map,
        roi_mask=integration.roi_mask,
        threshold_ratio=integration.threshold_ratio,
        morphology_size=integration.morphology_size,
        smoothing_sigma_pixels=integration.smoothing_sigma_pixels,
        roi_dilation_iterations=integration.roi_dilation_iterations,
        reference_is_shared_with_transmission=(
            transmission_reference_is_shared
        ),
    )


def apply_absolute_calibration(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        calibration: ResolvedAbsoluteCalibration,
        input_intensity_unit: str,
) -> AbsoluteCalibrationResult:
    """Apply a resolved incident-beam calibration to detector arrays."""

    input_intensity = _as_detector_array("intensity", intensity)
    input_variance = _as_detector_array("variance", variance)
    if input_variance.shape != input_intensity.shape:
        raise ValueError("variance must match intensity shape.")
    if np.any(input_variance < 0):
        raise ValueError("variance must be non-negative.")
    if not isinstance(calibration, ResolvedAbsoluteCalibration):
        raise TypeError("calibration must be a ResolvedAbsoluteCalibration.")
    unit = _as_non_empty_text("input_intensity_unit", input_intensity_unit)
    if not unit.endswith("_per_mm"):
        raise ValueError(
            "absolute calibration requires thickness-normalized input with "
            "an intensity unit ending in '_per_mm'."
        )
    with np.errstate(over="ignore", invalid="ignore"):
        calibrated_intensity = input_intensity * calibration.scale_factor
        calibrated_variance = (
            input_variance * calibration.scale_factor ** 2
        )
    if not np.all(np.isfinite(calibrated_intensity)):
        raise ValueError("absolute calibration produced non-finite intensity.")
    if not np.all(np.isfinite(calibrated_variance)):
        raise ValueError("absolute calibration produced non-finite variance.")
    return AbsoluteCalibrationResult(
        intensity=calibrated_intensity,
        variance=calibrated_variance,
        input_intensity_unit=unit,
        calibration=calibration,
    )


def _as_detector_array(name: str, values: np.ndarray) -> np.ndarray:
    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != 2 or values.size == 0:
        raise ValueError(f"{name} must be a non-empty two-dimensional array.")
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype,
            np.complexfloating,
    ):
        raise TypeError(f"{name} must contain real numeric values.")
    result = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values.")
    return result


def _as_roi_mask(value: np.ndarray) -> np.ndarray:
    if not isinstance(value, np.ndarray):
        raise TypeError("roi_mask must be a numpy array.")
    if value.dtype != np.bool_ or value.ndim != 2:
        raise TypeError("roi_mask must be a two-dimensional boolean array.")
    if not np.any(value):
        raise ValueError("roi_mask must contain an integrated pixel.")
    return value.copy()


def _as_non_empty_text(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")
    return value.strip()


def _as_normalization_mode(value: str) -> str:
    mode = _as_non_empty_text("normalization_mode", value).casefold()
    if mode not in {"monitor", "time", "none"}:
        raise ValueError(
            "normalization_mode must be one of: monitor, none, time."
        )
    return mode


def _as_positive_float(name: str, value: Real) -> float:
    result = _as_non_negative_float(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_non_negative_float(name: str, value: Real) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    if result < 0:
        raise ValueError(f"{name} must be non-negative.")
    return result


__all__ = [
    "ABSOLUTE_CALIBRATION_METHOD",
    "ABSOLUTE_INTENSITY_UNIT",
    "DEFAULT_ABSOLUTE_CALIBRATION_ROI_DILATION_ITERATIONS",
    "AbsoluteCalibrationResult",
    "ResolvedAbsoluteCalibration",
    "apply_absolute_calibration",
    "resolve_absolute_calibration",
]
