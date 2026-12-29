"""Calculate direct-beam transmission without background subtraction."""

from dataclasses import dataclass
import math
from numbers import Integral, Real
from typing import Optional

import numpy as np
from scipy.ndimage import (
    binary_closing,
    binary_dilation,
    binary_fill_holes,
    gaussian_filter,
    label,
    median_filter,
)

from sans_reduction.models import Scan
from sans_reduction.reduction.normalization import normalize_scan_counts
from sans_reduction.reduction.sensitivity_correction import SensitivityMap


DEFAULT_TRANSMISSION_THRESHOLD_RATIO = 0.3
DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE = 2
DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS = 0.5
DEFAULT_TRANSMISSION_ROI_DILATION_ITERATIONS = 0
_TRANSMISSION_MEDIAN_FILTER_SIZE = 3
_TRANSMISSION_METHOD = "robust_direct_beam_shared_roi"


@dataclass(frozen=True, eq=False)
class TransmissionResult:
    """Immutable transmission value, ROI, uncertainty, and provenance."""

    direct_scan_id: str
    direct_source_file: Optional[str]
    transmitted_scan_id: str
    transmitted_source_file: Optional[str]
    detector_shape: tuple[int, int]
    normalization_mode: str
    normalization_reference_target: Optional[int]
    direct_reference_value: Optional[int]
    transmitted_reference_value: Optional[int]
    direct_scale_factor: float
    transmitted_scale_factor: float
    direct_raw_integral: float
    transmitted_raw_integral: float
    direct_normalized_integral: float
    transmitted_normalized_integral: float
    transmission: float
    statistical_standard_uncertainty: float
    relative_statistical_uncertainty: float
    roi_mask: np.ndarray
    threshold_ratio: float
    morphology_size: int
    smoothing_sigma_pixels: float
    roi_dilation_iterations: int
    direct_max_count: float
    segmentation_baseline_count: float
    segmentation_peak_count: float
    threshold_count: float
    mask_provided: bool
    valid_pixel_count: int
    method: str = _TRANSMISSION_METHOD
    sensitivity_map: Optional[SensitivityMap] = None
    direct_normalized_variance: Optional[float] = None
    transmitted_normalized_variance: Optional[float] = None

    def __post_init__(self) -> None:
        direct_scan_id = _as_non_empty_string(
            "direct_scan_id",
            self.direct_scan_id,
        )
        transmitted_scan_id = _as_non_empty_string(
            "transmitted_scan_id",
            self.transmitted_scan_id,
        )
        direct_source_file = _as_optional_string(
            "direct_source_file",
            self.direct_source_file,
        )
        transmitted_source_file = _as_optional_string(
            "transmitted_source_file",
            self.transmitted_source_file,
        )
        detector_shape = _as_detector_shape(self.detector_shape)
        normalization_mode = _as_normalization_mode(
            self.normalization_mode
        )
        reference_target = _as_optional_positive_integer(
            "normalization_reference_target",
            self.normalization_reference_target,
        )
        direct_reference = _as_optional_positive_integer(
            "direct_reference_value",
            self.direct_reference_value,
        )
        transmitted_reference = _as_optional_positive_integer(
            "transmitted_reference_value",
            self.transmitted_reference_value,
        )
        if normalization_mode == "none":
            if any(
                    value is not None
                    for value in (
                        reference_target,
                        direct_reference,
                        transmitted_reference,
                    )
            ):
                raise ValueError(
                    "normalization reference values must be None in none mode."
                )
        elif any(
                value is None
                for value in (
                    reference_target,
                    direct_reference,
                    transmitted_reference,
                )
        ):
            raise ValueError(
                "normalization reference values are required outside none "
                "mode."
            )

        positive_fields = (
            "direct_scale_factor",
            "transmitted_scale_factor",
            "direct_raw_integral",
            "transmitted_raw_integral",
            "direct_normalized_integral",
            "transmitted_normalized_integral",
            "transmission",
            "direct_max_count",
            "segmentation_peak_count",
            "threshold_count",
        )
        non_negative_fields = (
            "statistical_standard_uncertainty",
            "relative_statistical_uncertainty",
            "smoothing_sigma_pixels",
            "segmentation_baseline_count",
        )
        normalized_values = {}
        for name in positive_fields:
            normalized_values[name] = _as_positive_finite_float(
                name,
                getattr(self, name),
            )
        for name in non_negative_fields:
            normalized_values[name] = _as_non_negative_finite_float(
                name,
                getattr(self, name),
            )
        threshold_ratio = _as_threshold_ratio(self.threshold_ratio)
        morphology_size = _as_positive_integer(
            "morphology_size",
            self.morphology_size,
        )
        roi_dilation_iterations = _as_non_negative_integer(
            "roi_dilation_iterations",
            self.roi_dilation_iterations,
        )
        if morphology_size > min(detector_shape):
            raise ValueError(
                "morphology_size must not exceed the detector dimensions."
            )
        if roi_dilation_iterations > max(detector_shape):
            raise ValueError(
                "roi_dilation_iterations must not exceed the largest "
                "detector dimension."
            )
        if not (
                normalized_values["segmentation_baseline_count"]
                < normalized_values["threshold_count"]
                <= normalized_values["segmentation_peak_count"]
        ):
            raise ValueError(
                "threshold_count must be above segmentation_baseline_count "
                "and no greater than segmentation_peak_count."
            )
        if not isinstance(self.mask_provided, bool):
            raise TypeError("mask_provided must be a boolean.")
        valid_pixel_count = _as_positive_integer(
            "valid_pixel_count",
            self.valid_pixel_count,
        )
        if valid_pixel_count > math.prod(detector_shape):
            raise ValueError(
                "valid_pixel_count must not exceed the detector pixel count."
            )
        if self.method != _TRANSMISSION_METHOD:
            raise ValueError(
                f"method must be {_TRANSMISSION_METHOD!r}."
            )

        roi_mask = _as_roi_mask(self.roi_mask, detector_shape)
        if self.sensitivity_map is not None:
            if not isinstance(self.sensitivity_map, SensitivityMap):
                raise TypeError("sensitivity_map must be a SensitivityMap.")
            if not np.array_equal(self.sensitivity_map.combine_mask(roi_mask), roi_mask):
                raise ValueError("ROI includes pixels without sensitivity calibration.")
        for name in ("direct_normalized_variance", "transmitted_normalized_variance"):
            value = getattr(self, name)
            if value is not None or self.sensitivity_map is not None:
                object.__setattr__(self, name, _as_positive_finite_float(name, value))

        roi_mask.setflags(write=False)
        object.__setattr__(self, "direct_scan_id", direct_scan_id)
        object.__setattr__(
            self,
            "transmitted_scan_id",
            transmitted_scan_id,
        )
        object.__setattr__(
            self,
            "direct_source_file",
            direct_source_file,
        )
        object.__setattr__(
            self,
            "transmitted_source_file",
            transmitted_source_file,
        )
        object.__setattr__(self, "detector_shape", detector_shape)
        object.__setattr__(
            self,
            "normalization_mode",
            normalization_mode,
        )
        object.__setattr__(
            self,
            "normalization_reference_target",
            reference_target,
        )
        object.__setattr__(
            self,
            "direct_reference_value",
            direct_reference,
        )
        object.__setattr__(
            self,
            "transmitted_reference_value",
            transmitted_reference,
        )
        for name, value in normalized_values.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, "threshold_ratio", threshold_ratio)
        object.__setattr__(self, "morphology_size", morphology_size)
        object.__setattr__(
            self,
            "roi_dilation_iterations",
            roi_dilation_iterations,
        )
        object.__setattr__(
            self,
            "valid_pixel_count",
            valid_pixel_count,
        )
        object.__setattr__(self, "roi_mask", roi_mask)

    @property
    def roi_pixel_count(self) -> int:
        """Return the number of detector pixels in the shared beam ROI."""

        return int(np.count_nonzero(self.roi_mask))

    def independent_relative_uncertainty(
            self,
            *,
            shared_direct_reference: bool,
    ) -> float:
        """Return the relative uncertainty left by a shared direct beam.

        The transmission ratio ``T = (S/M_s) / (D/M_d)`` contains the
        direct-beam ROI integral ``D`` and its monitor ``M_d``.  When the
        absolute calibration uses that same direct-beam measurement, both
        terms cancel against the incident intensity, so only the
        transmitted-beam counting term and its monitor remain.  With an
        independent reference the full statistical uncertainty is returned.
        """

        if not isinstance(shared_direct_reference, bool):
            raise TypeError("shared_direct_reference must be a boolean.")
        if not shared_direct_reference:
            return self.relative_statistical_uncertainty
        variance = (
            1.0 / self.transmitted_raw_integral
            if self.sensitivity_map is None else
            self.transmitted_normalized_variance / self.transmitted_normalized_integral ** 2
        )
        if self.normalization_mode == "monitor":
            variance += 1.0 / self.transmitted_reference_value
        return math.sqrt(variance)

    def to_mapping(self) -> dict:
        """Return a stable, YAML-safe transmission calculation report."""

        y_pixel, x_pixel = np.nonzero(self.roi_mask)
        return {
            "format": "carr-sans-transmission-calculation",
            "format_version": 2 if self.sensitivity_map is not None else 1,
            "method": self.method,
            "source": {
                "direct_beam": {
                    "scan_id": self.direct_scan_id,
                    "file": self.direct_source_file,
                    "normalization_reference_value": (
                        self.direct_reference_value
                    ),
                    "scale_factor": self.direct_scale_factor,
                },
                "transmitted_beam": {
                    "scan_id": self.transmitted_scan_id,
                    "file": self.transmitted_source_file,
                    "normalization_reference_value": (
                        self.transmitted_reference_value
                    ),
                    "scale_factor": self.transmitted_scale_factor,
                },
            },
            "processing": {
                **({"sensitivity_correction": self.sensitivity_map.to_metadata()}
                   if self.sensitivity_map is not None else {}),
                "normalization": {
                    "mode": self.normalization_mode,
                    "reference_target": (
                        self.normalization_reference_target
                    ),
                },
                "detector_mask": {
                    "provided": self.mask_provided,
                    "semantics": "true_is_valid",
                    "valid_pixel_count": self.valid_pixel_count,
                    "masked_pixel_count": (
                        math.prod(self.detector_shape)
                        - self.valid_pixel_count
                    ),
                },
            },
            "detector": {
                "shape": list(self.detector_shape),
            },
            "roi": {
                "semantics": "true_is_integrated",
                "source": "direct_beam_only",
                "shared_by_both_measurements": True,
                "pixel_count": self.roi_pixel_count,
                "threshold_ratio": self.threshold_ratio,
                "median_filter_size": _TRANSMISSION_MEDIAN_FILTER_SIZE,
                "smoothing_sigma_pixels": self.smoothing_sigma_pixels,
                "morphology_size": self.morphology_size,
                "dilation_iterations": self.roi_dilation_iterations,
                "direct_max_count": self.direct_max_count,
                "segmentation_baseline_count": (
                    self.segmentation_baseline_count
                ),
                "segmentation_peak_count": (
                    self.segmentation_peak_count
                ),
                "threshold_count": self.threshold_count,
                "bounding_box": {
                    "x_min_pixel": int(np.min(x_pixel)),
                    "x_max_pixel": int(np.max(x_pixel)),
                    "y_min_pixel": int(np.min(y_pixel)),
                    "y_max_pixel": int(np.max(y_pixel)),
                },
                "coordinates_yx": [
                    [int(y), int(x)]
                    for y, x in zip(y_pixel, x_pixel)
                ],
            },
            "integrals": {
                **({
                    "direct_normalized_variance": self.direct_normalized_variance,
                    "transmitted_normalized_variance": self.transmitted_normalized_variance,
                } if self.sensitivity_map is not None else {}),
                "direct_raw_counts": self.direct_raw_integral,
                "transmitted_raw_counts": (
                    self.transmitted_raw_integral
                ),
                "direct_normalized": self.direct_normalized_integral,
                "transmitted_normalized": (
                    self.transmitted_normalized_integral
                ),
            },
            "transmission": {
                "value": self.transmission,
                "statistical_standard_uncertainty": (
                    self.statistical_standard_uncertainty
                ),
                "relative_statistical_uncertainty": (
                    self.relative_statistical_uncertainty
                ),
                "uncertainty_scope": (
                    "independent detector Poisson counts and monitor Poisson "
                    "normalization when applicable; ROI-selection and other "
                    "systematic uncertainties are not included"
                ),
            },
        }


