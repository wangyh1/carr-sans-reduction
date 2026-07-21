"""Core configuration and algorithms for SANS reduction."""

from .config import ReductionConfig
from .normalization import (
    MONITOR_REFERENCE_COUNTS,
    TIME_REFERENCE_SECONDS,
    NormalizationResult,
    normalize_detector_data,
)
from .q_mapping import calculate_q_map
from .q_range import ResolvedQRange, create_q_bin_edges, resolve_q_range
from .radial_average import radial_average

__all__ = [
    "MONITOR_REFERENCE_COUNTS",
    "NormalizationResult",
    "ReductionConfig",
    "ResolvedQRange",
    "TIME_REFERENCE_SECONDS",
    "calculate_q_map",
    "create_q_bin_edges",
    "normalize_detector_data",
    "radial_average",
    "resolve_q_range",
]
