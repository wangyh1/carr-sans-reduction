"""Unit tests for optionally masked, uncorrected radial averaging."""

import numpy as np
import pytest

from sans_reduction.io import read_reduction_config
from sans_reduction.models import IqCurve, Scan
from sans_reduction.reduction import (
    calculate_q_map,
    create_q_bin_edges,
    normalize_detector_data,
    radial_average,
    resolve_q_range,
)


def make_inputs():
    """Return a two-bin detector example with known statistics."""

    intensity = np.array([
        [10.0, 20.0],
        [30.0, 40.0],
    ])
    variance = np.array([
        [1.0, 4.0],
        [9.0, 16.0],
    ])
    q_map = np.array([
        [0.1, 0.2],
        [0.3, 0.4],
    ])
    q_bin_edges = np.array([0.1, 0.3, 0.4])
    return intensity, variance, q_map, q_bin_edges


def make_curve(**overrides):
    """Construct a radial-average curve with optional input overrides."""

    intensity, variance, q_map, q_bin_edges = make_inputs()
    values = {
        "intensity": intensity,
        "variance": variance,
        "q_map": q_map,
        "q_bin_edges": q_bin_edges,
        "source_scan_id": "sample_001",
        "intensity_unit": "counts_per_hour",
    }
    values.update(overrides)
    return radial_average(**values)


def test_radial_average_returns_expected_bin_statistics():
    curve = make_curve()

    assert isinstance(curve, IqCurve)
    np.testing.assert_allclose(curve.q, [0.15, 0.35])
    np.testing.assert_allclose(curve.intensity, [15.0, 35.0])
    np.testing.assert_allclose(
        curve.uncertainty,
        [np.sqrt(5.0) / 2.0, 2.5],
    )
    np.testing.assert_array_equal(curve.n_pixels, [2, 2])
    assert curve.q_unit == "1/angstrom"
    assert curve.intensity_unit == "counts_per_hour"


def test_final_q_edge_is_included_in_last_bin():
    curve = make_curve()

    assert curve.n_pixels[-1] == 2
    assert curve.q[-1] == pytest.approx(0.35)


def test_uniform_detector_produces_uniform_nonempty_bins():
    curve = make_curve(
        intensity=np.full((2, 2), 7.0),
        variance=np.full((2, 2), 7.0),
    )

    np.testing.assert_allclose(curve.intensity, [7.0, 7.0])


def test_pixels_outside_manual_range_are_excluded():
    curve = make_curve(
        q_bin_edges=np.array([0.2, 0.3]),
    )

    assert len(curve) == 1
    assert curve.q[0] == pytest.approx(0.25)
    assert curve.intensity[0] == pytest.approx(25.0)
    assert curve.n_pixels[0] == 2


def test_valid_pixel_mask_excludes_pixels_from_statistics():
    mask = np.array([
        [True, False],
        [True, True],
    ])

    curve = make_curve(valid_pixel_mask=mask)

    np.testing.assert_allclose(curve.q, [0.1, 0.35])
    np.testing.assert_allclose(curve.intensity, [10.0, 35.0])
    np.testing.assert_allclose(curve.uncertainty, [1.0, 2.5])
    np.testing.assert_array_equal(curve.n_pixels, [1, 2])
    details = curve.metadata["radial_average"]
    assert details["mask_applied"] is True
    assert details["valid_pixel_count"] == 3
    assert details["masked_pixel_count"] == 1


def test_empty_bins_are_omitted_and_reported_in_metadata():
    intensity = np.array([[2.0, 8.0]])
    variance = np.array([[2.0, 8.0]])
    q_map = np.array([[0.1, 0.9]])
    edges = np.array([0.1, 0.2, 0.8, 0.9])

    curve = radial_average(
        intensity,
        variance,
        q_map,
        edges,
        source_scan_id="sample",
        intensity_unit="counts",
    )

    np.testing.assert_allclose(curve.q, [0.1, 0.9])
    np.testing.assert_allclose(curve.intensity, [2.0, 8.0])
    np.testing.assert_array_equal(curve.n_pixels, [1, 1])
    details = curve.metadata["radial_average"]
    assert details["requested_q_bin_count"] == 3
    assert details["output_q_bin_count"] == 2
    assert details["empty_q_bin_count"] == 1


