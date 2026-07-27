"""Detect a central beamstop shadow without instrument-size parameters."""

from dataclasses import dataclass
import math
from numbers import Real
from typing import Optional

import numpy as np
from scipy.ndimage import (
    binary_closing,
    binary_dilation,
    binary_erosion,
    binary_fill_holes,
    binary_opening,
    label,
    median_filter,
)


_CONNECTIVITY = np.ones((3, 3), dtype=np.bool_)
_MEDIAN_FILTER_SIZE = 3
_SAFETY_DILATION_ITERATIONS = 1
_MIN_CONTRAST_SIGMA = 5.0
_MIN_HALO_HIGH_FRACTION = 0.75
_STABILITY_RELATIVE_AREA = 0.05
_MIN_RADIUS_PIXELS = 2
_STABILITY_STEPS = 2
_MAX_WINDOW_FRACTION_OF_INSCRIBED_RADIUS = 0.5
_METHOD = "adaptive_central_dark_component"


class BeamstopDetectionError(ValueError):
    """Raised when an enabled beamstop shadow cannot be identified safely."""


@dataclass(frozen=True, eq=False)
class BeamstopMaskResult:
    """Immutable beamstop mask and data-derived detection diagnostics.

    ``beamstop_mask`` uses ``True`` for pixels excluded as beamstop shadow.
    The mask includes the fixed one-pixel safety dilation.
    """

    beamstop_mask: np.ndarray
    threshold_intensity: float
    shadow_median_intensity: float
    halo_median_intensity: float
    contrast_intensity: float
    contrast_sigma: float
    detected_radius_pixels: float
    detected_pixel_count: int
    masked_pixel_count: int
    detection_window_radius_pixels: int
    safety_dilation_iterations: int = _SAFETY_DILATION_ITERATIONS
    method: str = _METHOD

    def __post_init__(self) -> None:
        mask = self.beamstop_mask
        if not isinstance(mask, np.ndarray):
            raise TypeError("beamstop_mask must be a numpy array.")
        if mask.ndim != 2:
            raise ValueError("beamstop_mask must be two-dimensional.")
        if mask.size == 0:
            raise ValueError("beamstop_mask must not be empty.")
        if mask.dtype != np.bool_:
            raise TypeError("beamstop_mask must have boolean dtype.")
        if not np.any(mask):
            raise ValueError("beamstop_mask must contain a blocked pixel.")

        finite_fields = (
            "threshold_intensity",
            "shadow_median_intensity",
            "halo_median_intensity",
            "contrast_intensity",
            "contrast_sigma",
            "detected_radius_pixels",
        )
        normalized_values = {}
        for name in finite_fields:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, Real):
                raise TypeError(f"{name} must be a real number.")
            value = float(value)
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite.")
            normalized_values[name] = value

        if normalized_values["contrast_intensity"] <= 0:
            raise ValueError("contrast_intensity must be greater than zero.")
        if normalized_values["contrast_sigma"] <= 0:
            raise ValueError("contrast_sigma must be greater than zero.")
        if normalized_values["detected_radius_pixels"] <= 0:
            raise ValueError(
                "detected_radius_pixels must be greater than zero."
            )

        integer_fields = (
            "detected_pixel_count",
            "masked_pixel_count",
            "detection_window_radius_pixels",
            "safety_dilation_iterations",
        )
        for name in integer_fields:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(
                    value, (int, np.integer)
            ):
                raise TypeError(f"{name} must be an integer.")
            value = int(value)
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero.")
            object.__setattr__(self, name, value)

        if self.masked_pixel_count < self.detected_pixel_count:
            raise ValueError(
                "masked_pixel_count must not be smaller than "
                "detected_pixel_count."
            )
        if self.masked_pixel_count != int(np.count_nonzero(mask)):
            raise ValueError(
                "masked_pixel_count must match beamstop_mask."
            )
        if self.method != _METHOD:
            raise ValueError(f"method must be {_METHOD!r}.")

        detached_mask = mask.copy()
        detached_mask.setflags(write=False)
        object.__setattr__(self, "beamstop_mask", detached_mask)
        for name, value in normalized_values.items():
            object.__setattr__(self, name, value)

    def to_metadata(self) -> dict:
        """Return JSON-compatible detection diagnostics without the mask."""

        return {
            "method": self.method,
            "threshold_intensity": self.threshold_intensity,
            "shadow_median_intensity": self.shadow_median_intensity,
            "halo_median_intensity": self.halo_median_intensity,
            "contrast_intensity": self.contrast_intensity,
            "contrast_sigma": self.contrast_sigma,
            "detected_radius_pixels": self.detected_radius_pixels,
            "detected_pixel_count": self.detected_pixel_count,
            "masked_pixel_count": self.masked_pixel_count,
            "detection_window_radius_pixels": (
                self.detection_window_radius_pixels
            ),
            "safety_dilation_iterations": (
                self.safety_dilation_iterations
            ),
            "mask_semantics": "true_is_beamstop_shadow",
        }


