"""Versioned masks, reduction settings and workbench measurements."""

from collections.abc import Sequence
from dataclasses import asdict, fields
import os
from pathlib import Path
import tempfile
from typing import Any, Union

import yaml

from sans_reduction.io.workflow_config_reader import _UniqueKeyLoader
from sans_reduction.io.workflow_config_writer import _relative_posix
from sans_reduction.io.sensitivity import resolve_sensitivity_file
from sans_reduction.io.scan_group import resolve_scan_paths
from sans_reduction.models.task import InstrumentProfile, MeasurementDraft, ROLES
from sans_reduction.models.workflow import (
    AbsoluteCalibrationConfig, BatchConfig, CARR_SANS_INSTRUMENT_ID,
    _as_finite_float, _as_instrument_id, _as_optional_positive_float, _as_scan_references,
)
from sans_reduction.reduction.mask import MaskDefinition, MaskRegion, compile_valid_pixel_mask


_MEASUREMENT_FORMAT = "carr-sans-measurements"
_OPTIONAL_POSITIVE_FIELDS = (
    "sample_thickness_mm", "wavelength_angstrom", "sample_aperture_diameter_mm",
    "air_direct_attenuator_transmission",
)
_ATTENUATOR_UNCERTAINTY = "air_direct_attenuator_relative_standard_uncertainty"
_MEASUREMENT_FIELDS = ("sample_name", *_OPTIONAL_POSITIVE_FIELDS, _ATTENUATOR_UNCERTAINTY, *ROLES)


def read_document(path: Union[str, Path]) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8-sig") as stream:
        value = yaml.load(stream, Loader=_UniqueKeyLoader)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a mapping.")
    return value


def check_fields(value, allowed, required=()) -> None:
    if not isinstance(value, dict):
        raise TypeError("Expected a mapping.")
    unknown, missing = set(value) - set(allowed), set(required) - set(value)
    if unknown or missing:
        raise ValueError(f"Unknown fields: {sorted(map(str, unknown))}; missing fields: {sorted(missing)}")


def write_document(value: dict[str, Any], path: Union[str, Path], *, overwrite: bool = False) -> Path:
    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be boolean.")
    path = Path(path)
    if path.exists() and not overwrite:
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yaml.safe_dump(value, stream, allow_unicode=True, sort_keys=False)
        if path.exists() and not overwrite:
            raise FileExistsError(path)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


def read_mask(path: Union[str, Path]) -> MaskDefinition:
    value = read_document(path)
    keys = {"format", "version", "detector_shape", "regions"}
    check_fields(value, keys, keys)
    if value["format"] != MaskDefinition.FORMAT or type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("Unsupported mask format/version.")
    if not isinstance(value["regions"], list):
        raise TypeError("mask regions must be a list.")
    regions = []
    for region in value["regions"]:
        check_fields(region, {f.name for f in fields(MaskRegion)}, {"name", "type"})
        regions.append(MaskRegion(**region))
    definition = MaskDefinition(value["detector_shape"], tuple(regions))
    compile_valid_pixel_mask(definition)
    return definition


def write_mask(mask: MaskDefinition, path: Union[str, Path], *, overwrite: bool = False) -> Path:
    compile_valid_pixel_mask(mask)
    return write_document(mask.to_dict(), path, overwrite=overwrite)


def write_settings(profile: InstrumentProfile, options: BatchConfig, path: Union[str, Path], *, overwrite: bool = False) -> Path:
    if not isinstance(profile, InstrumentProfile) or not isinstance(options, BatchConfig):
        raise TypeError("Expected instrument profile and reduction options.")
    instrument = asdict(profile)
    if profile.sensitivity_file is None:
        del instrument["sensitivity_file"]
    else:
        instrument["sensitivity_file"] = _relative_posix(Path(path).parent, Path(profile.sensitivity_file))
    return write_document({"format": "carr-sans-reduction-settings", "schema_version": 1,
                           "instrument": instrument, "options": asdict(options)},
                          path, overwrite=overwrite)


