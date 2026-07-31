"""Tests for fixed-factor and reference-curve absolute scaling."""

import numpy as np
import pytest

from sans_reduction.models import IqCurve
from sans_reduction.reduction import (
    apply_absolute_scale_factor,
    fit_reference_curve_scale,
    load_absolute_scale_reference,
)


def test_loads_srm_style_reference_and_fits_multiplicative_scale(tmp_path):
    path = tmp_path / "reference.dat"
    rows = []
    q = np.array([0.05, 0.075, 0.10, 0.15])
    reference_intensity = np.array([8.0, 6.0, 4.0, 2.0])
    for q_value, intensity in zip(q, reference_intensity):
        rows.append(
            f"{q_value} {intensity} {0.01 * intensity} "
            f"{0.002 * intensity} {0.05 * intensity} "
            f"{0.0513 * intensity} {0.1006 * intensity}"
        )
    path.write_text("# synthetic reference\n" + "\n".join(rows), encoding="utf-8")

    reference = load_absolute_scale_reference(path)
    measured = IqCurve(
        source_scan_id="standard",
        q=q,
        intensity=reference_intensity / 2.5,
        uncertainty=reference_intensity / 2.5 * 0.01,
        n_pixels=np.full(len(q), 10),
        intensity_unit="relative/mm",
    )
    factor, diagnostics = fit_reference_curve_scale(
        measured,
        reference,
        q_min_inv_angstrom=0.05,
        q_max_inv_angstrom=0.15,
    )

    assert factor == pytest.approx(2.5)
    assert diagnostics["fit_point_count"] == 4
    assert diagnostics["rms_relative_residual"] == pytest.approx(0.0)
    assert diagnostics[
        "reference_relative_standard_uncertainty"
    ] == pytest.approx(0.0513)
    assert diagnostics[
        "reference_relative_expanded_uncertainty"
    ] == pytest.approx(0.1006)


def test_applies_factor_to_intensity_and_variance():
    result = apply_absolute_scale_factor(
        np.array([[1.0, -2.0]]),
        np.array([[0.25, 1.0]]),
        scale_factor=3.0,
        input_intensity_unit="relative/mm",
    )

    np.testing.assert_allclose(result.intensity, [[3.0, -6.0]])
    np.testing.assert_allclose(result.variance, [[2.25, 9.0]])
    assert result.intensity_unit == "1/cm"
    assert result.method == "factor"


def test_reference_fit_rejects_insufficient_positive_overlap(tmp_path):
    path = tmp_path / "reference.dat"
    path.write_text("0.05 1\n0.10 0.5\n", encoding="utf-8")
    reference = load_absolute_scale_reference(path)
    measured = IqCurve(
        source_scan_id="standard",
        q=np.array([0.05, 0.10]),
        intensity=np.array([-1.0, 0.5]),
        uncertainty=np.array([0.1, 0.1]),
        n_pixels=np.array([10, 10]),
    )

    with pytest.raises(ValueError, match="at least two positive"):
        fit_reference_curve_scale(
            measured,
            reference,
            q_min_inv_angstrom=0.05,
            q_max_inv_angstrom=0.10,
        )
