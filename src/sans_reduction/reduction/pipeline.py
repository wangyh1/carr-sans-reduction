"""Orchestrate the current simplified SANS reduction workflow."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Optional

import numpy as np

from sans_reduction.models import Scan

from .config import ReductionConfig
from .normalization import NormalizationResult, normalize_detector_data
from .q_mapping import calculate_q_map
from .q_range import (
    ResolvedQRange,
    create_q_bin_edges,
    resolve_q_range,
)
from .radial_average import radial_average
from .result import ReductionInputs, ReductionResult, ScanSnapshot


logger = logging.getLogger(__name__)

_BEIJING_TIMEZONE = timezone(timedelta(hours=8))

SIMPLIFIED_PIPELINE_VERSION = 1

_UNSUPPORTED_CORRECTION_FLAGS = (
    "subtract_blocked_beam",
    "subtract_dark_current",
    "apply_sensitivity",
    "apply_solid_angle",
    "apply_transmission",
    "subtract_empty_cell",
    "apply_thickness",
)


def reduce_scan(
        inputs: ReductionInputs,
        config: ReductionConfig,
        *,
        metadata: Optional[Mapping[str, Any]] = None,
) -> ReductionResult:
    """Reduce sample scattering and return a complete immutable result.

    This entry point initializes independent pixel variance with the raw
    non-negative counts (a Poisson model), applies the configured
    monitor/time/none normalization, calculates the detector q-map, resolves
    q-bin edges, and performs unweighted radial averaging.

    Masks, scientific corrections, and absolute scaling are intentionally not
    part of this simplified pipeline.  Enabling any corresponding config flag
    raises ``NotImplementedError`` instead of silently ignoring it.
    """

    _validate_inputs(inputs, config, metadata)
    _reject_reference_inputs(inputs)
    _reject_unsupported_corrections(config)
    scan = inputs.sample_scattering
    logger.debug(
        "Simplified reduction started: scan_id=%s detector_shape=%s "
        "normalization=%s",
        scan.scan_id,
        scan.detector_shape,
        config.normalization_mode,
    )

    raw_counts = _as_poisson_counts(scan.detector_data)
    raw_variance = raw_counts.copy()
    normalized = normalize_detector_data(
        raw_counts,
        raw_variance,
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

    q_map = calculate_q_map(raw_counts.shape, config)
    logger.debug(
        "Detector q-map calculated: q_min=%.12g q_max=%.12g",
        float(np.min(q_map)),
        float(np.max(q_map)),
    )
    q_range = resolve_q_range(q_map, config)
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
    result_metadata = _build_metadata(
        scan=scan,
        config=config,
        normalized=normalized,
        q_range=q_range,
        q_bin_edges=q_bin_edges,
        metadata=metadata,
    )

    curve = radial_average(
        normalized.intensity,
        normalized.variance,
        q_map,
        q_bin_edges,
        source_scan_id=scan.scan_id,
        intensity_unit=normalized.intensity_unit,
        relative_scale_uncertainty=(
            normalized.relative_scale_uncertainty
        ),
        metadata=result_metadata,
    )
    completed_at = datetime.now(_BEIJING_TIMEZONE).replace(microsecond=0)
    result = ReductionResult(
        sample_scan=ScanSnapshot.from_scan(scan),
        empty_cell_scan=None,
        blocked_beam_scan=None,
        config=config,
        raw_counts=raw_counts,
        raw_variance=raw_variance,
        normalization=normalized,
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
    if not isinstance(scan.scan_id, str):
        raise TypeError("scan.scan_id must be a string.")
    if not scan.scan_id.strip():
        raise ValueError("scan.scan_id must not be empty.")
    if not isinstance(scan.detector_data, np.ndarray):
        raise TypeError("scan.detector_data must be a numpy array.")

    scan.validate()


def _reject_reference_inputs(inputs: ReductionInputs) -> None:
    """Fail explicitly until reference-signal subtraction is implemented."""

    provided = []
    if inputs.empty_cell_scattering is not None:
        provided.append("empty_cell_scattering")
    if inputs.blocked_beam is not None:
        provided.append("blocked_beam")
    if provided:
        names = ", ".join(provided)
        raise NotImplementedError(
            "reference-signal subtraction is not implemented for supplied "
            f"input(s): {names}."
        )


def _as_poisson_counts(detector_data: np.ndarray) -> np.ndarray:
    """Return finite, non-negative float64 counts for Poisson variance."""

    if detector_data.size == 0:
        raise ValueError("scan.detector_data must not be empty.")
    if not np.issubdtype(
            detector_data.dtype, np.number
    ) or np.issubdtype(detector_data.dtype, np.complexfloating):
        raise TypeError(
            "scan.detector_data must contain real numeric counts."
        )

    counts = np.asarray(detector_data, dtype=np.float64).copy()
    if not np.all(np.isfinite(counts)):
        raise ValueError(
            "scan.detector_data must contain only finite counts."
        )
    if np.any(counts < 0):
        raise ValueError(
            "scan.detector_data must contain non-negative raw counts for "
            "Poisson variance initialization."
        )
    return counts


def _reject_unsupported_corrections(config: ReductionConfig) -> None:
    """Reject enabled operations that this pipeline cannot perform yet."""

    enabled = [
        field_name
        for field_name in _UNSUPPORTED_CORRECTION_FLAGS
        if getattr(config, field_name)
    ]
    if config.absolute_scale_method != "none":
        enabled.append("absolute_scale_method")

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
        q_range: ResolvedQRange,
        q_bin_edges: np.ndarray,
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
        "mask_applied": False,
        "corrections_applied": False,
        "absolute_scaled": False,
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
    result["q_range"] = {
        **asdict(q_range),
        "binning": config.q_binning,
        "requested_bin_count": config.q_bin_count,
        "edge_count": len(q_bin_edges),
    }
    return result


__all__ = ["SIMPLIFIED_PIPELINE_VERSION", "reduce_scan"]
