"""Read versioned detector-mask definitions from YAML."""

from collections.abc import Mapping
from pathlib import Path
from typing import AbstractSet, Any, Sequence, Union

import numpy as np
import yaml

from sans_reduction.reduction.mask import (
    MaskDefinition,
    MaskRegion,
    compile_valid_pixel_mask,
)


_TOP_LEVEL_FIELDS = frozenset({
    "format",
    "version",
    "detector_shape",
    "regions",
})
_COMMON_REGION_FIELDS = frozenset({
    "name",
    "type",
    "enabled",
})
_REGION_FIELDS = {
    "rectangle": _COMMON_REGION_FIELDS | {"x_range", "y_range"},
    "edge": _COMMON_REGION_FIELDS | {"width_pixels"},
}


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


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


def read_mask_definition(path: Union[str, Path]) -> MaskDefinition:
    """Read and validate one versioned YAML detector-mask definition."""

    mask_path = _as_yaml_file(path)
    try:
        with mask_path.open("r", encoding="utf-8") as stream:
            values = yaml.load(stream, Loader=_UniqueKeyLoader)
    except UnicodeDecodeError as error:
        raise ValueError(f"Mask file is not UTF-8: {mask_path}") from error
    except yaml.YAMLError as error:
        raise ValueError(
            f"Invalid YAML mask file {mask_path}: {error}"
        ) from error

    if not isinstance(values, Mapping):
        raise TypeError(
            f"YAML mask must contain a mapping at the top level: {mask_path}"
        )
    _validate_fields(
        values,
        allowed=_TOP_LEVEL_FIELDS,
        required=_TOP_LEVEL_FIELDS,
        source=f"mask file {mask_path}",
    )
    if values["format"] != MaskDefinition.FORMAT:
        raise ValueError(
            f"Mask format must be {MaskDefinition.FORMAT!r}: {mask_path}"
        )
    version = values["version"]
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != MaskDefinition.VERSION
    ):
        raise ValueError(
            f"Mask version must be {MaskDefinition.VERSION}: {mask_path}"
        )

    raw_regions = values["regions"]
    if not isinstance(raw_regions, list):
        raise TypeError(
            f"Mask regions must be a YAML sequence: {mask_path}"
        )
    regions = tuple(
        _parse_region(region, index=index, source=mask_path)
        for index, region in enumerate(raw_regions)
    )
    try:
        return MaskDefinition(
            detector_shape=values["detector_shape"],
            regions=regions,
        )
    except (TypeError, ValueError) as error:
        raise type(error)(
            f"Invalid mask definition in {mask_path}: {error}"
        ) from error


def read_valid_pixel_mask(
        path: Union[str, Path],
        *,
        detector_shape: Sequence,
) -> np.ndarray:
    """Read YAML and compile a boolean valid-pixel matrix."""

    definition = read_mask_definition(path)
    return compile_valid_pixel_mask(
        definition,
        detector_shape=detector_shape,
    )


def _parse_region(
        value: Any,
        *,
        index: int,
        source: Path,
) -> MaskRegion:
    location = f"mask region {index} in {source}"
    if not isinstance(value, Mapping):
        raise TypeError(f"{location} must be a mapping.")
    if "type" not in value:
        raise ValueError(f"{location} is missing required field: type.")
    region_type = value["type"]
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
        value,
        allowed=allowed_fields,
        required=required_fields,
        source=location,
    )
    try:
        return MaskRegion(
            name=value["name"],
            type=normalized_type,
            enabled=value.get("enabled", True),
            x_range=value.get("x_range"),
            y_range=value.get("y_range"),
            width_pixels=value.get("width_pixels"),
        )
    except (TypeError, ValueError) as error:
        raise type(error)(f"Invalid {location}: {error}") from error


def _validate_fields(
        values: Mapping,
        *,
        allowed: AbstractSet,
        required: AbstractSet,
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


def _as_yaml_file(path: Union[str, Path]) -> Path:
    try:
        mask_path = Path(path)
    except TypeError as error:
        raise TypeError(
            "mask path must be a string or pathlib.Path."
        ) from error
    if not mask_path.exists():
        raise FileNotFoundError(f"Mask file not found: {mask_path}")
    if not mask_path.is_file():
        raise ValueError(f"Mask path is not a file: {mask_path}")
    if mask_path.suffix.casefold() not in {".yaml", ".yml"}:
        raise ValueError(
            f"Mask file must use .yaml or .yml: {mask_path}"
        )
    return mask_path


__all__ = [
    "read_mask_definition",
    "read_valid_pixel_mask",
]
