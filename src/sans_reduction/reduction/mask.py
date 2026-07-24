"""Validated detector-mask definitions and boolean-mask compilation."""

from collections.abc import Sequence
from dataclasses import dataclass
from numbers import Integral
from typing import Any, ClassVar, Optional

import numpy as np


@dataclass(frozen=True)
class MaskRegion:
    """One named exclusion region in detector pixel coordinates."""

    name: str
    type: str
    enabled: bool = True
    x_range: Optional[tuple[int, int]] = None
    y_range: Optional[tuple[int, int]] = None
    width_pixels: Optional[int] = None

    _TYPES: ClassVar[frozenset[str]] = frozenset({
        "rectangle",
        "edge",
    })

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("mask region name must be a non-empty string.")
        if not isinstance(self.type, str):
            raise TypeError("mask region type must be a string.")
        region_type = self.type.strip().casefold()
        if region_type not in self._TYPES:
            allowed = ", ".join(sorted(self._TYPES))
            raise ValueError(
                f"mask region type must be one of: {allowed}."
            )
        if not isinstance(self.enabled, bool):
            raise TypeError("mask region enabled must be a boolean.")

        x_range = self.x_range
        y_range = self.y_range
        width_pixels = self.width_pixels
        if region_type == "rectangle":
            x_range = _normalize_index_range("x_range", x_range)
            y_range = _normalize_index_range("y_range", y_range)
            if width_pixels is not None:
                raise ValueError(
                    "rectangle mask regions must not define width_pixels."
                )
        else:
            if x_range is not None or y_range is not None:
                raise ValueError(
                    "edge mask regions must not define x_range or y_range."
                )
            width_pixels = _as_positive_integer(
                "width_pixels",
                width_pixels,
            )

        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "type", region_type)
        object.__setattr__(self, "x_range", x_range)
        object.__setattr__(self, "y_range", y_range)
        object.__setattr__(self, "width_pixels", width_pixels)

    def to_dict(self) -> dict[str, Any]:
        """Return the normalized region in JSON-compatible form."""

        result = {
            "name": self.name,
            "type": self.type,
            "enabled": self.enabled,
        }
        if self.type == "rectangle":
            result["x_range"] = list(self.x_range)
            result["y_range"] = list(self.y_range)
        else:
            result["width_pixels"] = self.width_pixels
        return result


@dataclass(frozen=True)
class MaskDefinition:
    """A versioned collection of detector exclusion regions."""

    detector_shape: tuple[int, int]
    regions: tuple[MaskRegion, ...]

    FORMAT: ClassVar[str] = "carr-sans-mask"
    VERSION: ClassVar[int] = 1

    def __post_init__(self) -> None:
        detector_shape = _normalize_detector_shape(self.detector_shape)
        if (
            isinstance(self.regions, (str, bytes))
            or not isinstance(self.regions, Sequence)
        ):
            raise TypeError("mask regions must be a sequence.")
        regions = tuple(self.regions)
        if any(not isinstance(region, MaskRegion) for region in regions):
            raise TypeError(
                "mask regions must contain only MaskRegion objects."
            )

        names = [region.name for region in regions]
        duplicate_names = sorted({
            name for name in names if names.count(name) > 1
        })
        if duplicate_names:
            names_text = ", ".join(repr(name) for name in duplicate_names)
            raise ValueError(
                f"mask region names must be unique; duplicates: {names_text}."
            )

        rows, columns = detector_shape
        for region in regions:
            if region.type == "rectangle":
                x_min, x_max = region.x_range
                y_min, y_max = region.y_range
                if x_min < 0 or x_max >= columns:
                    raise ValueError(
                        f"mask region {region.name!r} x_range must lie "
                        f"within [0, {columns - 1}]."
                    )
                if y_min < 0 or y_max >= rows:
                    raise ValueError(
                        f"mask region {region.name!r} y_range must lie "
                        f"within [0, {rows - 1}]."
                    )
            elif (
                region.width_pixels * 2 >= rows
                or region.width_pixels * 2 >= columns
            ):
                raise ValueError(
                    f"mask region {region.name!r} width_pixels must leave "
                    "at least one interior detector pixel."
                )

        object.__setattr__(self, "detector_shape", detector_shape)
        object.__setattr__(self, "regions", regions)

    def to_dict(self) -> dict[str, Any]:
        """Return the normalized definition in JSON-compatible form."""

        return {
            "format": self.FORMAT,
            "version": self.VERSION,
            "detector_shape": list(self.detector_shape),
            "regions": [region.to_dict() for region in self.regions],
        }


def compile_valid_pixel_mask(
        definition: MaskDefinition,
        *,
        detector_shape: Optional[Sequence] = None,
) -> np.ndarray:
    """Compile exclusion regions into ``True = valid`` pixel semantics."""

    if not isinstance(definition, MaskDefinition):
        raise TypeError("definition must be a MaskDefinition object.")
    resolved_shape = (
        definition.detector_shape
        if detector_shape is None
        else _normalize_detector_shape(detector_shape)
    )
    if resolved_shape != definition.detector_shape:
        raise ValueError(
            "mask detector_shape does not match the sample detector shape: "
            f"mask={definition.detector_shape}, sample={resolved_shape}."
        )

    valid_pixel_mask = np.ones(resolved_shape, dtype=np.bool_)
    for region in definition.regions:
        if not region.enabled:
            continue
        if region.type == "rectangle":
            x_min, x_max = region.x_range
            y_min, y_max = region.y_range
            valid_pixel_mask[
                y_min:y_max + 1,
                x_min:x_max + 1,
            ] = False
        else:
            width = region.width_pixels
            valid_pixel_mask[:width, :] = False
            valid_pixel_mask[-width:, :] = False
            valid_pixel_mask[:, :width] = False
            valid_pixel_mask[:, -width:] = False

    if not np.any(valid_pixel_mask):
        raise ValueError("mask definition excludes every detector pixel.")
    return valid_pixel_mask


def _normalize_detector_shape(value: Sequence) -> tuple[int, int]:
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(
            "detector_shape must contain exactly two integer values."
        )
    rows = _as_positive_integer("detector_shape[0]", value[0])
    columns = _as_positive_integer("detector_shape[1]", value[1])
    return rows, columns


def _normalize_index_range(
        name: str,
        value: Optional[Sequence],
) -> tuple[int, int]:
    if (
        value is None
        or isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(f"{name} must contain exactly two integer values.")
    first = _as_integer(f"{name}[0]", value[0])
    second = _as_integer(f"{name}[1]", value[1])
    return min(first, second), max(first, second)


def _as_positive_integer(name: str, value: Any) -> int:
    result = _as_integer(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_integer(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be an integer.")
    return int(value)


__all__ = [
    "MaskDefinition",
    "MaskRegion",
    "compile_valid_pixel_mask",
]