def calculate_transmission(
        direct_beam: Scan,
        transmitted_beam: Scan,
        *,
        normalization_mode: str = "monitor",
        valid_pixel_mask: Optional[np.ndarray] = None,
        sensitivity_map: Optional[SensitivityMap] = None,
        threshold_ratio: Real = DEFAULT_TRANSMISSION_THRESHOLD_RATIO,
        morphology_size: int = DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE,
        smoothing_sigma_pixels: Real = (
            DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS
        ),
        roi_dilation_iterations: int = (
            DEFAULT_TRANSMISSION_ROI_DILATION_ITERATIONS
        ),
) -> TransmissionResult:
    """Calculate one sample or empty-cell transmission measurement.

    The beam ROI is derived from the direct beam after optional efficiency
    correction and shared by both measurements. Values are normalized using
    the selected monitor/time/none mode before integration.  No background
    estimate or subtraction is performed.
    """

    direct_counts = _as_scan_counts(direct_beam, name="direct_beam")
    transmitted_counts = _as_scan_counts(
        transmitted_beam,
        name="transmitted_beam",
    )
    if transmitted_counts.shape != direct_counts.shape:
        raise ValueError(
            "direct and transmitted detector shapes must match."
        )
    mask, mask_provided = _as_valid_pixel_mask(
        valid_pixel_mask,
        detector_shape=direct_counts.shape,
    )
    ratio = _as_threshold_ratio(threshold_ratio)
    size = _as_positive_integer("morphology_size", morphology_size)
    smoothing_sigma = _as_non_negative_finite_float(
        "smoothing_sigma_pixels",
        smoothing_sigma_pixels,
    )
    dilation_iterations = _as_non_negative_integer(
        "roi_dilation_iterations",
        roi_dilation_iterations,
    )
    if size > min(direct_counts.shape):
        raise ValueError(
            "morphology_size must not exceed the detector dimensions."
        )
    if dilation_iterations > max(direct_counts.shape):
        raise ValueError(
            "roi_dilation_iterations must not exceed the largest detector "
            "dimension."
        )

    direct_correction, direct_normalization = normalize_scan_counts(
        direct_counts,
        sensitivity_map=sensitivity_map,
        normalization_mode=normalization_mode,
        monitor_counts=direct_beam.monitor_counts,
        count_time_seconds=direct_beam.count_time,
    )
    _, transmitted_normalization = normalize_scan_counts(
        transmitted_counts,
        sensitivity_map=sensitivity_map,
        normalization_mode=normalization_mode,
        monitor_counts=transmitted_beam.monitor_counts,
        count_time_seconds=transmitted_beam.count_time,
    )
    if sensitivity_map is not None:
        mask = sensitivity_map.combine_mask(mask)
    (
        roi_mask,
        direct_max,
        segmentation_baseline,
        segmentation_peak,
        threshold,
    ) = _build_shared_roi(
        direct_counts if direct_correction is None else direct_correction.intensity,
        valid_pixel_mask=mask,
        threshold_ratio=ratio,
        morphology_size=size,
        smoothing_sigma_pixels=smoothing_sigma,
        roi_dilation_iterations=dilation_iterations,
    )

    direct_raw_integral = _sum_roi(
        "direct raw",
        direct_counts,
        roi_mask,
    )
    transmitted_raw_integral = _sum_roi(
        "transmitted raw",
        transmitted_counts,
        roi_mask,
    )
    direct_integral = _sum_roi(
        "direct normalized",
        direct_normalization.intensity,
        roi_mask,
    )
    transmitted_integral = _sum_roi(
        "transmitted normalized",
        transmitted_normalization.intensity,
        roi_mask,
    )
    direct_variance = _sum_roi(
        "direct normalized variance",
        direct_normalization.variance,
        roi_mask,
        require_positive=False,
    )
    transmitted_variance = _sum_roi(
        "transmitted normalized variance",
        transmitted_normalization.variance,
        roi_mask,
        require_positive=False,
    )

    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        transmission = transmitted_integral / direct_integral
        relative_variance = (
            transmitted_variance / transmitted_integral ** 2
            + direct_variance / direct_integral ** 2
            + transmitted_normalization.relative_scale_uncertainty ** 2
            + direct_normalization.relative_scale_uncertainty ** 2
        )
        relative_uncertainty = math.sqrt(relative_variance)
        standard_uncertainty = transmission * relative_uncertainty
    for name, value in (
        ("transmission", transmission),
        ("relative statistical uncertainty", relative_uncertainty),
        ("statistical standard uncertainty", standard_uncertainty),
    ):
        if not math.isfinite(value):
            raise ValueError(f"{name} is not finite.")
    if transmission <= 0:
        raise ValueError("transmission must be greater than zero.")

    return TransmissionResult(
        direct_scan_id=direct_beam.scan_id,
        direct_source_file=direct_beam.source_file,
        transmitted_scan_id=transmitted_beam.scan_id,
        transmitted_source_file=transmitted_beam.source_file,
        detector_shape=direct_counts.shape,
        normalization_mode=direct_normalization.mode,
        normalization_reference_target=(
            direct_normalization.reference_target
        ),
        direct_reference_value=direct_normalization.reference_value,
        transmitted_reference_value=(
            transmitted_normalization.reference_value
        ),
        direct_scale_factor=direct_normalization.scale_factor,
        transmitted_scale_factor=(
            transmitted_normalization.scale_factor
        ),
        direct_raw_integral=direct_raw_integral,
        transmitted_raw_integral=transmitted_raw_integral,
        direct_normalized_integral=direct_integral,
        transmitted_normalized_integral=transmitted_integral,
        direct_normalized_variance=direct_variance,
        transmitted_normalized_variance=transmitted_variance,
        sensitivity_map=sensitivity_map,
        transmission=transmission,
        statistical_standard_uncertainty=standard_uncertainty,
        relative_statistical_uncertainty=relative_uncertainty,
        roi_mask=roi_mask,
        threshold_ratio=ratio,
        morphology_size=size,
        smoothing_sigma_pixels=smoothing_sigma,
        roi_dilation_iterations=dilation_iterations,
        direct_max_count=direct_max,
        segmentation_baseline_count=segmentation_baseline,
        segmentation_peak_count=segmentation_peak,
        threshold_count=threshold,
        mask_provided=mask_provided or sensitivity_map is not None,
        valid_pixel_count=int(np.count_nonzero(mask)),
    )


