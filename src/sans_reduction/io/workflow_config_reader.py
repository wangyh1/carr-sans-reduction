"""Read the instrument, batch, and sample-information YAML documents."""

from collections.abc import Mapping, Set
from pathlib import Path
from typing import Any, Union

import yaml

from sans_reduction.models.workflow import (
    AbsoluteCalibrationConfig,
    BatchConfig,
    ExperimentalConditions,
    InstrumentConfig,
    MeasurementInfo,
    PositionCalibration,
    SampleInfo,
)
from sans_reduction.reduction import MaskDefinition, MaskRegion

from .sensitivity import resolve_sensitivity_file


_INSTRUMENT_FIELDS = frozenset({
    "schema_version",
    "instrument_id",
    "detector",
    "position_calibrations",
})
_DETECTOR_FIELDS = frozenset({
    "shape",
    "pixel_size_mm",
    "detector_distance_offset_mm",
    "mask",
})
_MASK_FIELDS = frozenset({"regions"})
_CALIBRATION_FIELDS = frozenset({
    "detector_motor_position_mm",
    "beam_center_pixel",
})
_BATCH_FIELDS = frozenset({
    "schema_version",
    "instrument_id",
    "normalization_mode",
    "q_binning",
    "q_bin_count",
    "q_min_inv_angstrom",
    "q_max_inv_angstrom",
    "auto_mask_beamstop",
    "subtract_blocked_beam",
    "subtract_dark_current",
    "apply_sensitivity",
    "apply_transmission",
    "subtract_empty_cell",
    "apply_thickness",
    "absolute_calibration",
    "transmission",
})
_ABSOLUTE_CALIBRATION_FIELDS = frozenset({
    "enabled",
    "threshold_ratio",
    "morphology_size",
    "smoothing_sigma_pixels",
    "roi_dilation_iterations",
})
_TRANSMISSION_FIELDS = frozenset({
    "threshold_ratio",
    "morphology_size",
    "smoothing_sigma_pixels",
    "roi_dilation_iterations",
})
_SAMPLE_INFO_FIELDS = frozenset({
    "schema_version",
    "instrument_id",
    "experimental_conditions",
    "measurements",
})
_CONDITION_FIELDS = frozenset({
    "sample_aperture_diameter_mm",
    "wavelength_angstrom",
})
_MEASUREMENT_FIELDS = frozenset({
    "sample_name",
    "sample_thickness_mm",
    "sample_scattering",
    "empty_cell_scattering",
    "sample_direct",
    "empty_cell_direct",
    "air_direct",
    "air_direct_attenuator_transmission",
    "air_direct_attenuator_relative_standard_uncertainty",
})
_REQUIRED_MEASUREMENT_FIELDS = frozenset({
    "sample_name",
    "sample_thickness_mm",
    "sample_scattering",
    "empty_cell_scattering",
    "sample_direct",
    "empty_cell_direct",
    "air_direct",
})
_COMMON_REGION_FIELDS = frozenset({"name", "type", "enabled"})
_REGION_FIELDS = {
    "rectangle": _COMMON_REGION_FIELDS | {"x_range", "y_range"},
    "edge": _COMMON_REGION_FIELDS | {"width_pixels"},
}


class _UniqueKeyLoader(yaml.SafeLoader):
    """YAML loader that rejects duplicate mapping keys."""


