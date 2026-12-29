"""Apply a multiplicative detector flat field before normalization."""

from dataclasses import dataclass, field
from typing import Optional

import numpy as np


def _matrix(name: str, values: np.ndarray) -> np.ndarray:
    if not isinstance(values, np.ndarray) or values.dtype.kind not in "iuf":
        raise TypeError(f"{name} must be a real numeric numpy array.")
    if values.ndim != 2 or not values.size:
        raise ValueError(f"{name} must be a non-empty two-dimensional array.")
    return values.astype(np.float64, copy=True)


@dataclass(frozen=True, eq=False)
class SensitivityMap:
    """Positive [y, x] multipliers. NaN marks an uncalibrated pixel."""

    coefficients: np.ndarray
    source_file: Optional[str] = None
    source_sha256: Optional[str] = None
    valid_pixel_mask: np.ndarray = field(init=False, repr=False)
    correction_factor: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        values = _matrix("sensitivity coefficients", self.coefficients)
        if np.any(np.isinf(values)) or np.any(values <= 0):
            raise ValueError(
                "sensitivity coefficients must be positive and finite "
                "or NaN for excluded pixels."
            )
        valid = ~np.isnan(values)
        if not valid.any():
            raise ValueError("sensitivity map excludes every pixel.")
        # Keep uncalibrated pixels unchanged in finite 2-D intermediates.
        factor = np.where(valid, values, 1.0)
        if self.source_file is not None or self.source_sha256 is not None:
            if not isinstance(self.source_file, str) or not self.source_file.strip():
                raise ValueError("sensitivity source_file must be a non-empty path.")
            digest = self.source_sha256
            if (not isinstance(digest, str) or len(digest) != 64
                    or any(c not in "0123456789abcdef" for c in digest)):
                raise ValueError("sensitivity source_sha256 must be a SHA-256 digest.")
        for array in (values, valid, factor):
            array.setflags(write=False)
        object.__setattr__(self, "coefficients", values)
        object.__setattr__(self, "valid_pixel_mask", valid)
        object.__setattr__(self, "correction_factor", factor)

    def combine_mask(self, configured: np.ndarray) -> np.ndarray:
        """Intersect the calibration domain with the fixed detector mask."""

        if not isinstance(configured, np.ndarray) or configured.dtype != np.bool_:
            raise TypeError("configured mask must be a boolean numpy array.")
        if configured.shape != self.coefficients.shape:
            raise ValueError(
                f"sensitivity map shape {self.coefficients.shape} must match "
                f"detector shape {configured.shape}."
            )
        valid = configured & self.valid_pixel_mask
        if not valid.any():
            raise ValueError("sensitivity and configured masks exclude every pixel.")
        return valid

    def to_metadata(self) -> dict:
        """Describe the calibration without embedding arrays in reports."""

        return {
            "status": "applied",
            "operation": "multiply_by_detector_pixel_coefficient",
            "application_order": "per_scan_before_normalization",
            "pixel_variance_model": "poisson_counts_times_coefficient_squared",
            "coefficient_uncertainty_included": False,
            "intensity_unit": "counts",
            "source_file": self.source_file,
            "source_sha256": self.source_sha256,
            "valid_pixel_count": int(self.valid_pixel_mask.sum()),
            "excluded_pixel_count": int((~self.valid_pixel_mask).sum()),
        }


@dataclass(frozen=True, eq=False)
class SensitivityCorrectionResult:
    """Efficiency-corrected counts and independent pixel variance."""

    sensitivity_map: SensitivityMap
    intensity: np.ndarray
    variance: np.ndarray
    intensity_unit: str = field(default="counts", init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.sensitivity_map, SensitivityMap):
            raise TypeError("sensitivity_map must be a SensitivityMap.")
        for name in ("intensity", "variance"):
            values = _matrix(name, getattr(self, name))
            if values.shape != self.sensitivity_map.coefficients.shape:
                raise ValueError(f"{name} must match the sensitivity map shape.")
            if not np.all(np.isfinite(values)):
                raise ValueError(f"sensitivity correction produced non-finite {name}.")
            if np.any(values < 0):
                raise ValueError(f"efficiency-corrected {name} must be non-negative.")
            values.setflags(write=False)
            object.__setattr__(self, name, values)


def apply_sensitivity_correction(
        raw_counts: np.ndarray,
        *,
        sensitivity_map: SensitivityMap,
) -> SensitivityCorrectionResult:
    """Scale Poisson counts N to N*C and independent variance to N*C²."""

    if not isinstance(sensitivity_map, SensitivityMap):
        raise TypeError("sensitivity_map must be a SensitivityMap.")
    counts = _matrix("raw_counts", raw_counts)
    factor = sensitivity_map.correction_factor
    if counts.shape != factor.shape:
        raise ValueError("raw_counts must match the sensitivity map shape.")
    if not np.all(np.isfinite(counts)) or np.any(counts < 0):
        raise ValueError("raw_counts must be finite and non-negative.")
    with np.errstate(over="ignore", invalid="ignore"):
        return SensitivityCorrectionResult(
            sensitivity_map, counts * factor, counts * np.square(factor),
        )
