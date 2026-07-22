"""Tests for the simplified full-result reduction pipeline."""

from copy import deepcopy
from datetime import timedelta

import numpy as np
import pytest

from sans_reduction.models import Scan
from sans_reduction.reduction import (
    SIMPLIFIED_PIPELINE_VERSION,
    ReductionConfig,
    ReductionInputs,
    ReductionResult,
    reduce_scan,
)


def make_scan(**overrides):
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


def run_reduction(scan=None, config=None, *, metadata=None):
    return reduce_scan(
        ReductionInputs(sample_scattering=scan or make_scan()),
        config or make_config(),
        metadata=metadata,
    )


def test_reduce_scan_returns_complete_result_and_curve():
    result = run_reduction()
    curve = result.iq_curve

    assert isinstance(result, ReductionResult)
    assert result.sample_scan.scan_id == "sample_001"
    assert result.empty_cell_scan is None
    assert result.blocked_beam_scan is None
    assert result.title == "sample_001 I(Q)"
    assert result.completed_at.utcoffset() == timedelta(hours=8)
    assert curve.source_scan_id == "sample_001"
    assert curve.intensity_unit == "counts"
    np.testing.assert_allclose(curve.intensity, 10.0)
    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(10.0 / curve.n_pixels),
    )
    assert np.sum(curve.n_pixels) == 16
    np.testing.assert_array_equal(result.raw_counts, 10.0)
    np.testing.assert_array_equal(result.raw_variance, 10.0)
    assert result.raw_counts.flags.writeable is False
    assert result.q_map.flags.writeable is False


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
    result = run_reduction(
        config=make_config(normalization_mode=mode)
    )

    np.testing.assert_allclose(
        result.iq_curve.intensity, expected_intensity
    )
    assert result.normalization.intensity_unit == expected_unit
    assert result.provenance["normalization"]["mode"] == mode


def test_monitor_uncertainty_combines_pixel_and_shared_scale_terms():
    scan = make_scan()
    result = run_reduction(
        scan=scan,
        config=make_config(normalization_mode="monitor"),
    )
    curve = result.iq_curve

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
        np.sqrt(expected_statistical_variance + expected_scale_variance),
    )


def test_pipeline_records_resolved_provenance_and_config_snapshot():
    result = run_reduction()
    provenance = result.provenance

    assert provenance["reduction_pipeline"] == {
        "name": "simplified",
        "version": SIMPLIFIED_PIPELINE_VERSION,
        "raw_variance_model": "poisson_counts",
        "detector_shape": [4, 4],
        "mask_applied": False,
        "corrections_applied": False,
        "absolute_scaled": False,
    }
    assert provenance["reduction_config"]["wavelength_angstrom"] == 5.0
    assert provenance["q_range"]["q_min_source"] == "auto"
    assert provenance["q_range"]["q_max_source"] == "auto"
    assert provenance["q_range"]["requested_bin_count"] == 2
    assert provenance["q_range"]["edge_count"] == 3


def test_caller_metadata_is_preserved_but_generated_provenance_wins():
    metadata = {
        "operator": "tester",
        "geometry": {"beam_center_source": "geometric_center"},
        "reduction_pipeline": {"name": "incorrect"},
    }
    original_metadata = deepcopy(metadata)
    result = run_reduction(metadata=metadata)

    assert metadata == original_metadata
    assert result.provenance["operator"] == "tester"
    assert result.provenance["geometry"] == {
        "beam_center_source": "geometric_center"
    }
    assert result.provenance["reduction_pipeline"]["name"] == "simplified"


def test_pipeline_detaches_result_from_mutable_input_scan():
    scan = make_scan(parameters={"sample": "A"})
    original_data = scan.detector_data.copy()
    result = run_reduction(scan=scan)

    scan.detector_data[:] = 99
    scan.parameters["sample"] = "changed"
    np.testing.assert_array_equal(result.sample_scan.detector_data, original_data)
    assert result.sample_scan.parameters["sample"] == "A"


@pytest.mark.parametrize(
    ("input_name", "message"),
    [
        ("empty_cell_scattering", "empty_cell_scattering"),
        ("blocked_beam", "blocked_beam"),
    ],
)
def test_pipeline_rejects_reserved_reference_inputs_until_implemented(
        input_name, message
):
    values = {"sample_scattering": make_scan()}
    values[input_name] = make_scan(scan_id="reference")
    with pytest.raises(NotImplementedError, match=message):
        reduce_scan(ReductionInputs(**values), make_config())


def test_reduction_inputs_requires_sample_scan():
    with pytest.raises(TypeError, match="sample_scattering"):
        ReductionInputs(sample_scattering=None)


@pytest.mark.parametrize(
    ("config_overrides", "field_name"),
    [
        ({"subtract_blocked_beam": True}, "subtract_blocked_beam"),
        ({"subtract_dark_current": True}, "subtract_dark_current"),
        ({"apply_sensitivity": True}, "apply_sensitivity"),
        ({"apply_solid_angle": True}, "apply_solid_angle"),
        ({"apply_transmission": True, "sample_transmission": 0.9},
         "apply_transmission"),
        ({"subtract_empty_cell": True}, "subtract_empty_cell"),
        ({"apply_thickness": True, "sample_thickness_cm": 0.1},
         "apply_thickness"),
        ({"absolute_scale_method": "factor", "absolute_scale_factor": 2.0},
         "absolute_scale_method"),
    ],
)
def test_pipeline_rejects_unimplemented_enabled_corrections(
        config_overrides, field_name
):
    with pytest.raises(NotImplementedError, match=field_name):
        run_reduction(config=make_config(**config_overrides))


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
        run_reduction(scan=make_scan(detector_data=detector_data))


@pytest.mark.parametrize(
    ("inputs_value", "config_value", "metadata", "message"),
    [
        (object(), make_config(), None, "inputs"),
        (ReductionInputs(make_scan()), object(), None, "config"),
        (ReductionInputs(make_scan()), make_config(), [], "metadata"),
    ],
)
def test_pipeline_rejects_invalid_public_inputs(
        inputs_value, config_value, metadata, message
):
    with pytest.raises(TypeError, match=message):
        reduce_scan(inputs_value, config_value, metadata=metadata)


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
        run_reduction(
            scan=make_scan(**scan_overrides),
            config=make_config(normalization_mode=mode),
        )