def _build_shared_roi(
        direct_counts: np.ndarray,
        *,
        valid_pixel_mask: np.ndarray,
        threshold_ratio: float,
        morphology_size: int,
        smoothing_sigma_pixels: float,
        roi_dilation_iterations: int,
) -> tuple[np.ndarray, float, float, float, float]:
    direct_max = float(np.max(direct_counts[valid_pixel_mask]))
    if direct_max <= 0:
        raise ValueError(
            "direct_beam has no positive count in the valid detector area."
        )

    valid_counts = direct_counts[valid_pixel_mask]
    fill_value = float(np.median(valid_counts))
    detection_source = direct_counts.copy()
    detection_source[~valid_pixel_mask] = fill_value
    detection_image = median_filter(
        detection_source,
        size=_TRANSMISSION_MEDIAN_FILTER_SIZE,
        mode="nearest",
    )
    if smoothing_sigma_pixels > 0:
        detection_image = gaussian_filter(
            detection_image,
            sigma=smoothing_sigma_pixels,
            mode="nearest",
        )
    detection_image = np.asarray(
        detection_image,
        dtype=np.float64,
    )
    valid_detection = detection_image[valid_pixel_mask]
    segmentation_baseline = float(np.median(valid_detection))
    segmentation_peak = float(
        np.percentile(valid_detection, 99.9)
    )
    if (
            not math.isfinite(segmentation_baseline)
            or not math.isfinite(segmentation_peak)
    ):
        raise ValueError(
            "direct-beam ROI segmentation produced non-finite levels."
        )
    if segmentation_peak <= segmentation_baseline:
        raise ValueError(
            "direct_beam has no resolvable beam spot above the detector "
            "baseline."
        )
    threshold = (
        segmentation_baseline
        + threshold_ratio
        * (segmentation_peak - segmentation_baseline)
    )
    initial_roi = (
        valid_pixel_mask
        & (detection_image >= threshold)
    )
    structure = np.ones(
        (morphology_size, morphology_size),
        dtype=np.bool_,
    )
    closed_roi = binary_fill_holes(
        binary_closing(initial_roi, structure=structure)
    )
    closed_roi &= valid_pixel_mask
    components, component_count = label(
        closed_roi,
        structure=np.ones((3, 3), dtype=np.bool_),
    )
    if component_count == 0:
        raise ValueError(
            "direct-beam threshold and morphology produced an empty ROI."
        )

    peak_detection_image = detection_image.copy()
    peak_detection_image[~valid_pixel_mask] = -np.inf
    peak_index = np.unravel_index(
        int(np.argmax(peak_detection_image)),
        direct_counts.shape,
    )
    selected_label = int(components[peak_index])
    if selected_label == 0:
        raise ValueError(
            "direct-beam peak is not contained in the closed ROI."
        )
    roi_mask = components == selected_label
    if roi_dilation_iterations > 0:
        roi_mask = binary_dilation(
            roi_mask,
            structure=np.ones((3, 3), dtype=np.bool_),
            iterations=roi_dilation_iterations,
        )
        roi_mask = binary_fill_holes(roi_mask)
        roi_mask &= valid_pixel_mask
    if not np.any(roi_mask):
        raise ValueError("direct-beam ROI must contain at least one pixel.")
    return (
        roi_mask,
        direct_max,
        segmentation_baseline,
        segmentation_peak,
        threshold,
    )