def test_monitor_scale_uncertainty_is_added_at_bin_level():
    curve = radial_average(
        np.array([[10.0, 10.0]]),
        np.array([[4.0, 4.0]]),
        np.array([[0.1, 0.2]]),
        np.array([0.1, 0.2]),
        source_scan_id="sample",
        intensity_unit="counts_per_million_monitor",
        relative_scale_uncertainty=0.1,
    )

    statistical_variance = (4.0 + 4.0) / 2 ** 2
    scale_variance = (10.0 * 0.1) ** 2
    assert curve.uncertainty[0] == pytest.approx(
        np.sqrt(statistical_variance + scale_variance)
    )
    details = curve.metadata["radial_average"]
    assert details["relative_scale_uncertainty"] == 0.1
    assert details["scale_uncertainty_is_correlated"] is True


def test_independent_scale_uncertainty_components_are_added_at_bin_level():
    sample = np.array([[20.0, 20.0]])
    empty_cell = np.array([[-16.0, -16.0]])
    curve = radial_average(
        sample + empty_cell,
        np.array([[104.0, 104.0]]),
        np.array([[0.1, 0.2]]),
        np.array([0.1, 0.2]),
        source_scan_id="sample",
        intensity_unit="counts_per_million_monitor",
        scale_uncertainty_components={
            "sample_scattering": (sample, 0.1),
            "empty_cell_scattering": (empty_cell, 0.2),
        },
    )

    statistical_variance = (104.0 + 104.0) / 2 ** 2
    scale_variance = (20.0 * 0.1) ** 2 + (-16.0 * 0.2) ** 2
    assert curve.intensity[0] == pytest.approx(4.0)
    assert curve.uncertainty[0] == pytest.approx(
        np.sqrt(statistical_variance + scale_variance)
    )
    details = curve.metadata["radial_average"]
    assert set(details["scale_uncertainty_components"]) == {
        "sample_scattering",
        "empty_cell_scattering",
    }
    assert details["scale_uncertainty_is_correlated"] is True


def test_negative_intensity_is_allowed():
    curve = make_curve(
        intensity=np.array([
            [-10.0, -20.0],
            [30.0, 40.0],
        ])
    )

    assert curve.intensity[0] == pytest.approx(-15.0)


def test_metadata_is_extended_without_modifying_input():
    metadata = {"normalization": {"mode": "none"}}

    curve = make_curve(metadata=metadata)

    assert metadata == {"normalization": {"mode": "none"}}
    assert curve.metadata["normalization"]["mode"] == "none"
    assert curve.metadata["radial_average"]["mask_applied"] is False
    assert curve.metadata["radial_average"]["absolute_scaled"] is False


def test_metadata_records_whether_input_corrections_were_applied():
    uncorrected = make_curve()
    corrected = make_curve(corrections_applied=True)

    assert uncorrected.metadata["radial_average"][
        "corrections_applied"
    ] is False
    assert corrected.metadata["radial_average"][
        "corrections_applied"
    ] is True


def test_corrections_applied_must_be_boolean():
    with pytest.raises(TypeError, match="corrections_applied"):
        make_curve(corrections_applied=1)


def test_inputs_are_not_modified_and_result_arrays_are_read_only():
    intensity, variance, q_map, edges = make_inputs()
    original_values = [
        values.copy()
        for values in (intensity, variance, q_map, edges)
    ]

    curve = radial_average(
        intensity,
        variance,
        q_map,
        edges,
        source_scan_id="sample",
        intensity_unit="counts",
    )

    for values, original in zip(
            (intensity, variance, q_map, edges),
            original_values,
    ):
        np.testing.assert_array_equal(values, original)
    assert curve.q.flags.writeable is False
    assert curve.intensity.flags.writeable is False


@pytest.mark.parametrize(
    ("mask", "error_type", "message"),
    [
        ([[True, True], [True, True]], TypeError, "numpy array"),
        (np.ones(4, dtype=bool), ValueError, "two-dimensional"),
        (np.ones((1, 4), dtype=bool), ValueError, "same shape"),
        (np.ones((2, 2), dtype=np.uint8), TypeError, "boolean"),
        (np.zeros((2, 2), dtype=bool), ValueError, "no detector pixels"),
    ],
)
def test_invalid_valid_pixel_masks_are_rejected(mask, error_type, message):
    with pytest.raises(error_type, match=message):
        make_curve(valid_pixel_mask=mask)


