"""Validated configuration models for batch reduction workflows."""

from collections.abc import Sequence
from dataclasses import dataclass
import math
from numbers import Integral, Real
from typing import Any, ClassVar, Optional, Union

from sans_reduction.reduction.mask import MaskDefinition


CARR_SANS_INSTRUMENT_ID = "carr-sans-30m"
ScanReference = Union[int, str]


@dataclass(frozen=True)
class PositionCalibration:
    """Beam-centre calibration for one detector motor position."""

    detector_motor_position_mm: int
    beam_center_pixel: tuple[float, float]

    def __post_init__(self) -> None:
        position = _as_integer(
            "detector_motor_position_mm",
            self.detector_motor_position_mm,
        )
        center = _as_two_finite_floats(
            "beam_center_pixel",
            self.beam_center_pixel,
        )
        object.__setattr__(self, "detector_motor_position_mm", position)
        object.__setattr__(self, "beam_center_pixel", center)


@dataclass(frozen=True)
class InstrumentConfig:
    """Stable CARR SANS instrument geometry, mask, and calibrations."""

    instrument_id: str
    detector_shape: tuple[int, int]
    pixel_size_x_mm: float
    pixel_size_y_mm: float
    detector_distance_offset_mm: float
    mask_definition: MaskDefinition
    position_calibrations: tuple[PositionCalibration, ...]
    schema_version: int = 1

    def __post_init__(self) -> None:
        _validate_schema_version(self.schema_version)
        instrument_id = _as_instrument_id(self.instrument_id)
        shape = _as_detector_shape(self.detector_shape)
        pixel_size_x = _as_positive_float(
            "pixel_size_x_mm",
            self.pixel_size_x_mm,
        )
        pixel_size_y = _as_positive_float(
            "pixel_size_y_mm",
            self.pixel_size_y_mm,
        )
        distance_offset = _as_finite_float(
            "detector_distance_offset_mm",
            self.detector_distance_offset_mm,
        )
        if not isinstance(self.mask_definition, MaskDefinition):
            raise TypeError("mask_definition must be a MaskDefinition.")
        if self.mask_definition.detector_shape != shape:
            raise ValueError(
                "mask detector shape must match detector_shape."
            )
        if (
            isinstance(self.position_calibrations, (str, bytes))
            or not isinstance(self.position_calibrations, Sequence)
        ):
            raise TypeError("position_calibrations must be a sequence.")
        calibrations = tuple(self.position_calibrations)
        if not calibrations:
            raise ValueError(
                "position_calibrations must contain at least one entry."
            )
        if any(
            not isinstance(item, PositionCalibration)
            for item in calibrations
        ):
            raise TypeError(
                "position_calibrations must contain PositionCalibration "
                "objects."
            )
        positions = [
            item.detector_motor_position_mm for item in calibrations
        ]
        duplicates = sorted({
            value for value in positions if positions.count(value) > 1
        })
        if duplicates:
            raise ValueError(
                "detector motor positions in position_calibrations must be "
                f"unique; duplicates: {duplicates}."
            )

        object.__setattr__(self, "instrument_id", instrument_id)
        object.__setattr__(self, "detector_shape", shape)
        object.__setattr__(self, "pixel_size_x_mm", pixel_size_x)
        object.__setattr__(self, "pixel_size_y_mm", pixel_size_y)
        object.__setattr__(
            self,
            "detector_distance_offset_mm",
            distance_offset,
        )
        object.__setattr__(
            self,
            "position_calibrations",
            tuple(sorted(
                calibrations,
                key=lambda item: item.detector_motor_position_mm,
            )),
        )

    def beam_center_for(
            self,
            detector_motor_position_mm: int,
    ) -> tuple[float, float]:
        """Return the exact beam-centre calibration for one motor position."""

        position = _as_integer(
            "detector_motor_position_mm",
            detector_motor_position_mm,
        )
        for calibration in self.position_calibrations:
            if calibration.detector_motor_position_mm == position:
                return calibration.beam_center_pixel
        available = ", ".join(
            str(item.detector_motor_position_mm)
            for item in self.position_calibrations
        )
        raise ValueError(
            "No beam-centre calibration is available for detector motor "
            f"position {position} mm. Available positions: {available}."
        )

    def to_mapping(self) -> dict[str, Any]:
        """Return normalized instrument data without a mask version field."""

        return {
            "schema_version": self.schema_version,
            "instrument_id": self.instrument_id,
            "detector": {
                "shape": list(self.detector_shape),
                "pixel_size_mm": [
                    self.pixel_size_x_mm,
                    self.pixel_size_y_mm,
                ],
                "detector_distance_offset_mm": (
                    self.detector_distance_offset_mm
                ),
                "mask": {
                    "regions": [
                        region.to_dict()
                        for region in self.mask_definition.regions
                    ],
                },
            },
            "position_calibrations": [
                {
                    "detector_motor_position_mm": (
                        item.detector_motor_position_mm
                    ),
                    "beam_center_pixel": list(item.beam_center_pixel),
                }
                for item in self.position_calibrations
            ],
        }