def _sum_roi(
        name: str,
        values: np.ndarray,
        roi_mask: np.ndarray,
        *,
        require_positive: bool = True,
) -> float:
    with np.errstate(over="ignore", invalid="ignore"):
        result = float(np.sum(values[roi_mask], dtype=np.float64))
    if not math.isfinite(result):
        raise ValueError(f"{name} ROI integral is not finite.")
    if require_positive and result <= 0:
        raise ValueError(f"{name} ROI integral must be greater than zero.")
    if not require_positive and result < 0:
        raise ValueError(f"{name} ROI integral must be non-negative.")
    return result


def _as_scan_counts(scan: Scan, *, name: str) -> np.ndarray:
    if not isinstance(scan, Scan):
        raise TypeError(f"{name} must be a Scan object.")
    if not isinstance(scan.scan_id, str) or not scan.scan_id.strip():
        raise ValueError(f"{name}.scan_id must be a non-empty string.")
    if not isinstance(scan.detector_data, np.ndarray):
        raise TypeError(f"{name}.detector_data must be a numpy array.")
    scan.validate()
    values = scan.detector_data
    if values.size == 0:
        raise ValueError(f"{name}.detector_data must not be empty.")
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype,
            np.complexfloating,
    ):
        raise TypeError(
            f"{name}.detector_data must contain real numeric values."
        )
    result = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(result)):
        raise ValueError(
            f"{name}.detector_data must contain only finite values."
        )
    if np.any(result < 0):
        raise ValueError(
            f"{name}.detector_data must contain non-negative raw counts."
        )
    return result


