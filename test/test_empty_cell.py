"""Tests for normalized empty-cell subtraction."""

import numpy as np
import pytest

from sans_reduction.reduction import (
    EmptyCellSubtractionResult,
    normalize_detector_data,
    subtract_empty_cell,
)


def normalize(counts, *, mode="none", monitor_counts=None):
    values = np.asarray(counts, dtype=np.float64)
    return normalize_detector_data(
        values,
        values.copy(),
        normalization_mode=mode,
        monitor_counts=monitor_counts,
    )


def test_subtract_empty_cell_returns_intensity_and_variance():
    sample = normalize([[10.0, 20.0]])
    empty_cell = normalize([[3.0, 5.0]])

    result = subtract_empty_cell(sample, empty_cell)

    assert isinstance(result, EmptyCellSubtractionResult)
    np.testing.assert_allclose(result.intensity, [[7.0, 15.0]])
    np.testing.assert_allclose(result.variance, [[13.0, 25.0]])
    assert result.intensity.flags.writeable is False
    assert result.variance.flags.writeable is False


def test_subtract_empty_cell_uses_independent_normalization_factors():
    sample = normalize(
        [[10.0]],
        mode="monitor",
        monitor_counts=500_000,
    )
    empty_cell = normalize(
        [[4.0]],
        mode="monitor",
        monitor_counts=250_000,
    )

    result = subtract_empty_cell(sample, empty_cell)

    np.testing.assert_allclose(result.intensity, [[4.0]])
    np.testing.assert_allclose(result.variance, [[104.0]])


def test_subtract_empty_cell_allows_negative_intensity():
    result = subtract_empty_cell(
        normalize([[2.0]]),
        normalize([[5.0]]),
    )

    np.testing.assert_allclose(result.intensity, [[-3.0]])
    np.testing.assert_allclose(result.variance, [[7.0]])


def test_subtract_empty_cell_requires_matching_shapes():
    with pytest.raises(ValueError, match="detector shapes must match"):
        subtract_empty_cell(
            normalize([[1.0, 2.0]]),
            normalize([[1.0]]),
        )
