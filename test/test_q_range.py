"""Unit tests for automatic q coverage and manual boundary resolution."""

from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from sans_reduction.reduction import (
    ReductionConfig,
    ResolvedQRange,
    create_q_bin_edges,
    resolve_q_range,
)


def make_config(**overrides):
    """Create a valid reduction configuration for q-range tests."""

    values = {
        "wavelength_angstrom": 5.0,
        "detector_distance_mm": 4000.0,
        "beam_center_x_pixel": 1.0,
        "beam_center_y_pixel": 1.0,
        "q_binning": "linear",
        "q_bin_count": 4,
    }
    values.update(overrides)
    return ReductionConfig(**values)


def make_q_map():
    """Return a small map containing zero, finite values, and NaN."""

    return np.array([
        [0.0, 0.1, 0.2],
        [np.nan, 0.3, 0.4],
    ])


def test_linear_automatic_range_includes_zero():
    q_range = resolve_q_range(make_q_map(), make_config())

    assert q_range.auto_q_min_inv_angstrom == 0.0
    assert q_range.auto_q_max_inv_angstrom == 0.4
    assert q_range.q_min_inv_angstrom == 0.0
    assert q_range.q_max_inv_angstrom == 0.4
    assert q_range.q_min_source == "auto"
    assert q_range.q_max_source == "auto"


def test_log_automatic_range_uses_smallest_positive_q():
    q_range = resolve_q_range(
        make_q_map(),
        make_config(q_binning="log"),
    )

    assert q_range.auto_q_min_inv_angstrom == 0.1
    assert q_range.auto_q_max_inv_angstrom == 0.4


@pytest.mark.parametrize(
    ("overrides", "expected_min", "expected_max", "sources"),
    [
        (
            {"q_min_inv_angstrom": 0.1},
            0.1,
            0.4,
            ("manual", "auto"),
        ),
        (
            {"q_max_inv_angstrom": 0.3},
            0.0,
            0.3,
            ("auto", "manual"),
        ),
        (
            {
                "q_min_inv_angstrom": 0.1,
                "q_max_inv_angstrom": 0.3,
            },
            0.1,
            0.3,
            ("manual", "manual"),
        ),
    ],
)
def test_manual_boundaries_override_independently(
        overrides, expected_min, expected_max, sources
):
    q_range = resolve_q_range(
        make_q_map(),
        make_config(**overrides),
    )

    assert q_range.q_min_inv_angstrom == expected_min
    assert q_range.q_max_inv_angstrom == expected_max
    assert (q_range.q_min_source, q_range.q_max_source) == sources


def test_manual_boundaries_may_equal_automatic_boundaries():
    q_range = resolve_q_range(
        make_q_map(),
        make_config(
            q_min_inv_angstrom=0.0,
            q_max_inv_angstrom=0.4,
        ),
    )

    assert q_range.q_min_source == "manual"
    assert q_range.q_max_source == "manual"


@pytest.mark.parametrize(
    "overrides",
    [
        {"q_min_inv_angstrom": 0.05},
        {"q_max_inv_angstrom": 0.5},
    ],
)
def test_manual_boundaries_outside_masked_coverage_are_rejected(overrides):
    q_map = make_q_map()
    mask = np.array([
        [False, True, True],
        [False, True, False],
    ])

    with pytest.raises(ValueError, match="automatic q coverage"):
        resolve_q_range(q_map, make_config(**overrides), mask)


def test_mask_changes_automatic_coverage():
    mask = np.array([
        [False, True, True],
        [False, True, False],
    ])

    q_range = resolve_q_range(make_q_map(), make_config(), mask)

    assert q_range.auto_q_min_inv_angstrom == 0.1
    assert q_range.auto_q_max_inv_angstrom == 0.3


def test_nonfinite_q_values_are_excluded():
    q_map = np.array([
        [np.nan, 0.1],
        [np.inf, 0.2],
    ])

    q_range = resolve_q_range(q_map, make_config())

    assert q_range.auto_q_min_inv_angstrom == 0.1
    assert q_range.auto_q_max_inv_angstrom == 0.2


