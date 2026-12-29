"""Orchestrate the current simplified SANS reduction workflow."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import logging
import math
from typing import Any, Optional

import numpy as np

from sans_reduction.models import Scan

from .absolute_calibration import (
    AbsoluteCalibrationResult,
    ResolvedAbsoluteCalibration,
)
from .beamstop_mask import BeamstopMaskResult, detect_beamstop_mask
from .config import ReductionConfig
from .normalization import NormalizationResult, normalize_scan_counts
from .q_mapping import calculate_q_map
from .q_range import (
    ResolvedQRange,
    create_q_bin_edges,
    resolve_q_range,
)
from .radial_average import radial_average
from .result import ReductionInputs, ReductionResult, ScanSnapshot
from .sensitivity_correction import SensitivityMap
from .solid_angle_correction import (
    SolidAngleCorrectionResult,
    apply_solid_angle_correction,
)
from .transmission_correction import (
    TransmissionCorrectionResult,
    apply_transmission_correction,
    calculate_exit_path_exponent_map,
)
from .thickness_correction import (
    ThicknessCorrectionResult,
    apply_thickness_correction,
)


logger = logging.getLogger(__name__)

_BEIJING_TIMEZONE = timezone(timedelta(hours=8))

SIMPLIFIED_PIPELINE_VERSION = 13

_UNSUPPORTED_CORRECTION_FLAGS = (
    "subtract_blocked_beam",
    "subtract_dark_current",
)


def reduce_scan(
        inputs: ReductionInputs,
        config: ReductionConfig,
        *,
        metadata: Optional[Mapping[str, Any]] = None,
        absolute_calibration: Optional[ResolvedAbsoluteCalibration] = None,
) -> ReductionResult:
    """Reduce sample scattering and return a complete immutable result.

    This entry point initializes independent pixel variance with the raw
    non-negative counts (a Poisson model), optionally corrects detector
    efficiency on each scattering scan, then applies the configured
    monitor/time/none normalization, optionally detects the beamstop shadow,
    calculates the detector q-map, resolves q-bin edges, and performs
    optionally masked unweighted radial averaging.

    Relative solid-angle correction is always applied independently to
    normalized sample and empty-cell data.  Each pixel is scaled by the
    ratio of the on-axis reference solid angle to its own solid angle, so
    intensity units are preserved.  Transmission correction is then
    optionally applied to each scan before empty-cell subtraction, scaling
    every pixel by ``T**-exponent`` with the flat-sample exit-path exponent
    ``(1 + sec(2theta)) / 2``.  Each
    transmission carries a relative standard uncertainty that is propagated
    at bin level: as one independent correlated component per scan when an
    empty cell is subtracted, and combined with the monitor term otherwise.
    Optional sample-thickness normalization uses millimetres after
    subtraction. Fixed, sensitivity and beamstop masks are
    combined before q-range resolution.  The final valid-pixel mask affects
    q coverage and radial averaging without modifying detector arrays.
    Absolute calibration is applied last from the incident-beam measurement
    resolved by the workflow, adding its effective scale uncertainty as a
    further correlated component.
    """

    _validate_inputs(inputs, config, metadata)
    if config.apply_absolute_calibration:
        if not isinstance(
            absolute_calibration,
            ResolvedAbsoluteCalibration,
        ):
            raise TypeError(
                "enabled absolute calibration requires a resolved "
                "AbsoluteCalibration."
            )
    elif absolute_calibration is not None:
        raise ValueError(
            "absolute_calibration may only be supplied when "
            "apply_absolute_calibration is enabled."
        )
    _validate_reference_inputs(inputs, config)
    _reject_unsupported_corrections(config)
    scan = inputs.sample_scattering
    mask_provided = inputs.valid_pixel_mask is not None or inputs.sensitivity_map is not None
    configured_valid_pixel_mask = (
        np.ones(scan.detector_shape, dtype=np.bool_)
        if inputs.valid_pixel_mask is None
        else inputs.valid_pixel_mask.copy()
    )
    sensitivity_map = inputs.sensitivity_map
    if config.apply_sensitivity != (sensitivity_map is not None):
        raise ValueError(
            "sensitivity_map must be provided exactly when apply_sensitivity is enabled."
        )
    if absolute_calibration is not None:
        direct_map = absolute_calibration.sensitivity_map
        if (direct_map is None) != (sensitivity_map is None) or (
            direct_map is not None and not np.array_equal(
                direct_map.coefficients, sensitivity_map.coefficients, equal_nan=True,
            )
        ):
            raise ValueError("I0 and scattering must use the same sensitivity map.")
    valid_pixel_mask = (
        configured_valid_pixel_mask.copy()
        if sensitivity_map is None
        else sensitivity_map.combine_mask(configured_valid_pixel_mask)
    )
    logger.debug(
        "Simplified reduction started: scan_id=%s detector_shape=%s "
        "normalization=%s",
        scan.scan_id,
        scan.detector_shape,
        config.normalization_mode,
    )

    raw_counts = _as_poisson_counts(scan.detector_data)
    raw_variance = raw_counts.copy()
    sensitivity_correction, normalized = normalize_scan_counts(
        raw_counts,
        sensitivity_map=sensitivity_map,
        normalization_mode=config.normalization_mode,
        monitor_counts=scan.monitor_counts,
        count_time_seconds=scan.count_time,
    )
    logger.debug(
        "Detector normalization completed: mode=%s scale_factor=%.12g "
        "intensity_unit=%s",
        normalized.mode,
        normalized.scale_factor,
        normalized.intensity_unit,
    )

    solid_angle_correction = apply_solid_angle_correction(
        normalized.intensity,
        normalized.variance,
        config=config,
        intensity_unit=normalized.intensity_unit,
    )
    logger.debug(
        "Sample relative solid-angle correction completed: "
        "reference_solid_angle_sr=%.12g "
        "correction_factor_min=%.12g correction_factor_max=%.12g "
        "intensity_unit=%s",
        solid_angle_correction.reference_solid_angle_sr,
        float(np.min(solid_angle_correction.relative_correction_factor)),
        float(np.max(solid_angle_correction.relative_correction_factor)),
        solid_angle_correction.intensity_unit,
    )

    transmission_correction = None
    working_sample_intensity = solid_angle_correction.intensity
    working_sample_variance = solid_angle_correction.variance
    exit_path_exponents = calculate_exit_path_exponent_map(
        scan.detector_shape,
        config,
    )
    if config.apply_transmission:
        transmission_correction = apply_transmission_correction(
            working_sample_intensity,
            working_sample_variance,
            transmission=config.sample_transmission,
            exponent_map=exit_path_exponents,
            relative_scale_uncertainty=(
                config.sample_transmission_relative_uncertainty
            ),
        )
        working_sample_intensity = transmission_correction.intensity
        working_sample_variance = transmission_correction.variance
        logger.debug(
            "Sample transmission correction completed: "
            "transmission=%.12g correction_factor=%.12g "
            "correction_factor_min=%.12g correction_factor_max=%.12g",
            transmission_correction.transmission,
            transmission_correction.correction_factor,
            transmission_correction.correction_factor_min,
            transmission_correction.correction_factor_max,
        )

    empty_cell_sensitivity_correction = None
    empty_cell_normalization = None
    empty_cell_solid_angle_correction = None
    empty_cell_transmission_correction = None
    reduced_intensity = working_sample_intensity
    reduced_variance = working_sample_variance
    scale_uncertainty_components = None
    relative_scale_uncertainty = (
        normalized.relative_scale_uncertainty
    )
    if transmission_correction is not None:
        relative_scale_uncertainty = float(math.hypot(
            relative_scale_uncertainty,
            transmission_correction.relative_scale_uncertainty,
        ))
    if config.subtract_empty_cell:
        empty_cell_scan = inputs.empty_cell_scattering
        empty_cell_counts = _as_poisson_counts(
            empty_cell_scan.detector_data,
            name="empty_cell_scattering.detector_data",
        )
        (
            empty_cell_sensitivity_correction,
            empty_cell_normalization,
        ) = normalize_scan_counts(
            empty_cell_counts,
            sensitivity_map=sensitivity_map,
            normalization_mode=config.normalization_mode,
            monitor_counts=empty_cell_scan.monitor_counts,
            count_time_seconds=empty_cell_scan.count_time,
        )
        working_empty_cell_intensity = empty_cell_normalization.intensity
        working_empty_cell_variance = empty_cell_normalization.variance
        empty_cell_solid_angle_correction = apply_solid_angle_correction(
            working_empty_cell_intensity,
            working_empty_cell_variance,
            config=config,
            intensity_unit=empty_cell_normalization.intensity_unit,
        )
        working_empty_cell_intensity = (
            empty_cell_solid_angle_correction.intensity
        )
        working_empty_cell_variance = (
            empty_cell_solid_angle_correction.variance
        )
        if config.apply_transmission:
            empty_cell_transmission_correction = (
                apply_transmission_correction(
                    working_empty_cell_intensity,
                    working_empty_cell_variance,
                    transmission=config.empty_cell_transmission,
                    exponent_map=exit_path_exponents,
                    relative_scale_uncertainty=(
                        config.empty_cell_transmission_relative_uncertainty
                    ),
                )
            )
            working_empty_cell_intensity = (
                empty_cell_transmission_correction.intensity
            )
            working_empty_cell_variance = (
                empty_cell_transmission_correction.variance
            )
            logger.debug(
                "Empty-cell transmission correction completed: "
                "transmission=%.12g correction_factor=%.12g",
                empty_cell_transmission_correction.transmission,
                empty_cell_transmission_correction.correction_factor,
            )

        (
            reduced_intensity,
            reduced_variance,
        ) = _subtract_independent_signals(
            working_sample_intensity,
            working_sample_variance,
            working_empty_cell_intensity,
            working_empty_cell_variance,
        )
        relative_scale_uncertainty = 0.0
        scale_uncertainty_components = {
            "sample_scattering": (
                working_sample_intensity,
                normalized.relative_scale_uncertainty,
            ),
            "empty_cell_scattering": (
                -working_empty_cell_intensity,
                empty_cell_normalization.relative_scale_uncertainty,
            ),
        }
        if transmission_correction is not None:
            scale_uncertainty_components["sample_transmission"] = (
                working_sample_intensity,
                transmission_correction.relative_scale_uncertainty,
            )
        if empty_cell_transmission_correction is not None:
            scale_uncertainty_components["empty_cell_transmission"] = (
                -working_empty_cell_intensity,
                empty_cell_transmission_correction
                .relative_scale_uncertainty,
            )
        logger.debug(
            "Empty-cell subtraction completed: sample=%s empty_cell=%s "
            "sample_scale=%.12g empty_cell_scale=%.12g",
            scan.scan_id,
            empty_cell_scan.scan_id,
            normalized.scale_factor,
            empty_cell_normalization.scale_factor,
        )

    thickness_correction = None
    output_intensity_unit = solid_angle_correction.intensity_unit
    if config.apply_thickness:
        thickness_correction = apply_thickness_correction(
            reduced_intensity,
            reduced_variance,
            sample_thickness_mm=config.sample_thickness_mm,
            intensity_unit=output_intensity_unit,
        )
        reduced_intensity = thickness_correction.intensity
        reduced_variance = thickness_correction.variance
        output_intensity_unit = thickness_correction.intensity_unit
        if scale_uncertainty_components is not None:
            factor = thickness_correction.correction_factor_per_mm
            scale_uncertainty_components = {
                name: (values * factor, relative_uncertainty)
                for name, (values, relative_uncertainty)
                in scale_uncertainty_components.items()
            }
        logger.debug(
            "Sample thickness normalization completed: "
            "sample_thickness_mm=%.12g correction_factor_per_mm=%.12g",
            thickness_correction.sample_thickness_mm,
            thickness_correction.correction_factor_per_mm,
        )

    beamstop_detection = None
    if config.auto_mask_beamstop:
        beamstop_detection = detect_beamstop_mask(
            reduced_intensity,
            reduced_variance,
            beam_center_x_pixel=config.beam_center_x_pixel,
            beam_center_y_pixel=config.beam_center_y_pixel,
            configured_valid_pixel_mask=valid_pixel_mask,
        )
        valid_pixel_mask &= ~beamstop_detection.beamstop_mask
        if not np.any(valid_pixel_mask):
            raise ValueError(
                "beamstop shadow mask excludes every detector pixel."
            )
        logger.debug(
            "Automatic beamstop mask detected: pixels=%d "
            "radius_pixels=%.6g contrast_sigma=%.6g",
            beamstop_detection.masked_pixel_count,
            beamstop_detection.detected_radius_pixels,
            beamstop_detection.contrast_sigma,
        )

    q_map = calculate_q_map(raw_counts.shape, config)
    logger.debug(
        "Detector q-map calculated: q_min=%.12g q_max=%.12g",
        float(np.min(q_map)),
        float(np.max(q_map)),
    )
    q_range = resolve_q_range(q_map, config, valid_pixel_mask)
    logger.debug(
        "Q range resolved: q_min=%.12g (%s) q_max=%.12g (%s)",
        q_range.q_min_inv_angstrom,
        q_range.q_min_source,
        q_range.q_max_inv_angstrom,
        q_range.q_max_source,
    )
    q_bin_edges = create_q_bin_edges(q_range, config)
    logger.debug(
        "Q-bin edges created: binning=%s bins=%d",
        config.q_binning,
        config.q_bin_count,
    )
    absolute_calibration_result = None
    if config.apply_absolute_calibration:
        absolute_calibration_result = absolute_calibration.apply(
            reduced_intensity,
            reduced_variance,
            input_intensity_unit=output_intensity_unit,
        )

    if absolute_calibration_result is not None:
        scale_factor = absolute_calibration_result.scale_factor
        reduced_intensity = absolute_calibration_result.intensity
        reduced_variance = absolute_calibration_result.variance
        output_intensity_unit = absolute_calibration_result.intensity_unit
        if scale_uncertainty_components is not None:
            scale_uncertainty_components = {
                name: (values * scale_factor, relative_uncertainty)
                for name, (values, relative_uncertainty)
                in scale_uncertainty_components.items()
            }
        relative_scale_uncertainty = float(math.hypot(
            relative_scale_uncertainty,
            absolute_calibration_result.relative_scale_uncertainty,
        ))
        logger.debug(
            "Absolute calibration completed: method=%s scale_factor=%.12g "
            "intensity_unit=%s",
            absolute_calibration_result.method,
            absolute_calibration_result.scale_factor,
            output_intensity_unit,
        )

    result_metadata = _build_metadata(
        scan=scan,
        config=config,
        normalized=normalized,
        solid_angle_correction=solid_angle_correction,
        transmission_correction=transmission_correction,
        empty_cell_normalization=empty_cell_normalization,
        empty_cell_solid_angle_correction=(
            empty_cell_solid_angle_correction
        ),
        empty_cell_transmission_correction=(
            empty_cell_transmission_correction
        ),
        sensitivity_map=sensitivity_map,
        thickness_correction=thickness_correction,
        absolute_calibration_result=absolute_calibration_result,
        empty_cell_scan_id=(
            None
            if inputs.empty_cell_scattering is None
            else inputs.empty_cell_scattering.scan_id
        ),
        q_range=q_range,
        q_bin_edges=q_bin_edges,
        configured_valid_pixel_mask=configured_valid_pixel_mask,
        valid_pixel_mask=valid_pixel_mask,
        mask_provided=mask_provided,
        beamstop_detection=beamstop_detection,
        metadata=metadata,
    )

    curve = radial_average(
        reduced_intensity,
        reduced_variance,
        q_map,
        q_bin_edges,
        source_scan_id=scan.scan_id,
        intensity_unit=output_intensity_unit,
        valid_pixel_mask=valid_pixel_mask,
        corrections_applied=True,
        absolute_calibrated=absolute_calibration_result is not None,
        relative_scale_uncertainty=relative_scale_uncertainty,
        scale_uncertainty_components=scale_uncertainty_components,
        metadata=result_metadata,
    )
    completed_at = datetime.now(_BEIJING_TIMEZONE).replace(microsecond=0)
    result = ReductionResult(
        sample_scan=ScanSnapshot.from_scan(scan),
        empty_cell_scan=(
            None
            if inputs.empty_cell_scattering is None
            else ScanSnapshot.from_scan(inputs.empty_cell_scattering)
        ),
        blocked_beam_scan=None,
        configured_valid_pixel_mask=configured_valid_pixel_mask,
        valid_pixel_mask=valid_pixel_mask,
        beamstop_detection=beamstop_detection,
        config=config,
        raw_counts=raw_counts,
        raw_variance=raw_variance,
        sensitivity_correction=sensitivity_correction,
        empty_cell_sensitivity_correction=empty_cell_sensitivity_correction,
        normalization=normalized,
        solid_angle_correction=solid_angle_correction,
        transmission_correction=transmission_correction,
        empty_cell_normalization=empty_cell_normalization,
        empty_cell_solid_angle_correction=(
            empty_cell_solid_angle_correction
        ),
        empty_cell_transmission_correction=(
            empty_cell_transmission_correction
        ),
        thickness_correction=thickness_correction,
        absolute_calibration=absolute_calibration_result,
        reduced_intensity=reduced_intensity,
        reduced_variance=reduced_variance,
        q_map=q_map,
        q_range=q_range,
        q_bin_edges=q_bin_edges,
        iq_curve=curve,
        title=f"{scan.scan_id} I(Q)",
        completed_at=completed_at,
        provenance=result_metadata,
    )
    logger.debug(
        "Simplified reduction completed: scan_id=%s output_bins=%d",
        scan.scan_id,
        len(curve),
    )
    return result


def _validate_inputs(
        inputs: ReductionInputs,
        config: ReductionConfig,
        metadata: Optional[Mapping[str, Any]],
) -> None:
    """Validate public pipeline inputs before any calculation starts."""

    if not isinstance(inputs, ReductionInputs):
        raise TypeError("inputs must be a ReductionInputs object.")
    if not isinstance(config, ReductionConfig):
        raise TypeError("config must be a ReductionConfig.")
    if metadata is not None and not isinstance(metadata, Mapping):
        raise TypeError("metadata must be a mapping or None.")
    scan = inputs.sample_scattering
    _validate_scan(scan, name="sample_scattering")

    if inputs.empty_cell_scattering is not None:
        _validate_scan(
            inputs.empty_cell_scattering,
            name="empty_cell_scattering",
        )
    if inputs.blocked_beam is not None:
        _validate_scan(inputs.blocked_beam, name="blocked_beam")


def _validate_scan(scan: Scan, *, name: str) -> None:
    """Validate one scan used by the public pipeline."""

    if not isinstance(scan.scan_id, str):
        raise TypeError(f"{name}.scan_id must be a string.")
    if not scan.scan_id.strip():
        raise ValueError(f"{name}.scan_id must not be empty.")
    if not isinstance(scan.detector_data, np.ndarray):
        raise TypeError(f"{name}.detector_data must be a numpy array.")

    scan.validate()


def _validate_reference_inputs(
        inputs: ReductionInputs,
        config: ReductionConfig,
) -> None:
    """Require explicit empty-cell intent and reject blocked-beam input."""

    if inputs.blocked_beam is not None:
        raise NotImplementedError(
            "blocked-beam subtraction is not implemented for supplied "
            "input: blocked_beam."
        )
    empty_cell = inputs.empty_cell_scattering
    if config.subtract_empty_cell and empty_cell is None:
        raise ValueError(
            "empty_cell_scattering is required when "
            "subtract_empty_cell is enabled."
        )
    if not config.subtract_empty_cell and empty_cell is not None:
        raise ValueError(
            "empty_cell_scattering was provided but subtract_empty_cell "
            "is disabled."
        )
    if (
        empty_cell is not None
        and empty_cell.detector_shape
        != inputs.sample_scattering.detector_shape
    ):
        raise ValueError(
            "sample and empty-cell detector shapes must match."
        )
    sample_motor_positions = inputs.sample_scattering.motor_positions
    empty_cell_motor_positions = (
        None if empty_cell is None else empty_cell.motor_positions
    )
    if (
        empty_cell is not None
        and sample_motor_positions is not None
        and empty_cell_motor_positions is not None
        and empty_cell_motor_positions[0] != sample_motor_positions[0]
    ):
        raise ValueError(
            "sample and empty-cell detector motor positions must match "
            "for a shared solid-angle map."
        )


def _as_poisson_counts(
        detector_data: np.ndarray,
        *,
        name: str = "scan.detector_data",
) -> np.ndarray:
    """Return finite, non-negative float64 counts for Poisson variance."""

    if detector_data.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if not np.issubdtype(
            detector_data.dtype, np.number
    ) or np.issubdtype(detector_data.dtype, np.complexfloating):
        raise TypeError(
            f"{name} must contain real numeric counts."
        )

    counts = np.asarray(detector_data, dtype=np.float64).copy()
    if not np.all(np.isfinite(counts)):
        raise ValueError(
            f"{name} must contain only finite counts."
        )
    if np.any(counts < 0):
        raise ValueError(
            f"{name} must contain non-negative raw counts for "
            "Poisson variance initialization."
        )
    return counts


def _subtract_independent_signals(
        sample_intensity: np.ndarray,
        sample_variance: np.ndarray,
        empty_cell_intensity: np.ndarray,
        empty_cell_variance: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Subtract two already-corrected signals and add their variances."""

    with np.errstate(over="ignore", invalid="ignore"):
        intensity = sample_intensity - empty_cell_intensity
        variance = sample_variance + empty_cell_variance
    if not np.all(np.isfinite(intensity)) or not np.all(
            np.isfinite(variance)
    ):
        raise ValueError(
            "empty-cell subtraction produced non-finite values."
        )
    return intensity, variance


