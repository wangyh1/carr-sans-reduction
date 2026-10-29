"""Validated, immutable configuration for SANS reduction."""

import math
from dataclasses import dataclass
from numbers import Integral, Real
from typing import ClassVar, FrozenSet, Optional


@dataclass(frozen=True)
class ReductionConfig:
    """Resolved scientific parameters for one SANS reduction.

    All values use the units stated in their field names.  The object stores
    only small, JSON-compatible configuration values; measured data, masks,
    file paths, and processing state belong to the reduction pipeline instead.

    Pixel coordinates follow NumPy array indexing: ``detector_data[y,x]``.
    The centre of the top-left pixel is ``(0,0)``, and sub-pixel beam-centre
    coordinates are permitted.  The q-range fields are optional manual
    overrides; ``None`` leaves that boundary to detector-coverage calculation
    in the reduction pipeline.

    ``sample_transmission_relative_uncertainty`` and
    ``empty_cell_transmission_relative_uncertainty`` are the relative standard
    uncertainties of the corresponding transmission values that are
    statistically independent of every other correction.  When a transmission
    measurement shares its direct-beam reference with the absolute
    calibration, the shared counting and monitor terms cancel and must not be
    included here.
    """

    wavelength_angstrom: float
    detector_distance_mm: float
    beam_center_x_pixel: float
    beam_center_y_pixel: float

    pixel_size_x_mm: float = 5.0
    pixel_size_y_mm: float = 5.0

    q_min_inv_angstrom: Optional[float] = None
    q_max_inv_angstrom: Optional[float] = None
    q_bin_count: int = 128
    q_binning: str = "log"

    normalization_mode: str = "monitor"

    auto_mask_beamstop: bool = False
    subtract_blocked_beam: bool = False
    subtract_dark_current: bool = False
    apply_sensitivity: bool = False
    apply_transmission: bool = False
    subtract_empty_cell: bool = False
    apply_thickness: bool = False
    apply_absolute_calibration: bool = False

    sample_transmission: Optional[float] = None
    empty_cell_transmission: Optional[float] = None
    sample_thickness_mm: Optional[float] = None
    sample_transmission_relative_uncertainty: Optional[float] = None
    empty_cell_transmission_relative_uncertainty: Optional[float] = None

    _Q_BINNING_MODES: ClassVar[FrozenSet[str]] = frozenset({
        "linear",
        "log",
    })
    _NORMALIZATION_MODES: ClassVar[FrozenSet[str]] = frozenset({
        "monitor",
        "time",
        "none",
    })
    _BOOLEAN_FIELDS: ClassVar[tuple] = (
        "auto_mask_beamstop",
        "subtract_blocked_beam",
        "subtract_dark_current",
        "apply_sensitivity",
        "apply_transmission",
        "subtract_empty_cell",
        "apply_thickness",
        "apply_absolute_calibration",
    )

    def __post_init__(self) -> None:
        """Normalize scalar types and reject inconsistent configurations."""

        wavelength = self._as_finite_float(
            "wavelength_angstrom", self.wavelength_angstrom
        )
        detector_distance = self._as_finite_float(
            "detector_distance_mm", self.detector_distance_mm
        )
        pixel_size_x = self._as_finite_float(
            "pixel_size_x_mm", self.pixel_size_x_mm
        )
        pixel_size_y = self._as_finite_float(
            "pixel_size_y_mm", self.pixel_size_y_mm
        )
        beam_center_x = self._as_finite_float(
            "beam_center_x_pixel", self.beam_center_x_pixel
        )
        beam_center_y = self._as_finite_float(
            "beam_center_y_pixel", self.beam_center_y_pixel
        )
        q_min = self._as_optional_finite_float(
            "q_min_inv_angstrom", self.q_min_inv_angstrom
        )
        q_max = self._as_optional_finite_float(
            "q_max_inv_angstrom", self.q_max_inv_angstrom
        )
        q_bin_count = self._as_bin_count(self.q_bin_count)

        q_binning = self._as_choice(
            "q_binning", self.q_binning, self._Q_BINNING_MODES
        )
        normalization_mode = self._as_choice(
            "normalization_mode",
            self.normalization_mode,
            self._NORMALIZATION_MODES,
        )
        for field_name in self._BOOLEAN_FIELDS:
            if not isinstance(getattr(self, field_name), bool):
                raise TypeError(f"{field_name} must be a boolean.")

        sample_transmission = self._as_optional_positive_float(
            "sample_transmission", self.sample_transmission
        )
        empty_cell_transmission = self._as_optional_positive_float(
            "empty_cell_transmission", self.empty_cell_transmission
        )
        sample_thickness = self._as_optional_positive_float(
            "sample_thickness_mm", self.sample_thickness_mm
        )
        sample_transmission_uncertainty = (
            self._as_optional_non_negative_float(
                "sample_transmission_relative_uncertainty",
                self.sample_transmission_relative_uncertainty,
            )
        )
        empty_cell_transmission_uncertainty = (
            self._as_optional_non_negative_float(
                "empty_cell_transmission_relative_uncertainty",
                self.empty_cell_transmission_relative_uncertainty,
            )
        )
        for name, value in (
            ("wavelength_angstrom", wavelength),
            ("detector_distance_mm", detector_distance),
            ("pixel_size_x_mm", pixel_size_x),
            ("pixel_size_y_mm", pixel_size_y),
        ):
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero.")

        if q_min is not None and q_min < 0:
            raise ValueError("q_min_inv_angstrom must be non-negative.")
        if q_max is not None and q_max <= 0:
            raise ValueError("q_max_inv_angstrom must be greater than zero.")
        if q_min is not None and q_max is not None and q_max <= q_min:
            raise ValueError(
                "q_max_inv_angstrom must be greater than "
                "q_min_inv_angstrom."
            )
        if q_binning == "log" and q_min == 0:
            raise ValueError(
                "q_min_inv_angstrom must be greater than zero for log binning."
            )

        if self.apply_transmission and sample_transmission is None:
            raise ValueError(
                "sample_transmission is required when "
                "apply_transmission is enabled."
            )
        if (
            self.apply_transmission
            and self.subtract_empty_cell
            and empty_cell_transmission is None
        ):
            raise ValueError(
                "empty_cell_transmission is required when transmission "
                "correction and empty-cell subtraction are enabled."
            )
        if (
            self.apply_transmission
            and sample_transmission_uncertainty is None
        ):
            raise ValueError(
                "sample_transmission_relative_uncertainty is required when "
                "apply_transmission is enabled."
            )
        if (
            self.apply_transmission
            and self.subtract_empty_cell
            and empty_cell_transmission_uncertainty is None
        ):
            raise ValueError(
                "empty_cell_transmission_relative_uncertainty is required "
                "when transmission correction and empty-cell subtraction are "
                "enabled."
            )
        if (
            not self.apply_transmission
            and (
                sample_transmission_uncertainty is not None
                or empty_cell_transmission_uncertainty is not None
            )
        ):
            raise ValueError(
                "transmission relative uncertainties require "
                "apply_transmission."
            )
        if (
            not self.subtract_empty_cell
            and empty_cell_transmission_uncertainty is not None
        ):
            raise ValueError(
                "empty_cell_transmission_relative_uncertainty was provided "
                "but subtract_empty_cell is disabled."
            )
        if self.apply_thickness and sample_thickness is None:
            raise ValueError(
                "sample_thickness_mm is required when apply_thickness is "
                "enabled."
            )
        if self.apply_absolute_calibration and not self.apply_transmission:
            raise ValueError(
                "apply_transmission must be enabled when absolute "
                "calibration is enabled."
            )
        if self.apply_absolute_calibration and not self.apply_thickness:
            raise ValueError(
                "apply_thickness must be enabled when absolute calibration "
                "is enabled."
            )

        normalized_values = {
            "wavelength_angstrom": wavelength,
            "detector_distance_mm": detector_distance,
            "pixel_size_x_mm": pixel_size_x,
            "pixel_size_y_mm": pixel_size_y,
            "beam_center_x_pixel": beam_center_x,
            "beam_center_y_pixel": beam_center_y,
            "q_min_inv_angstrom": q_min,
            "q_max_inv_angstrom": q_max,
            "q_bin_count": q_bin_count,
            "q_binning": q_binning,
            "normalization_mode": normalization_mode,
            "sample_transmission": sample_transmission,
            "empty_cell_transmission": empty_cell_transmission,
            "sample_thickness_mm": sample_thickness,
            "sample_transmission_relative_uncertainty": (
                sample_transmission_uncertainty
            ),
            "empty_cell_transmission_relative_uncertainty": (
                empty_cell_transmission_uncertainty
            ),
        }
        for field_name, value in normalized_values.items():
            object.__setattr__(self, field_name, value)

    @staticmethod
    def _as_finite_float(name: str, value: Real) -> float:
        if isinstance(value, bool) or not isinstance(value, Real):
            raise TypeError(f"{name} must be a real number.")
        value = float(value)
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite.")
        return value

    @classmethod
    def _as_optional_finite_float(
            cls,
            name: str,
            value: Optional[Real]
    ) -> Optional[float]:
        if value is None:
            return None
        return cls._as_finite_float(name, value)

    @classmethod
    def _as_optional_positive_float(
            cls,
            name: str,
            value: Optional[Real]
    ) -> Optional[float]:
        if value is None:
            return None
        value = cls._as_finite_float(name, value)
        if value <= 0:
            raise ValueError(f"{name} must be greater than zero.")
        return value

    @classmethod
    def _as_optional_non_negative_float(
            cls,
            name: str,
            value: Optional[Real]
    ) -> Optional[float]:
        if value is None:
            return None
        value = cls._as_finite_float(name, value)
        if value < 0:
            raise ValueError(f"{name} must be non-negative.")
        return value

    @staticmethod
    def _as_optional_non_empty_text(
            name: str,
            value: Optional[str],
    ) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError(f"{name} must be a string or None.")
        result = value.strip()
        if not result:
            raise ValueError(f"{name} must not be empty.")
        return result

    @staticmethod
    def _as_bin_count(value: int) -> int:
        if isinstance(value, bool) or not isinstance(value, Integral):
            raise TypeError("q_bin_count must be an integer.")
        value = int(value)
        if value < 2:
            raise ValueError("q_bin_count must be at least 2.")
        return value

    @staticmethod
    def _as_choice(name: str, value: str, choices: FrozenSet[str]) -> str:
        if not isinstance(value, str):
            raise TypeError(f"{name} must be a string.")
        value = value.strip().casefold()
        if value not in choices:
            allowed = ", ".join(sorted(choices))
            raise ValueError(f"{name} must be one of: {allowed}.")
        return value


__all__ = ["ReductionConfig"]