@dataclass(frozen=True)
class BatchConfig:
    """Reduction parameters shared by every measurement in one batch."""

    instrument_id: str
    normalization_mode: str = "monitor"
    q_binning: str = "log"
    q_bin_count: int = 128
    q_min_inv_angstrom: Optional[float] = None
    q_max_inv_angstrom: Optional[float] = None
    auto_mask_beamstop: bool = False
    subtract_blocked_beam: bool = False
    subtract_dark_current: bool = False
    apply_sensitivity: bool = False
    apply_transmission: bool = False
    subtract_empty_cell: bool = False
    apply_thickness: bool = False
    absolute_scale_method: str = "none"
    absolute_scale_factor: Optional[float] = None
    absolute_scale_reference_file: Optional[str] = None
    absolute_scale_q_min_inv_angstrom: Optional[float] = None
    absolute_scale_q_max_inv_angstrom: Optional[float] = None
    transmission_threshold_ratio: float = 0.3
    transmission_morphology_size: int = 2
    transmission_smoothing_sigma_pixels: float = 0.5
    transmission_roi_dilation_iterations: int = 0
    schema_version: int = 1

    _NORMALIZATION_MODES: ClassVar[frozenset[str]] = frozenset({
        "monitor",
        "time",
        "none",
    })
    _Q_BINNING_MODES: ClassVar[frozenset[str]] = frozenset({
        "linear",
        "log",
    })
    _ABSOLUTE_SCALE_METHODS: ClassVar[frozenset[str]] = frozenset({
        "none",
        "factor",
        "reference_curve",
    })

    def __post_init__(self) -> None:
        _validate_schema_version(self.schema_version)
        instrument_id = _as_instrument_id(self.instrument_id)
        normalization = _as_choice(
            "normalization_mode",
            self.normalization_mode,
            self._NORMALIZATION_MODES,
        )
        q_binning = _as_choice(
            "q_binning",
            self.q_binning,
            self._Q_BINNING_MODES,
        )
        q_bin_count = _as_positive_integer(
            "q_bin_count",
            self.q_bin_count,
        )
        if q_bin_count < 2:
            raise ValueError("q_bin_count must be at least 2.")
        q_min = _as_optional_finite_float(
            "q_min_inv_angstrom",
            self.q_min_inv_angstrom,
        )
        q_max = _as_optional_finite_float(
            "q_max_inv_angstrom",
            self.q_max_inv_angstrom,
        )
        if q_min is not None and q_min < 0:
            raise ValueError("q_min_inv_angstrom must be non-negative.")
        if q_max is not None and q_max <= 0:
            raise ValueError(
                "q_max_inv_angstrom must be greater than zero."
            )
        if q_min is not None and q_max is not None and q_max <= q_min:
            raise ValueError(
                "q_max_inv_angstrom must be greater than "
                "q_min_inv_angstrom."
            )
        if q_binning == "log" and q_min == 0:
            raise ValueError(
                "q_min_inv_angstrom must be greater than zero for log "
                "binning."
            )
        for name in (
            "auto_mask_beamstop",
            "subtract_blocked_beam",
            "subtract_dark_current",
            "apply_sensitivity",
            "apply_transmission",
            "subtract_empty_cell",
            "apply_thickness",
        ):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"{name} must be a boolean.")

        scale_method = _as_choice(
            "absolute_scale_method",
            self.absolute_scale_method,
            self._ABSOLUTE_SCALE_METHODS,
        )
        scale_factor = _as_optional_positive_float(
            "absolute_scale_factor",
            self.absolute_scale_factor,
        )
        reference_file = _as_optional_non_empty_text(
            "absolute_scale_reference_file",
            self.absolute_scale_reference_file,
        )
        scale_q_min = _as_optional_finite_float(
            "absolute_scale_q_min_inv_angstrom",
            self.absolute_scale_q_min_inv_angstrom,
        )
        scale_q_max = _as_optional_finite_float(
            "absolute_scale_q_max_inv_angstrom",
            self.absolute_scale_q_max_inv_angstrom,
        )
        if scale_method == "factor" and scale_factor is None:
            raise ValueError(
                "absolute_scale_factor is required when "
                "absolute_scale_method is 'factor'."
            )
        if scale_method == "reference_curve":
            if reference_file is None:
                raise ValueError(
                    "absolute_scale_reference_file is required when "
                    "absolute_scale_method is 'reference_curve'."
                )
            if scale_q_min is None or scale_q_max is None:
                raise ValueError(
                    "absolute_scale_q_min_inv_angstrom and "
                    "absolute_scale_q_max_inv_angstrom are required when "
                    "absolute_scale_method is 'reference_curve'."
                )
            if scale_q_min <= 0:
                raise ValueError(
                    "absolute_scale_q_min_inv_angstrom must be greater than zero."
                )
            if scale_q_max <= scale_q_min:
                raise ValueError(
                    "absolute_scale_q_max_inv_angstrom must be greater than "
                    "absolute_scale_q_min_inv_angstrom."
                )
        if scale_method != "factor" and scale_factor is not None:
            raise ValueError(
                "absolute_scale_factor may only be set when "
                "absolute_scale_method is 'factor'."
            )
        if (
            scale_method != "reference_curve"
            and any(value is not None for value in (
                reference_file,
                scale_q_min,
                scale_q_max,
            ))
        ):
            raise ValueError(
                "absolute scale reference file and q bounds may only be set "
                "when absolute_scale_method is 'reference_curve'."
            )

        threshold_ratio = _as_finite_float(
            "transmission_threshold_ratio",
            self.transmission_threshold_ratio,
        )
        if not 0 < threshold_ratio < 1:
            raise ValueError(
                "transmission_threshold_ratio must be between zero and one."
            )
        morphology_size = _as_positive_integer(
            "transmission_morphology_size",
            self.transmission_morphology_size,
        )
        smoothing_sigma = _as_finite_float(
            "transmission_smoothing_sigma_pixels",
            self.transmission_smoothing_sigma_pixels,
        )
        if smoothing_sigma < 0:
            raise ValueError(
                "transmission_smoothing_sigma_pixels must be non-negative."
            )
        dilation_iterations = _as_non_negative_integer(
            "transmission_roi_dilation_iterations",
            self.transmission_roi_dilation_iterations,
        )

        object.__setattr__(self, "instrument_id", instrument_id)
        object.__setattr__(self, "normalization_mode", normalization)
        object.__setattr__(self, "q_binning", q_binning)
        object.__setattr__(self, "q_bin_count", q_bin_count)
        object.__setattr__(self, "q_min_inv_angstrom", q_min)
        object.__setattr__(self, "q_max_inv_angstrom", q_max)
        object.__setattr__(self, "absolute_scale_method", scale_method)
        object.__setattr__(self, "absolute_scale_factor", scale_factor)
        object.__setattr__(self, "absolute_scale_reference_file", reference_file)
        object.__setattr__(
            self,
            "absolute_scale_q_min_inv_angstrom",
            scale_q_min,
        )
        object.__setattr__(
            self,
            "absolute_scale_q_max_inv_angstrom",
            scale_q_max,
        )
        object.__setattr__(
            self,
            "transmission_threshold_ratio",
            threshold_ratio,
        )
        object.__setattr__(
            self,
            "transmission_morphology_size",
            morphology_size,
        )
        object.__setattr__(
            self,
            "transmission_smoothing_sigma_pixels",
            smoothing_sigma,
        )
        object.__setattr__(
            self,
            "transmission_roi_dilation_iterations",
            dilation_iterations,
        )

    def reduction_values(self) -> dict[str, Any]:
        """Return batch fields consumed by ``ReductionConfig``."""

        return {
            "q_min_inv_angstrom": self.q_min_inv_angstrom,
            "q_max_inv_angstrom": self.q_max_inv_angstrom,
            "q_bin_count": self.q_bin_count,
            "q_binning": self.q_binning,
            "normalization_mode": self.normalization_mode,
            "auto_mask_beamstop": self.auto_mask_beamstop,
            "subtract_blocked_beam": self.subtract_blocked_beam,
            "subtract_dark_current": self.subtract_dark_current,
            "apply_sensitivity": self.apply_sensitivity,
            "apply_transmission": self.apply_transmission,
            "subtract_empty_cell": self.subtract_empty_cell,
            "apply_thickness": self.apply_thickness,
            "absolute_scale_method": self.absolute_scale_method,
            "absolute_scale_factor": self.absolute_scale_factor,
            "absolute_scale_reference_file": (
                self.absolute_scale_reference_file
            ),
            "absolute_scale_q_min_inv_angstrom": (
                self.absolute_scale_q_min_inv_angstrom
            ),
            "absolute_scale_q_max_inv_angstrom": (
                self.absolute_scale_q_max_inv_angstrom
            ),
        }