def _reject_unsupported_corrections(config: ReductionConfig) -> None:
    """Reject enabled operations that this pipeline cannot perform yet."""

    enabled = [
        field_name
        for field_name in _UNSUPPORTED_CORRECTION_FLAGS
        if getattr(config, field_name)
    ]
    if enabled:
        names = ", ".join(enabled)
        raise NotImplementedError(
            "simplified reduction pipeline does not implement enabled "
            f"correction(s): {names}."
        )


def _build_metadata(
        *,
        scan: Scan,
        config: ReductionConfig,
        normalized: NormalizationResult,
        solid_angle_correction: SolidAngleCorrectionResult,
        transmission_correction: Optional[TransmissionCorrectionResult],
        empty_cell_normalization: Optional[NormalizationResult],
        empty_cell_solid_angle_correction: Optional[
            SolidAngleCorrectionResult
        ],
        empty_cell_transmission_correction: Optional[
            TransmissionCorrectionResult
        ],
        sensitivity_map: Optional[SensitivityMap],
        thickness_correction: Optional[ThicknessCorrectionResult],
        absolute_calibration_result: Optional[AbsoluteCalibrationResult],
        empty_cell_scan_id: Optional[str],
        q_range: ResolvedQRange,
        q_bin_edges: np.ndarray,
        configured_valid_pixel_mask: np.ndarray,
        valid_pixel_mask: np.ndarray,
        mask_provided: bool,
        beamstop_detection: Optional[BeamstopMaskResult],
        metadata: Optional[Mapping[str, Any]],
) -> dict:
    """Return caller metadata extended with authoritative provenance."""

    result = (
        {}
        if metadata is None
        else deepcopy(dict(metadata))
    )
    result["reduction_pipeline"] = {
        "name": "simplified",
        "version": SIMPLIFIED_PIPELINE_VERSION,
        "raw_variance_model": "poisson_counts",
        "detector_shape": list(scan.detector_shape),
        "mask_applied": bool(np.any(~valid_pixel_mask)),
        "corrections_applied": True,
        "absolute_calibrated": absolute_calibration_result is not None,
    }
    result["reduction_config"] = asdict(config)
    result["normalization"] = {
        "mode": normalized.mode,
        "scale_factor": normalized.scale_factor,
        "reference_value": normalized.reference_value,
        "reference_target": normalized.reference_target,
        "intensity_unit": normalized.intensity_unit,
        "relative_scale_uncertainty": (
            normalized.relative_scale_uncertainty
        ),
    }
    result["solid_angle_correction"] = {
        "status": "always_applied",
        "mode": "relative_to_beam_axis",
        "operation": (
            "detector_intensity_multiplied_by_reference_to_pixel_"
            "solid_angle_ratio"
        ),
        "application_order": (
            "per_scan_after_normalization_before_optional_"
            "transmission_and_empty_cell_subtraction"
        ),
        "geometry_model": "flat_rectangular_detector",
        "pixel_approximation": "pixel_center_differential_area",
        "solid_angle_unit": "sr",
        "solid_angle_formula": "A*L/(L^2+x^2+y^2)^(3/2)",
        "reference_solid_angle_formula": "A/L^2",
        "relative_correction_formula": (
            "Omega_reference/Omega_pixel="
            "(L^2+x^2+y^2)^(3/2)/L^3"
        ),
        "relative_correction_factor_unit": "1",
        "pixel_variance_model": (
            "multiply_independent_pixel_variance_by_relative_"
            "correction_factor_squared"
        ),
        "sample": {
            "input_intensity_unit": (
                solid_angle_correction.input_intensity_unit
            ),
            "output_intensity_unit": solid_angle_correction.intensity_unit,
            "solid_angle_min_sr": float(
                np.min(solid_angle_correction.solid_angle_sr)
            ),
            "solid_angle_max_sr": float(
                np.max(solid_angle_correction.solid_angle_sr)
            ),
            "reference_solid_angle_sr": (
                solid_angle_correction.reference_solid_angle_sr
            ),
            "relative_correction_factor_min": float(
                np.min(
                    solid_angle_correction.relative_correction_factor
                )
            ),
            "relative_correction_factor_max": float(
                np.max(
                    solid_angle_correction.relative_correction_factor
                )
            ),
        },
        "empty_cell": (
            None
            if empty_cell_solid_angle_correction is None
            else {
                "input_intensity_unit": (
                    empty_cell_solid_angle_correction
                    .input_intensity_unit
                ),
                "output_intensity_unit": (
                    empty_cell_solid_angle_correction.intensity_unit
                ),
            }
        ),
    }
    valid_pixel_count = int(np.count_nonzero(valid_pixel_mask))
    result["mask"] = {
        "provided": mask_provided,
        "applied": valid_pixel_count < valid_pixel_mask.size,
        "semantics": "true_is_valid",
        "valid_pixel_count": valid_pixel_count,
        "masked_pixel_count": int(
            valid_pixel_mask.size - valid_pixel_count
        ),
    }
    configured_valid_count = int(
        np.count_nonzero(configured_valid_pixel_mask)
    )
    result["beamstop_shadow_mask"] = {
        "enabled": config.auto_mask_beamstop,
        "status": (
            "applied"
            if beamstop_detection is not None
            else "not_requested"
        ),
        "configured_valid_pixel_count": configured_valid_count,
        "configured_masked_pixel_count": int(
            configured_valid_pixel_mask.size - configured_valid_count
        ),
        "detection": (
            None
            if beamstop_detection is None
            else beamstop_detection.to_metadata()
        ),
    }
    if empty_cell_normalization is not None:
        result["empty_cell_normalization"] = {
            "mode": empty_cell_normalization.mode,
            "scale_factor": empty_cell_normalization.scale_factor,
            "reference_value": empty_cell_normalization.reference_value,
            "reference_target": empty_cell_normalization.reference_target,
            "intensity_unit": empty_cell_normalization.intensity_unit,
            "relative_scale_uncertainty": (
                empty_cell_normalization.relative_scale_uncertainty
            ),
        }
    if transmission_correction is not None:
        result["transmission_correction"] = {
            "operation": (
                "solid_angle_corrected_intensity_divided_by_transmission"
            ),
            "application_order": (
                "per_scan_before_optional_empty_cell_subtraction"
            ),
            "exponent_model": (
                "flat_sample_perpendicular_beam_(1_plus_sec_2theta)_over_2"
            ),
            "exponent_min": float(
                np.min(transmission_correction.exponent_map)
            ),
            "exponent_max": float(
                np.max(transmission_correction.exponent_map)
            ),
            "sample": {
                "transmission": transmission_correction.transmission,
                "correction_factor": (
                    transmission_correction.correction_factor
                ),
                "correction_factor_min": (
                    transmission_correction.correction_factor_min
                ),
                "correction_factor_max": (
                    transmission_correction.correction_factor_max
                ),
                "relative_scale_uncertainty": (
                    transmission_correction.relative_scale_uncertainty
                ),
            },
            "empty_cell": (
                None
                if empty_cell_transmission_correction is None
                else {
                    "transmission": (
                        empty_cell_transmission_correction.transmission
                    ),
                    "correction_factor": (
                        empty_cell_transmission_correction.correction_factor
                    ),
                    "correction_factor_min": (
                        empty_cell_transmission_correction
                        .correction_factor_min
                    ),
                    "correction_factor_max": (
                        empty_cell_transmission_correction
                        .correction_factor_max
                    ),
                    "relative_scale_uncertainty": (
                        empty_cell_transmission_correction
                        .relative_scale_uncertainty
                    ),
                }
            ),
            "pixel_variance_model": (
                "divide_independent_pixel_variance_by_the_squared_"
                "per_pixel_correction_factor"
            ),
            "transmission_uncertainty_model": (
                "independent_part_propagated_as_correlated_scale_component"
            ),
        }
    result["sensitivity_correction"] = (
        sensitivity_map.to_metadata() if sensitivity_map is not None
        else {"status": "not_requested"}
    )
    result["thickness_correction"] = {
        "enabled": config.apply_thickness,
        "status": (
            "applied"
            if thickness_correction is not None
            else "not_requested"
        ),
        "sample_thickness_mm": (
            None
            if thickness_correction is None
            else thickness_correction.sample_thickness_mm
        ),
        "operation": (
            None
            if thickness_correction is None
            else "intensity_divided_by_sample_thickness_mm"
        ),
        "application_order": (
            None
            if thickness_correction is None
            else "after_optional_empty_cell_subtraction"
        ),
        "output_intensity_unit": (
            solid_angle_correction.intensity_unit
            if thickness_correction is None
            else thickness_correction.intensity_unit
        ),
        "pixel_variance_model": (
            None
            if thickness_correction is None
            else "divide_variance_by_sample_thickness_mm_squared"
        ),
    }
    result["absolute_calibration"] = (
        {
            "status": "not_requested",
            "output_intensity_unit": (
                solid_angle_correction.intensity_unit
                if thickness_correction is None
                else thickness_correction.intensity_unit
            ),
        }
        if absolute_calibration_result is None
        else absolute_calibration_result.to_metadata()
    )
    result["reference_subtraction"] = {
        "empty_cell_is_background": True,
        "empty_cell_status": (
            "applied"
            if empty_cell_normalization is not None
            else "not_requested"
        ),
        "empty_cell_scan_id": (
            None
            if empty_cell_normalization is None
            else empty_cell_scan_id
        ),
        "operation": (
            (
                "transmission_corrected_sample_minus_"
                "transmission_corrected_empty_cell"
                if config.apply_transmission
                else (
                    "solid_angle_corrected_sample_minus_"
                    "solid_angle_corrected_empty_cell"
                )
            )
            if empty_cell_normalization is not None
            else None
        ),
        "pixel_variance_model": (
            (
                "sum_of_independent_transmission_scaled_"
                "poisson_variances"
                if config.apply_transmission
                else (
                    "sum_of_independent_solid_angle_scaled_"
                    "poisson_variances"
                )
            )
            if empty_cell_normalization is not None
            else None
        ),
        "blocked_beam_status": "not_implemented",
        "beamstop_shadow_mask_status": (
            "applied"
            if beamstop_detection is not None
            else "not_requested"
        ),
    }
    result["q_range"] = {
        **asdict(q_range),
        "binning": config.q_binning,
        "requested_bin_count": config.q_bin_count,
        "edge_count": len(q_bin_edges),
    }
    return result


__all__ = ["SIMPLIFIED_PIPELINE_VERSION", "reduce_scan"]