@pytest.mark.parametrize(
    ("field_name", "value", "error_type", "message"),
    [
        ("intensity", [[1.0]], TypeError, "numpy array"),
        (
            "intensity",
            np.array([1.0]),
            ValueError,
            "two-dimensional",
        ),
        (
            "intensity",
            np.array([[np.nan]]),
            ValueError,
            "finite",
        ),
        (
            "variance",
            np.array([[1.0, -1.0], [1.0, 1.0]]),
            ValueError,
            "non-negative",
        ),
        (
            "q_map",
            np.array([[0.1, -0.2], [0.3, 0.4]]),
            ValueError,
            "non-negative",
        ),
    ],
)
def test_invalid_detector_arrays_are_rejected(
        field_name, value, error_type, message
):
    with pytest.raises(error_type, match=message):
        make_curve(**{field_name: value})


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("variance", np.ones((1, 4))),
        ("q_map", np.ones((1, 4))),
    ],
)
def test_detector_array_shapes_must_match(field_name, value):
    with pytest.raises(ValueError, match="same shape"):
        make_curve(**{field_name: value})


@pytest.mark.parametrize(
    ("edges", "error_type", "message"),
    [
        ([0.1, 0.2], TypeError, "numpy array"),
        (np.array([[0.1, 0.2]]), ValueError, "one-dimensional"),
        (np.array([0.1]), ValueError, "at least two"),
        (np.array([-0.1, 0.2]), ValueError, "non-negative"),
        (np.array([0.1, 0.1]), ValueError, "strictly increasing"),
        (np.array([0.2, 0.1]), ValueError, "strictly increasing"),
        (np.array([0.1, np.inf]), ValueError, "finite"),
    ],
)
def test_invalid_q_bin_edges_are_rejected(edges, error_type, message):
    with pytest.raises(error_type, match=message):
        make_curve(q_bin_edges=edges)


def test_range_without_detector_pixels_is_rejected():
    with pytest.raises(ValueError, match="no detector pixels"):
        make_curve(q_bin_edges=np.array([0.5, 0.6]))


@pytest.mark.parametrize(
    ("value", "error_type"),
    [
        (-0.1, ValueError),
        (float("nan"), ValueError),
        (True, TypeError),
        ("0.1", TypeError),
    ],
)
def test_invalid_relative_scale_uncertainty_is_rejected(
        value, error_type
):
    with pytest.raises(error_type, match="relative_scale_uncertainty"):
        make_curve(relative_scale_uncertainty=value)


def test_metadata_must_be_mapping():
    with pytest.raises(TypeError, match="metadata"):
        make_curve(metadata=[])


def test_simplified_scan_to_iq_workflow_uses_temporary_geometry(tmp_path):
    scan = Scan(
        scan_id="uniform_sample",
        motor_positions=(500, 0),
        count_time=3_600,
        monitor_counts=1_000_000,
        detector_data=np.full((4, 4), 10, dtype=np.int64),
    )
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "\n".join([
            "pixel_size_x_mm: 5.0",
            "pixel_size_y_mm: 5.0",
            "detector_distance_offset_mm: 689.0",
            "q_binning: linear",
            "q_bin_count: 2",
            "normalization_mode: none",
        ]),
        encoding="utf-8",
    )

    config = read_reduction_config(
        config_path,
        scan=scan,
        wavelength_angstrom=5.0,
    )
    assert config.detector_distance_mm == 1189.0
    assert config.beam_center_x_pixel == 1.5
    assert config.beam_center_y_pixel == 1.5

    raw_intensity = scan.detector_data.astype(np.float64)
    normalized = normalize_detector_data(
        raw_intensity,
        raw_intensity,
        normalization_mode=config.normalization_mode,
        monitor_counts=scan.monitor_counts,
        count_time_seconds=scan.count_time,
    )
    q_map = calculate_q_map(scan.detector_shape, config)
    q_range = resolve_q_range(q_map, config)
    q_bin_edges = create_q_bin_edges(q_range, config)
    curve = radial_average(
        normalized.intensity,
        normalized.variance,
        q_map,
        q_bin_edges,
        source_scan_id=scan.scan_id,
        intensity_unit=normalized.intensity_unit,
        relative_scale_uncertainty=(
            normalized.relative_scale_uncertainty
        ),
        metadata={
            "geometry": {
                "beam_center_source": "detector_geometric_center",
                "detector_distance_offset_mm": 689.0,
                "detector_distance_offset_source": "selected_configuration",
            },
        },
    )

    assert len(curve) == 2
    np.testing.assert_allclose(curve.intensity, [10.0, 10.0])
    assert curve.intensity_unit == "counts"
    assert curve.metadata["radial_average"]["mask_applied"] is False
    assert curve.metadata["radial_average"]["absolute_scaled"] is False
    assert curve.metadata["geometry"] == {
        "beam_center_source": "detector_geometric_center",
        "detector_distance_offset_mm": 689.0,
        "detector_distance_offset_source": "selected_configuration",
    }
