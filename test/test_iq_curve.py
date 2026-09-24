"""Unit tests for the IqCurve data model."""

from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from sans_reduction.models import IqCurve


def make_curve(**overrides):
    values = {
        "source_scan_id": "sample_001",
        "q": np.array([0.01, 0.02, 0.03]),
        "intensity": np.array([12.0, -0.5, 3.0]),
        "uncertainty": np.array([1.0, 0.2, 0.5]),
        "n_pixels": np.array([8, 12, 16]),
        "metadata": {"absolute_calibrated": False},
    }
    values.update(overrides)
    return IqCurve(**values)


def test_create_valid_iq_curve():
    curve = make_curve()

    assert curve.source_scan_id == "sample_001"
    assert len(curve) == 3
    assert curve.q.dtype == np.float64
    assert curve.n_pixels.dtype == np.int64
    assert curve.q_unit == "1/angstrom"
    assert curve.intensity_unit == "relative"
    assert curve.intensity[1] == -0.5


def test_arrays_must_have_equal_lengths():
    with pytest.raises(ValueError, match="equal lengths"):
        make_curve(uncertainty=np.array([0.1, 0.2]))


@pytest.mark.parametrize(
    "q",
    [
        np.array([[0.01, 0.02]]),
        np.array([0.01, 0.01, 0.03]),
        np.array([0.02, 0.01, 0.03]),
        np.array([-0.01, 0.01, 0.02]),
    ],
)
def test_q_must_be_one_dimensional_non_negative_and_increasing(q):
    with pytest.raises(ValueError):
        make_curve(q=q)


def test_uncertainty_must_be_non_negative():
    with pytest.raises(ValueError, match="uncertainty"):
        make_curve(uncertainty=np.array([1.0, -0.2, 0.5]))


def test_pixel_counts_must_be_integers():
    with pytest.raises(ValueError, match="integer"):
        make_curve(n_pixels=np.array([8, 12.5, 16]))


def test_arrays_are_copied_and_read_only():
    q = np.array([0.01, 0.02, 0.03])
    curve = make_curve(q=q)

    q[0] = 0.5
    assert curve.q[0] == 0.01

    with pytest.raises(ValueError):
        curve.q[0] = 0.5
    with pytest.raises(FrozenInstanceError):
        curve.q = np.array([0.1])


def test_metadata_is_copied_and_read_only_at_top_level():
    metadata = {"absolute_calibrated": False}
    curve = make_curve(metadata=metadata)

    metadata["absolute_calibrated"] = True
    assert curve.metadata["absolute_calibrated"] is False

    with pytest.raises(TypeError):
        curve.metadata["new_key"] = "value"


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("source_scan_id", " "),
        ("q_unit", ""),
        ("intensity_unit", " "),
    ],
)
def test_required_text_fields_must_not_be_empty(field_name, value):
    with pytest.raises(ValueError, match=field_name):
        make_curve(**{field_name: value})
