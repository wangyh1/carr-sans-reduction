"""Generate deterministic reduction output names from physical metadata."""

from decimal import Decimal
from numbers import Integral, Real
from typing import Union


def build_output_stem(
        *,
        sample_name: str,
        sample_aperture_diameter_mm: Real,
        wavelength_angstrom: Real,
        detector_motor_position_mm: int,
) -> str:
    """Return the Excel-compatible output stem for one measurement."""

    if not isinstance(sample_name, str) or not sample_name.strip():
        raise ValueError("sample_name must be a non-empty string.")
    if (
        isinstance(detector_motor_position_mm, bool)
        or not isinstance(detector_motor_position_mm, Integral)
    ):
        raise TypeError("detector_motor_position_mm must be an integer.")
    aperture = _format_decimal(sample_aperture_diameter_mm)
    wavelength = _format_decimal(wavelength_angstrom)
    position_metres = _format_decimal(
        Decimal(detector_motor_position_mm) / Decimal(1000)
    )
    return (
        f"{sample_name}_{aperture}mm_{wavelength}A_"
        f"{position_metres}m"
    )


def _format_decimal(value: Union[Real, Decimal]) -> str:
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        raise TypeError("output-name numeric values must be real numbers.")
    decimal_value = (
        value if isinstance(value, Decimal) else Decimal(str(value))
    )
    if not decimal_value.is_finite():
        raise ValueError("output-name numeric values must be finite.")
    text = format(decimal_value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


__all__ = ["build_output_stem"]
