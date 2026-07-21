"""Resolve detector q coverage and create q-bin edges."""

import math
from dataclasses import dataclass
from numbers import Real
from typing import Optional

import numpy as np

from .config import ReductionConfig


@dataclass(frozen=True)
class ResolvedQRange:
    """Automatic detector coverage and the boundaries selected for reduction.

    All q values use inverse angstrom.  Boundary-source fields are either
    ``"auto"`` or ``"manual"`` and make partial user overrides explicit in
    result metadata.
    """

    auto_q_min_inv_angstrom: float
    auto_q_max_inv_angstrom: float
    q_min_inv_angstrom: float
    q_max_inv_angstrom: float
    q_min_source: str
    q_max_source: str

    def __post_init__(self) -> None:
        """Normalize scalar values and protect the resolved-range contract."""

        normalized_values = {}
        for field_name in (
            "auto_q_min_inv_angstrom",
            "auto_q_max_inv_angstrom",
            "q_min_inv_angstrom",
            "q_max_inv_angstrom",
        ):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, Real):
                raise TypeError(f"{field_name} must be a real number.")
            value = float(value)
            if not math.isfinite(value):
                raise ValueError(f"{field_name} must be finite.")
            normalized_values[field_name] = value

        auto_min = normalized_values["auto_q_min_inv_angstrom"]
        auto_max = normalized_values["auto_q_max_inv_angstrom"]
        resolved_min = normalized_values["q_min_inv_angstrom"]
        resolved_max = normalized_values["q_max_inv_angstrom"]

        if auto_min < 0:
            raise ValueError(
                "auto_q_min_inv_angstrom must be non-negative."
            )
        if auto_min >= auto_max:
            raise ValueError(
                "automatic q range must have a positive width."
            )
        if resolved_min < auto_min or resolved_min > auto_max:
            raise ValueError(
                "q_min_inv_angstrom must lie within automatic q coverage."
            )
        if resolved_max < auto_min or resolved_max > auto_max:
            raise ValueError(
                "q_max_inv_angstrom must lie within automatic q coverage."
            )
        if resolved_min >= resolved_max:
            raise ValueError(
                "q_max_inv_angstrom must be greater than "
                "q_min_inv_angstrom."
            )

        for field_name in ("q_min_source", "q_max_source"):
            value = getattr(self, field_name)
            if value not in {"auto", "manual"}:
                raise ValueError(
                    f"{field_name} must be 'auto' or 'manual'."
                )

        for field_name, value in normalized_values.items():
            object.__setattr__(self, field_name, value)


def resolve_q_range(
        q_map: np.ndarray,
        config: ReductionConfig,
        valid_pixel_mask: Optional[np.ndarray] = None,
) -> ResolvedQRange:
    """Resolve automatic q coverage and optional manual boundaries.

    Non-finite q values are excluded.  For logarithmic binning, zero-valued
    pixels are also excluded because they cannot be represented on a log
    scale.  Manual boundaries must lie within the resulting detector coverage
    and are never silently clipped.
    """

    if not isinstance(config, ReductionConfig):
        raise TypeError("config must be a ReductionConfig.")

    q_values = _validate_q_map(q_map)
    valid_mask = _resolve_valid_mask(valid_pixel_mask, q_values.shape)
    valid_mask = valid_mask & np.isfinite(q_values)

    if np.any(q_values[valid_mask] < 0):
        raise ValueError("valid q values must be non-negative.")

    valid_q = q_values[valid_mask]
    if config.q_binning == "log":
        valid_q = valid_q[valid_q > 0]

    if valid_q.size == 0:
        if config.q_binning == "log":
            raise ValueError(
                "no positive finite q values are available for log binning."
            )
        raise ValueError("no finite q values are available.")

    auto_min = float(np.min(valid_q))
    auto_max = float(np.max(valid_q))
    if auto_min >= auto_max:
        raise ValueError(
            "automatic q range must contain at least two distinct values."
        )

    manual_min = config.q_min_inv_angstrom
    manual_max = config.q_max_inv_angstrom
    _validate_manual_boundary(
        "q_min_inv_angstrom",
        manual_min,
        auto_min,
        auto_max,
    )
    _validate_manual_boundary(
        "q_max_inv_angstrom",
        manual_max,
        auto_min,
        auto_max,
    )

    resolved_min = auto_min if manual_min is None else manual_min
    resolved_max = auto_max if manual_max is None else manual_max

    if resolved_min >= resolved_max:
        raise ValueError(
            "resolved q maximum must be greater than resolved q minimum."
        )
    if config.q_binning == "log" and resolved_min <= 0:
        raise ValueError(
            "resolved q minimum must be greater than zero for log binning."
        )

    selected_q = valid_q[
        (valid_q >= resolved_min) & (valid_q <= resolved_max)
    ]
    if selected_q.size == 0:
        raise ValueError(
            "resolved q range contains no valid detector pixels."
        )

    return ResolvedQRange(
        auto_q_min_inv_angstrom=auto_min,
        auto_q_max_inv_angstrom=auto_max,
        q_min_inv_angstrom=resolved_min,
        q_max_inv_angstrom=resolved_max,
        q_min_source="auto" if manual_min is None else "manual",
        q_max_source="auto" if manual_max is None else "manual",
    )