def detect_beamstop_mask(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        beam_center_x_pixel: Real,
        beam_center_y_pixel: Real,
        configured_valid_pixel_mask: Optional[np.ndarray] = None,
) -> BeamstopMaskResult:
    """Detect the stable low-intensity component surrounding the beam centre.

    The search window grows one pixel at a time.  Each window receives its
    own data-derived Otsu threshold.  A candidate is accepted only after a
    centre-connected low-intensity component is enclosed by a high-intensity
    halo, has statistically significant contrast, and remains stable for two
    consecutive window expansions.

    Detector intensity and variance are never modified.
    """

    values = _as_detector_array("intensity", intensity)
    variances = _as_detector_array("variance", variance)
    if variances.shape != values.shape:
        raise ValueError("variance must have the same shape as intensity.")
    if np.any(variances < 0):
        raise ValueError("variance values must be non-negative.")

    center_x = _as_finite_float(
        "beam_center_x_pixel", beam_center_x_pixel
    )
    center_y = _as_finite_float(
        "beam_center_y_pixel", beam_center_y_pixel
    )
    height, width = values.shape
    if not (
        -0.5 <= center_x <= width - 0.5
        and -0.5 <= center_y <= height - 0.5
    ):
        raise BeamstopDetectionError(
            "beam centre must lie on the detector for automatic beamstop "
            "detection."
        )

    configured_mask = _as_valid_pixel_mask(
        configured_valid_pixel_mask,
        values.shape,
    )
    distance = _pixel_distance(values.shape, center_x, center_y)
    seed = _central_seed(distance, configured_mask)
    if not np.any(seed):
        raise BeamstopDetectionError(
            "configured mask leaves no valid beam-centre seed pixels."
        )

    complete_radius = _maximum_complete_radius(
        values.shape,
        center_x,
        center_y,
    )
    max_radius = int(math.floor(
        complete_radius * _MAX_WINDOW_FRACTION_OF_INSCRIBED_RADIUS
    ))
    if max_radius < _MIN_RADIUS_PIXELS + _STABILITY_STEPS + 1:
        raise BeamstopDetectionError(
            "detector area around the beam centre is too small for "
            "automatic beamstop detection."
        )

    smoothed = median_filter(
        values,
        size=_MEDIAN_FILTER_SIZE,
        mode="nearest",
    )
    previous_component = None
    stable_steps = 0
    accepted = None

    for radius in range(_MIN_RADIUS_PIXELS, max_radius + 1):
        window = distance <= radius + 0.5
        statistics_mask = window & configured_mask
        threshold = _otsu_threshold(smoothed[statistics_mask])
        if threshold is None:
            previous_component = None
            stable_steps = 0
            continue

        low_pixels = window & configured_mask & (smoothed <= threshold)
        component = _central_component(low_pixels, seed)
        if component is None:
            previous_component = None
            stable_steps = 0
            continue

        diagnostics = _candidate_diagnostics(
            component,
            window,
            configured_mask,
            smoothed,
            variances,
            threshold,
            distance,
        )
        if diagnostics is None:
            previous_component = None
            stable_steps = 0
            continue

        if (
            previous_component is not None
            and _components_are_stable(previous_component, component)
        ):
            stable_steps += 1
        else:
            stable_steps = 1
        previous_component = component

        if stable_steps >= _STABILITY_STEPS:
            accepted = (component, radius, threshold, diagnostics)
            break

    if accepted is None:
        raise BeamstopDetectionError(
            "no stable, statistically distinct beamstop shadow was found "
            "around the beam centre."
        )

    component, radius, threshold, diagnostics = accepted
    detected_pixel_count = int(np.count_nonzero(component))
    expanded = binary_dilation(
        component,
        structure=_CONNECTIVITY,
        iterations=_SAFETY_DILATION_ITERATIONS,
    )
    expanded = np.asarray(expanded, dtype=np.bool_)
    masked_pixel_count = int(np.count_nonzero(expanded))

    return BeamstopMaskResult(
        beamstop_mask=expanded,
        threshold_intensity=threshold,
        shadow_median_intensity=diagnostics["shadow_median"],
        halo_median_intensity=diagnostics["halo_median"],
        contrast_intensity=diagnostics["contrast"],
        contrast_sigma=diagnostics["contrast_sigma"],
        detected_radius_pixels=diagnostics["detected_radius"],
        detected_pixel_count=detected_pixel_count,
        masked_pixel_count=masked_pixel_count,
        detection_window_radius_pixels=radius,
    )


