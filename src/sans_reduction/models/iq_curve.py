"""One-dimensional SANS intensity curve data model."""

from copy import deepcopy
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

import numpy as np


@dataclass(frozen=True, eq=False)
class IqCurve:
    """Result of reducing one SANS scan to a one-dimensional I(q) curve.

    The model stores calculation results only.  It does not perform reduction,
    plotting, or file output.  All arrays are copied and made read-only during
    construction so later changes to working arrays cannot alter the result.

    Parameters
    ----------
    source_scan_id:
        Identifier of the sample Scan used to produce this curve.
    q:
        One-dimensional array containing the centre of each q bin.
    intensity:
        One-dimensional I(q) values.  Negative values are permitted because
        they can occur after background subtraction.
    uncertainty:
        One-dimensional non-negative uncertainty values dI(q).
    n_pixels:
        Number of valid detector pixels contributing to each q bin.
    q_unit:
        Unit of q.  The project-wide default is inverse angstrom.
    intensity_unit:
        ``"relative"`` before absolute scaling, or an absolute unit such as
        ``"1/cm"`` after scaling.
    metadata:
        Small, JSON-compatible result metadata such as reference scan IDs and
        a resolved reduction-configuration snapshot.
    """

    source_scan_id: str
    q: np.ndarray
    intensity: np.ndarray
    uncertainty: np.ndarray
    n_pixels: np.ndarray
    q_unit: str = "1/angstrom"
    intensity_unit: str = "relative"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        source_scan_id = self._validate_non_empty_text(
            "source_scan_id", self.source_scan_id
        )
        q_unit = self._validate_non_empty_text(
            "q_unit", self.q_unit
        )
        intensity_unit = self._validate_non_empty_text(
            "intensity_unit", self.intensity_unit
        )

        q = self._as_float_array("q", self.q)
        intensity = self._as_float_array("intensity", self.intensity)
        uncertainty = self._as_float_array("uncertainty", self.uncertainty)
        n_pixels = self._as_pixel_count_array(self.n_pixels)

        lengths = {len(q), len(intensity), len(uncertainty), len(n_pixels)}
        if len(lengths) != 1:
            raise ValueError(
                "q, intensity, uncertainty, and n_pixels must have equal lengths."
            )
        if len(q) == 0:
            raise ValueError("IqCurve arrays must not be empty.")

        if np.any(q < 0):
            raise ValueError("q values must be non-negative.")
        if np.any(np.diff(q) <= 0):
            raise ValueError("q values must be strictly increasing.")
        if np.any(uncertainty < 0):
            raise ValueError("uncertainty values must be non-negative.")
        if np.any(n_pixels < 0):
            raise ValueError("n_pixels values must be non-negative.")

        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping.")
        metadata = MappingProxyType(deepcopy(dict(self.metadata)))

        for array in (q, intensity, uncertainty, n_pixels):
            array.setflags(write=False)

        object.__setattr__(self, "source_scan_id", source_scan_id)
        object.__setattr__(self, "q", q)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "uncertainty", uncertainty)
        object.__setattr__(self, "n_pixels", n_pixels)
        object.__setattr__(self, "q_unit", q_unit)
        object.__setattr__(self, "intensity_unit", intensity_unit)
        object.__setattr__(self, "metadata", metadata)

    def __len__(self) -> int:
        """Return the number of valid q bins in the curve."""

        return len(self.q)

    @staticmethod
    def _validate_non_empty_text(name: str, value: str) -> str:
        if not isinstance(value, str):
            raise TypeError(f"{name} must be a string.")
        value = value.strip()
        if not value:
            raise ValueError(f"{name} must not be empty.")
        return value

    @staticmethod
    def _as_float_array(name: str, values: np.ndarray) -> np.ndarray:
        try:
            array = np.asarray(values, dtype=np.float64)
        except (TypeError, ValueError) as error:
            raise TypeError(f"{name} must contain numeric values.") from error

        if array.ndim != 1:
            raise ValueError(f"{name} must be a one-dimensional array.")
        if not np.all(np.isfinite(array)):
            raise ValueError(f"{name} must contain only finite values.")
        return array.copy()

    @staticmethod
    def _as_pixel_count_array(values: np.ndarray) -> np.ndarray:
        try:
            numeric_values = np.asarray(values, dtype=np.float64)
        except (TypeError, ValueError) as error:
            raise TypeError("n_pixels must contain numeric values.") from error

        if numeric_values.ndim != 1:
            raise ValueError("n_pixels must be a one-dimensional array.")
        if not np.all(np.isfinite(numeric_values)):
            raise ValueError("n_pixels must contain only finite values.")
        if not np.all(numeric_values == np.floor(numeric_values)):
            raise ValueError("n_pixels must contain integer values.")
        return numeric_values.astype(np.int64)


__all__ = ["IqCurve"]
