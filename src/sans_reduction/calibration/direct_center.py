"""Count-weighted direct-beam centroid in an explicit, unblocked ROI."""

from dataclasses import dataclass
import math
from typing import Optional, Sequence
import numpy as np
from sans_reduction.models import Scan
from sans_reduction.calibration.transmission import _as_scan_counts, _as_valid_pixel_mask
from sans_reduction.reduction.sensitivity_correction import (
    SensitivityMap, apply_sensitivity_correction,
)


@dataclass(frozen=True)
class DirectCenterResult:
    beam_center_x_pixel: float
    beam_center_y_pixel: float
    standard_error_x_pixel: float
    standard_error_y_pixel: float
    total_counts: float
    roi: tuple[int, int, int, int]
    sensitivity_map: Optional[SensitivityMap] = None
    corrected_total_counts: Optional[float] = None

    def to_mapping(self) -> dict:
        report = {
            "format": "carr-sans-direct-center", "format_version": 1,
            "method": "raw_count_centroid_roi",
            "beam_center_x_pixel": self.beam_center_x_pixel,
            "beam_center_y_pixel": self.beam_center_y_pixel,
            "standard_error_x_pixel": self.standard_error_x_pixel,
            "standard_error_y_pixel": self.standard_error_y_pixel,
            "total_counts": self.total_counts, "roi": self.roi,
        }
        if self.sensitivity_map is not None:
            report.update(
                format_version=2, method="efficiency_corrected_centroid_roi",
                corrected_total_counts=self.corrected_total_counts,
                processing={"sensitivity_correction": self.sensitivity_map.to_metadata()},
            )
        return report


def calibrate_direct_center(scan: Scan, *, roi: Sequence[int],
                            valid_pixel_mask: Optional[np.ndarray] = None,
                            sensitivity_map: Optional[SensitivityMap] = None) -> DirectCenterResult:
    """Centroid and delta-method Poisson errors, without background fitting.

    ROI is (x_min, x_max, y_min, y_max), inclusive. The beam must dominate
    the background, be unsaturated and fully contained in this ROI. Mask
    clipping and background systematics are not included in the errors.
    """
    data = _as_scan_counts(scan, name="direct_beam")
    valid, _ = _as_valid_pixel_mask(valid_pixel_mask, detector_shape=data.shape)
    intensity = variance = data
    if sensitivity_map is not None:
        correction = apply_sensitivity_correction(data, sensitivity_map=sensitivity_map)
        valid = sensitivity_map.combine_mask(valid)
        intensity, variance = correction.intensity, correction.variance
    if not isinstance(roi, (tuple, list)) or len(roi) != 4 or any(type(v) is not int for v in roi):
        raise TypeError("ROI must contain four integer pixel indices.")
    x0, x1, y0, y1 = roi
    h, w = data.shape
    if not (0 <= x0 < x1 < w and 0 <= y0 < y1 < h):
        raise ValueError("ROI must lie inside the detector and span at least two pixels per axis.")
    y, x = np.indices(data.shape)
    mask = valid & (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
    counts = intensity[mask]
    if counts.size < 4 or np.ptp(counts) <= 0:
        raise ValueError("ROI 中没有可定位的直射束。")
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        total = float(counts.sum())
        if not math.isfinite(total) or total <= 0:
            raise ValueError("ROI total counts must be finite and positive.")
        cx, cy = float(np.dot(counts, x[mask]) / total), float(np.dot(counts, y[mask]) / total)
        sx = float(np.sqrt(np.dot(variance[mask], (x[mask] - cx) ** 2)) / total)
        sy = float(np.sqrt(np.dot(variance[mask], (y[mask] - cy) ** 2)) / total)
    if not all(math.isfinite(value) for value in (cx, cy, sx, sy)):
        raise ValueError("Direct beam centroid calculation produced non-finite values.")
    return DirectCenterResult(
        cx, cy, sx, sy, float(data[mask].sum()), tuple(roi),
        sensitivity_map=sensitivity_map,
        corrected_total_counts=total if sensitivity_map is not None else None,
    )
