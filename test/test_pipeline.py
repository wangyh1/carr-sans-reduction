"""Tests for the simplified Scan-to-IqCurve reduction pipeline."""

from copy import deepcopy

import numpy as np
import pytest

from sans_reduction.io import write_iq_curve
from sans_reduction.models import IqCurve, Scan
from sans_reduction.reduction import (
    SIMPLIFIED_PIPELINE_VERSION,
    ReductionConfig,
    reduce_scan,
)


def make_scan(**overrides):
    """Return a structurally valid detector scan."""

    values = {
        "scan_id": "sample_001",
        "source_file": "sample_001.txt",
        "motor_positions": (500, 0),
        "count_time": 1_800,
        "monitor_counts": 500_000,
        "detector_data": np.full((4, 4), 10, dtype=np.int64),
    }
    values.update(overrides)
    return Scan(**values)


def make_config(**overrides):
    """Return a simple two-bin geometry configuration."""

    values = {
        "wavelength_angstrom": 5.0,
        "detector_distance_mm": 1_500.0,
        "beam_center_x_pixel": 1.5,
        "beam_center_y_pixel": 1.5,
        "q_bin_count": 2,
        "q_binning": "linear",
        "normalization_mode": "none",
    }
    values.update(overrides)
    return ReductionConfig(**values)


def test_reduce_scan_runs_complete_simplified_algorithm_chain():
    curve = reduce_scan(make_scan(), make_config())

    assert isinstance(curve, IqCurve)
    assert curve.source_scan_id == "sample_001"
    assert curve.intensity_unit == "counts"
    np.testing.assert_allclose(curve.intensity, 10.0)
    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(10.0 / curve.n_pixels),
    )
    assert np.sum(curve.n_pixels) == 16


@pytest.mark.parametrize(
    ("mode", "expected_intensity", "expected_unit"),
    [
        ("none", 10.0, "counts"),
        ("time", 20.0, "counts_per_hour"),
        ("monitor", 20.0, "counts_per_million_monitor"),
    ],
)
def test_pipeline_applies_configured_normalization(
        mode, expected_intensity, expected_unit
):
    curve = reduce_scan(
        make_scan(),
        make_config(normalization_mode=mode),
    )

    np.testing.assert_allclose(curve.intensity, expected_intensity)
    assert curve.intensity_unit == expected_unit
    assert curve.metadata["normalization"]["mode"] == mode


def test_monitor_uncertainty_combines_pixel_and_shared_scale_terms():
    scan = make_scan()
    curve = reduce_scan(
        scan,
        make_config(normalization_mode="monitor"),
    )

    scale_factor = 1_000_000 / scan.monitor_counts
    mean_intensity = 10.0 * scale_factor
    expected_statistical_variance = (
        10.0 * scale_factor ** 2 / curve.n_pixels
    )
    expected_scale_variance = (
        mean_intensity / np.sqrt(scan.monitor_counts)
    ) ** 2
    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(
            expected_statistical_variance
            + expected_scale_variance
        ),
    )


def test_pipeline_records_resolved_provenance_and_config_snapshot():
    curve = reduce_scan(make_scan(), make_config())

    pipeline = curve.metadata["reduction_pipeline"]
    assert pipeline == {
        "name": "simplified",
        "version": SIMPLIFIED_PIPELINE_VERSION,
        "raw_variance_model": "poisson_counts",
        "detector_shape": [4, 4],
        "mask_applied": False,
        "corrections_applied": False,
        "absolute_scaled": False,
    }
    assert curve.metadata["reduction_config"][
        "wavelength_angstrom"
    ] == 5.0
    assert curve.metadata["q_range"]["q_min_source"] == "auto"
    assert curve.metadata["q_range"]["q_max_source"] == "auto"
    assert curve.metadata["q_range"]["requested_bin_count"] == 2
    assert curve.metadata["q_range"]["edge_count"] == 3


