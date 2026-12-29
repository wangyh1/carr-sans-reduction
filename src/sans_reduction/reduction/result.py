"""Immutable records for one complete reduction run."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Optional

import numpy as np

from sans_reduction.models import IqCurve, Scan

from .absolute_calibration import AbsoluteCalibrationResult
from .beamstop_mask import BeamstopMaskResult
from .config import ReductionConfig
from .normalization import NormalizationResult
from .q_range import ResolvedQRange
from .sensitivity_correction import SensitivityCorrectionResult, SensitivityMap
from .solid_angle_correction import SolidAngleCorrectionResult
from .thickness_correction import ThicknessCorrectionResult
from .transmission_correction import TransmissionCorrectionResult


@dataclass(frozen=True)
class ReductionInputs:
    """Scientific inputs reserved by the reduction workflow.

    Empty-cell scattering is the supported background measurement.
    ``valid_pixel_mask`` uses ``True`` for pixels included in q coverage and
    radial averaging.  Automatic beamstop shadow detection does not require
    another scan.  ``blocked_beam`` remains reserved for a later numerical
    background-subtraction stage.
    """

    sample_scattering: Scan
    empty_cell_scattering: Optional[Scan] = None
    blocked_beam: Optional[Scan] = None
    valid_pixel_mask: Optional[np.ndarray] = None
    sensitivity_map: Optional[SensitivityMap] = None

    def __post_init__(self) -> None:
        if not isinstance(self.sample_scattering, Scan):
            raise TypeError("sample_scattering must be a Scan.")
        for name in ("empty_cell_scattering", "blocked_beam"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, Scan):
                raise TypeError(f"{name} must be a Scan or None.")
        if self.sensitivity_map is not None:
            if not isinstance(self.sensitivity_map, SensitivityMap):
                raise TypeError("sensitivity_map must be a SensitivityMap or None.")
            if self.sensitivity_map.coefficients.shape != self.sample_scattering.detector_shape:
                raise ValueError("sensitivity_map must match the sample detector shape.")
        mask = self.valid_pixel_mask
        if mask is not None:
            if not isinstance(mask, np.ndarray):
                raise TypeError(
                    "valid_pixel_mask must be a numpy array or None."
                )
            if mask.ndim != 2:
                raise ValueError(
                    "valid_pixel_mask must be a two-dimensional array."
                )
            if mask.dtype != np.bool_:
                raise TypeError(
                    "valid_pixel_mask must contain boolean values."
                )
            if mask.shape != self.sample_scattering.detector_shape:
                raise ValueError(
                    "valid_pixel_mask must match the sample detector shape."
                )
            if not np.any(mask):
                raise ValueError(
                    "valid_pixel_mask must retain at least one pixel."
                )
            detached_mask = mask.copy()
            detached_mask.setflags(write=False)
            object.__setattr__(
                self,
                "valid_pixel_mask",
                detached_mask,
            )


@dataclass(frozen=True, eq=False)
class ScanSnapshot:
    """Defensive, read-only copy of a parsed input scan."""

    scan_id: str
    source_file: Optional[str]
    end_time: Optional[datetime]
    motor_positions: Optional[tuple[int, int]]
    count_time: Optional[int]
    monitor_counts: Optional[int]
    parameters: Mapping[str, str]
    detector_data: np.ndarray
    processing_info: Mapping[str, str]

    @classmethod
    def from_scan(cls, scan: Scan) -> "ScanSnapshot":
        """Validate and detach all mutable values from ``scan``."""

        if not isinstance(scan, Scan):
            raise TypeError("scan must be a Scan object.")
        scan.validate()
        detector_data = np.asarray(scan.detector_data).copy()
        detector_data.setflags(write=False)
        return cls(
            scan_id=scan.scan_id,
            source_file=scan.source_file,
            end_time=scan.end_time,
            motor_positions=scan.motor_positions,
            count_time=(
                None if scan.count_time is None else int(scan.count_time)
            ),
            monitor_counts=(
                None
                if scan.monitor_counts is None
                else int(scan.monitor_counts)
            ),
            parameters=MappingProxyType(deepcopy(scan.parameters)),
            detector_data=detector_data,
            processing_info=MappingProxyType(
                deepcopy(scan.processing_info)
            ),
        )


@dataclass(frozen=True, eq=False)
class ReductionResult:
    """All inputs, intermediates, results, and provenance from one run."""

    sample_scan: ScanSnapshot
    empty_cell_scan: Optional[ScanSnapshot]
    blocked_beam_scan: Optional[ScanSnapshot]
    configured_valid_pixel_mask: np.ndarray
    valid_pixel_mask: np.ndarray
    beamstop_detection: Optional[BeamstopMaskResult]
    config: ReductionConfig
    raw_counts: np.ndarray
    raw_variance: np.ndarray
    normalization: NormalizationResult
    solid_angle_correction: SolidAngleCorrectionResult
    empty_cell_normalization: Optional[NormalizationResult]
    empty_cell_solid_angle_correction: Optional[
        SolidAngleCorrectionResult
    ]
    reduced_intensity: np.ndarray
    reduced_variance: np.ndarray
    q_map: np.ndarray
    q_range: ResolvedQRange
    q_bin_edges: np.ndarray
    iq_curve: IqCurve
    title: str
    completed_at: datetime
    provenance: Mapping[str, Any]
    transmission_correction: Optional[
        TransmissionCorrectionResult
    ] = None
    empty_cell_transmission_correction: Optional[
        TransmissionCorrectionResult
    ] = None
    thickness_correction: Optional[ThicknessCorrectionResult] = None
    absolute_calibration: Optional[AbsoluteCalibrationResult] = None
    sensitivity_correction: Optional[SensitivityCorrectionResult] = None
    empty_cell_sensitivity_correction: Optional[SensitivityCorrectionResult] = None

    def __post_init__(self) -> None:
        if not isinstance(self.sample_scan, ScanSnapshot):
            raise TypeError("sample_scan must be a ScanSnapshot.")
        for name in ("empty_cell_scan", "blocked_beam_scan"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, ScanSnapshot):
                raise TypeError(f"{name} must be a ScanSnapshot or None.")
        if not isinstance(self.config, ReductionConfig):
            raise TypeError("config must be a ReductionConfig.")
        if (
            self.beamstop_detection is not None
            and not isinstance(self.beamstop_detection, BeamstopMaskResult)
        ):
            raise TypeError(
                "beamstop_detection must be a BeamstopMaskResult or None."
            )
        if not isinstance(self.normalization, NormalizationResult):
            raise TypeError("normalization must be a NormalizationResult.")
        if not isinstance(
            self.solid_angle_correction,
            SolidAngleCorrectionResult,
        ):
            raise TypeError(
                "solid_angle_correction must be a "
                "SolidAngleCorrectionResult."
            )
        if (
            self.transmission_correction is not None
            and not isinstance(
                self.transmission_correction,
                TransmissionCorrectionResult,
            )
        ):
            raise TypeError(
                "transmission_correction must be a "
                "TransmissionCorrectionResult or None."
            )
        if (
            self.empty_cell_normalization is not None
            and not isinstance(
                self.empty_cell_normalization,
                NormalizationResult,
            )
        ):
            raise TypeError(
                "empty_cell_normalization must be a "
                "NormalizationResult or None."
            )
        if (
            self.empty_cell_solid_angle_correction is not None
            and not isinstance(
                self.empty_cell_solid_angle_correction,
                SolidAngleCorrectionResult,
            )
        ):
            raise TypeError(
                "empty_cell_solid_angle_correction must be a "
                "SolidAngleCorrectionResult or None."
            )
        if (
            self.empty_cell_transmission_correction is not None
            and not isinstance(
                self.empty_cell_transmission_correction,
                TransmissionCorrectionResult,
            )
        ):
            raise TypeError(
                "empty_cell_transmission_correction must be a "
                "TransmissionCorrectionResult or None."
            )
        if (
            self.thickness_correction is not None
            and not isinstance(
                self.thickness_correction,
                ThicknessCorrectionResult,
            )
        ):
            raise TypeError(
                "thickness_correction must be a "
                "ThicknessCorrectionResult or None."
            )
        if (
            self.absolute_calibration is not None
            and not isinstance(
                self.absolute_calibration,
                AbsoluteCalibrationResult,
            )
        ):
            raise TypeError(
                "absolute_calibration must be an "
                "AbsoluteCalibrationResult or None."
            )
        if not isinstance(self.q_range, ResolvedQRange):
            raise TypeError("q_range must be a ResolvedQRange.")
        if not isinstance(self.iq_curve, IqCurve):
            raise TypeError("iq_curve must be an IqCurve.")

        raw_counts = _readonly_array("raw_counts", self.raw_counts, 2)
        raw_variance = _readonly_array(
            "raw_variance", self.raw_variance, 2
        )
        reduced_intensity = _readonly_array(
            "reduced_intensity", self.reduced_intensity, 2
        )
        reduced_variance = _readonly_array(
            "reduced_variance", self.reduced_variance, 2
        )
        q_map = _readonly_array("q_map", self.q_map, 2)
        valid_pixel_mask = _readonly_boolean_array(
            "valid_pixel_mask",
            self.valid_pixel_mask,
        )
        configured_valid_pixel_mask = _readonly_boolean_array(
            "configured_valid_pixel_mask",
            self.configured_valid_pixel_mask,
        )
        q_bin_edges = _readonly_array(
            "q_bin_edges", self.q_bin_edges, 1
        )
        if raw_variance.shape != raw_counts.shape:
            raise ValueError(
                "raw_variance must have the same shape as raw_counts."
            )
        if q_map.shape != raw_counts.shape:
            raise ValueError("q_map must have the same shape as raw_counts.")
        if valid_pixel_mask.shape != raw_counts.shape:
            raise ValueError(
                "valid_pixel_mask must have the same shape as raw_counts."
            )
        if configured_valid_pixel_mask.shape != raw_counts.shape:
            raise ValueError(
                "configured_valid_pixel_mask must have the same shape as "
                "raw_counts."
            )
        if not np.any(valid_pixel_mask):
            raise ValueError(
                "valid_pixel_mask must retain at least one pixel."
            )
        if not np.any(configured_valid_pixel_mask):
            raise ValueError(
                "configured_valid_pixel_mask must retain at least one pixel."
            )
        if self.config.auto_mask_beamstop != (
            self.beamstop_detection is not None
        ):
            raise ValueError(
                "beamstop detection result state must match "
                "auto_mask_beamstop."
            )
        expected_valid_mask = configured_valid_pixel_mask.copy()
        sensitivity = self.sensitivity_correction
        if self.config.apply_sensitivity != (sensitivity is not None):
            raise ValueError("sensitivity result state must match apply_sensitivity.")
        if sensitivity is not None:
            if not isinstance(sensitivity, SensitivityCorrectionResult):
                raise TypeError("sensitivity_correction must be a SensitivityCorrectionResult.")
            expected_valid_mask = sensitivity.sensitivity_map.combine_mask(expected_valid_mask)
        empty_sensitivity = self.empty_cell_sensitivity_correction
        if (self.config.apply_sensitivity and self.config.subtract_empty_cell) != (
            empty_sensitivity is not None
        ):
            raise ValueError("empty-cell sensitivity result must match configured corrections.")
        if empty_sensitivity is not None:
            if not isinstance(empty_sensitivity, SensitivityCorrectionResult):
                raise TypeError("invalid empty_cell_sensitivity_correction.")
            if empty_sensitivity.sensitivity_map is not sensitivity.sensitivity_map:
                raise ValueError("sample and empty cell must share the sensitivity map.")
        if self.beamstop_detection is not None:
            if (
                self.beamstop_detection.beamstop_mask.shape
                != raw_counts.shape
            ):
                raise ValueError(
                    "beamstop mask must have the same shape as raw_counts."
                )
            expected_valid_mask &= ~(
                self.beamstop_detection.beamstop_mask
            )
        if not np.array_equal(valid_pixel_mask, expected_valid_mask):
            raise ValueError(
                "valid_pixel_mask must be the intersection of the "
                "configured mask, sensitivity mask and inverse beamstop mask."
            )
        if self.normalization.intensity.shape != raw_counts.shape:
            raise ValueError(
                "normalization arrays must match raw_counts shape."
            )
        if (
            self.solid_angle_correction.intensity.shape
            != raw_counts.shape
        ):
            raise ValueError(
                "solid-angle correction arrays must match raw_counts shape."
            )
        if (
            self.solid_angle_correction.input_intensity_unit
            != self.normalization.intensity_unit
        ):
            raise ValueError(
                "solid-angle correction input unit must match "
                "normalization intensity unit."
            )
        if (
            self.transmission_correction is not None
            and self.transmission_correction.intensity.shape
            != raw_counts.shape
        ):
            raise ValueError(
                "transmission correction arrays must match raw_counts shape."
            )
        if reduced_intensity.shape != raw_counts.shape:
            raise ValueError(
                "reduced_intensity must match raw_counts shape."
            )
        if reduced_variance.shape != raw_counts.shape:
            raise ValueError(
                "reduced_variance must match raw_counts shape."
            )
        if np.any(reduced_variance < 0):
            raise ValueError("reduced_variance values must be non-negative.")
        if (
            self.thickness_correction is not None
            and self.thickness_correction.intensity.shape
            != raw_counts.shape
        ):
            raise ValueError(
                "thickness correction arrays must match raw_counts shape."
            )
        if (
            self.empty_cell_normalization is not None
            and self.empty_cell_normalization.intensity.shape
            != raw_counts.shape
        ):
            raise ValueError(
                "empty_cell_normalization arrays must match raw_counts shape."
            )
        if (
            self.empty_cell_solid_angle_correction is not None
            and self.empty_cell_solid_angle_correction.intensity.shape
            != raw_counts.shape
        ):
            raise ValueError(
                "empty-cell solid-angle correction arrays must match "
                "raw_counts shape."
            )
        if (
            self.empty_cell_transmission_correction is not None
            and self.empty_cell_transmission_correction.intensity.shape
            != raw_counts.shape
        ):
            raise ValueError(
                "empty-cell transmission correction arrays must match "
                "raw_counts shape."
            )
        if (
            (self.empty_cell_scan is None)
            != (self.empty_cell_normalization is None)
        ):
            raise ValueError(
                "empty_cell_scan and empty_cell_normalization must either "
                "both be present or both be absent."
            )
        if (
            (self.empty_cell_scan is None)
            != (self.empty_cell_solid_angle_correction is None)
        ):
            raise ValueError(
                "empty_cell_scan and empty_cell_solid_angle_correction "
                "must either both be present or both be absent."
            )
        if self.empty_cell_solid_angle_correction is not None:
            if (
                self.empty_cell_solid_angle_correction.input_intensity_unit
                != self.empty_cell_normalization.intensity_unit
            ):
                raise ValueError(
                    "empty-cell solid-angle correction input unit must "
                    "match empty-cell normalization intensity unit."
                )
            if not np.array_equal(
                self.empty_cell_solid_angle_correction.solid_angle_sr,
                self.solid_angle_correction.solid_angle_sr,
            ):
                raise ValueError(
                    "sample and empty-cell solid-angle maps must match."
                )
        if self.config.subtract_empty_cell != (
            self.empty_cell_scan is not None
        ):
            raise ValueError(
                "empty-cell result state must match subtract_empty_cell."
            )
        if self.config.apply_transmission != (
            self.transmission_correction is not None
        ):
            raise ValueError(
                "sample transmission result state must match "
                "apply_transmission."
            )
        expected_empty_cell_transmission = (
            self.config.apply_transmission
            and self.config.subtract_empty_cell
        )
        if expected_empty_cell_transmission != (
            self.empty_cell_transmission_correction is not None
        ):
            raise ValueError(
                "empty-cell transmission result state must match the "
                "configured corrections."
            )
        if (
            self.transmission_correction is not None
            and self.transmission_correction.transmission
            != self.config.sample_transmission
        ):
            raise ValueError(
                "sample transmission result must match the configuration."
            )
        if (
            self.empty_cell_transmission_correction is not None
            and self.empty_cell_transmission_correction.transmission
            != self.config.empty_cell_transmission
        ):
            raise ValueError(
                "empty-cell transmission result must match the "
                "configuration."
            )
        if self.config.apply_thickness != (
            self.thickness_correction is not None
        ):
            raise ValueError(
                "thickness correction result state must match "
                "apply_thickness."
            )
        if (
            self.thickness_correction is not None
            and self.thickness_correction.sample_thickness_mm
            != self.config.sample_thickness_mm
        ):
            raise ValueError(
                "thickness correction result must match the configuration."
            )
        if self.config.apply_absolute_calibration != (
            self.absolute_calibration is not None
        ):
            raise ValueError(
                "absolute-calibration result state must match the "
                "configuration."
            )
        if self.absolute_calibration is not None:
            if self.absolute_calibration.intensity.shape != raw_counts.shape:
                raise ValueError(
                    "absolute-calibration result arrays must match "
                    "raw_counts shape."
                )
            if (
                self.absolute_calibration.calibration.roi_mask.shape
                != raw_counts.shape
            ):
                raise ValueError(
                    "absolute-calibration ROI mask must match raw_counts "
                    "shape."
                )
            if not np.array_equal(
                reduced_intensity,
                self.absolute_calibration.intensity,
            ):
                raise ValueError(
                    "reduced_intensity must match the absolute-calibration "
                    "result."
                )
            if not np.array_equal(
                reduced_variance,
                self.absolute_calibration.variance,
            ):
                raise ValueError(
                    "reduced_variance must match the absolute-calibration "
                    "result."
                )
        if len(q_bin_edges) != self.config.q_bin_count + 1:
            raise ValueError(
                "q_bin_edges length must match config.q_bin_count."
            )
        if np.any(np.diff(q_bin_edges) <= 0):
            raise ValueError("q_bin_edges must be strictly increasing.")
        if self.iq_curve.source_scan_id != self.sample_scan.scan_id:
            raise ValueError(
                "iq_curve source_scan_id must match the sample scan."
            )
        expected_intensity_unit = (
            self.absolute_calibration.intensity_unit
            if self.absolute_calibration is not None
            else (
                self.solid_angle_correction.intensity_unit
                if self.thickness_correction is None
                else self.thickness_correction.intensity_unit
            )
        )
        if self.iq_curve.intensity_unit != expected_intensity_unit:
            raise ValueError(
                "iq_curve intensity unit must match the final corrected "
                "intensity unit."
            )

        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("title must be a non-empty string.")
        if not isinstance(self.completed_at, datetime):
            raise TypeError("completed_at must be a datetime.")
        if self.completed_at.utcoffset() is None:
            raise ValueError("completed_at must include a timezone.")
        if not isinstance(self.provenance, Mapping):
            raise TypeError("provenance must be a mapping.")

        object.__setattr__(self, "raw_counts", raw_counts)
        object.__setattr__(self, "raw_variance", raw_variance)
        object.__setattr__(
            self,
            "reduced_intensity",
            reduced_intensity,
        )
        object.__setattr__(
            self,
            "reduced_variance",
            reduced_variance,
        )
        object.__setattr__(self, "q_map", q_map)
        object.__setattr__(
            self,
            "configured_valid_pixel_mask",
            configured_valid_pixel_mask,
        )
        object.__setattr__(
            self,
            "valid_pixel_mask",
            valid_pixel_mask,
        )
        object.__setattr__(self, "q_bin_edges", q_bin_edges)
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(
            self,
            "provenance",
            MappingProxyType(deepcopy(dict(self.provenance))),
        )


def _readonly_array(name: str, values: np.ndarray, ndim: int) -> np.ndarray:
    """Return a detached, finite float64 array with fixed dimensionality."""

    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != ndim:
        raise ValueError(f"{name} must be {ndim}-dimensional.")
    if values.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype, np.complexfloating
    ):
        raise TypeError(f"{name} must contain real numeric values.")
    result = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values.")
    result.setflags(write=False)
    return result


def _readonly_boolean_array(name: str, values: np.ndarray) -> np.ndarray:
    """Return a detached, read-only two-dimensional boolean array."""

    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != 2:
        raise ValueError(f"{name} must be two-dimensional.")
    if values.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if values.dtype != np.bool_:
        raise TypeError(f"{name} must contain boolean values.")
    result = values.copy()
    result.setflags(write=False)
    return result


__all__ = ["ReductionInputs", "ReductionResult", "ScanSnapshot"]