def _construct_unique_mapping(
        loader: _UniqueKeyLoader,
        node: yaml.MappingNode,
        deep: bool = False,
) -> dict:
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def read_instrument_config(
        path: Union[str, Path],
) -> InstrumentConfig:
    """Read stable detector geometry, embedded mask, and calibrations."""

    source_path, values = _read_yaml_mapping(path, "instrument configuration")
    _validate_fields(
        values,
        allowed=_INSTRUMENT_FIELDS,
        required=_INSTRUMENT_FIELDS,
        source=f"instrument configuration {source_path}",
    )
    detector = _as_mapping(
        values["detector"],
        f"detector in {source_path}",
    )
    _validate_fields(
        detector,
        allowed=_DETECTOR_FIELDS | {"sensitivity_file"},
        required=_DETECTOR_FIELDS,
        source=f"detector in {source_path}",
    )
    mask = _as_mapping(
        detector["mask"],
        f"detector mask in {source_path}",
    )
    _validate_fields(
        mask,
        allowed=_MASK_FIELDS,
        required=_MASK_FIELDS,
        source=f"detector mask in {source_path}",
    )
    regions_value = mask["regions"]
    if not isinstance(regions_value, list):
        raise TypeError(
            f"detector mask regions in {source_path} must be a YAML sequence."
        )
    regions = tuple(
        _parse_mask_region(
            item,
            index=index,
            source=source_path,
        )
        for index, item in enumerate(regions_value)
    )

    calibrations_value = values["position_calibrations"]
    if not isinstance(calibrations_value, list):
        raise TypeError(
            f"position_calibrations in {source_path} must be a YAML sequence."
        )
    calibrations = []
    for index, value in enumerate(calibrations_value):
        location = f"position_calibrations[{index}] in {source_path}"
        mapping = _as_mapping(value, location)
        _validate_fields(
            mapping,
            allowed=_CALIBRATION_FIELDS,
            required=_CALIBRATION_FIELDS,
            source=location,
        )
        calibrations.append(PositionCalibration(
            detector_motor_position_mm=(
                mapping["detector_motor_position_mm"]
            ),
            beam_center_pixel=mapping["beam_center_pixel"],
        ))

    pixel_size = detector["pixel_size_mm"]
    if (
        isinstance(pixel_size, (str, bytes))
        or not isinstance(pixel_size, list)
        or len(pixel_size) != 2
    ):
        raise TypeError(
            f"pixel_size_mm in {source_path} must contain [x_mm, y_mm]."
        )
    try:
        mask_definition = MaskDefinition(
            detector_shape=detector["shape"],
            regions=regions,
        )
        return InstrumentConfig(
            schema_version=values["schema_version"],
            instrument_id=values["instrument_id"],
            detector_shape=detector["shape"],
            pixel_size_x_mm=pixel_size[0],
            pixel_size_y_mm=pixel_size[1],
            detector_distance_offset_mm=(
                detector["detector_distance_offset_mm"]
            ),
            mask_definition=mask_definition,
            position_calibrations=tuple(calibrations),
            sensitivity_file=(
                resolve_sensitivity_file(detector["sensitivity_file"], source_path)
                if "sensitivity_file" in detector else None
            ),
        )
    except (TypeError, ValueError) as error:
        raise type(error)(
            f"Invalid instrument configuration {source_path}: {error}"
        ) from error


def read_batch_config(path: Union[str, Path]) -> BatchConfig:
    """Read batch-wide reduction and transmission parameters."""

    source_path, values = _read_yaml_mapping(path, "batch configuration")
    _validate_fields(
        values,
        allowed=_BATCH_FIELDS,
        required={
            "schema_version",
            "instrument_id",
            "absolute_calibration",
        },
        source=f"batch configuration {source_path}",
    )
    transmission = _as_mapping(
        values.get("transmission", {}),
        f"transmission in {source_path}",
    )
    _validate_fields(
        transmission,
        allowed=_TRANSMISSION_FIELDS,
        required=set(),
        source=f"transmission in {source_path}",
    )
    constructor_values = {
        key: value
        for key, value in values.items()
        if key not in {"transmission", "absolute_calibration"}
    }
    for source_name, target_name in (
        ("threshold_ratio", "transmission_threshold_ratio"),
        ("morphology_size", "transmission_morphology_size"),
        (
            "smoothing_sigma_pixels",
            "transmission_smoothing_sigma_pixels",
        ),
        (
            "roi_dilation_iterations",
            "transmission_roi_dilation_iterations",
        ),
    ):
        if source_name in transmission:
            constructor_values[target_name] = transmission[source_name]
    for field_name in ("q_min_inv_angstrom", "q_max_inv_angstrom"):
        if field_name not in constructor_values:
            continue
        value = constructor_values[field_name]
        if value == "auto":
            constructor_values[field_name] = None
        elif value is None:
            raise ValueError(
                f"{field_name} in {source_path} must use 'auto' instead "
                "of null."
            )
    constructor_values["absolute_calibration"] = (
        _parse_absolute_calibration(
            values["absolute_calibration"],
            source_path=source_path,
        )
    )
    try:
        return BatchConfig(**constructor_values)
    except (TypeError, ValueError) as error:
        raise type(error)(
            f"Invalid batch configuration {source_path}: {error}"
        ) from error


def _parse_absolute_calibration(
        value: Any,
        *,
        source_path: Path,
) -> AbsoluteCalibrationConfig:
    location = f"absolute_calibration in {source_path}"
    mapping = _as_mapping(value, location)
    _validate_fields(
        mapping,
        allowed=_ABSOLUTE_CALIBRATION_FIELDS,
        required={"enabled"},
        source=location,
    )
    try:
        return AbsoluteCalibrationConfig(**mapping)
    except (TypeError, ValueError) as error:
        raise type(error)(f"Invalid {location}: {error}") from error


