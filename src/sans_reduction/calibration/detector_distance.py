"""Calibrate the sample-to-detector distance motor offset."""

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


SILVER_BEHENATE_D_SPACING_ANGSTROM = 58.38
# AgSt d001 reference: Nyam-Osor et al., J. Phys.: Conf. Ser. 351 (2012) 012024.
SILVER_STEARATE_D_SPACING_ANGSTROM = 48.68
_CALIBRATION_METHOD = "fixed_center_single_ring_distance_fit"


@dataclass(frozen=True)
class DetectorDistanceOffsetCalibrationResult:
    """Fixed-centre detector-distance offset calibration for one scan."""

    source_scan_id: str
    source_file: Optional[str]
    detector_shape: tuple[int, int]
    beam_center_x_pixel: float
    beam_center_y_pixel: float
    pixel_size_x_mm: float
    pixel_size_y_mm: float
    wavelength_angstrom: float
    reference_d_spacing_angstrom: float
    ring_order: int
    scattering_angle_degree: float
    detector_motor_position_mm: float
    ring_radius_mm: float
    ring_radius_standard_error_mm: float
    ring_fwhm_mm: float
    peak_signal_to_noise: float
    profile_fit_rmse: float
    sample_detector_distance_mm: float
    detector_distance_offset_mm: float
    offset_standard_error_mm: float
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
        finite_fields = (
            "beam_center_x_pixel",
            "beam_center_y_pixel",
            "detector_motor_position_mm",
            "detector_distance_offset_mm",
        )
        positive_fields = (
            "pixel_size_x_mm",
            "pixel_size_y_mm",
            "wavelength_angstrom",
            "reference_d_spacing_angstrom",
            "scattering_angle_degree",
            "ring_radius_mm",
            "ring_fwhm_mm",
            "sample_detector_distance_mm",
        )
        non_negative_fields = (
            "ring_radius_standard_error_mm",
            "peak_signal_to_noise",
            "profile_fit_rmse",
            "offset_standard_error_mm",
        )
        for name in finite_fields:
            object.__setattr__(
                self,
                name,
                _as_finite_float(name, getattr(self, name)),
            )
        for name in positive_fields:
            object.__setattr__(
                self,
                name,
                _as_positive_float(name, getattr(self, name)),
            )
        if self.scattering_angle_degree >= 90.0:
            raise ValueError(
                "scattering_angle_degree must be less than 90."
            )
        for name in non_negative_fields:
            value = _as_finite_float(name, getattr(self, name))
            if value < 0:
                raise ValueError(f"{name} must be non-negative.")
            object.__setattr__(self, name, value)
        ring_order = _as_positive_integer("ring_order", self.ring_order)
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
            else _as_positive_integer(
                "valid_pixel_count",
                self.valid_pixel_count,
            )
        )
        if valid_pixel_count > total_pixel_count:
            raise ValueError(
                "valid_pixel_count must not exceed the detector pixel "
                "count."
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
        object.__setattr__(self, "ring_order", ring_order)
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
        """Return a stable, YAML-safe administrator calibration report."""

        return {
            "format": "carr-sans-detector-distance-offset-calibration",
            "format_version": 3 if self.sensitivity_map is not None else 2,
            "method": self.method,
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
            "beam_center": {
                "x_pixel": self.beam_center_x_pixel,
                "y_pixel": self.beam_center_y_pixel,
                "fitted_during_distance_calibration": False,
            },
            "detector": {
                "shape": list(self.detector_shape),
                "pixel_size_x_mm": self.pixel_size_x_mm,
                "pixel_size_y_mm": self.pixel_size_y_mm,
            },
            "reference": {
                "material": "silver_behenate",
                "d_spacing_angstrom": (
                    self.reference_d_spacing_angstrom
                ),
                "ring_order": self.ring_order,
                "wavelength_angstrom": self.wavelength_angstrom,
                "scattering_angle_degree": (
                    self.scattering_angle_degree
                ),
            },
            "ring_fit": {
                "radius_mm": self.ring_radius_mm,
                "radius_standard_error_mm": (
                    self.ring_radius_standard_error_mm
                ),
                "fwhm_mm": self.ring_fwhm_mm,
                "peak_signal_to_noise": self.peak_signal_to_noise,
                "profile_fit_rmse": self.profile_fit_rmse,
            },
            "calibration": {
                "detector_motor_position_mm": (
                    self.detector_motor_position_mm
                ),
                "sample_detector_distance_mm": (
                    self.sample_detector_distance_mm
                ),
                "detector_distance_offset_mm": (
                    self.detector_distance_offset_mm
                ),
                "statistical_standard_error_mm": (
                    self.offset_standard_error_mm
                ),
                "uncertainty_scope": (
                    "ring-fit statistics only; motor-position, "
                    "wavelength, d-spacing, and pixel-size systematics "
                    "are not included"
                ),
            },
        }


@dataclass(frozen=True)
class _RingRadiusFit:
    radius_mm: float
    radius_standard_error_mm: float
    fwhm_mm: float
    signal_to_noise: float
    profile_fit_rmse: float


def calibrate_detector_distance_offset(
        scan: Scan,
        *,
        beam_center: Sequence,
        wavelength_angstrom: Real,
        pixel_size_x_mm: Real = 5.0,
        pixel_size_y_mm: Real = 5.0,
        empty_cell_scattering: Optional[Scan] = None,
        normalization_mode: str = "none",
        valid_pixel_mask: Optional[np.ndarray] = None,
        sensitivity_map: Optional[SensitivityMap] = None,
        reference_d_spacing_angstrom: Real = (
            SILVER_BEHENATE_D_SPACING_ANGSTROM
        ),
        ring_order: int = 1,
        ring_radius_range_mm: Optional[Sequence] = None,
        border_pixels: int = 2,
) -> DetectorDistanceOffsetCalibrationResult:
    """Calibrate one scan's distance offset at its fixed beam centre.

    Optional empty-cell data is independently normalized and subtracted before
    fitting.  Only pixels selected by ``valid_pixel_mask`` contribute to the
    radial profile and reference-ring fit.
    """

    prepared = prepare_calibration_data(
        scan,
        empty_cell_scattering=empty_cell_scattering,
        normalization_mode=normalization_mode,
        valid_pixel_mask=valid_pixel_mask,
        sensitivity_map=sensitivity_map,
    )
    data = prepared.intensity
    detector_shape = data.shape
    center_x, center_y = _as_beam_center(
        beam_center,
        detector_shape=detector_shape,
    )
    wavelength = _as_positive_float(
        "wavelength_angstrom",
        wavelength_angstrom,
    )
    pixel_size_x = _as_positive_float(
        "pixel_size_x_mm",
        pixel_size_x_mm,
    )
    pixel_size_y = _as_positive_float(
        "pixel_size_y_mm",
        pixel_size_y_mm,
    )
    d_spacing = _as_positive_float(
        "reference_d_spacing_angstrom",
        reference_d_spacing_angstrom,
    )
    order = _as_positive_integer("ring_order", ring_order)
    border = _as_non_negative_integer("border_pixels", border_pixels)
    bragg_argument = order * wavelength / (2.0 * d_spacing)
    if bragg_argument >= 1.0:
        raise ValueError(
            "ring_order, wavelength, and d-spacing do not permit a "
            "real Bragg scattering angle."
        )
    scattering_angle = 2.0 * math.asin(bragg_argument)
    if scattering_angle >= math.pi / 2.0:
        raise ValueError(
            "ring_order, wavelength, and d-spacing must produce a "
            "forward-detector scattering angle below 90 degrees."
        )
    distance_per_radius = 1.0 / math.tan(scattering_angle)

    motor_position = _detector_motor_position(scan)
    radius_fit = _fit_ring_radius(
        data,
        beam_center_x_pixel=center_x,
        beam_center_y_pixel=center_y,
        pixel_size_x_mm=pixel_size_x,
        pixel_size_y_mm=pixel_size_y,
        ring_radius_range_mm=ring_radius_range_mm,
        border_pixels=border,
        valid_pixel_mask=prepared.valid_pixel_mask,
    )
    detector_distance = (
        radius_fit.radius_mm * distance_per_radius
    )
    distance_standard_error = (
        radius_fit.radius_standard_error_mm
        * distance_per_radius
    )
    return DetectorDistanceOffsetCalibrationResult(
        source_scan_id=scan.scan_id,
        source_file=scan.source_file,
        detector_shape=detector_shape,
        beam_center_x_pixel=center_x,
        beam_center_y_pixel=center_y,
        pixel_size_x_mm=pixel_size_x,
        pixel_size_y_mm=pixel_size_y,
        wavelength_angstrom=wavelength,
        reference_d_spacing_angstrom=d_spacing,
        ring_order=order,
        scattering_angle_degree=math.degrees(scattering_angle),
        detector_motor_position_mm=motor_position,
        ring_radius_mm=radius_fit.radius_mm,
        ring_radius_standard_error_mm=(
            radius_fit.radius_standard_error_mm
        ),
        ring_fwhm_mm=radius_fit.fwhm_mm,
        peak_signal_to_noise=radius_fit.signal_to_noise,
        profile_fit_rmse=radius_fit.profile_fit_rmse,
        sample_detector_distance_mm=detector_distance,
        detector_distance_offset_mm=(
            detector_distance - motor_position
        ),
        offset_standard_error_mm=distance_standard_error,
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


def _fit_ring_radius(
        data: np.ndarray,
        *,
        beam_center_x_pixel: float,
        beam_center_y_pixel: float,
        pixel_size_x_mm: float,
        pixel_size_y_mm: float,
        ring_radius_range_mm: Optional[Sequence],
        border_pixels: int,
        valid_pixel_mask: np.ndarray,
) -> _RingRadiusFit:
    height, width = data.shape
    if (
        height - 2 * border_pixels < 8
        or width - 2 * border_pixels < 8
    ):
        raise ValueError(
            "border_pixels leaves too little detector area for calibration."
        )

    radius_min, radius_max = _as_ring_radius_range(
        ring_radius_range_mm,
        detector_shape=data.shape,
        pixel_size_x_mm=pixel_size_x_mm,
        pixel_size_y_mm=pixel_size_y_mm,
    )
    y_pixel, x_pixel = np.indices(data.shape, dtype=np.float64)
    radius_map = np.hypot(
        (x_pixel - beam_center_x_pixel) * pixel_size_x_mm,
        (y_pixel - beam_center_y_pixel) * pixel_size_y_mm,
    )
    interior = (
        (x_pixel >= border_pixels)
        & (x_pixel < width - border_pixels)
        & (y_pixel >= border_pixels)
        & (y_pixel < height - border_pixels)
        & valid_pixel_mask
    )
    if np.count_nonzero(interior) < 64:
        raise ValueError(
            "valid_pixel_mask leaves too little detector area for "
            "distance calibration."
        )
    clipped_data = _winsorize(data, interior)
    valid_clipped_data = clipped_data[interior]
    if np.ptp(valid_clipped_data) <= (
        np.finfo(np.float64).eps
        * max(1.0, float(np.max(np.abs(valid_clipped_data))))
    ):
        raise ValueError(
            "no statistically distinct diffraction peak was found."
        )

    minimum_pixel_size = min(pixel_size_x_mm, pixel_size_y_mm)
    radial_bin_width = minimum_pixel_size / 5.0
    radial_bins = np.floor(
        radius_map[interior] / radial_bin_width
    ).astype(np.int64)
    bin_counts = np.bincount(radial_bins)
    intensity_sum = np.bincount(
        radial_bins,
        weights=clipped_data[interior],
    )
    profile = intensity_sum / np.maximum(bin_counts, 1)
    radii = (
        np.arange(len(profile), dtype=np.float64) + 0.5
    ) * radial_bin_width

    smoothed = gaussian_filter1d(profile, sigma=2.0)
    slow_background = gaussian_filter1d(
        profile,
        sigma=max(10.0, 5.0 * minimum_pixel_size / radial_bin_width),
    )
    peak_score = smoothed - slow_background
    valid = (
        (bin_counts >= max(8, int(0.1 * np.max(bin_counts))))
        & (radii >= radius_min)
        & (radii <= radius_max)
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
    score_noise = max(
        _robust_sigma(valid_scores),
        np.finfo(np.float64).eps
        * max(1.0, float(np.max(np.abs(valid_scores)))),
    )
    initial_signal_to_noise = (
        float(peak_score[peak_index]) - score_median
    ) / score_noise
    if initial_signal_to_noise < 3.0:
        raise ValueError(
            "no statistically distinct diffraction peak was found in "
            "the requested radius range."
        )

    initial_fwhm = _peak_width_mm(
        peak_score,
        peak_index,
        radial_bin_width,
    )
    initial_radius = float(radii[peak_index])
    fit_window = max(
        4.0 * minimum_pixel_size,
        min(
            20.0 * minimum_pixel_size,
            3.0 * initial_fwhm,
        ),
    )
    local = (
        valid
        & (np.abs(radii - initial_radius) <= fit_window)
    )
    local_radii = radii[local]
    local_intensity = profile[local]
    local_counts = bin_counts[local].astype(np.float64)
    if len(local_radii) < 12:
        raise ValueError(
            "too few radial-profile bins are available for peak fitting."
        )

    background_initial = float(np.median(local_intensity))
    amplitude_initial = max(
        float(peak_score[peak_index]),
        float(
            np.percentile(local_intensity, 95)
            - np.percentile(local_intensity, 20)
        ),
    )
    sigma_initial = max(
        initial_fwhm / 2.354820045,
        radial_bin_width,
    )

    def model(parameters: np.ndarray) -> np.ndarray:
        background, slope, amplitude, center, sigma = parameters
        return (
            background
            + slope * (local_radii - initial_radius)
            + amplitude
            * np.exp(
                -0.5 * ((local_radii - center) / sigma) ** 2
            )
        )

    weights = np.sqrt(local_counts / np.max(local_counts))

    def residuals(parameters: np.ndarray) -> np.ndarray:
        return weights * (model(parameters) - local_intensity)

    center_tolerance = max(initial_fwhm, 2.0 * minimum_pixel_size)
    lower_bounds = np.array([
        -np.inf,
        -np.inf,
        0.0,
        initial_radius - center_tolerance,
        0.5 * radial_bin_width,
    ])
    upper_bounds = np.array([
        np.inf,
        np.inf,
        np.inf,
        initial_radius + center_tolerance,
        max(2.0 * initial_fwhm, 2.0 * minimum_pixel_size),
    ])
    initial_parameters = np.array([
        background_initial,
        0.0,
        amplitude_initial,
        initial_radius,
        sigma_initial,
    ])
    fit = least_squares(
        residuals,
        initial_parameters,
        bounds=(lower_bounds, upper_bounds),
        loss="soft_l1",
        f_scale=max(
            _robust_sigma(local_intensity),
            math.sqrt(max(abs(background_initial), 1.0)),
        ),
    )
    if not fit.success or not np.all(np.isfinite(fit.x)):
        raise ValueError(
            "diffraction peak fitting did not converge to a finite result."
        )
    fitted_profile = model(fit.x)
    profile_rmse = float(np.sqrt(np.mean(
        (fitted_profile - local_intensity) ** 2
    )))
    fitted_background = (
        fit.x[0] + fit.x[1] * (fit.x[3] - initial_radius)
    )
    fit_noise = max(
        _robust_sigma(local_intensity - fitted_profile),
        np.finfo(np.float64).eps,
    )
    signal_to_noise = float(
        fit.x[2] / max(fit_noise, math.sqrt(max(
            abs(fitted_background),
            1.0,
        )))
    )
    if signal_to_noise < 3.0:
        raise ValueError(
            "fitted diffraction peak does not have sufficient "
            "signal-to-noise."
        )

    radius_standard_error = _parameter_standard_error(
        fit,
        parameter_index=3,
        observation_count=len(local_radii),
    )
    return _RingRadiusFit(
        radius_mm=float(fit.x[3]),
        radius_standard_error_mm=radius_standard_error,
        fwhm_mm=float(2.354820045 * fit.x[4]),
        signal_to_noise=signal_to_noise,
        profile_fit_rmse=profile_rmse,
    )


def _parameter_standard_error(
        fit,
        *,
        parameter_index: int,
        observation_count: int,
) -> float:
    degrees_of_freedom = observation_count - len(fit.x)
    if degrees_of_freedom <= 0:
        return 0.0
    residual_variance = float(
        2.0 * fit.cost / degrees_of_freedom
    )
    covariance = np.linalg.pinv(fit.jac.T @ fit.jac) * residual_variance
    return math.sqrt(max(
        float(covariance[parameter_index, parameter_index]),
        0.0,
    ))


def _detector_motor_position(scan: Scan) -> float:
    positions = scan.motor_positions
    if (
        not isinstance(positions, tuple)
        or len(positions) != 2
        or isinstance(positions[0], bool)
        or not isinstance(positions[0], Integral)
    ):
        raise ValueError(
            "each distance-calibration scan must provide two integer "
            "motor positions."
        )
    return float(positions[0])


def _as_beam_center(
        value: Sequence,
        *,
        detector_shape: tuple[int, int],
) -> tuple[float, float]:
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(
            "beam_center must contain two values in (x, y) order."
        )
    center_x = _as_finite_float("beam_center[0]", value[0])
    center_y = _as_finite_float("beam_center[1]", value[1])
    height, width = detector_shape
    if not 0 <= center_x <= width - 1:
        raise ValueError("beam_center[0] must lie inside the detector.")
    if not 0 <= center_y <= height - 1:
        raise ValueError("beam_center[1] must lie inside the detector.")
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


def _peak_width_mm(
        peak_score: np.ndarray,
        peak_index: int,
        radial_bin_width_mm: float,
) -> float:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        width = float(
            peak_widths(
                peak_score,
                [peak_index],
                rel_height=0.5,
            )[0][0]
        )
    if not math.isfinite(width) or width <= 0:
        width = 3.0
    return width * radial_bin_width_mm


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


__all__ = [
    "SILVER_BEHENATE_D_SPACING_ANGSTROM",
    "SILVER_STEARATE_D_SPACING_ANGSTROM",
    "DetectorDistanceOffsetCalibrationResult",
    "calibrate_detector_distance_offset",
]