def create_q_bin_edges(
        q_range: ResolvedQRange,
        config: ReductionConfig,
) -> np.ndarray:
    """Create read-only linear or logarithmic edges for the resolved range."""

    if not isinstance(q_range, ResolvedQRange):
        raise TypeError("q_range must be a ResolvedQRange.")
    if not isinstance(config, ReductionConfig):
        raise TypeError("config must be a ReductionConfig.")

    q_min = q_range.q_min_inv_angstrom
    q_max = q_range.q_max_inv_angstrom
    edge_count = config.q_bin_count + 1

    if config.q_binning == "linear":
        edges = np.linspace(
            q_min,
            q_max,
            edge_count,
            dtype=np.float64,
        )
    else:
        if q_min <= 0:
            raise ValueError(
                "q minimum must be greater than zero for log binning."
            )
        edges = np.geomspace(
            q_min,
            q_max,
            edge_count,
            dtype=np.float64,
        )

    if not np.all(np.isfinite(edges)) or np.any(np.diff(edges) <= 0):
        raise ValueError(
            "q-bin edges must be finite and strictly increasing."
        )

    edges.setflags(write=False)
    return edges


def _validate_q_map(q_map: np.ndarray) -> np.ndarray:
    """Return q values as float64 after structural validation."""

    if not isinstance(q_map, np.ndarray):
        raise TypeError("q_map must be a numpy array.")
    if q_map.ndim != 2:
        raise ValueError("q_map must be a two-dimensional array.")
    if q_map.size == 0:
        raise ValueError("q_map must not be empty.")
    if not np.issubdtype(q_map.dtype, np.number) or np.issubdtype(
            q_map.dtype, np.complexfloating
    ):
        raise TypeError("q_map must contain real numeric values.")
    return np.asarray(q_map, dtype=np.float64)


def _resolve_valid_mask(
        valid_pixel_mask: Optional[np.ndarray],
        q_shape: tuple,
) -> np.ndarray:
    """Return a boolean mask matching the q-map shape."""

    if valid_pixel_mask is None:
        return np.ones(q_shape, dtype=bool)
    if not isinstance(valid_pixel_mask, np.ndarray):
        raise TypeError("valid_pixel_mask must be a numpy array.")
    if valid_pixel_mask.shape != q_shape:
        raise ValueError(
            "valid_pixel_mask must have the same shape as q_map."
        )
    if valid_pixel_mask.dtype != np.bool_:
        raise TypeError("valid_pixel_mask must contain boolean values.")
    return valid_pixel_mask


def _validate_manual_boundary(
        name: str,
        value: Optional[float],
        auto_min: float,
        auto_max: float,
) -> None:
    """Reject a manual boundary outside actual detector coverage."""

    if value is None:
        return
    if value < auto_min or value > auto_max:
        raise ValueError(
            f"manual {name} must lie within automatic q coverage "
            f"[{auto_min}, {auto_max}]."
        )


__all__ = [
    "ResolvedQRange",
    "create_q_bin_edges",
    "resolve_q_range",
]
