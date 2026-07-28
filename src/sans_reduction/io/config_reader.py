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
from sans_reduction.models.workflow import BatchConfig, InstrumentConfig
from sans_reduction.reduction import ReductionConfig


logger = logging.getLogger(__name__)

_DERIVED_CONFIG_FIELDS = frozenset({
    "detector_distance_mm",
    "beam_center_x_pixel",
    "beam_center_y_pixel",
})
_READER_ONLY_FIELDS = frozenset({
    "detector_distance_offset_mm",
})
_REQUIRED_FILE_FIELDS = frozenset({
    "pixel_size_x_mm",
    "pixel_size_y_mm",
    "detector_distance_offset_mm",
})
_CONFIG_FIELDS = frozenset(
    item.name for item in fields(ReductionConfig) if item.init
)
_INPUT_FIELDS = (_CONFIG_FIELDS - _DERIVED_CONFIG_FIELDS) | _READER_ONLY_FIELDS
_Q_RANGE_FIELDS = frozenset({
    "q_min_inv_angstrom",
    "q_max_inv_angstrom",
})


def read_config_mapping(path: Union[str, Path]) -> Dict[str, Any]:
    """Read one YAML file as a configuration mapping.

    Empty YAML files are treated as empty mappings.  The function performs
    only syntax and top-level structure checks; scientific validation is
    delegated to :class:`ReductionConfig` after the selected values are
    resolved.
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
        wavelength_angstrom: Real,
        beam_center: Optional[Sequence] = None,
        overrides: Optional[Mapping] = None,
) -> ReductionConfig:
    """Resolve one immutable :class:`ReductionConfig`.

    One explicitly selected YAML file contains reduction parameters, detector
    geometry, and calibration values.  Configurable values are resolved from
    lowest to highest priority:

    ``selected YAML < explicit overrides``.

    ``wavelength_angstrom`` is an explicit per-reduction input.
    ``detector_distance_offset_mm`` and pixel sizes must be present in the
    selected YAML.  The ``auto`` token for either q-range boundary is
    normalized to the internal automatic-boundary representation.  No
    default path or implicit fallback configuration is used.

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
        "Resolving reduction config: config=%s "
        "beam_center_supplied=%s overrides=%s",
        config_path,
        beam_center is not None,
        (
            sorted(repr(key) for key in overrides)
            if overrides is not None
            else []
        ),
    )

    config_values = read_config_mapping(config_path)
    override_values = {} if overrides is None else dict(overrides)

    _validate_input_fields(config_values, config_path)
    _validate_input_fields(override_values, "explicit overrides")
    _normalize_q_range_tokens(config_values, config_path)
    _normalize_q_range_tokens(override_values, "explicit overrides")

    missing_fields = _REQUIRED_FILE_FIELDS - set(config_values)
    if missing_fields:
        names = ", ".join(sorted(missing_fields))
        raise ValueError(
            f"Configuration {config_path} is missing required field(s): "
            f"{names}."
        )

    resolved_values: Dict[str, Any] = dict(config_values)
    resolved_values.update(override_values)
    distance_offset = _as_finite_float(
        "detector_distance_offset_mm",
        resolved_values.pop("detector_distance_offset_mm"),
    )
    resolved_values["wavelength_angstrom"] = wavelength_angstrom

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


def resolve_workflow_reduction_config(
        *,
        instrument: InstrumentConfig,
        batch: BatchConfig,
        scan: Scan,
        wavelength_angstrom: Real,
        sample_thickness_mm: Real,
        sample_transmission: Optional[Real] = None,
        empty_cell_transmission: Optional[Real] = None,
) -> ReductionConfig:
    """Resolve one measurement from the three-level workflow configuration."""

    if not isinstance(instrument, InstrumentConfig):
        raise TypeError("instrument must be an InstrumentConfig.")
    if not isinstance(batch, BatchConfig):
        raise TypeError("batch must be a BatchConfig.")
    if not isinstance(scan, Scan):
        raise TypeError("scan must be a Scan.")
    if batch.instrument_id != instrument.instrument_id:
        raise ValueError(
            "batch instrument_id must match the instrument configuration."
        )
    if scan.detector_shape != instrument.detector_shape:
        raise ValueError(
            "sample detector shape does not match the instrument "
            f"configuration: sample={scan.detector_shape}, "
            f"instrument={instrument.detector_shape}."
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
            "sample scattering data header must contain exactly two integer "
            "motor positions in millimetres."
        )
    motor_position = int(scan.motor_positions[0])
    beam_center_x, beam_center_y = instrument.beam_center_for(
        motor_position
    )
    values = batch.reduction_values()
    values.update({
        "wavelength_angstrom": wavelength_angstrom,
        "detector_distance_mm": (
            motor_position + instrument.detector_distance_offset_mm
        ),
        "beam_center_x_pixel": beam_center_x,
        "beam_center_y_pixel": beam_center_y,
        "pixel_size_x_mm": instrument.pixel_size_x_mm,
        "pixel_size_y_mm": instrument.pixel_size_y_mm,
        "sample_transmission": sample_transmission,
        "empty_cell_transmission": empty_cell_transmission,
        "sample_thickness_mm": sample_thickness_mm,
    })
    try:
        return ReductionConfig(**values)
    except (TypeError, ValueError) as error:
        raise type(error)(
            f"Invalid resolved workflow reduction configuration: {error}"
        ) from error


def _validate_input_fields(values: Mapping, source: Any) -> None:
    unknown_fields = set(values) - _INPUT_FIELDS
    if unknown_fields:
        names = ", ".join(sorted(repr(name) for name in unknown_fields))
        raise ValueError(
            f"Unknown or derived configuration field(s) in {source}: {names}."
        )


def _normalize_q_range_tokens(values: Dict[str, Any], source: Any) -> None:
    for field_name in _Q_RANGE_FIELDS:
        if field_name not in values:
            continue
        value = values[field_name]
        if value == "auto":
            values[field_name] = None
        elif value is None:
            raise ValueError(
                f"{field_name} in {source} must use 'auto' instead of null."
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
    "read_config_mapping",
    "read_reduction_config",
    "resolve_workflow_reduction_config",
]