def _as_valid_pixel_mask(
        value: Optional[np.ndarray],
        *,
        detector_shape: tuple[int, int],
) -> tuple[np.ndarray, bool]:
    if value is None:
        return np.ones(detector_shape, dtype=np.bool_), False
    if not isinstance(value, np.ndarray):
        raise TypeError("valid_pixel_mask must be a numpy array or None.")
    if value.dtype != np.bool_:
        raise TypeError("valid_pixel_mask must have boolean dtype.")
    if value.ndim != 2:
        raise ValueError("valid_pixel_mask must be two-dimensional.")
    if value.shape != detector_shape:
        raise ValueError(
            "valid_pixel_mask shape must match direct_beam.detector_data."
        )
    result = value.copy()
    if not np.any(result):
        raise ValueError("valid_pixel_mask must contain a valid pixel.")
    return result, True


def _as_roi_mask(
        value: np.ndarray,
        detector_shape: tuple[int, int],
) -> np.ndarray:
    if not isinstance(value, np.ndarray):
        raise TypeError("roi_mask must be a numpy array.")
    if value.dtype != np.bool_:
        raise TypeError("roi_mask must have boolean dtype.")
    if value.ndim != 2 or value.shape != detector_shape:
        raise ValueError("roi_mask must match detector_shape.")
    result = value.copy()
    if not np.any(result):
        raise ValueError("roi_mask must contain an integrated pixel.")
    return result