def read_sample_info(path: Union[str, Path]) -> SampleInfo:
    """Read experimental conditions and all measurement file groups."""

    source_path, values = _read_yaml_mapping(path, "sample information")
    _validate_fields(
        values,
        allowed=_SAMPLE_INFO_FIELDS,
        required=_SAMPLE_INFO_FIELDS,
        source=f"sample information {source_path}",
    )
    conditions = _as_mapping(
        values["experimental_conditions"],
        f"experimental_conditions in {source_path}",
    )
    _validate_fields(
        conditions,
        allowed=_CONDITION_FIELDS,
        required=_CONDITION_FIELDS,
        source=f"experimental_conditions in {source_path}",
    )
    measurements_value = values["measurements"]
    if not isinstance(measurements_value, list):
        raise TypeError(
            f"measurements in {source_path} must be a YAML sequence."
        )
    measurements = []
    for index, value in enumerate(measurements_value):
        location = f"measurements[{index}] in {source_path}"
        mapping = _as_mapping(value, location)
        _validate_fields(
            mapping,
            allowed=_MEASUREMENT_FIELDS,
            required=_REQUIRED_MEASUREMENT_FIELDS,
            source=location,
        )
        try:
            measurements.append(MeasurementInfo(**mapping))
        except (TypeError, ValueError) as error:
            raise type(error)(f"Invalid {location}: {error}") from error
    try:
        return SampleInfo(
            schema_version=values["schema_version"],
            instrument_id=values["instrument_id"],
            experimental_conditions=ExperimentalConditions(**conditions),
            measurements=tuple(measurements),
        )
    except (TypeError, ValueError) as error:
        raise type(error)(
            f"Invalid sample information {source_path}: {error}"
        ) from error


def _parse_mask_region(
        value: Any,
        *,
        index: int,
        source: Path,
) -> MaskRegion:
    location = f"detector mask regions[{index}] in {source}"
    mapping = _as_mapping(value, location)
    if "type" not in mapping:
        raise ValueError(f"{location} is missing required field: type.")
    region_type = mapping["type"]
    if not isinstance(region_type, str):
        raise TypeError(f"{location} type must be a string.")
    normalized_type = region_type.strip().casefold()
    allowed_fields = _REGION_FIELDS.get(normalized_type)
    if allowed_fields is None:
        allowed = ", ".join(sorted(_REGION_FIELDS))
        raise ValueError(f"{location} type must be one of: {allowed}.")
    required_fields = (
        {"name", "type", "x_range", "y_range"}
        if normalized_type == "rectangle"
        else {"name", "type", "width_pixels"}
    )
    _validate_fields(
        mapping,
        allowed=allowed_fields,
        required=required_fields,
        source=location,
    )
    try:
        return MaskRegion(
            name=mapping["name"],
            type=normalized_type,
            enabled=mapping.get("enabled", True),
            x_range=mapping.get("x_range"),
            y_range=mapping.get("y_range"),
            width_pixels=mapping.get("width_pixels"),
        )
    except (TypeError, ValueError) as error:
        raise type(error)(f"Invalid {location}: {error}") from error


def _read_yaml_mapping(
        path: Union[str, Path],
        document_name: str,
) -> tuple[Path, dict]:
    source_path = _as_yaml_file(path, document_name)
    try:
        with source_path.open("r", encoding="utf-8") as stream:
            values = yaml.load(stream, Loader=_UniqueKeyLoader)
    except UnicodeDecodeError as error:
        raise ValueError(
            f"{document_name.capitalize()} is not UTF-8: {source_path}"
        ) from error
    except yaml.YAMLError as error:
        raise ValueError(
            f"Invalid {document_name} YAML {source_path}: {error}"
        ) from error
    if not isinstance(values, Mapping):
        raise TypeError(
            f"{document_name.capitalize()} must contain a mapping at the "
            f"top level: {source_path}"
        )
    return source_path, dict(values)


def _as_yaml_file(
        path: Union[str, Path],
        document_name: str,
) -> Path:
    try:
        result = Path(path)
    except TypeError as error:
        raise TypeError(
            f"{document_name} path must be a string or pathlib.Path."
        ) from error
    if not result.exists():
        raise FileNotFoundError(
            f"{document_name.capitalize()} file not found: {result}"
        )
    if not result.is_file():
        raise ValueError(
            f"{document_name.capitalize()} path is not a file: {result}"
        )
    if result.suffix.casefold() not in {".yaml", ".yml"}:
        raise ValueError(
            f"{document_name.capitalize()} file must use .yaml or .yml: "
            f"{result}"
        )
    return result


def _as_mapping(value: Any, source: str) -> dict:
    if not isinstance(value, Mapping):
        raise TypeError(f"{source} must be a mapping.")
    return dict(value)


def _validate_fields(
        values: Mapping,
        *,
        allowed: Set,
        required: Set,
        source: str,
) -> None:
    unknown = set(values) - set(allowed)
    if unknown:
        names = ", ".join(sorted(repr(name) for name in unknown))
        raise ValueError(f"Unknown field(s) in {source}: {names}.")
    missing = set(required) - set(values)
    if missing:
        names = ", ".join(sorted(missing))
        raise ValueError(f"{source} is missing required field(s): {names}.")


__all__ = [
    "read_batch_config",
    "read_instrument_config",
    "read_sample_info",
]
