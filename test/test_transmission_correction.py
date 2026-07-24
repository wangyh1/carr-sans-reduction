"""Tests for detector-level transmission correction."""

import numpy as np
import pytest

from sans_reduction.reduction import (
    TransmissionCorrectionResult,
    apply_transmission_correction,
)


def test_transmission_correction_scales_intensity_and_variance():
    intensity = np.array([[2.0, 8.0], [18.0, 32.0]])
    variance = np.array([[1.0, 4.0], [9.0, 16.0]])

    result = apply_transmission_correction(
        intensity,
        variance,
        transmission=0.5,
    )

    assert isinstance(result, TransmissionCorrectionResult)
    assert result.transmission == 0.5
    assert result.correction_factor == 2.0
    np.testing.assert_allclose(
        result.intensity,
        [[4.0, 16.0], [36.0, 64.0]],
    )
    np.testing.assert_allclose(
        result.variance,
        [[4.0, 16.0], [36.0, 64.0]],
    )


def test_transmission_correction_accepts_values_greater_than_one():
    result = apply_transmission_correction(
        np.array([[4.0]]),
        np.array([[4.0]]),
        transmission=2.0,
    )

    np.testing.assert_allclose(result.intensity, [[2.0]])
    np.testing.assert_allclose(result.variance, [[1.0]])


def test_transmission_correction_detaches_result_arrays():
    intensity = np.ones((2, 2))
    variance = np.ones((2, 2))
    result = apply_transmission_correction(
        intensity,
        variance,
        transmission=0.5,
    )

    intensity[:] = 99.0
    variance[:] = 99.0

    np.testing.assert_array_equal(result.intensity, 2.0)
    np.testing.assert_array_equal(result.variance, 4.0)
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
        )
