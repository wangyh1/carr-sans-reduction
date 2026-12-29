"""Calibrate the beam centre from one strong powder-diffraction ring."""

from collections.abc import Sequence
from dataclasses import dataclass
import math
from numbers import Integral, Real
from typing import Optional
import warnings

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import least_squares
from scipy.signal import peak_widths

from sans_reduction.models import Scan
from sans_reduction.reduction.sensitivity_correction import SensitivityMap
from .preprocessing import prepare_calibration_data


DEFAULT_BEAM_CENTER_SECTOR_COUNT = 36
_CALIBRATION_METHOD = "single_ring_sector_circle_fit"
_MIN_SECTOR_COUNT = 12
_MAX_SECTOR_COUNT = 360
_MIN_VALID_SECTORS = 8
_MAX_ALLOWED_ANGULAR_GAP_DEGREE = 200.0


@dataclass(frozen=True)
class BeamCenterCalibrationResult:
    """Result and quality metrics from a single-ring centre calibration."""

    source_scan_id: str
    source_file: Optional[str]
    detector_shape: tuple[int, int]
    pixel_size_x_mm: float
    pixel_size_y_mm: float
    initial_center_x_pixel: float
    initial_center_y_pixel: float
    beam_center_x_pixel: float
    beam_center_y_pixel: float
    center_standard_error_x_pixel: float
    center_standard_error_y_pixel: float
    ring_radius_mm: float
    ring_fwhm_mm: float
    fit_rmse_mm: float
    peak_signal_to_noise: float
    valid_sector_count: int
    sector_count: int
    angular_coverage_degree: float
    iteration_count: int
    converged: bool
    method: str = _CALIBRATION_METHOD
    normalization_mode: str = "none"
    sample_scale_factor: float = 1.0
    empty_cell_scan_id: Optional[str] = None
    empty_cell_source_file: Optional[str] = None
    empty_cell_scale_factor: Optional[float] = None
    mask_provided: bool = False
    valid_pixel_count: Optional[int] = None
    sensitivity_map: Optional[SensitivityMap] = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_scan_id, str):
            raise TypeError("source_scan_id must be a string.")
        source_scan_id = self.source_scan_id.strip()
        if not source_scan_id:
            raise ValueError("source_scan_id must not be empty.")
        if self.source_file is not None and not isinstance(
                self.source_file, str
        ):
            raise TypeError("source_file must be a string or None.")
        if (
            not isinstance(self.detector_shape, tuple)
            or len(self.detector_shape) != 2
            or any(
                isinstance(value, bool)
                or not isinstance(value, Integral)
                or value <= 0
                for value in self.detector_shape
            )
        ):
            raise ValueError(
                "detector_shape must contain two positive integers."
            )

        positive_fields = (
            "pixel_size_x_mm",
            "pixel_size_y_mm",
            "ring_radius_mm",
            "ring_fwhm_mm",
        )
        non_negative_fields = (
            "center_standard_error_x_pixel",
            "center_standard_error_y_pixel",
            "fit_rmse_mm",
            "peak_signal_to_noise",
            "angular_coverage_degree",
        )
        finite_fields = (
            "initial_center_x_pixel",
            "initial_center_y_pixel",
            "beam_center_x_pixel",
            "beam_center_y_pixel",
        )
        for name in positive_fields:
            value = _as_finite_float(name, getattr(self, name))
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero.")
            object.__setattr__(self, name, value)
        for name in non_negative_fields:
            value = _as_finite_float(name, getattr(self, name))
            if value < 0:
                raise ValueError(f"{name} must be non-negative.")
            object.__setattr__(self, name, value)
        for name in finite_fields:
            object.__setattr__(
                self,
                name,
                _as_finite_float(name, getattr(self, name)),
            )

        sector_count = _as_integer(
            "sector_count",
            self.sector_count,
            minimum=_MIN_SECTOR_COUNT,
        )
        valid_sector_count = _as_integer(
            "valid_sector_count",
            self.valid_sector_count,
            minimum=_MIN_VALID_SECTORS,
        )
        if valid_sector_count > sector_count:
            raise ValueError(
                "valid_sector_count must not exceed sector_count."
            )
        iteration_count = _as_integer(
            "iteration_count",
            self.iteration_count,
            minimum=1,
        )
        if not isinstance(self.converged, bool):
            raise TypeError("converged must be a boolean.")
        if self.method != _CALIBRATION_METHOD:
            raise ValueError(
                f"method must be {_CALIBRATION_METHOD!r}."
            )
        normalization_mode = _as_normalization_mode(
            self.normalization_mode
        )
        sample_scale_factor = _as_positive_float(
            "sample_scale_factor",
            self.sample_scale_factor,
        )
        if not isinstance(self.mask_provided, bool):
            raise TypeError("mask_provided must be a boolean.")
        total_pixel_count = math.prod(self.detector_shape)
        valid_pixel_count = (
            total_pixel_count
            if self.valid_pixel_count is None
            else _as_integer(
                "valid_pixel_count",
                self.valid_pixel_count,
                minimum=1,
                maximum=total_pixel_count,
            )
        )
        empty_cell_scan_id = _as_optional_non_empty_string(
            "empty_cell_scan_id",
            self.empty_cell_scan_id,
        )
        empty_cell_source_file = _as_optional_string(
            "empty_cell_source_file",
            self.empty_cell_source_file,
        )
        if empty_cell_scan_id is None:
            if empty_cell_source_file is not None:
                raise ValueError(
                    "empty_cell_source_file requires empty_cell_scan_id."
                )
            if self.empty_cell_scale_factor is not None:
                raise ValueError(
                    "empty_cell_scale_factor requires empty_cell_scan_id."
                )
            empty_cell_scale_factor = None
        else:
            if self.empty_cell_scale_factor is None:
                raise ValueError(
                    "empty_cell_scale_factor is required when an "
                    "empty-cell scan was subtracted."
                )
            empty_cell_scale_factor = _as_positive_float(
                "empty_cell_scale_factor",
                self.empty_cell_scale_factor,
            )
        if not self.mask_provided and valid_pixel_count != total_pixel_count:
            raise ValueError(
                "valid_pixel_count must equal the detector pixel count "
                "when no mask was provided."
            )
        object.__setattr__(self, "source_scan_id", source_scan_id)
        object.__setattr__(self, "sector_count", sector_count)
        object.__setattr__(
            self,
            "valid_sector_count",
            valid_sector_count,
        )
        object.__setattr__(self, "iteration_count", iteration_count)
        object.__setattr__(
            self,
            "normalization_mode",
            normalization_mode,
        )
        object.__setattr__(
            self,
            "sample_scale_factor",
            sample_scale_factor,
        )
        object.__setattr__(
            self,
            "empty_cell_scan_id",
            empty_cell_scan_id,
        )
        object.__setattr__(
            self,
            "empty_cell_source_file",
            empty_cell_source_file,
        )
        object.__setattr__(
            self,
            "empty_cell_scale_factor",
            empty_cell_scale_factor,
        )
        object.__setattr__(
            self,
            "valid_pixel_count",
            valid_pixel_count,
        )

    def to_mapping(self) -> dict:
        """Return a stable, YAML-safe calibration report."""

        return {
            "format": "carr-sans-beam-center-calibration",
            "format_version": 3 if self.sensitivity_map is not None else 2,
            "source": {
                "scan_id": self.source_scan_id,
                "file": self.source_file,
            },
            "processing": {
                **({"sensitivity_correction": self.sensitivity_map.to_metadata()}
                   if self.sensitivity_map is not None else {}),
                "normalization": {
                    "mode": self.normalization_mode,
                    "sample_scale_factor": self.sample_scale_factor,
                },
                "background_subtraction": {
                    "applied": self.empty_cell_scan_id is not None,
                    "empty_cell": (
                        None
                        if self.empty_cell_scan_id is None
                        else {
                            "scan_id": self.empty_cell_scan_id,
                            "file": self.empty_cell_source_file,
                            "scale_factor": (
                                self.empty_cell_scale_factor
                            ),
                        }
                    ),
                },
                "mask": {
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
                "pixel_size_x_mm": self.pixel_size_x_mm,
                "pixel_size_y_mm": self.pixel_size_y_mm,
            },
            "beam_center": {
                "x_pixel": self.beam_center_x_pixel,
                "y_pixel": self.beam_center_y_pixel,
                "standard_error_x_pixel": (
                    self.center_standard_error_x_pixel
                ),
                "standard_error_y_pixel": (
                    self.center_standard_error_y_pixel
                ),
                "initial_x_pixel": self.initial_center_x_pixel,
                "initial_y_pixel": self.initial_center_y_pixel,
            },
            "ring_fit": {
                "radius_mm": self.ring_radius_mm,
                "fwhm_mm": self.ring_fwhm_mm,
                "rmse_mm": self.fit_rmse_mm,
                "peak_signal_to_noise": self.peak_signal_to_noise,
                "valid_sector_count": self.valid_sector_count,
                "sector_count": self.sector_count,
                "angular_coverage_degree": (
                    self.angular_coverage_degree
                ),
                "iteration_count": self.iteration_count,
                "converged": self.converged,
                "method": self.method,
            },
        }


@dataclass(frozen=True)
class _RingPeak:
    radius_mm: float
    fwhm_mm: float
    annulus_half_width_mm: float
    signal_to_noise: float


@dataclass(frozen=True)
class _CircleFit:
    center_x_mm: float
    center_y_mm: float
    radius_mm: float
    points_mm: np.ndarray
    sector_indices: np.ndarray


def calibrate_beam_center(
        scan: Scan,
        *,
        pixel_size_x_mm: Real = 5.0,
        pixel_size_y_mm: Real = 5.0,
        empty_cell_scattering: Optional[Scan] = None,
        normalization_mode: str = "none",
        valid_pixel_mask: Optional[np.ndarray] = None,
        sensitivity_map: Optional[SensitivityMap] = None,
        initial_center: Optional[Sequence] = None,
        sector_count: int = DEFAULT_BEAM_CENTER_SECTOR_COUNT,
        ring_radius_range_mm: Optional[Sequence] = None,
        max_iterations: int = 8,
        border_pixels: int = 2,
) -> BeamCenterCalibrationResult:
    """Fit the centre of the strongest complete diffraction ring.

    This calibration intentionally does not use wavelength, reference
    d-spacing, detector motor position, or sample-to-detector distance.  Those
    quantities belong to the lower-frequency distance-offset calibration.
    When supplied, empty-cell data is independently normalized and subtracted
    before fitting, and only pixels selected by ``valid_pixel_mask`` enter
    ring detection or circle fitting.
    """

    prepared = prepare_calibration_data(
        scan,
        empty_cell_scattering=empty_cell_scattering,
        normalization_mode=normalization_mode,
        valid_pixel_mask=valid_pixel_mask,
        sensitivity_map=sensitivity_map,
    )
    data = prepared.intensity
    pixel_size_x = _as_positive_float(
        "pixel_size_x_mm",
        pixel_size_x_mm,
    )
    pixel_size_y = _as_positive_float(
        "pixel_size_y_mm",
        pixel_size_y_mm,
    )
    sectors = _as_integer(
        "sector_count",
        sector_count,
        minimum=_MIN_SECTOR_COUNT,
        maximum=_MAX_SECTOR_COUNT,
    )
    iteration_limit = _as_integer(
        "max_iterations",
        max_iterations,
        minimum=1,
        maximum=50,
    )
    border = _as_integer(
        "border_pixels",
        border_pixels,
        minimum=0,
    )

    height, width = data.shape
    if height - 2 * border < 8 or width - 2 * border < 8:
        raise ValueError(
            "border_pixels leaves too little detector area for calibration."
        )
    initial_x, initial_y = _as_initial_center(
        initial_center,
        detector_shape=data.shape,
    )
    radius_min, radius_max = _as_ring_radius_range(
        ring_radius_range_mm,
        detector_shape=data.shape,
        pixel_size_x_mm=pixel_size_x,
        pixel_size_y_mm=pixel_size_y,
    )

    y_pixel, x_pixel = np.indices(data.shape, dtype=np.float64)
    interior_mask = (
        (x_pixel >= border)
        & (x_pixel < width - border)
        & (y_pixel >= border)
        & (y_pixel < height - border)
        & prepared.valid_pixel_mask
    )
    if np.count_nonzero(interior_mask) < 64:
        raise ValueError(
            "valid_pixel_mask leaves too little detector area for "
            "beam-centre calibration."
        )
    clipped_data = _winsorize(data, interior_mask)
    valid_clipped_data = clipped_data[interior_mask]
    if np.ptp(valid_clipped_data) <= (
        np.finfo(np.float64).eps
        * max(1.0, float(np.max(np.abs(valid_clipped_data))))
    ):
        raise ValueError(
            "no statistically distinct diffraction ring was found in "
            "the detector data."
        )

    center_x = initial_x
    center_y = initial_y
    previous_radius = None
    converged = False
    final_peak = None
    final_fit = None
    iteration_count = 0

    for iteration_count in range(1, iteration_limit + 1):
        radius_map = np.hypot(
            (x_pixel - center_x) * pixel_size_x,
            (y_pixel - center_y) * pixel_size_y,
        )
        peak = _find_dominant_ring(
            clipped_data,
            radius_map,
            interior_mask,
            radius_min_mm=radius_min,
            radius_max_mm=radius_max,
            radial_bin_width_mm=min(
                pixel_size_x,
                pixel_size_y,
            ) / 2.0,
        )
        points, weights, sector_indices = _extract_sector_points(
            clipped_data,
            radius_map,
            x_pixel,
            y_pixel,
            interior_mask,
            center_x_pixel=center_x,
            center_y_pixel=center_y,
            pixel_size_x_mm=pixel_size_x,
            pixel_size_y_mm=pixel_size_y,
            peak=peak,
            sector_count=sectors,
        )
        minimum_valid = max(
            _MIN_VALID_SECTORS,
            math.ceil(sectors / 4),
        )
        if len(points) < minimum_valid:
            raise ValueError(
                "insufficient valid ring sectors for beam-centre fitting: "
                f"{len(points)} found, at least {minimum_valid} required."
            )
        _validate_angular_distribution(sector_indices, sectors)

        circle_fit = _fit_circle(
            points,
            weights,
            sector_indices,
            initial_center_x_mm=center_x * pixel_size_x,
            initial_center_y_mm=center_y * pixel_size_y,
            initial_radius_mm=peak.radius_mm,
            annulus_half_width_mm=peak.annulus_half_width_mm,
            detector_width_mm=(width - 1) * pixel_size_x,
            detector_height_mm=(height - 1) * pixel_size_y,
            minimum_pixel_size_mm=min(
                pixel_size_x,
                pixel_size_y,
            ),
            minimum_valid_sector_count=minimum_valid,
        )
        new_center_x = circle_fit.center_x_mm / pixel_size_x
        new_center_y = circle_fit.center_y_mm / pixel_size_y
        center_shift_pixel = math.hypot(
            new_center_x - center_x,
            new_center_y - center_y,
        )
        radius_shift_mm = (
            math.inf
            if previous_radius is None
            else abs(circle_fit.radius_mm - previous_radius)
        )

        center_x = new_center_x
        center_y = new_center_y
        previous_radius = circle_fit.radius_mm
        final_peak = peak
        final_fit = circle_fit
        if (
            center_shift_pixel < 0.01
            and radius_shift_mm
            < 0.01 * min(pixel_size_x, pixel_size_y)
        ):
            converged = True
            break

    if final_fit is None or final_peak is None:
        raise ValueError("beam-centre calibration did not produce a fit.")

    fit_rmse, standard_error_x, standard_error_y = (
        _fit_quality_and_standard_errors(final_fit)
    )
    valid_sector_count = len(final_fit.sector_indices)
    angular_coverage = 360.0 * valid_sector_count / sectors

    return BeamCenterCalibrationResult(
        source_scan_id=scan.scan_id,
        source_file=scan.source_file,
        detector_shape=(height, width),
        pixel_size_x_mm=pixel_size_x,
        pixel_size_y_mm=pixel_size_y,
        initial_center_x_pixel=initial_x,
        initial_center_y_pixel=initial_y,
        beam_center_x_pixel=final_fit.center_x_mm / pixel_size_x,
        beam_center_y_pixel=final_fit.center_y_mm / pixel_size_y,
        center_standard_error_x_pixel=(
            standard_error_x / pixel_size_x
        ),
        center_standard_error_y_pixel=(
            standard_error_y / pixel_size_y
        ),
        ring_radius_mm=final_fit.radius_mm,
        ring_fwhm_mm=final_peak.fwhm_mm,
        fit_rmse_mm=fit_rmse,
        peak_signal_to_noise=final_peak.signal_to_noise,
        valid_sector_count=valid_sector_count,
        sector_count=sectors,
        angular_coverage_degree=angular_coverage,
        iteration_count=iteration_count,
        converged=converged,
        normalization_mode=prepared.normalization_mode,
        sensitivity_map=sensitivity_map,
        sample_scale_factor=prepared.sample_scale_factor,
        empty_cell_scan_id=prepared.empty_cell_scan_id,
        empty_cell_source_file=prepared.empty_cell_source_file,
        empty_cell_scale_factor=prepared.empty_cell_scale_factor,
        mask_provided=prepared.mask_provided,
        valid_pixel_count=int(np.count_nonzero(
            prepared.valid_pixel_mask
        )),
    )

def _as_initial_center(
        value: Optional[Sequence],
        *,
        detector_shape: tuple[int, int],
) -> tuple[float, float]:
    height, width = detector_shape
    if value is None:
        return (width - 1) / 2.0, (height - 1) / 2.0
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(
            "initial_center must contain two values in (x, y) order."
        )
    center_x = _as_finite_float("initial_center[0]", value[0])
    center_y = _as_finite_float("initial_center[1]", value[1])
    if not 0 <= center_x <= width - 1:
        raise ValueError(
            "initial_center[0] must lie inside the detector."
        )
    if not 0 <= center_y <= height - 1:
        raise ValueError(
            "initial_center[1] must lie inside the detector."
        )
    return center_x, center_y


def _as_ring_radius_range(
        value: Optional[Sequence],
        *,
        detector_shape: tuple[int, int],
        pixel_size_x_mm: float,
        pixel_size_y_mm: float,
) -> tuple[float, float]:
    height, width = detector_shape
    minimum_extent = min(
        height * pixel_size_y_mm,
        width * pixel_size_x_mm,
    )
    if value is None:
        return 0.08 * minimum_extent, 0.46 * minimum_extent
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(
            "ring_radius_range_mm must contain minimum and maximum values."
        )
    radius_min = _as_positive_float(
        "ring_radius_range_mm[0]",
        value[0],
    )
    radius_max = _as_positive_float(
        "ring_radius_range_mm[1]",
        value[1],
    )
    if radius_max <= radius_min:
        raise ValueError(
            "ring_radius_range_mm maximum must exceed its minimum."
        )
    return radius_min, radius_max


def _winsorize(
        data: np.ndarray,
        valid_pixel_mask: np.ndarray,
) -> np.ndarray:
    lower, upper = np.percentile(
        data[valid_pixel_mask],
        [0.1, 99.9],
    )
    if upper <= lower:
        return data.copy()
    return np.clip(data, lower, upper)


def _find_dominant_ring(
        data: np.ndarray,
        radius_map: np.ndarray,
        interior_mask: np.ndarray,
        *,
        radius_min_mm: float,
        radius_max_mm: float,
        radial_bin_width_mm: float,
) -> _RingPeak:
    radial_bins = np.floor(
        radius_map[interior_mask] / radial_bin_width_mm
    ).astype(np.int64)
    bin_counts = np.bincount(radial_bins)
    intensity_sum = np.bincount(
        radial_bins,
        weights=data[interior_mask],
    )
    profile = intensity_sum / np.maximum(bin_counts, 1)
    radii = (
        np.arange(len(profile), dtype=np.float64) + 0.5
    ) * radial_bin_width_mm

    smoothed = gaussian_filter1d(profile, sigma=1.2)
    slow_background = gaussian_filter1d(profile, sigma=10.0)
    peak_score = smoothed - slow_background
    sufficient_coverage = bin_counts >= max(
        8,
        int(0.15 * np.max(bin_counts)),
    )
    valid = (
        sufficient_coverage
        & (radii >= radius_min_mm)
        & (radii <= radius_max_mm)
    )
    if not np.any(valid):
        raise ValueError(
            "ring-radius search range contains no sufficiently sampled bins."
        )

    valid_indices = np.flatnonzero(valid)
    peak_index = int(
        valid_indices[np.argmax(peak_score[valid_indices])]
    )
    valid_scores = peak_score[valid]
    score_median = float(np.median(valid_scores))
    score_noise = _robust_sigma(valid_scores)
    score_noise = max(
        score_noise,
        np.finfo(np.float64).eps
        * max(1.0, float(np.max(np.abs(valid_scores)))),
    )
    signal_to_noise = (
        float(peak_score[peak_index]) - score_median
    ) / score_noise
    if signal_to_noise < 2.0:
        raise ValueError(
            "no statistically distinct diffraction ring was found in "
            "the requested radius range."
        )

    fwhm = _peak_width_mm(
        peak_score,
        peak_index,
        radial_bin_width_mm,
        relative_height=0.5,
    )
    broad_width = _peak_width_mm(
        peak_score,
        peak_index,
        radial_bin_width_mm,
        relative_height=0.7,
    )
    minimum_pixel_size = 2.0 * radial_bin_width_mm
    annulus_half_width = max(
        3.0 * minimum_pixel_size,
        min(
            12.0 * minimum_pixel_size,
            0.8 * broad_width,
        ),
    )
    return _RingPeak(
        radius_mm=float(radii[peak_index]),
        fwhm_mm=max(fwhm, radial_bin_width_mm),
        annulus_half_width_mm=annulus_half_width,
        signal_to_noise=signal_to_noise,
    )


def _peak_width_mm(
        peak_score: np.ndarray,
        peak_index: int,
        bin_width_mm: float,
        *,
        relative_height: float,
) -> float:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        width = float(
            peak_widths(
                peak_score,
                [peak_index],
                rel_height=relative_height,
            )[0][0]
        )
    if not math.isfinite(width) or width <= 0:
        width = 3.0
    return width * bin_width_mm


def _extract_sector_points(
        data: np.ndarray,
        radius_map: np.ndarray,
        x_pixel: np.ndarray,
        y_pixel: np.ndarray,
        interior_mask: np.ndarray,
        *,
        center_x_pixel: float,
        center_y_pixel: float,
        pixel_size_x_mm: float,
        pixel_size_y_mm: float,
        peak: _RingPeak,
        sector_count: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    angles = np.mod(
        np.arctan2(
            (y_pixel - center_y_pixel) * pixel_size_y_mm,
            (x_pixel - center_x_pixel) * pixel_size_x_mm,
        ),
        2.0 * math.pi,
    )
    points = []
    fit_weights = []
    valid_sector_indices = []

    for sector_index in range(sector_count):
        angle_min = 2.0 * math.pi * sector_index / sector_count
        angle_max = (
            2.0 * math.pi * (sector_index + 1) / sector_count
        )
        sector_mask = (
            interior_mask
            & (angles >= angle_min)
            & (angles < angle_max)
            & (
                np.abs(radius_map - peak.radius_mm)
                <= peak.annulus_half_width_mm
            )
        )
        values = data[sector_mask]
        sector_radii = radius_map[sector_mask]
        sector_angles = angles[sector_mask]
        if len(values) < 6:
            continue

        background_region = (
            np.abs(sector_radii - peak.radius_mm)
            >= 0.6 * peak.annulus_half_width_mm
        )
        background_values = (
            values[background_region]
            if np.count_nonzero(background_region) >= 3
            else values
        )
        background = float(np.median(background_values))
        noise = max(
            _robust_sigma(background_values),
            math.sqrt(max(abs(background), 1.0)),
        )
        signal_weights = np.maximum(
            values - background - noise,
            0.0,
        )
        signal = signal_weights > 0
        if np.count_nonzero(signal) < 2:
            continue

        selected_weights = signal_weights[signal]
        selected_radii = sector_radii[signal]
        selected_angles = sector_angles[signal]
        weight_sum = float(np.sum(selected_weights))
        peak_radius = float(
            np.sum(selected_radii * selected_weights) / weight_sum
        )
        peak_angle = math.atan2(
            float(np.sum(np.sin(selected_angles) * selected_weights)),
            float(np.sum(np.cos(selected_angles) * selected_weights)),
        )
        center_x_mm = center_x_pixel * pixel_size_x_mm
        center_y_mm = center_y_pixel * pixel_size_y_mm
        points.append((
            center_x_mm + peak_radius * math.cos(peak_angle),
            center_y_mm + peak_radius * math.sin(peak_angle),
        ))
        quality_weight = weight_sum / (
            noise * np.count_nonzero(signal)
        )
        fit_weights.append(min(max(quality_weight, 0.1), 100.0))
        valid_sector_indices.append(sector_index)

    return (
        np.asarray(points, dtype=np.float64),
        np.asarray(fit_weights, dtype=np.float64),
        np.asarray(valid_sector_indices, dtype=np.int64),
    )


def _fit_circle(
        points_mm: np.ndarray,
        weights: np.ndarray,
        sector_indices: np.ndarray,
        *,
        initial_center_x_mm: float,
        initial_center_y_mm: float,
        initial_radius_mm: float,
        annulus_half_width_mm: float,
        detector_width_mm: float,
        detector_height_mm: float,
        minimum_pixel_size_mm: float,
        minimum_valid_sector_count: int,
) -> _CircleFit:
    def residuals(
            parameters: np.ndarray,
            selected_points: np.ndarray,
            selected_weights: np.ndarray,
    ) -> np.ndarray:
        distances = np.hypot(
            selected_points[:, 0] - parameters[0],
            selected_points[:, 1] - parameters[1],
        )
        normalized_weights = (
            selected_weights / np.median(selected_weights)
        )
        return np.sqrt(normalized_weights) * (
            distances - parameters[2]
        )

    radius_min = max(
        minimum_pixel_size_mm,
        initial_radius_mm - annulus_half_width_mm,
    )
    radius_max = initial_radius_mm + annulus_half_width_mm
    lower_bounds = np.array([0.0, 0.0, radius_min])
    upper_bounds = np.array([
        detector_width_mm,
        detector_height_mm,
        radius_max,
    ])
    initial_parameters = np.array([
        initial_center_x_mm,
        initial_center_y_mm,
        initial_radius_mm,
    ])

    fit = least_squares(
        residuals,
        initial_parameters,
        args=(points_mm, weights),
        bounds=(lower_bounds, upper_bounds),
        loss="soft_l1",
        f_scale=0.25 * minimum_pixel_size_mm,
    )
    unweighted_residuals = (
        np.hypot(
            points_mm[:, 0] - fit.x[0],
            points_mm[:, 1] - fit.x[1],
        )
        - fit.x[2]
    )
    residual_median = float(np.median(unweighted_residuals))
    residual_sigma = _robust_sigma(unweighted_residuals)
    outlier_threshold = max(
        3.0 * residual_sigma,
        0.5 * minimum_pixel_size_mm,
    )
    keep = (
        np.abs(unweighted_residuals - residual_median)
        <= outlier_threshold
    )
    if (
        not np.all(keep)
        and np.count_nonzero(keep) >= minimum_valid_sector_count
    ):
        points_mm = points_mm[keep]
        weights = weights[keep]
        sector_indices = sector_indices[keep]
        fit = least_squares(
            residuals,
            fit.x,
            args=(points_mm, weights),
            bounds=(lower_bounds, upper_bounds),
            loss="soft_l1",
            f_scale=0.25 * minimum_pixel_size_mm,
        )

    return _CircleFit(
        center_x_mm=float(fit.x[0]),
        center_y_mm=float(fit.x[1]),
        radius_mm=float(fit.x[2]),
        points_mm=points_mm.copy(),
        sector_indices=sector_indices.copy(),
    )


def _validate_angular_distribution(
        sector_indices: np.ndarray,
        sector_count: int,
) -> None:
    sorted_indices = np.sort(np.unique(sector_indices))
    wrapped = np.concatenate([
        sorted_indices,
        [sorted_indices[0] + sector_count],
    ])
    largest_gap = float(np.max(np.diff(wrapped)))
    largest_gap_degree = 360.0 * largest_gap / sector_count
    if largest_gap_degree > _MAX_ALLOWED_ANGULAR_GAP_DEGREE:
        raise ValueError(
            "valid ring sectors do not cover enough azimuth for a stable "
            "beam-centre fit."
        )


def _fit_quality_and_standard_errors(
        fit: _CircleFit,
) -> tuple[float, float, float]:
    points = fit.points_mm
    delta_x = fit.center_x_mm - points[:, 0]
    delta_y = fit.center_y_mm - points[:, 1]
    distances = np.hypot(delta_x, delta_y)
    residuals = distances - fit.radius_mm
    rmse = float(np.sqrt(np.mean(residuals ** 2)))

    jacobian = np.column_stack((
        delta_x / distances,
        delta_y / distances,
        -np.ones(len(points)),
    ))
    degrees_of_freedom = len(points) - 3
    if degrees_of_freedom <= 0:
        return rmse, 0.0, 0.0
    residual_variance = float(
        np.sum(residuals ** 2) / degrees_of_freedom
    )
    covariance = (
        np.linalg.pinv(jacobian.T @ jacobian)
        * residual_variance
    )
    standard_error_x = math.sqrt(max(float(covariance[0, 0]), 0.0))
    standard_error_y = math.sqrt(max(float(covariance[1, 1]), 0.0))
    return rmse, standard_error_x, standard_error_y


def _robust_sigma(values: np.ndarray) -> float:
    values = np.asarray(values, dtype=np.float64)
    median = float(np.median(values))
    return 1.4826 * float(np.median(np.abs(values - median)))


def _as_positive_float(name: str, value: Real) -> float:
    result = _as_finite_float(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_finite_float(name: str, value: Real) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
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


def _as_optional_non_empty_string(
        name: str,
        value: Optional[str],
) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or None.")
    result = value.strip()
    if not result:
        raise ValueError(f"{name} must not be empty.")
    return result


def _as_optional_string(
        name: str,
        value: Optional[str],
) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or None.")
    return value


def _as_integer(
        name: str,
        value: int,
        *,
        minimum: int,
        maximum: Optional[int] = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be an integer.")
    result = int(value)
    if result < minimum:
        raise ValueError(f"{name} must be at least {minimum}.")
    if maximum is not None and result > maximum:
        raise ValueError(f"{name} must not exceed {maximum}.")
    return result


__all__ = [
    "DEFAULT_BEAM_CENTER_SECTOR_COUNT",
    "BeamCenterCalibrationResult",
    "calibrate_beam_center",
]