def test_negative_valid_q_is_rejected_but_masked_negative_q_is_ignored():
    q_map = np.array([[-0.1, 0.1, 0.2]])

    with pytest.raises(ValueError, match="non-negative"):
        resolve_q_range(q_map, make_config())

    mask = np.array([[False, True, True]])
    q_range = resolve_q_range(q_map, make_config(), mask)
    assert q_range.auto_q_min_inv_angstrom == 0.1


def test_resolved_range_must_contain_a_valid_pixel():
    q_map = np.array([[0.0, 0.1, 0.9, 1.0]])
    config = make_config(
        q_min_inv_angstrom=0.2,
        q_max_inv_angstrom=0.8,
    )

    with pytest.raises(ValueError, match="no valid detector pixels"):
        resolve_q_range(q_map, config)


@pytest.mark.parametrize(
    ("q_map", "config", "message"),
    [
        (
            np.array([[np.nan, np.inf]]),
            make_config(),
            "no finite q values",
        ),
        (
            np.array([[0.0, np.nan]]),
            make_config(q_binning="log"),
            "no positive finite q values",
        ),
        (
            np.array([[0.2, 0.2]]),
            make_config(),
            "two distinct values",
        ),
    ],
)
def test_insufficient_automatic_coverage_is_rejected(
        q_map, config, message
):
    with pytest.raises(ValueError, match=message):
        resolve_q_range(q_map, config)


@pytest.mark.parametrize(
    ("q_map", "error_type", "message"),
    [
        ([[0.1, 0.2]], TypeError, "numpy array"),
        (np.array([0.1, 0.2]), ValueError, "two-dimensional"),
        (np.empty((0, 2)), ValueError, "must not be empty"),
        (
            np.array([[0.1 + 1j, 0.2 + 1j]]),
            TypeError,
            "real numeric",
        ),
        (np.array([[True, False]]), TypeError, "real numeric"),
    ],
)
def test_invalid_q_maps_are_rejected(q_map, error_type, message):
    with pytest.raises(error_type, match=message):
        resolve_q_range(q_map, make_config())


@pytest.mark.parametrize(
    ("mask", "error_type", "message"),
    [
        ([[True, True]], TypeError, "numpy array"),
        (
            np.array([[True], [True]]),
            ValueError,
            "same shape",
        ),
        (
            np.array([[1, 1]], dtype=np.int64),
            TypeError,
            "boolean",
        ),
    ],
)
def test_invalid_masks_are_rejected(mask, error_type, message):
    q_map = np.array([[0.1, 0.2]])

    with pytest.raises(error_type, match=message):
        resolve_q_range(q_map, make_config(), mask)


def test_linear_bin_edges_are_read_only_and_include_endpoints():
    config = make_config(q_bin_count=4)
    q_range = resolve_q_range(make_q_map(), config)

    edges = create_q_bin_edges(q_range, config)

    np.testing.assert_allclose(edges, [0.0, 0.1, 0.2, 0.3, 0.4])
    assert edges.dtype == np.float64
    assert edges.flags.writeable is False
    with pytest.raises(ValueError):
        edges[0] = 1.0


def test_log_bin_edges_are_geometrically_spaced():
    q_map = np.array([[0.01, 0.1, 1.0]])
    config = make_config(q_binning="log", q_bin_count=2)
    q_range = resolve_q_range(q_map, config)

    edges = create_q_bin_edges(q_range, config)

    np.testing.assert_allclose(edges, [0.01, 0.1, 1.0])


def test_resolved_q_range_is_frozen():
    q_range = resolve_q_range(make_q_map(), make_config())

    with pytest.raises(FrozenInstanceError):
        q_range.q_min_inv_angstrom = 0.1


def test_public_functions_require_expected_model_types():
    with pytest.raises(TypeError, match="ReductionConfig"):
        resolve_q_range(make_q_map(), object())
    with pytest.raises(TypeError, match="ResolvedQRange"):
        create_q_bin_edges(object(), make_config())
    q_range = resolve_q_range(make_q_map(), make_config())
    with pytest.raises(TypeError, match="ReductionConfig"):
        create_q_bin_edges(q_range, object())
