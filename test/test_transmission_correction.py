"""Tests for detector-level transmission correction with exit-path angle."""

import numpy as np
import pytest

from sans_reduction.reduction import (
    ReductionConfig,
    TransmissionCorrectionResult,
    apply_transmission_correction,
    calculate_exit_path_exponent_map,
)


def uniform_exponents(value, shape=(2, 2)):
    return np.full(shape, float(value))


def test_transmission_correction_scales_intensity_and_variance():
    intensity = np.array([[2.0, 8.0], [18.0, 32.0]])
    variance = np.array([[1.0, 4.0], [9.0, 16.0]])

    result = apply_transmission_correction(
        intensity,
        variance,
        transmission=0.5,
        exponent_map=uniform_exponents(1.0),
        relative_scale_uncertainty=0.02,
    )

    assert isinstance(result, TransmissionCorrectionResult)
    assert result.transmission == 0.5
    assert result.correction_factor == 2.0
    assert result.relative_scale_uncertainty == 0.02
    np.testing.assert_allclose(
        result.intensity,
        [[4.0, 16.0], [36.0, 64.0]],
    )
    np.testing.assert_allclose(
        result.variance,
        [[4.0, 16.0], [36.0, 64.0]],
    )
    assert result.correction_factor_min == pytest.approx(2.0)
    assert result.correction_factor_max == pytest.approx(2.0)


def test_exit_path_exponents_scale_each_pixel_independently():
    exponents = np.array([[1.0, 1.1], [1.2, 1.3]])
    intensity = np.array([[2.0, 8.0], [18.0, 32.0]])
    variance = np.array([[1.0, 4.0], [9.0, 16.0]])

    result = apply_transmission_correction(
        intensity,
        variance,
        transmission=0.5,
        exponent_map=exponents,
        relative_scale_uncertainty=0.0,
    )

    factors = np.power(0.5, -exponents)
    np.testing.assert_allclose(result.intensity, intensity * factors)
    np.testing.assert_allclose(result.variance, variance * factors ** 2)
    assert result.correction_factor == 2.0
    assert result.correction_factor_min == pytest.approx(2.0 ** 1.0)
    assert result.correction_factor_max == pytest.approx(2.0 ** 1.3)
    np.testing.assert_allclose(result.exponent_map, exponents)
    assert result.exponent_map.flags.writeable is False


def test_scale_uncertainty_does_not_enter_the_pixel_variance():
    exponents = np.array([[1.0]])
    exact = apply_transmission_correction(
        np.array([[3.0]]),
        np.array([[3.0]]),
        transmission=0.5,
        exponent_map=exponents,
        relative_scale_uncertainty=0.0,
    )
    uncertain = apply_transmission_correction(
        np.array([[3.0]]),
        np.array([[3.0]]),
        transmission=0.5,
        exponent_map=exponents,
        relative_scale_uncertainty=0.4,
    )

    np.testing.assert_allclose(uncertain.intensity, exact.intensity)
    np.testing.assert_allclose(uncertain.variance, exact.variance)
    assert uncertain.relative_scale_uncertainty == 0.4


def test_transmission_correction_accepts_values_greater_than_one():
    result = apply_transmission_correction(
        np.array([[4.0]]),
        np.array([[4.0]]),
        transmission=2.0,
        exponent_map=np.array([[1.0]]),
        relative_scale_uncertainty=0.0,
    )

    np.testing.assert_allclose(result.intensity, [[2.0]])
    np.testing.assert_allclose(result.variance, [[1.0]])


def test_transmission_correction_detaches_result_arrays():
    intensity = np.ones((2, 2))
    variance = np.ones((2, 2))
    exponents = uniform_exponents(1.0)
    result = apply_transmission_correction(
        intensity,
        variance,
        transmission=0.5,
        exponent_map=exponents,
        relative_scale_uncertainty=0.0,
    )

    intensity[:] = 99.0
    variance[:] = 99.0
    exponents[:] = 99.0

    np.testing.assert_array_equal(result.intensity, 2.0)
    np.testing.assert_array_equal(result.variance, 4.0)
    np.testing.assert_array_equal(result.exponent_map, 1.0)
    assert result.intensity.flags.writeable is False
    assert result.variance.flags.writeable is False


@pytest.mark.parametrize(
    ("transmission", "error_type", "message"),
    [
        (True, TypeError, "real number"),
        ("0.5", TypeError, "real number"),
        (0.0, ValueError, "greater than zero"),
        (-0.5, ValueError, "greater than zero"),
        (np.nan, ValueError, "finite"),
        (np.inf, ValueError, "finite"),
    ],
)
def test_transmission_correction_rejects_invalid_transmission(
        transmission, error_type, message
):
    with pytest.raises(error_type, match=message):
        apply_transmission_correction(
            np.ones((1, 1)),
            np.ones((1, 1)),
            transmission=transmission,
            exponent_map=np.array([[1.0]]),
            relative_scale_uncertainty=0.0,
        )


