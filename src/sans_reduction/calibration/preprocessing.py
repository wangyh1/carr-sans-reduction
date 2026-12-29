"""Shared detector-data preparation for instrument calibrations."""

from dataclasses import dataclass
from typing import Optional

import numpy as np

from sans_reduction.models import Scan
from sans_reduction.reduction.normalization import normalize_scan_counts
from sans_reduction.reduction.sensitivity_correction import SensitivityMap
from sans_reduction.reduction.reference_subtraction import (
    subtract_empty_cell,
)


@dataclass(frozen=True, eq=False)
class CalibrationData:
    """Prepared calibration intensity, mask, and processing provenance."""

    intensity: np.ndarray
    valid_pixel_mask: np.ndarray
    normalization_mode: str
    sample_scale_factor: float
    empty_cell_scan_id: Optional[str]
    empty_cell_source_file: Optional[str]
    empty_cell_scale_factor: Optional[float]
    mask_provided: bool


def prepare_calibration_data(
        scan: Scan,
        *,
        empty_cell_scattering: Optional[Scan] = None,
        normalization_mode: str = "none",
        valid_pixel_mask: Optional[np.ndarray] = None,
        sensitivity_map: Optional[SensitivityMap] = None,
) -> CalibrationData:
    """Normalize a calibration scan, subtract background, and validate mask.

    Sample and empty-cell scans are normalized independently before
    subtraction.  The returned mask remains separate from the detector
    intensity so excluded pixels cannot influence calibration statistics.
    """

    sample_counts = _as_calibration_counts(scan, name="scan")
    mask, mask_provided = _as_valid_pixel_mask(
        valid_pixel_mask,
        detector_shape=sample_counts.shape,
    )
    if sensitivity_map is not None:
        if not isinstance(sensitivity_map, SensitivityMap):
            raise TypeError("sensitivity_map must be a SensitivityMap.")
        mask = sensitivity_map.combine_mask(mask)
    _, sample_normalization = normalize_scan_counts(
        sample_counts,
        sensitivity_map=sensitivity_map,
        normalization_mode=normalization_mode,
        monitor_counts=scan.monitor_counts,
        count_time_seconds=scan.count_time,
    )

    empty_cell_scan_id = None
    empty_cell_source_file = None
    empty_cell_scale_factor = None
    intensity = sample_normalization.intensity.copy()
    if empty_cell_scattering is not None:
        empty_cell_counts = _as_calibration_counts(
            empty_cell_scattering,
            name="empty_cell_scattering",
        )
        if empty_cell_counts.shape != sample_counts.shape:
            raise ValueError(
                "scan and empty-cell detector shapes must match."
            )
        _, empty_cell_normalization = normalize_scan_counts(
            empty_cell_counts,
            sensitivity_map=sensitivity_map,
            normalization_mode=normalization_mode,
            monitor_counts=empty_cell_scattering.monitor_counts,
            count_time_seconds=empty_cell_scattering.count_time,
        )
        intensity = subtract_empty_cell(
            sample_normalization,
            empty_cell_normalization,
        ).intensity.copy()
        empty_cell_scan_id = empty_cell_scattering.scan_id
        empty_cell_source_file = empty_cell_scattering.source_file
        empty_cell_scale_factor = empty_cell_normalization.scale_factor

    intensity.setflags(write=False)
    mask.setflags(write=False)
    return CalibrationData(
        intensity=intensity,
        valid_pixel_mask=mask,
        normalization_mode=sample_normalization.mode,
        sample_scale_factor=sample_normalization.scale_factor,
        empty_cell_scan_id=empty_cell_scan_id,
        empty_cell_source_file=empty_cell_source_file,
        empty_cell_scale_factor=empty_cell_scale_factor,
        mask_provided=mask_provided or sensitivity_map is not None,
    )


def _as_calibration_counts(scan: Scan, *, name: str) -> np.ndarray:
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
    if min(values.shape) < 16:
        raise ValueError(
            f"{name}.detector_data must be at least 16 by 16 pixels."
        )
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
            "valid_pixel_mask shape must match scan.detector_data."
        )
    result = value.copy()
    if not np.any(result):
        raise ValueError("valid_pixel_mask must contain a valid pixel.")
    return result, True


__all__ = [
    "CalibrationData",
    "prepare_calibration_data",
]