def read_settings(path: Union[str, Path]) -> tuple[InstrumentProfile, BatchConfig]:
    value = read_document(path)
    keys = {"format", "schema_version", "instrument", "options"}
    check_fields(value, keys, keys)
    if value["format"] != "carr-sans-reduction-settings" or type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Unsupported settings format/version.")
    profile = value["instrument"]
    check_fields(profile, {f.name for f in fields(InstrumentProfile)})
    if "sensitivity_file" in profile:
        profile["sensitivity_file"] = resolve_sensitivity_file(profile["sensitivity_file"], Path(path))
    check_fields(value["options"], {f.name for f in fields(BatchConfig)})
    options = dict(value["options"])
    absolute = options.get("absolute_calibration", {})
    check_fields(absolute, {f.name for f in fields(AbsoluteCalibrationConfig)})
    options["absolute_calibration"] = AbsoluteCalibrationConfig(**absolute)
    result = InstrumentProfile(**profile), BatchConfig(**options)
    if result[0].instrument_id != result[1].instrument_id:
        raise ValueError("Instrument IDs differ.")
    return result


def _measurement_values(value: Any) -> dict[str, Any]:
    check_fields(value, _MEASUREMENT_FIELDS, _MEASUREMENT_FIELDS)
    values = dict(value)
    if not isinstance(values["sample_name"], str):
        raise TypeError("sample_name must be a string.")
    for field in _OPTIONAL_POSITIVE_FIELDS:
        values[field] = _as_optional_positive_float(field, values[field])
    transmission = values["air_direct_attenuator_transmission"]
    if transmission is not None and transmission > 1:
        raise ValueError("air_direct_attenuator_transmission must not exceed one.")
    values[_ATTENUATOR_UNCERTAINTY] = _as_finite_float(_ATTENUATOR_UNCERTAINTY, values[_ATTENUATOR_UNCERTAINTY])
    if values[_ATTENUATOR_UNCERTAINTY] < 0:
        raise ValueError(f"{_ATTENUATOR_UNCERTAINTY} must be non-negative.")
    for role in ROLES:
        refs = values[role]
        if not isinstance(refs, (list, tuple)):
            raise TypeError(f"{role} must be a sequence of scan references.")
        values[role] = list(_as_scan_references(role, refs)) if refs else []
    return values


def read_measurements(path: Union[str, Path]) -> tuple[MeasurementDraft, ...]:
    """Read editable measurements with fresh IDs and resolve their scan paths."""
    document = read_document(path)
    keys = {"format", "schema_version", "instrument_id", "measurements"}
    check_fields(document, keys, keys)
    if (document["format"] != _MEASUREMENT_FORMAT
            or type(document["schema_version"]) is not int or document["schema_version"] != 1):
        raise ValueError(f"{path}: unsupported measurement file format/version.")
    _as_instrument_id(document["instrument_id"])
    rows = document["measurements"]
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{path}: measurements must be a non-empty list.")
    measurements = []
    for index, row in enumerate(rows, start=1):
        try:
            values = _measurement_values(row)
            for role in ROLES:
                values[role] = resolve_scan_paths(values[role], sample_info_path=path)
            measurements.append(MeasurementDraft(**values))
        except (TypeError, ValueError) as error:
            raise type(error)(f"{path}: 测量第 {index} 行：{error}") from error
    return tuple(measurements)


def write_measurements(measurements: Sequence[MeasurementDraft], path: Union[str, Path], *,
                       overwrite: bool = False) -> Path:
    """Write measurement inputs and scan references as a standalone YAML file."""
    if not measurements:
        raise ValueError("没有可导出的测量。")
    rows = []
    for index, row in enumerate(measurements, start=1):
        if not isinstance(row, MeasurementDraft):
            raise TypeError(f"测量第 {index} 行必须是 MeasurementDraft。")
        try:
            rows.append(_measurement_values({field: getattr(row, field) for field in _MEASUREMENT_FIELDS}))
        except (TypeError, ValueError) as error:
            raise type(error)(f"测量第 {index} 行：{error}") from error
    return write_document({
        "format": _MEASUREMENT_FORMAT,
        "schema_version": 1,
        "instrument_id": CARR_SANS_INSTRUMENT_ID,
        "measurements": rows,
    }, path, overwrite=overwrite)
