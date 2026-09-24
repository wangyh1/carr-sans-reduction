"""Reduce two-dimensional detector values to an unweighted I(q) curve."""

import math
from collections.abc import Mapping, Sequence
from numbers import Real
from typing import Any, Optional

import numpy as np

from sans_reduction.models import IqCurve


def radial_average(
        intensity: np.ndarray,
        variance: np.ndarray,
        q_map: np.ndarray,
        q_bin_edges: np.ndarray,
        *,
        source_scan_id: str,
        intensity_unit: str,
        valid_pixel_mask: Optional[np.ndarray] = None,
        corrections_applied: bool = False,
        absolute_calibrated: bool = False,
        relative_scale_uncertainty: float = 0.0,
        scale_uncertainty_components: Optional[
            Mapping[str, Sequence]
        ] = None,
        metadata: Optional[Mapping[str, Any]] = None,
) -> IqCurve:
    """Calculate an optionally masked, unweighted radial average.

    Pixel intensity is averaged arithmetically in each q bin.  Independent
    pixel variances are propagated through that mean.  A shared relative scale
    uncertainty, such as monitor-count uncertainty, is added at bin level and
    retained in metadata as a correlated contribution.  A subtraction may
    instead provide multiple independent correlated scale components; each
    component is propagated from its own pre-subtraction detector intensity.

    Empty bins are omitted.  Bin intervals are left-closed and right-open,
    except that the final interval includes its right endpoint.
    """

    working_intensity = _as_detector_array("intensity", intensity)
    working_variance = _as_detector_array("variance", variance)
    working_q_map = _as_detector_array("q_map", q_map)

    if working_variance.shape != working_intensity.shape:
        raise ValueError(
            "variance must have the same shape as intensity."
        )
    if working_q_map.shape != working_intensity.shape:
        raise ValueError(
            "q_map must have the same shape as intensity."
        )
    if np.any(working_variance < 0):
        raise ValueError("variance values must be non-negative.")
    if np.any(working_q_map < 0):
        raise ValueError("q_map values must be non-negative.")

    edges = _as_q_bin_edges(q_bin_edges)
    working_mask = _as_valid_pixel_mask(
        valid_pixel_mask,
        working_intensity.shape,
    )
    if not isinstance(corrections_applied, bool):
        raise TypeError("corrections_applied must be a boolean.")
    if not isinstance(absolute_calibrated, bool):
        raise TypeError("absolute_calibrated must be a boolean.")
    scale_uncertainty = _as_non_negative_finite_real(
        "relative_scale_uncertainty",
        relative_scale_uncertainty,
    )
    scale_components = _as_scale_uncertainty_components(
        scale_uncertainty_components,
        detector_shape=working_intensity.shape,
    )
    result_metadata = _copy_metadata(metadata)

    flat_intensity = working_intensity.ravel()
    flat_variance = working_variance.ravel()
    flat_q = working_q_map.ravel()

    flat_mask = working_mask.ravel()
    in_range = (
        flat_mask
        & (flat_q >= edges[0])
        & (flat_q <= edges[-1])
    )
    if not np.any(in_range):
        raise ValueError(
            "q-bin range contains no detector pixels."
        )

    selected_q = flat_q[in_range]
    selected_intensity = flat_intensity[in_range]
    selected_variance = flat_variance[in_range]

    bin_count = len(edges) - 1
    bin_indices = np.searchsorted(
        edges,
        selected_q,
        side="right",
    ) - 1
    bin_indices[selected_q == edges[-1]] = bin_count - 1

    if np.any((bin_indices < 0) | (bin_indices >= bin_count)):
        raise ValueError(
            "failed to assign in-range q values to q bins."
        )

    n_pixels = np.bincount(
        bin_indices,
        minlength=bin_count,
    ).astype(np.int64)
    intensity_sum = np.bincount(
        bin_indices,
        weights=selected_intensity,
        minlength=bin_count,
    )
    variance_sum = np.bincount(
        bin_indices,
        weights=selected_variance,
        minlength=bin_count,
    )
    q_sum = np.bincount(
        bin_indices,
        weights=selected_q,
        minlength=bin_count,
    )

    nonempty = n_pixels > 0
    populated_counts = n_pixels[nonempty]
    populated_counts_float = populated_counts.astype(np.float64)

    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        mean_q = q_sum[nonempty] / populated_counts_float
        mean_intensity = intensity_sum[nonempty] / populated_counts_float
        statistical_variance = (
            variance_sum[nonempty] / populated_counts_float ** 2
        )
        scale_variance = (
            mean_intensity * scale_uncertainty
        ) ** 2
        component_metadata = {}
        for component_name, (
            component_intensity,
            component_uncertainty,
        ) in scale_components.items():
            component_selected = component_intensity.ravel()[in_range]
            component_sum = np.bincount(
                bin_indices,
                weights=component_selected,
                minlength=bin_count,
            )
            component_mean = (
                component_sum[nonempty] / populated_counts_float
            )
            scale_variance += (
                component_mean * component_uncertainty
            ) ** 2
            component_metadata[component_name] = {
                "relative_scale_uncertainty": component_uncertainty,
                "scale_uncertainty_is_correlated": (
                    component_uncertainty > 0
                ),
            }
        total_variance = statistical_variance + scale_variance
        uncertainty = np.sqrt(total_variance)

    for name, values in (
        ("mean q", mean_q),
        ("mean intensity", mean_intensity),
        ("uncertainty", uncertainty),
    ):
        if not np.all(np.isfinite(values)):
            raise ValueError(
                f"radial averaging produced non-finite {name} values."
            )

    output_bin_count = int(np.count_nonzero(nonempty))
    valid_pixel_count = int(np.count_nonzero(working_mask))
    masked_pixel_count = int(working_mask.size - valid_pixel_count)
    result_metadata["radial_average"] = {
        "method": "unweighted_mean",
        "mask_applied": masked_pixel_count > 0,
        "valid_pixel_count": valid_pixel_count,
        "masked_pixel_count": masked_pixel_count,
        "corrections_applied": corrections_applied,
        "absolute_calibrated": absolute_calibrated,
        "requested_q_bin_count": bin_count,
        "output_q_bin_count": output_bin_count,
        "empty_q_bin_count": bin_count - output_bin_count,
        "q_min_inv_angstrom": float(edges[0]),
        "q_max_inv_angstrom": float(edges[-1]),
        "relative_scale_uncertainty": scale_uncertainty,
        "scale_uncertainty_components": component_metadata,
        "scale_uncertainty_is_correlated": (
            scale_uncertainty > 0
            or any(
                uncertainty > 0
                for _, uncertainty in scale_components.values()
            )
        ),
    }

    return IqCurve(
        source_scan_id=source_scan_id,
        q=mean_q,
        intensity=mean_intensity,
        uncertainty=uncertainty,
        n_pixels=populated_counts,
        q_unit="1/angstrom",
        intensity_unit=intensity_unit,
        metadata=result_metadata,
    )


