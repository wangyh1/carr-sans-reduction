"""Unit tests for detector monitor/time/none normalization."""

from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from sans_reduction.reduction import (
    MONITOR_REFERENCE_COUNTS,
    TIME_REFERENCE_SECONDS,
    NormalizationResult,
    normalize_detector_data,
)


def make_arrays():
    """Return finite intensity and variance arrays for normalization tests."""

    intensity = np.array([
        [100.0, 200.0],
        [-10.0, 400.0],
    ])
    variance = np.array([
        [100.0, 200.0],
        [10.0, 400.0],
    ])
    return intensity, variance


def test_monitor_reference_count_leaves_pixel_values_unchanged():
    intensity, variance = make_arrays()

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="monitor",
        monitor_counts=MONITOR_REFERENCE_COUNTS,
    )

    np.testing.assert_array_equal(result.intensity, intensity)
    np.testing.assert_array_equal(result.variance, variance)
    assert result.mode == "monitor"
    assert result.scale_factor == 1.0
    assert result.reference_value == MONITOR_REFERENCE_COUNTS
    assert result.reference_target == MONITOR_REFERENCE_COUNTS
    assert result.intensity_unit == "counts_per_million_monitor"
    assert result.relative_scale_uncertainty == pytest.approx(0.001)


def test_monitor_mode_scales_intensity_and_variance():
    intensity, variance = make_arrays()

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="monitor",
        monitor_counts=2_000_000,
    )

    np.testing.assert_allclose(result.intensity, intensity * 0.5)
    np.testing.assert_allclose(result.variance, variance * 0.25)
    assert result.scale_factor == 0.5
    assert result.relative_scale_uncertainty == pytest.approx(
        1.0 / np.sqrt(2_000_000)
    )


def test_monitor_uncertainty_is_not_added_to_pixel_variance():
    intensity = np.array([[100.0]])
    variance = np.array([[100.0]])

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="monitor",
        monitor_counts=100,
    )

    scale_factor = 10_000.0
    assert result.variance[0, 0] == pytest.approx(
        variance[0, 0] * scale_factor ** 2
    )
    assert result.relative_scale_uncertainty == pytest.approx(0.1)


def test_one_hour_leaves_pixel_values_unchanged():
    intensity, variance = make_arrays()

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="time",
        count_time_seconds=TIME_REFERENCE_SECONDS,
    )

    np.testing.assert_array_equal(result.intensity, intensity)
    np.testing.assert_array_equal(result.variance, variance)
    assert result.scale_factor == 1.0
    assert result.reference_target == TIME_REFERENCE_SECONDS
    assert result.intensity_unit == "counts_per_hour"
    assert result.relative_scale_uncertainty == 0.0


def test_time_mode_scales_to_one_hour():
    intensity, variance = make_arrays()

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="time",
        count_time_seconds=7_200,
    )

    np.testing.assert_allclose(result.intensity, intensity * 0.5)
    np.testing.assert_allclose(result.variance, variance * 0.25)
    assert result.scale_factor == 0.5


def test_none_mode_returns_independent_read_only_copies():
    intensity, variance = make_arrays()

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="none",
    )

    np.testing.assert_array_equal(result.intensity, intensity)
    np.testing.assert_array_equal(result.variance, variance)
    assert not np.shares_memory(result.intensity, intensity)
    assert not np.shares_memory(result.variance, variance)
    assert result.intensity.flags.writeable is False
    assert result.variance.flags.writeable is False
    assert result.reference_value is None
    assert result.reference_target is None
    assert result.intensity_unit == "counts"

    with pytest.raises(ValueError):
        result.intensity[0, 0] = 1.0


def test_input_arrays_are_not_modified():
    intensity, variance = make_arrays()
    original_intensity = intensity.copy()
    original_variance = variance.copy()

    normalize_detector_data(
        intensity,
        variance,
        normalization_mode="monitor",
        monitor_counts=2_000_000,
    )

    np.testing.assert_array_equal(intensity, original_intensity)
    np.testing.assert_array_equal(variance, original_variance)


def test_negative_intensity_is_preserved():
    intensity = np.array([[-2.0, 4.0]])
    variance = np.array([[2.0, 4.0]])

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="time",
        count_time_seconds=1_800,
    )

    np.testing.assert_array_equal(result.intensity, [[-4.0, 8.0]])