@dataclass(frozen=True)
class ExperimentalConditions:
    """Experimental conditions shared by sample-information rows."""

    sample_aperture_diameter_mm: float
    wavelength_angstrom: float

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "sample_aperture_diameter_mm",
            _as_positive_float(
                "sample_aperture_diameter_mm",
                self.sample_aperture_diameter_mm,
            ),
        )
        object.__setattr__(
            self,
            "wavelength_angstrom",
            _as_positive_float(
                "wavelength_angstrom",
                self.wavelength_angstrom,
            ),
        )


@dataclass(frozen=True)
class MeasurementInfo:
    """Files and sample properties for one reduced output."""

    sample_name: str
    sample_thickness_mm: float
    sample_scattering: tuple[ScanReference, ...]
    empty_cell_scattering: tuple[ScanReference, ...]
    sample_direct: tuple[ScanReference, ...]
    empty_cell_direct: tuple[ScanReference, ...]
    air_direct: tuple[ScanReference, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.sample_name, str) or not self.sample_name.strip():
            raise ValueError("sample_name must be a non-empty string.")
        sample_name = self.sample_name.strip()
        if sample_name in {".", ".."} or any(
            character in sample_name for character in '<>:"/\\|?*'
        ):
            raise ValueError(
                "sample_name contains a character that is unsafe in an "
                "output file name."
            )
        if any(ord(character) < 32 for character in sample_name):
            raise ValueError("sample_name contains a control character.")
        object.__setattr__(self, "sample_name", sample_name)
        object.__setattr__(
            self,
            "sample_thickness_mm",
            _as_positive_float(
                "sample_thickness_mm",
                self.sample_thickness_mm,
            ),
        )
        for field_name in (
            "sample_scattering",
            "empty_cell_scattering",
            "sample_direct",
            "empty_cell_direct",
            "air_direct",
        ):
            object.__setattr__(
                self,
                field_name,
                _as_scan_references(field_name, getattr(self, field_name)),
            )