@pytest.mark.parametrize(
    ("relative_scale_uncertainty", "error_type", "message"),
    [
        (True, TypeError, "real number"),
        ("0.1", TypeError, "real number"),
        (-0.01, ValueError, "non-negative"),
        (np.nan, ValueError, "finite"),
        (np.inf, ValueError, "finite"),
    ],
)
def test_transmission_correction_rejects_invalid_scale_uncertainty(
        relative_scale_uncertainty, error_type, message
):
    with pytest.raises(error_type, match=message):
        apply_transmission_correction(
            np.ones((1, 1)),
            np.ones((1, 1)),
            transmission=0.5,
            exponent_map=np.array([[1.0]]),
            relative_scale_uncertainty=relative_scale_uncertainty,
        )


@pytest.mark.parametrize(
    ("exponent_map", "error_type", "message"),
    [
        ([[1.0]], TypeError, "numpy array"),
        (np.array([1.0]), ValueError, "two-dimensional"),
        (np.array([[1.0, 1.0]]), ValueError, "same shape"),
        (np.array([[0.5]]), ValueError, "at least one"),
        (np.array([[np.nan]]), ValueError, "finite"),
        (np.array([["a"]]), TypeError, "real numeric"),
    ],
)
def test_transmission_correction_rejects_invalid_exponent_maps(
        exponent_map, error_type, message
):
    with pytest.raises(error_type, match=message):
        apply_transmission_correction(
            np.ones((1, 1)),
            np.ones((1, 1)),
            transmission=0.5,
            exponent_map=exponent_map,
            relative_scale_uncertainty=0.0,
        )


@pytest.mark.parametrize(
    ("variance", "error_type", "message"),
    [
        (np.array([[1.0, -1.0]]), ValueError, "non-negative"),
        (np.array([[1.0, np.nan]]), ValueError, "finite"),
        (np.array([1.0]), ValueError, "two-dimensional"),
    ],
)
def test_transmission_correction_rejects_invalid_variance(
        variance, error_type, message
):
    intensity = np.ones(variance.shape)

    with pytest.raises(error_type, match=message):
        apply_transmission_correction(
            intensity,
            variance,
            transmission=0.5,
            exponent_map=np.full(variance.shape, 1.0),
            relative_scale_uncertainty=0.0,
        )


def make_geometry_config(**overrides):
    values = {
        "wavelength_angstrom": 5.0,
        "detector_distance_mm": 100.0,
        "beam_center_x_pixel": 1.0,
        "beam_center_y_pixel": 1.0,
        "pixel_size_x_mm": 10.0,
        "pixel_size_y_mm": 10.0,
    }
    values.update(overrides)
    return ReductionConfig(**values)


def test_exit_path_exponent_map_follows_the_flat_sample_geometry():
    exponents = calculate_exit_path_exponent_map(
        (3, 3),
        make_geometry_config(),
    )

    corner_secant = np.sqrt(100.0 ** 2 + 10.0 ** 2 + 10.0 ** 2) / 100.0
    assert exponents[1, 1] == pytest.approx(1.0)
    assert exponents[0, 0] == pytest.approx(0.5 * (1.0 + corner_secant))
    assert exponents[2, 2] == pytest.approx(0.5 * (1.0 + corner_secant))
    assert exponents[0, 0] > exponents[1, 0] > exponents[1, 1]
    np.testing.assert_allclose(exponents, np.flipud(np.fliplr(exponents)))
    assert exponents.flags.writeable is False
    assert np.all(exponents >= 1.0)


def test_exit_path_exponents_shrink_with_sample_detector_distance():
    near = calculate_exit_path_exponent_map(
        (3, 3),
        make_geometry_config(detector_distance_mm=100.0),
    )
    far = calculate_exit_path_exponent_map(
        (3, 3),
        make_geometry_config(detector_distance_mm=10_000.0),
    )

    assert near[0, 0] > far[0, 0]
    assert far[0, 0] == pytest.approx(1.000005, rel=1e-3)


@pytest.mark.parametrize(
    ("detector_shape", "error_type", "message"),
    [
        ([3, 3], TypeError, "tuple"),
        ((3,), ValueError, "exactly two"),
        ((3, 0), ValueError, "greater than zero"),
        ((3.0, 3), TypeError, "integers"),
        ((True, 3), TypeError, "integers"),
    ],
)
def test_exit_path_exponent_map_rejects_invalid_shapes(
        detector_shape, error_type, message
):
    with pytest.raises(error_type, match=message):
        calculate_exit_path_exponent_map(
            detector_shape,
            make_geometry_config(),
        )


def test_exit_path_exponent_map_requires_a_reduction_config():
    with pytest.raises(TypeError, match="ReductionConfig"):
        calculate_exit_path_exponent_map((3, 3), object())