def test_mode_is_normalized_from_user_text():
    intensity, variance = make_arrays()

    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode=" MONITOR ",
        monitor_counts=1_000_000,
    )

    assert result.mode == "monitor"


@pytest.mark.parametrize(
    ("mode", "keyword", "value", "error_type", "message"),
    [
        ("monitor", "monitor_counts", None, ValueError, "required"),
        ("monitor", "monitor_counts", 0, ValueError, "greater than zero"),
        ("monitor", "monitor_counts", -1, ValueError, "greater than zero"),
        ("monitor", "monitor_counts", 1.5, TypeError, "integer"),
        ("monitor", "monitor_counts", True, TypeError, "integer"),
        ("time", "count_time_seconds", None, ValueError, "required"),
        ("time", "count_time_seconds", 0, ValueError, "greater than zero"),
        ("time", "count_time_seconds", -1, ValueError, "greater than zero"),
        ("time", "count_time_seconds", 1.5, TypeError, "integer"),
        ("time", "count_time_seconds", False, TypeError, "integer"),
    ],
)
def test_used_normalization_reference_must_be_a_positive_integer(
        mode, keyword, value, error_type, message
):
    intensity, variance = make_arrays()
    arguments = {keyword: value}

    with pytest.raises(error_type, match=message):
        normalize_detector_data(
            intensity,
            variance,
            normalization_mode=mode,
            **arguments,
        )


def test_unused_normalization_references_are_ignored():
    intensity, variance = make_arrays()

    monitor_result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="monitor",
        monitor_counts=1_000_000,
        count_time_seconds=0,
    )
    time_result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="time",
        monitor_counts=0,
        count_time_seconds=3_600,
    )
    none_result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="none",
        monitor_counts=0,
        count_time_seconds=0,
    )

    assert monitor_result.mode == "monitor"
    assert time_result.mode == "time"
    assert none_result.mode == "none"


@pytest.mark.parametrize(
    ("mode", "error_type"),
    [
        ("proton_charge", ValueError),
        (1, TypeError),
    ],
)
def test_invalid_normalization_modes_are_rejected(mode, error_type):
    intensity, variance = make_arrays()

    with pytest.raises(error_type, match="normalization_mode"):
        normalize_detector_data(
            intensity,
            variance,
            normalization_mode=mode,
        )


@pytest.mark.parametrize(
    ("intensity", "error_type", "message"),
    [
        ([[1.0, 2.0]], TypeError, "numpy array"),
        (np.array([1.0, 2.0]), ValueError, "two-dimensional"),
        (np.empty((0, 2)), ValueError, "must not be empty"),
        (
            np.array([[1.0 + 1j, 2.0 + 1j]]),
            TypeError,
            "real numeric",
        ),
        (np.array([[True, False]]), TypeError, "real numeric"),
        (np.array([[np.nan, 1.0]]), ValueError, "finite"),
    ],
)
def test_invalid_intensity_arrays_are_rejected(
        intensity, error_type, message
):
    variance = np.ones((1, 2))

    with pytest.raises(error_type, match=message):
        normalize_detector_data(
            intensity,
            variance,
            normalization_mode="none",
        )


@pytest.mark.parametrize(
    ("variance", "error_type", "message"),
    [
        ([[1.0, 2.0]], TypeError, "numpy array"),
        (np.array([1.0, 2.0]), ValueError, "two-dimensional"),
        (np.array([[1.0], [2.0]]), ValueError, "same shape"),
        (np.array([[1.0, -1.0]]), ValueError, "non-negative"),
        (np.array([[1.0, np.inf]]), ValueError, "finite"),
    ],
)
def test_invalid_variance_arrays_are_rejected(
        variance, error_type, message
):
    intensity = np.ones((1, 2))

    with pytest.raises(error_type, match=message):
        normalize_detector_data(
            intensity,
            variance,
            normalization_mode="none",
        )


def test_result_is_frozen():
    intensity, variance = make_arrays()
    result = normalize_detector_data(
        intensity,
        variance,
        normalization_mode="none",
    )

    assert isinstance(result, NormalizationResult)
    with pytest.raises(FrozenInstanceError):
        result.mode = "time"


def test_nonfinite_output_from_scaling_is_rejected():
    intensity = np.array([[np.finfo(np.float64).max]])
    variance = np.array([[1.0]])

    with pytest.raises(ValueError, match="produced non-finite"):
        normalize_detector_data(
            intensity,
            variance,
            normalization_mode="monitor",
            monitor_counts=1,
        )