@dataclass(frozen=True)
class SampleInfo:
    """One sample-information document containing multiple measurements."""

    instrument_id: str
    experimental_conditions: ExperimentalConditions
    measurements: tuple[MeasurementInfo, ...]
    schema_version: int = 1

    def __post_init__(self) -> None:
        _validate_schema_version(self.schema_version)
        instrument_id = _as_instrument_id(self.instrument_id)
        if not isinstance(
            self.experimental_conditions,
            ExperimentalConditions,
        ):
            raise TypeError(
                "experimental_conditions must be ExperimentalConditions."
            )
        if (
            isinstance(self.measurements, (str, bytes))
            or not isinstance(self.measurements, Sequence)
        ):
            raise TypeError("measurements must be a sequence.")
        measurements = tuple(self.measurements)
        if not measurements:
            raise ValueError("measurements must contain at least one entry.")
        if any(
            not isinstance(item, MeasurementInfo)
            for item in measurements
        ):
            raise TypeError(
                "measurements must contain MeasurementInfo objects."
            )
        object.__setattr__(self, "instrument_id", instrument_id)
        object.__setattr__(self, "measurements", measurements)


def _validate_schema_version(value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError("schema_version must be an integer.")
    if int(value) != 1:
        raise ValueError("schema_version must be 1.")


def _as_instrument_id(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("instrument_id must be a string.")
    normalized = value.strip()
    if normalized != CARR_SANS_INSTRUMENT_ID:
        raise ValueError(
            f"instrument_id must be {CARR_SANS_INSTRUMENT_ID!r}."
        )
    return normalized


def _as_scan_references(
        name: str,
        value: Any,
) -> tuple[ScanReference, ...]:
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
    ):
        raise TypeError(f"{name} must be a sequence of scan references.")
    references = tuple(value)
    if not references:
        raise ValueError(f"{name} must contain at least one scan reference.")
    normalized = []
    for index, item in enumerate(references):
        if isinstance(item, bool) or not isinstance(item, (Integral, str)):
            raise TypeError(
                f"{name}[{index}] must be an integer scan number or path "
                "string."
            )
        if isinstance(item, Integral):
            normalized.append(int(item))
        else:
            text = item.strip()
            if not text:
                raise ValueError(f"{name}[{index}] must not be empty.")
            normalized.append(text)
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{name} must not contain duplicate scan references.")
    return tuple(normalized)


def _as_detector_shape(value: Any) -> tuple[int, int]:
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(
            "detector shape must contain exactly two integer values."
        )
    return (
        _as_positive_integer("detector_shape[0]", value[0]),
        _as_positive_integer("detector_shape[1]", value[1]),
    )


def _as_two_finite_floats(
        name: str,
        value: Any,
) -> tuple[float, float]:
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) != 2
    ):
        raise TypeError(f"{name} must contain exactly two real values.")
    return (
        _as_finite_float(f"{name}[0]", value[0]),
        _as_finite_float(f"{name}[1]", value[1]),
    )


