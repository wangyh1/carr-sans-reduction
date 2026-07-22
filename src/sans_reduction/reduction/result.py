"""Immutable records for one complete reduction run."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Optional

import numpy as np

from sans_reduction.models import IqCurve, Scan

from .config import ReductionConfig
from .normalization import NormalizationResult
from .q_range import ResolvedQRange


@dataclass(frozen=True)
class ReductionInputs:
    """Scientific inputs reserved by the reduction workflow.

    Empty-cell scattering is the background measurement.  The two reference
    inputs are part of the public data contract now, while their subtraction
    algorithms remain deliberately unimplemented.
    """

    sample_scattering: Scan
    empty_cell_scattering: Optional[Scan] = None
    blocked_beam: Optional[Scan] = None

    def __post_init__(self) -> None:
        if not isinstance(self.sample_scattering, Scan):
            raise TypeError("sample_scattering must be a Scan.")
        for name in ("empty_cell_scattering", "blocked_beam"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, Scan):
                raise TypeError(f"{name} must be a Scan or None.")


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
    config: ReductionConfig
    raw_counts: np.ndarray
    raw_variance: np.ndarray
    normalization: NormalizationResult
    q_map: np.ndarray
    q_range: ResolvedQRange
    q_bin_edges: np.ndarray
    iq_curve: IqCurve
    title: str
    completed_at: datetime
    provenance: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.sample_scan, ScanSnapshot):
            raise TypeError("sample_scan must be a ScanSnapshot.")
        for name in ("empty_cell_scan", "blocked_beam_scan"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, ScanSnapshot):
                raise TypeError(f"{name} must be a ScanSnapshot or None.")
        if not isinstance(self.config, ReductionConfig):
            raise TypeError("config must be a ReductionConfig.")
        if not isinstance(self.normalization, NormalizationResult):
            raise TypeError("normalization must be a NormalizationResult.")
        if not isinstance(self.q_range, ResolvedQRange):
            raise TypeError("q_range must be a ResolvedQRange.")
        if not isinstance(self.iq_curve, IqCurve):
            raise TypeError("iq_curve must be an IqCurve.")

        raw_counts = _readonly_array("raw_counts", self.raw_counts, 2)
        raw_variance = _readonly_array(
            "raw_variance", self.raw_variance, 2
        )
        q_map = _readonly_array("q_map", self.q_map, 2)
        q_bin_edges = _readonly_array(
            "q_bin_edges", self.q_bin_edges, 1
        )
        if raw_variance.shape != raw_counts.shape:
            raise ValueError(
                "raw_variance must have the same shape as raw_counts."
            )
        if q_map.shape != raw_counts.shape:
            raise ValueError("q_map must have the same shape as raw_counts.")
        if self.normalization.intensity.shape != raw_counts.shape:
            raise ValueError(
                "normalization arrays must match raw_counts shape."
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
        object.__setattr__(self, "q_map", q_map)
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


__all__ = ["ReductionInputs", "ReductionResult", "ScanSnapshot"]
