"""Count-weighted direct-beam centroid in an explicit, unblocked ROI."""

from dataclasses import dataclass, asdict
import math
from typing import Optional, Sequence
import numpy as np
from sans_reduction.models import Scan
from sans_reduction.calibration.transmission import _as_scan_counts, _as_valid_pixel_mask


@dataclass(frozen=True)
class DirectCenterResult:
    beam_center_x_pixel: float
    beam_center_y_pixel: float
    standard_error_x_pixel: float
    standard_error_y_pixel: float
    total_counts: float
    roi: tuple[int, int, int, int]

    def to_mapping(self) -> dict:
        return {"format": "carr-sans-direct-center", "format_version": 1,
                "method": "raw_count_centroid_roi", **asdict(self)}


def calibrate_direct_center(scan: Scan, *, roi: Sequence[int],
                            valid_pixel_mask: Optional[np.ndarray] = None) -> DirectCenterResult:
    """Centroid and delta-method Poisson errors, without background fitting.

    ROI is (x_min, x_max, y_min, y_max), inclusive. The beam must dominate
    the background, be unsaturated and fully contained in this ROI. Mask
    clipping and background systematics are not included in the errors.
    """
    data = _as_scan_counts(scan, name="direct_beam")
    valid, _ = _as_valid_pixel_mask(valid_pixel_mask, detector_shape=data.shape)
    if not isinstance(roi, (tuple, list)) or len(roi) != 4 or any(type(v) is not int for v in roi):
        raise TypeError("ROI must contain four integer pixel indices.")
    x0, x1, y0, y1 = roi
    h, w = data.shape
    if not (0 <= x0 < x1 < w and 0 <= y0 < y1 < h):
        raise ValueError("ROI must lie inside the detector and span at least two pixels per axis.")
    y, x = np.indices(data.shape)
    mask = valid & (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
    counts = data[mask]
    if counts.size < 4 or np.ptp(counts) <= 0:
        raise ValueError("ROI 中没有可定位的直射束。")
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        total = float(counts.sum())
        if not math.isfinite(total) or total <= 0:
            raise ValueError("ROI total counts must be finite and positive.")
        cx, cy = float(np.dot(counts, x[mask]) / total), float(np.dot(counts, y[mask]) / total)
        sx = float(np.sqrt(np.dot(counts, (x[mask] - cx) ** 2)) / total)
        sy = float(np.sqrt(np.dot(counts, (y[mask] - cy) ** 2)) / total)
    if not all(math.isfinite(value) for value in (cx, cy, sx, sy)):
        raise ValueError("Direct beam centroid calculation produced non-finite values.")
    return DirectCenterResult(cx, cy, sx, sy, total, tuple(roi))