def _as_detector_array(name: str, value: np.ndarray) -> np.ndarray:
    if not isinstance(value, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if value.ndim != 2:
        raise ValueError(f"{name} must be two-dimensional.")
    if value.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if not np.issubdtype(value.dtype, np.number) or np.issubdtype(
            value.dtype, np.complexfloating
    ):
        raise TypeError(f"{name} must contain real numeric values.")
    result = np.asarray(value, dtype=np.float64)
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values.")
    return result


def _as_valid_pixel_mask(
        value: Optional[np.ndarray],
        shape: tuple[int, int],
) -> np.ndarray:
    if value is None:
        return np.ones(shape, dtype=np.bool_)
    if not isinstance(value, np.ndarray):
        raise TypeError(
            "configured_valid_pixel_mask must be a numpy array or None."
        )
    if value.ndim != 2:
        raise ValueError(
            "configured_valid_pixel_mask must be two-dimensional."
        )
    if value.dtype != np.bool_:
        raise TypeError(
            "configured_valid_pixel_mask must have boolean dtype."
        )
    if value.shape != shape:
        raise ValueError(
            "configured_valid_pixel_mask must match intensity shape."
        )
    if not np.any(value):
        raise ValueError(
            "configured_valid_pixel_mask must retain a valid pixel."
        )
    return value


def _as_finite_float(name: str, value: Real) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    return result


def _pixel_distance(
        shape: tuple[int, int],
        center_x: float,
        center_y: float,
) -> np.ndarray:
    y_indices, x_indices = np.indices(shape, dtype=np.float64)
    return np.hypot(x_indices - center_x, y_indices - center_y)


def _central_seed(
        distance: np.ndarray,
        valid_mask: np.ndarray,
) -> np.ndarray:
    return (distance <= math.sqrt(2.0) + 1e-12) & valid_mask


def _maximum_complete_radius(
        shape: tuple[int, int],
        center_x: float,
        center_y: float,
) -> int:
    height, width = shape
    distances_to_edges = (
        center_x + 0.5,
        width - 0.5 - center_x,
        center_y + 0.5,
        height - 0.5 - center_y,
    )
    return int(math.floor(min(distances_to_edges)))


def _otsu_threshold(values: np.ndarray) -> Optional[float]:
    finite_values = np.asarray(values, dtype=np.float64)
    if finite_values.size < 4:
        return None
    lower, upper = np.quantile(finite_values, (0.01, 0.99))
    clipped = np.clip(finite_values, lower, upper)
    ordered = np.sort(clipped)
    if ordered[0] == ordered[-1]:
        return None

    cumulative_sum = np.cumsum(ordered)
    counts_low = np.arange(1, len(ordered), dtype=np.float64)
    counts_high = len(ordered) - counts_low
    distinct = ordered[:-1] < ordered[1:]
    if not np.any(distinct):
        return None

    mean_low = cumulative_sum[:-1] / counts_low
    mean_high = (
        cumulative_sum[-1] - cumulative_sum[:-1]
    ) / counts_high
    between = counts_low * counts_high * (mean_low - mean_high) ** 2
    between[~distinct] = -np.inf
    split_index = int(np.argmax(between))
    return float((ordered[split_index] + ordered[split_index + 1]) / 2.0)


def _central_component(
        low_pixels: np.ndarray,
        seed: np.ndarray,
) -> Optional[np.ndarray]:
    cleaned = binary_opening(low_pixels, structure=_CONNECTIVITY)
    cleaned = binary_closing(cleaned, structure=_CONNECTIVITY)
    cleaned = binary_fill_holes(cleaned)
    labels, count = label(cleaned, structure=_CONNECTIVITY)
    if count == 0:
        return None

    seed_labels = labels[seed]
    seed_labels = seed_labels[seed_labels > 0]
    if seed_labels.size == 0:
        return None
    labels_in_seed, overlaps = np.unique(seed_labels, return_counts=True)
    selected = int(labels_in_seed[np.argmax(overlaps)])
    return np.asarray(labels == selected, dtype=np.bool_)


def _candidate_diagnostics(
        component: np.ndarray,
        window: np.ndarray,
        valid_mask: np.ndarray,
        smoothed: np.ndarray,
        variance: np.ndarray,
        threshold: float,
        distance: np.ndarray,
) -> Optional[dict]:
    boundary = binary_dilation(
        component,
        structure=_CONNECTIVITY,
        iterations=1,
    ) & ~component
    if np.any(component & _window_boundary(window)):
        return None

    halo = boundary & valid_mask
    if np.count_nonzero(halo) < 4:
        return None
    halo_values = smoothed[halo]
    high_fraction = float(np.mean(halo_values > threshold))
    if high_fraction < _MIN_HALO_HIGH_FRACTION:
        return None

    shadow_values = smoothed[component & valid_mask]
    if shadow_values.size < 4:
        return None
    shadow_median = float(np.median(shadow_values))
    halo_median = float(np.median(halo_values))
    contrast = halo_median - shadow_median
    if contrast <= 0:
        return None

    shadow_count = shadow_values.size
    halo_count = halo_values.size
    propagated_se = math.sqrt(
        float(np.median(variance[component & valid_mask])) / shadow_count
        + float(np.median(variance[halo])) / halo_count
    )
    robust_se = math.sqrt(
        _robust_sigma(shadow_values) ** 2 / shadow_count
        + _robust_sigma(halo_values) ** 2 / halo_count
    )
    noise = max(propagated_se, robust_se, np.finfo(np.float64).eps)
    contrast_sigma = contrast / noise
    if contrast_sigma < _MIN_CONTRAST_SIGMA:
        return None

    return {
        "shadow_median": shadow_median,
        "halo_median": halo_median,
        "contrast": contrast,
        "contrast_sigma": contrast_sigma,
        "detected_radius": float(np.max(distance[component])),
    }


def _window_boundary(window: np.ndarray) -> np.ndarray:
    interior = binary_erosion(window, structure=_CONNECTIVITY)
    return window & ~interior


def _robust_sigma(values: np.ndarray) -> float:
    median = float(np.median(values))
    return 1.4826 * float(np.median(np.abs(values - median)))


def _components_are_stable(
        previous: np.ndarray,
        current: np.ndarray,
) -> bool:
    difference = int(np.count_nonzero(previous ^ current))
    area = max(
        int(np.count_nonzero(previous)),
        int(np.count_nonzero(current)),
    )
    allowed = max(1, int(math.ceil(area * _STABILITY_RELATIVE_AREA)))
    return difference <= allowed


__all__ = [
    "BeamstopDetectionError",
    "BeamstopMaskResult",
    "detect_beamstop_mask",
]
