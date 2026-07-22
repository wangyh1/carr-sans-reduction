"""Read and resolve YAML configuration for SANS reduction."""

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import fields
from numbers import Integral, Real
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

import yaml

from sans_reduction.models import Scan
from sans_reduction.reduction import ReductionConfig


logger = logging.getLogger(__name__)

DEFAULT_INSTRUMENT_CONFIG_PATH = (
    Path(__file__).resolve().parents[1]
    / "resources"
    / "instruments"
    / "carr.yaml"
)

_DERIVED_CONFIG_FIELDS = frozenset({
    "detector_distance_mm",
    "beam_center_x_pixel",
    "beam_center_y_pixel",
})
_READER_ONLY_FIELDS = frozenset({
    "detector_distance_offset_mm",
})
_CONFIG_FIELDS = frozenset(
    item.name for item in fields(ReductionConfig) if item.init
)
_INPUT_FIELDS = (_CONFIG_FIELDS - _DERIVED_CONFIG_FIELDS) | _READER_ONLY_FIELDS


def read_config_mapping(path: Union[str, Path]) -> Dict[str, Any]:
    """Read one YAML file as a configuration mapping.

    Empty YAML files are treated as empty mappings.  The function performs
    only syntax and top-level structure checks; scientific validation is
    delegated to :class:`ReductionConfig` after all sources are merged.
    """

    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")
    if not config_path.is_file():
        raise ValueError(f"Configuration path is not a file: {config_path}")
    if config_path.suffix.casefold() not in {".yaml", ".yml"}:
        raise ValueError(
            f"Configuration file must use .yaml or .yml: {config_path}"
        )

    try:
        with config_path.open("r", encoding="utf-8") as file:
            values = yaml.safe_load(file)
    except yaml.YAMLError as error:
        raise ValueError(
            f"Invalid YAML configuration: {config_path}"
        ) from error

    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise TypeError(
            f"YAML configuration must contain a mapping at the top level: "
            f"{config_path}"
        )
    return dict(values)


def read_reduction_config(
        config_path: Union[str, Path],
        *,
        scan: Scan,
        beam_center: Optional[Sequence] = None,
        instrument_config_path: Union[str, Path] = (
            DEFAULT_INSTRUMENT_CONFIG_PATH
        ),
        overrides: Optional[Mapping] = None,
) -> ReductionConfig:
    """Resolve one immutable :class:`ReductionConfig`.

    Values are merged in this order, from lowest to highest priority:

    ``instrument YAML < user YAML < explicit overrides``.

    The sample-to-detector distance is derived from the normalized integer
    motor position as
    ``scan.motor_positions[0] + detector_distance_offset_mm``.  Beam-centre
    coordinates are supplied by the direct-beam centring step and cannot be
    overridden by YAML.  Until that algorithm is available, omitting
    ``beam_center`` uses the detector's geometric centre.
    """

    if not isinstance(scan, Scan):
        raise TypeError("scan must be a Scan object.")
    if overrides is not None and not isinstance(overrides, Mapping):
        raise TypeError("overrides must be a mapping or None.")

    logger.debug(
        "Resolving reduction config: instrument=%s user=%s "
        "beam_center_supplied=%s overrides=%s",
        instrument_config_path,
        config_path,
        beam_center is not None,
        (
            sorted(repr(key) for key in overrides)
            if overrides is not None
            else []
        ),
    )

    instrument_values = read_config_mapping(instrument_config_path)
    user_values = read_config_mapping(config_path)
    override_values = {} if overrides is None else dict(overrides)

    _validate_input_fields(instrument_values, instrument_config_path)
    _validate_input_fields(user_values, config_path)
    _validate_input_fields(override_values, "explicit overrides")

    resolved_values: Dict[str, Any] = {}
    resolved_values.update(instrument_values)
    resolved_values.update(user_values)
    resolved_values.update(override_values)

    if "detector_distance_offset_mm" not in resolved_values:
        raise ValueError(
            "detector_distance_offset_mm is required to resolve the "
            "sample-to-detector distance."
        )
    distance_offset = _as_finite_float(
        "detector_distance_offset_mm",
        resolved_values.pop("detector_distance_offset_mm"),
    )

    if (
        scan.motor_positions is None
        or not isinstance(scan.motor_positions, tuple)
        or len(scan.motor_positions) != 2
        or any(
            isinstance(position, bool)
            or not isinstance(position, Integral)
            for position in scan.motor_positions
        )
    ):
        raise ValueError(
            "scan.motor_positions must contain exactly two integer "
            "millimetre positions."
        )
    detector_motor_position = _as_finite_float(
        "scan.motor_positions[0]",
        scan.motor_positions[0],
    )
    detector_distance = detector_motor_position + distance_offset

    if beam_center is None:
        beam_center_x, beam_center_y = _geometric_beam_center(scan)
    else:
        beam_center_x, beam_center_y = _as_beam_center(beam_center)
    resolved_values.update({
        "detector_distance_mm": detector_distance,
        "beam_center_x_pixel": beam_center_x,
        "beam_center_y_pixel": beam_center_y,
    })

    try:
        config = ReductionConfig(**resolved_values)
    except (TypeError, ValueError) as error:
        raise type(error)(
            f"Invalid resolved reduction configuration: {error}"
        ) from error

    logger.debug(
        "Reduction config resolved: normalization=%s q_binning=%s "
        "q_bins=%d distance_mm=%.6g beam_center=(%.6g, %.6g)",
        config.normalization_mode,
        config.q_binning,
        config.q_bin_count,
        config.detector_distance_mm,
        config.beam_center_x_pixel,
        config.beam_center_y_pixel,
    )
    return config


def _validate_input_fields(values: Mapping, source: Any) -> None:
    unknown_fields = set(values) - _INPUT_FIELDS
    if unknown_fields:
        names = ", ".join(sorted(repr(name) for name in unknown_fields))
        raise ValueError(
            f"Unknown or derived configuration field(s) in {source}: {names}."
        )


def _as_finite_float(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite.")
    return value


def _as_beam_center(beam_center: Sequence) -> Tuple[float, float]:
    if (
        isinstance(beam_center, (str, bytes))
        or not isinstance(beam_center, Sequence)
        or len(beam_center) != 2
    ):
        raise TypeError(
            "beam_center must be a two-value sequence in (x_pixel, y_pixel) "
            "order."
        )
    return (
        _as_finite_float("beam_center[0]", beam_center[0]),
        _as_finite_float("beam_center[1]", beam_center[1]),
    )


def _geometric_beam_center(scan: Scan) -> Tuple[float, float]:
    """Return the detector geometric centre in pixel-centre coordinates."""

    detector_shape = scan.detector_shape
    if detector_shape is None or len(detector_shape) != 2:
        raise ValueError(
            "scan.detector_data must be two-dimensional to derive the "
            "geometric beam centre."
        )
    height, width = detector_shape
    if height <= 0 or width <= 0:
        raise ValueError(
            "scan.detector_data must not be empty when deriving the "
            "geometric beam centre."
        )
    return (
        (width - 1) / 2.0,
        (height - 1) / 2.0,
    )


__all__ = [
    "DEFAULT_INSTRUMENT_CONFIG_PATH",
    "read_config_mapping",
    "read_reduction_config",
]