def _as_detector_array(name: str, values: np.ndarray) -> np.ndarray:
    """Return a finite two-dimensional float64 copy."""

    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != 2:
        raise ValueError(f"{name} must be a two-dimensional array.")
    if values.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype, np.complexfloating
    ):
        raise TypeError(f"{name} must contain real numeric values.")

    array = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must contain only finite values.")
    return array


def _as_valid_pixel_mask(
        values: Optional[np.ndarray],
        detector_shape: tuple,
) -> np.ndarray:
    """Return a detached mask where ``True`` means a usable pixel."""

    if values is None:
        return np.ones(detector_shape, dtype=np.bool_)
    if not isinstance(values, np.ndarray):
        raise TypeError("valid_pixel_mask must be a numpy array or None.")
    if values.ndim != 2:
        raise ValueError(
            "valid_pixel_mask must be a two-dimensional array."
        )
    if values.shape != detector_shape:
        raise ValueError(
            "valid_pixel_mask must have the same shape as intensity."
        )
    if values.dtype != np.bool_:
        raise TypeError(
            "valid_pixel_mask must contain boolean values."
        )
    return values.copy()


def _as_q_bin_edges(values: np.ndarray) -> np.ndarray:
    """Return validated one-dimensional q-bin edges."""

    if not isinstance(values, np.ndarray):
        raise TypeError("q_bin_edges must be a numpy array.")
    if values.ndim != 1:
        raise ValueError("q_bin_edges must be a one-dimensional array.")
    if len(values) < 2:
        raise ValueError(
            "q_bin_edges must contain at least two values."
        )
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype, np.complexfloating
    ):
        raise TypeError("q_bin_edges must contain real numeric values.")

    edges = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(edges)):
        raise ValueError("q_bin_edges must contain only finite values.")
    if edges[0] < 0:
        raise ValueError("q_bin_edges must be non-negative.")
    if np.any(np.diff(edges) <= 0):
        raise ValueError(
            "q_bin_edges must be strictly increasing."
        )
    return edges


def _as_non_negative_finite_real(name: str, value: Real) -> float:
    """Return a finite non-negative float."""

    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    if result < 0:
        raise ValueError(f"{name} must be non-negative.")
    return result


def _copy_metadata(
        metadata: Optional[Mapping[str, Any]],
) -> dict:
    """Return a shallow metadata copy without modifying caller state."""

    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise TypeError("metadata must be a mapping or None.")
    return dict(metadata)


def _as_scale_uncertainty_components(
        values: Optional[Mapping[str, Sequence]],
        *,
        detector_shape: tuple,
) -> dict:
    """Validate independent correlated scale-uncertainty components."""

    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise TypeError(
            "scale_uncertainty_components must be a mapping or None."
        )

    result = {}
    for raw_name, component in values.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError(
                "scale uncertainty component names must be non-empty strings."
            )
        name = raw_name.strip()
        if (
            isinstance(component, (str, bytes))
            or not isinstance(component, Sequence)
            or len(component) != 2
        ):
            raise TypeError(
                f"scale uncertainty component {name!r} must contain "
                "an intensity array and a relative uncertainty."
            )
        component_intensity = _as_detector_array(
            f"scale uncertainty component {name!r} intensity",
            component[0],
        )
        if component_intensity.shape != detector_shape:
            raise ValueError(
                f"scale uncertainty component {name!r} intensity must "
                "match detector shape."
            )
        component_uncertainty = _as_non_negative_finite_real(
            f"scale uncertainty component {name!r} relative uncertainty",
            component[1],
        )
        result[name] = (
            component_intensity,
            component_uncertainty,
        )
    return result


__all__ = ["radial_average"]
