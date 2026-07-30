"""Tests for sample-thickness normalization in millimetres."""

import numpy as np
import pytest

from sans_reduction.reduction import apply_thickness_correction


def test_thickness_correction_scales_intensity_and_variance_per_mm():
    intensity = np.array([[2.0, 4.0]])
    variance = np.array([[8.0, 16.0]])

    result = apply_thickness_correction(
        intensity,
        variance,
        sample_thickness_mm=2.0,
        intensity_unit="counts_per_million_monitor",
    )

    np.testing.assert_allclose(result.intensity, [[1.0, 2.0]])
    np.testing.assert_allclose(result.variance, [[2.0, 4.0]])
    assert result.correction_factor_per_mm == pytest.approx(0.5)
    assert result.intensity_unit == "counts_per_million_monitor_per_mm"
    assert not result.intensity.flags.writeable
    assert not result.variance.flags.writeable


@pytest.mark.parametrize(
    "thickness",
    [0, -1, float("nan"), float("inf")],
)
def test_thickness_correction_rejects_invalid_mm_values(thickness):
    with pytest.raises(ValueError, match="sample_thickness_mm"):
        apply_thickness_correction(
            np.ones((2, 2)),
            np.ones((2, 2)),
            sample_thickness_mm=thickness,
            intensity_unit="counts_per_million_monitor",
        )