def _as_choice(name: str, value: Any, choices: frozenset[str]) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string.")
    normalized = value.strip().casefold()
    if normalized not in choices:
        allowed = ", ".join(sorted(choices))
        raise ValueError(f"{name} must be one of: {allowed}.")
    return normalized


def _as_integer(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be an integer.")
    return int(value)


def _as_positive_integer(name: str, value: Any) -> int:
    result = _as_integer(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_non_negative_integer(name: str, value: Any) -> int:
    result = _as_integer(name, value)
    if result < 0:
        raise ValueError(f"{name} must be non-negative.")
    return result


def _as_finite_float(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    return result


def _as_positive_float(name: str, value: Any) -> float:
    result = _as_finite_float(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return result


def _as_optional_finite_float(
        name: str,
        value: Any,
) -> Optional[float]:
    if value is None:
        return None
    return _as_finite_float(name, value)


def _as_optional_non_empty_text(name: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or None.")
    result = value.strip()
    if not result:
        raise ValueError(f"{name} must not be empty.")
    return result


def _as_optional_positive_float(
        name: str,
        value: Any,
) -> Optional[float]:
    if value is None:
        return None
    return _as_positive_float(name, value)


__all__ = [
    "BatchConfig",
    "CARR_SANS_INSTRUMENT_ID",
    "ExperimentalConditions",
    "InstrumentConfig",
    "MeasurementInfo",
    "PositionCalibration",
    "SampleInfo",
    "ScanReference",
]