def _as_detector_shape(value) -> tuple[int, int]:
    if (
            not isinstance(value, tuple)
            or len(value) != 2
            or any(
                isinstance(dimension, bool)
                or not isinstance(dimension, Integral)
                or dimension <= 0
                for dimension in value
            )
    ):
        raise ValueError(
            "detector_shape must contain two positive integers."
        )
    return tuple(int(dimension) for dimension in value)


def _as_threshold_ratio(value: Real) -> float:
    result = _as_positive_finite_float("threshold_ratio", value)
    if result > 1:
        raise ValueError("threshold_ratio must not exceed one.")
    return result


def _as_normalization_mode(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("normalization_mode must be a string.")
    result = value.strip().casefold()
    if result not in {"monitor", "time", "none"}:
        raise ValueError(
            "normalization_mode must be one of: monitor, none, time."
        )
    return result


def _as_non_empty_string(name: str, value: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string.")
    result = value.strip()
    if not result:
        raise ValueError(f"{name} must not be empty.")
    return result


def _as_optional_string(name: str, value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or None.")
    return value


def _as_positive_integer(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be an integer.")
    result = int(value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_non_negative_integer(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be an integer.")
    result = int(value)
    if result < 0:
        raise ValueError(f"{name} must be non-negative.")
    return result


def _as_optional_positive_integer(
        name: str,
        value: Optional[int],
) -> Optional[int]:
    if value is None:
        return None
    return _as_positive_integer(name, value)


def _as_finite_float(name: str, value: Real) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    return result


def _as_positive_finite_float(name: str, value: Real) -> float:
    result = _as_finite_float(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_non_negative_finite_float(name: str, value: Real) -> float:
    result = _as_finite_float(name, value)
    if result < 0:
        raise ValueError(f"{name} must be non-negative.")
    return result


__all__ = [
    "DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE",
    "DEFAULT_TRANSMISSION_ROI_DILATION_ITERATIONS",
    "DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS",
    "DEFAULT_TRANSMISSION_THRESHOLD_RATIO",
    "TransmissionResult",
    "calculate_transmission",
]