def test_caller_metadata_is_preserved_but_generated_provenance_wins():
    metadata = {
        "operator": "tester",
        "geometry": {"beam_center_source": "geometric_center"},
        "reduction_pipeline": {"name": "incorrect"},
    }
    original_metadata = deepcopy(metadata)

    curve = reduce_scan(
        make_scan(),
        make_config(),
        metadata=metadata,
    )

    assert metadata == original_metadata
    assert curve.metadata["operator"] == "tester"
    assert curve.metadata["geometry"] == {
        "beam_center_source": "geometric_center"
    }
    assert curve.metadata["reduction_pipeline"]["name"] == "simplified"


def test_pipeline_does_not_modify_scan_detector_data():
    scan = make_scan()
    original_data = scan.detector_data.copy()

    reduce_scan(scan, make_config())

    np.testing.assert_array_equal(scan.detector_data, original_data)


@pytest.mark.parametrize(
    ("config_overrides", "field_name"),
    [
        ({"subtract_blocked_beam": True}, "subtract_blocked_beam"),
        ({"subtract_dark_current": True}, "subtract_dark_current"),
        ({"apply_sensitivity": True}, "apply_sensitivity"),
        ({"apply_solid_angle": True}, "apply_solid_angle"),
        (
            {
                "apply_transmission": True,
                "sample_transmission": 0.9,
            },
            "apply_transmission",
        ),
        ({"subtract_empty_cell": True}, "subtract_empty_cell"),
        (
            {
                "apply_thickness": True,
                "sample_thickness_cm": 0.1,
            },
            "apply_thickness",
        ),
        (
            {
                "absolute_scale_method": "factor",
                "absolute_scale_factor": 2.0,
            },
            "absolute_scale_method",
        ),
    ],
)
def test_pipeline_rejects_unimplemented_enabled_corrections(
        config_overrides, field_name
):
    with pytest.raises(NotImplementedError, match=field_name):
        reduce_scan(
            make_scan(),
            make_config(**config_overrides),
        )


@pytest.mark.parametrize(
    ("detector_data", "error_type", "message"),
    [
        (None, TypeError, "numpy array"),
        ([[1, 2], [3, 4]], TypeError, "numpy array"),
        (np.empty((0, 0)), ValueError, "not be empty"),
        (np.array([[1.0, -1.0]]), ValueError, "non-negative"),
        (np.array([[1.0, np.nan]]), ValueError, "finite"),
        (np.array([[1.0 + 2.0j]]), TypeError, "real numeric"),
        (np.ones((2, 2, 2)), ValueError, "2D"),
    ],
)
def test_pipeline_rejects_invalid_raw_detector_data(
        detector_data, error_type, message
):
    with pytest.raises(error_type, match=message):
        reduce_scan(
            make_scan(detector_data=detector_data),
            make_config(),
        )


@pytest.mark.parametrize(
    ("scan_value", "config_value", "metadata", "message"),
    [
        (object(), make_config(), None, "scan"),
        (make_scan(), object(), None, "config"),
        (make_scan(), make_config(), [], "metadata"),
    ],
)
def test_pipeline_rejects_invalid_public_inputs(
        scan_value, config_value, metadata, message
):
    with pytest.raises(TypeError, match=message):
        reduce_scan(
            scan_value,
            config_value,
            metadata=metadata,
        )


@pytest.mark.parametrize(
    ("scan_overrides", "mode", "message"),
    [
        ({"monitor_counts": None}, "monitor", "monitor_counts"),
        ({"count_time": None}, "time", "count_time_seconds"),
    ],
)
def test_pipeline_requires_selected_normalization_reference(
        scan_overrides, mode, message
):
    with pytest.raises(ValueError, match=message):
        reduce_scan(
            make_scan(**scan_overrides),
            make_config(normalization_mode=mode),
        )


def test_pipeline_result_can_be_written_as_iq_text(tmp_path):
    curve = reduce_scan(make_scan(), make_config())
    output_path = tmp_path / "sample.iq"

    write_iq_curve(curve, output_path)

    values = np.loadtxt(
        output_path,
        delimiter="\t",
        comments="#",
        encoding="utf-8",
    )
    np.testing.assert_allclose(values[:, 0], curve.q)
    np.testing.assert_allclose(values[:, 1], curve.intensity)
    np.testing.assert_allclose(values[:, 2], curve.uncertainty)
    np.testing.assert_allclose(values[:, 3], curve.n_pixels)
