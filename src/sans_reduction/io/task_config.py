"""Versioned independent masks and reusable reduction settings."""

from dataclasses import asdict, fields
import os
from pathlib import Path
import tempfile
from typing import Any, Union

import yaml

from sans_reduction.io.workflow_config_reader import _UniqueKeyLoader
from sans_reduction.models.task import InstrumentProfile
from sans_reduction.models.workflow import BatchConfig, AbsoluteCalibrationConfig
from sans_reduction.reduction.mask import MaskDefinition, MaskRegion, compile_valid_pixel_mask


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
    return write_document({"format": "carr-sans-reduction-settings", "schema_version": 1,
                           "instrument": asdict(profile), "options": asdict(options)},
                          path, overwrite=overwrite)


def read_settings(path: Union[str, Path]) -> tuple[InstrumentProfile, BatchConfig]:
    value = read_document(path)
    keys = {"format", "schema_version", "instrument", "options"}
    check_fields(value, keys, keys)
    if value["format"] != "carr-sans-reduction-settings" or type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Unsupported settings format/version.")
    profile = value["instrument"]
    check_fields(profile, {f.name for f in fields(InstrumentProfile)})
    check_fields(value["options"], {f.name for f in fields(BatchConfig)})
    options = dict(value["options"])
    absolute = options.get("absolute_calibration", {})
    check_fields(absolute, {f.name for f in fields(AbsoluteCalibrationConfig)})
    options["absolute_calibration"] = AbsoluteCalibrationConfig(**absolute)
    result = InstrumentProfile(**profile), BatchConfig(**options)
    if result[0].instrument_id != result[1].instrument_id:
        raise ValueError("Instrument IDs differ.")
    return result
