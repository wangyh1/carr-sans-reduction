"""Tests for mandatory relative solid-angle correction."""

import numpy as np
import pytest

from sans_reduction.reduction import (
    ReductionConfig,
    SolidAngleCorrectionResult,
    apply_solid_angle_correction,
    calculate_solid_angle_map,
)


def make_config(**overrides):
    values = {
        "wavelength_angstrom": 5.0,
        "detector_distance_mm": 4.0,
        "beam_center_x_pixel": 0.0,
        "beam_center_y_pixel": 0.0,
        "pixel_size_x_mm": 1.0,
        "pixel_size_y_mm": 1.0,
    }
    values.update(overrides)
    return ReductionConfig(**values)


def test_solid_angle_map_uses_flat_rectangular_pixel_geometry():
    solid_angle = calculate_solid_angle_map((1, 2), make_config())

    expected = np.array([
        [
            1.0 / 4.0 ** 2,
            4.0 / (4.0 ** 2 + 1.0 ** 2) ** 1.5,
        ],
    ])
    np.testing.assert_allclose(solid_angle, expected)
    assert solid_angle[0, 1] < solid_angle[0, 0]
    assert solid_angle.flags.writeable is False


def test_solid_angle_map_is_symmetric_about_beam_center():
    solid_angle = calculate_solid_angle_map(
        (3, 3),
        make_config(
            detector_distance_mm=100.0,
            beam_center_x_pixel=1.0,
            beam_center_y_pixel=1.0,
        ),
    )

    np.testing.assert_allclose(solid_angle, np.flipud(solid_angle))
    np.testing.assert_allclose(solid_angle, np.fliplr(solid_angle))
    assert solid_angle[1, 1] == np.max(solid_angle)


def test_isotropic_counts_become_uniform_at_reference_solid_angle():
    config = make_config(
        detector_distance_mm=10.0,
        beam_center_x_pixel=1.0,
        beam_center_y_pixel=1.0,
    )
    solid_angle = calculate_solid_angle_map((3, 3), config)
    intensity_density_per_sr = 250.0
    variance_density_per_sr2 = 16.0
    measured_intensity = intensity_density_per_sr * solid_angle
    measured_variance = variance_density_per_sr2 * solid_angle ** 2
    reference_solid_angle = 1.0 / 10.0 ** 2

    result = apply_solid_angle_correction(
        measured_intensity,
        measured_variance,
        config=config,
        intensity_unit="counts",
    )

    assert isinstance(result, SolidAngleCorrectionResult)
    np.testing.assert_allclose(
        result.intensity,
        intensity_density_per_sr * reference_solid_angle,
    )
    np.testing.assert_allclose(
        result.variance,
        variance_density_per_sr2 * reference_solid_angle ** 2,
    )
    np.testing.assert_allclose(
        result.relative_correction_factor,
        reference_solid_angle / solid_angle,
    )
    assert result.reference_solid_angle_sr == reference_solid_angle
    assert result.relative_correction_factor[1, 1] == pytest.approx(1.0)
    assert result.relative_correction_factor[0, 0] > 1.0
    assert result.input_intensity_unit == "counts"
    assert result.intensity_unit == "counts"


def test_correction_detaches_and_freezes_all_result_arrays():
    intensity = np.ones((2, 2), dtype=np.float64)
    variance = np.ones((2, 2), dtype=np.float64)

    result = apply_solid_angle_correction(
        intensity,
        variance,
        config=make_config(),
        intensity_unit="counts",
    )
    intensity[:] = 99.0
    variance[:] = 99.0

    assert np.all(result.intensity != 99.0)
    assert np.all(result.variance != 99.0)
    for values in (
        result.intensity,
        result.variance,
        result.solid_angle_sr,
        result.relative_correction_factor,
    ):
        assert values.flags.writeable is False


@pytest.mark.parametrize(
    ("values", "error_type", "message"),
    [
        ([[1.0]], TypeError, "numpy array"),
        (np.ones(2), ValueError, "two-dimensional"),
        (np.empty((0, 0)), ValueError, "not be empty"),
        (np.array([[np.nan]]), ValueError, "finite"),
        (np.array([[1.0 + 1.0j]]), TypeError, "real numeric"),
    ],
)
def test_correction_rejects_invalid_detector_arrays(
        values,
        error_type,
        message,
):
    with pytest.raises(error_type, match=message):
        apply_solid_angle_correction(
            values,
            np.ones((1, 1)),
            config=make_config(),
            intensity_unit="counts",
        )


def test_correction_rejects_mismatched_or_negative_variance():
    with pytest.raises(ValueError, match="same shape"):
        apply_solid_angle_correction(
            np.ones((2, 2)),
            np.ones((1, 1)),
            config=make_config(),
            intensity_unit="counts",
        )
    with pytest.raises(ValueError, match="non-negative"):
        apply_solid_angle_correction(
            np.ones((1, 1)),
            np.array([[-1.0]]),
            config=make_config(),
            intensity_unit="counts",
        )


@pytest.mark.parametrize("intensity_unit", ["", 1, "counts_per_sr"])
def test_correction_rejects_invalid_or_already_corrected_unit(
        intensity_unit,
):
    with pytest.raises((TypeError, ValueError), match="intensity_unit"):
        apply_solid_angle_correction(
            np.ones((1, 1)),
            np.ones((1, 1)),
            config=make_config(),
            intensity_unit=intensity_unit,
        )
