"""Tests for the simplified full-result reduction pipeline."""

from copy import deepcopy
from datetime import timedelta

import numpy as np
import pytest

from sans_reduction.models import Scan
from sans_reduction.reduction import (
    BeamstopDetectionError,
    SIMPLIFIED_PIPELINE_VERSION,
    ReductionConfig,
    ReductionInputs,
    ReductionResult,
    ResolvedAbsoluteCalibration,
    calculate_exit_path_exponent_map,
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


def run_reduction(
        scan=None,
        config=None,
        *,
        empty_cell=None,
        valid_pixel_mask=None,
        metadata=None,
        absolute_calibration=None,
):
    return reduce_scan(
        ReductionInputs(
            sample_scattering=scan or make_scan(),
            empty_cell_scattering=empty_cell,
            valid_pixel_mask=valid_pixel_mask,
        ),
        config or make_config(),
        metadata=metadata,
        absolute_calibration=absolute_calibration,
    )


def make_absolute_calibration(scale_factor=2.5):
    return ResolvedAbsoluteCalibration(
        scale_factor=scale_factor,
        measured_incident_intensity=1_000.0,
        incident_intensity=1_000.0,
        incident_intensity_standard_uncertainty=10.0,
        relative_scale_uncertainty=0.01,
        statistical_relative_uncertainty=0.01,
        attenuator_transmission=1.0,
        attenuator_relative_standard_uncertainty=0.0,
        reference_solid_angle_sr=0.004,
        direct_scan_id="air_direct",
        direct_source_file="air_direct.txt",
        normalization_mode="none",
        normalization_reference_target=None,
        normalization_reference_value=None,
        normalization_scale_factor=1.0,
        direct_raw_integral=1_000.0,
        roi_mask=np.ones((4, 4), dtype=np.bool_),
        threshold_ratio=0.3,
        morphology_size=2,
        smoothing_sigma_pixels=0.5,
        roi_dilation_iterations=2,
    )


def bin_mean(result, values):
    """Return arithmetic means using the result's q-bin assignment."""

    q_values = result.q_map.ravel()
    selected = np.asarray(values, dtype=np.float64).ravel()
    edges = result.q_bin_edges
    indices = np.searchsorted(edges, q_values, side="right") - 1
    indices[q_values == edges[-1]] = len(edges) - 2
    in_range = (
        result.valid_pixel_mask.ravel()
        & (q_values >= edges[0])
        & (q_values <= edges[-1])
    )
    indices = indices[in_range]
    selected = selected[in_range]
    counts = np.bincount(indices, minlength=len(edges) - 1)
    sums = np.bincount(
        indices,
        weights=selected,
        minlength=len(edges) - 1,
    )
    nonempty = counts > 0
    return sums[nonempty] / counts[nonempty]


def bin_mean_variance(result, values):
    """Propagate independent pixel variances through each bin mean."""

    q_values = result.q_map.ravel()
    selected = np.asarray(values, dtype=np.float64).ravel()
    edges = result.q_bin_edges
    indices = np.searchsorted(edges, q_values, side="right") - 1
    indices[q_values == edges[-1]] = len(edges) - 2
    in_range = (
        result.valid_pixel_mask.ravel()
        & (q_values >= edges[0])
        & (q_values <= edges[-1])
    )
    indices = indices[in_range]
    selected = selected[in_range]
    counts = np.bincount(indices, minlength=len(edges) - 1)
    sums = np.bincount(
        indices,
        weights=selected,
        minlength=len(edges) - 1,
    )
    nonempty = counts > 0
    return sums[nonempty] / counts[nonempty] ** 2


def transmission_factors(result, transmission):
    """Return the per-pixel ``T**-exponent`` factors of one transmission."""

    exponents = calculate_exit_path_exponent_map(
        result.q_map.shape,
        result.config,
    )
    return transmission ** -exponents


def test_reduce_scan_returns_complete_result_and_curve():
    result = run_reduction()
    curve = result.iq_curve

    assert isinstance(result, ReductionResult)
    assert result.sample_scan.scan_id == "sample_001"
    assert result.empty_cell_scan is None
    assert result.blocked_beam_scan is None
    assert result.transmission_correction is None
    assert result.empty_cell_transmission_correction is None
    assert result.title == "sample_001 I(Q)"
    assert result.completed_at.utcoffset() == timedelta(hours=8)
    assert curve.source_scan_id == "sample_001"
    assert result.solid_angle_correction is not None
    assert result.empty_cell_solid_angle_correction is None
    assert curve.intensity_unit == "counts"
    factor = result.solid_angle_correction.relative_correction_factor
    np.testing.assert_allclose(curve.intensity, bin_mean(result, 10.0 * factor))
    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(bin_mean_variance(result, 10.0 * factor ** 2)),
    )
    assert np.sum(curve.n_pixels) == 16
    np.testing.assert_array_equal(result.raw_counts, 10.0)
    np.testing.assert_array_equal(result.raw_variance, 10.0)
    np.testing.assert_allclose(result.reduced_intensity, 10.0 * factor)
    np.testing.assert_allclose(result.reduced_variance, 10.0 * factor ** 2)
    assert result.raw_counts.flags.writeable is False
    assert result.q_map.flags.writeable is False
    assert result.configured_valid_pixel_mask.flags.writeable is False
    assert result.valid_pixel_mask.flags.writeable is False
    assert result.beamstop_detection is None
    assert np.all(result.configured_valid_pixel_mask)
    assert np.all(result.valid_pixel_mask)


@pytest.mark.parametrize(
    ("mode", "expected_intensity", "expected_input_unit"),
    [
        ("none", 10.0, "counts"),
        ("time", 20.0, "counts_per_hour"),
        ("monitor", 20.0, "counts_per_million_monitor"),
    ],
)
def test_pipeline_applies_configured_normalization(
        mode, expected_intensity, expected_input_unit
):
    result = run_reduction(
        config=make_config(normalization_mode=mode)
    )

    factor = result.solid_angle_correction.relative_correction_factor
    np.testing.assert_allclose(
        result.iq_curve.intensity,
        bin_mean(result, expected_intensity * factor),
    )
    assert result.normalization.intensity_unit == expected_input_unit
    assert result.iq_curve.intensity_unit == expected_input_unit
    assert result.provenance["normalization"]["mode"] == mode


def test_pipeline_applies_sample_transmission_and_propagates_variance():
    result = run_reduction(
        config=make_config(
            apply_transmission=True,
            sample_transmission=0.5,
            sample_transmission_relative_uncertainty=0.0,
        )
    )

    assert result.transmission_correction is not None
    assert result.transmission_correction.transmission == 0.5
    assert result.transmission_correction.correction_factor == 2.0
    assert result.transmission_correction.relative_scale_uncertainty == 0.0
    assert result.empty_cell_transmission_correction is None
    factor = result.solid_angle_correction.relative_correction_factor
    t_factor = transmission_factors(result, 0.5)
    expected_intensity = 10.0 * factor * t_factor
    expected_variance = 10.0 * factor ** 2 * t_factor ** 2
    np.testing.assert_allclose(result.reduced_intensity, expected_intensity)
    np.testing.assert_allclose(result.reduced_variance, expected_variance)
    np.testing.assert_allclose(
        result.iq_curve.intensity,
        bin_mean(result, expected_intensity),
    )
    np.testing.assert_allclose(
        result.iq_curve.uncertainty,
        np.sqrt(bin_mean_variance(result, expected_variance)),
    )
    provenance = result.provenance["transmission_correction"]
    sample_provenance = provenance["sample"]
    assert sample_provenance["transmission"] == 0.5
    assert sample_provenance["correction_factor"] == 2.0
    assert sample_provenance["relative_scale_uncertainty"] == 0.0
    assert sample_provenance["correction_factor_min"] > 2.0
    assert (
        sample_provenance["correction_factor_max"]
        > sample_provenance["correction_factor_min"]
    )
    assert provenance["empty_cell"] is None
    assert provenance["exponent_model"] == (
        "flat_sample_perpendicular_beam_(1_plus_sec_2theta)_over_2"
    )
    assert 1.0 <= provenance["exponent_min"] < 1.001
    assert provenance["exponent_max"] > provenance["exponent_min"]
    assert provenance["transmission_uncertainty_model"] == (
        "independent_part_propagated_as_correlated_scale_component"
    )
    assert result.provenance["reduction_pipeline"][
        "corrections_applied"
    ] is True


def test_sample_transmission_uncertainty_combines_with_monitor_term():
    scan = make_scan()
    result = run_reduction(
        config=make_config(
            normalization_mode="monitor",
            apply_transmission=True,
            sample_transmission=0.5,
            sample_transmission_relative_uncertainty=0.05,
        )
    )
    curve = result.iq_curve

    scale_factor = 1_000_000 / scan.monitor_counts
    factor = result.solid_angle_correction.relative_correction_factor
    t_factor = transmission_factors(result, 0.5)
    corrected_intensity = 10.0 * scale_factor * factor * t_factor
    corrected_variance = (
        10.0 * scale_factor ** 2 * factor ** 2 * t_factor ** 2
    )
    expected_statistical_variance = bin_mean_variance(
        result,
        corrected_variance,
    )
    combined_scale_uncertainty = float(np.hypot(
        1.0 / np.sqrt(scan.monitor_counts),
        0.05,
    ))
    expected_scale_variance = (
        bin_mean(result, corrected_intensity) * combined_scale_uncertainty
    ) ** 2

    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(expected_statistical_variance + expected_scale_variance),
    )
    assert result.provenance["transmission_correction"]["sample"][
        "relative_scale_uncertainty"
    ] == 0.05


def test_monitor_uncertainty_combines_pixel_and_shared_scale_terms():
    scan = make_scan()
    result = run_reduction(
        scan=scan,
        config=make_config(normalization_mode="monitor"),
    )
    curve = result.iq_curve

    scale_factor = 1_000_000 / scan.monitor_counts
    factor = result.solid_angle_correction.relative_correction_factor
    corrected_intensity = 10.0 * scale_factor * factor
    corrected_variance = 10.0 * scale_factor ** 2 * factor ** 2
    expected_statistical_variance = bin_mean_variance(
        result,
        corrected_variance,
    )
    expected_scale_variance = (
        bin_mean(result, corrected_intensity)
        / np.sqrt(scan.monitor_counts)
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
        "corrections_applied": True,
        "absolute_calibrated": False,
    }
    assert provenance["reduction_config"]["wavelength_angstrom"] == 5.0
    assert "apply_solid_angle" not in provenance["reduction_config"]
    assert provenance["solid_angle_correction"]["status"] == (
        "always_applied"
    )
    assert provenance["solid_angle_correction"]["mode"] == (
        "relative_to_beam_axis"
    )
    assert provenance["solid_angle_correction"]["solid_angle_unit"] == "sr"
    assert result.iq_curve.metadata["radial_average"][
        "corrections_applied"
    ] is True
    assert provenance["q_range"]["q_min_source"] == "auto"
    assert provenance["q_range"]["q_max_source"] == "auto"
    assert provenance["q_range"]["requested_bin_count"] == 2
    assert provenance["q_range"]["edge_count"] == 3
    assert provenance["mask"] == {
        "provided": False,
        "applied": False,
        "semantics": "true_is_valid",
        "valid_pixel_count": 16,
        "masked_pixel_count": 0,
    }


def test_pipeline_applies_mask_to_q_coverage_and_radial_average():
    valid_pixel_mask = np.ones((4, 4), dtype=bool)
    valid_pixel_mask[0, 0] = False
    valid_pixel_mask[0, -1] = False
    valid_pixel_mask[-1, 0] = False
    valid_pixel_mask[-1, -1] = False
    unmasked = run_reduction()

    masked = run_reduction(valid_pixel_mask=valid_pixel_mask)

    assert masked.q_range.q_max_inv_angstrom < (
        unmasked.q_range.q_max_inv_angstrom
    )
    assert np.sum(masked.iq_curve.n_pixels) == 12
    np.testing.assert_array_equal(
        masked.valid_pixel_mask,
        valid_pixel_mask,
    )
    assert masked.provenance["reduction_pipeline"]["mask_applied"] is True
    assert masked.provenance["mask"] == {
        "provided": True,
        "applied": True,
        "semantics": "true_is_valid",
        "valid_pixel_count": 12,
        "masked_pixel_count": 4,
    }
    radial_metadata = masked.iq_curve.metadata["radial_average"]
    assert radial_metadata["mask_applied"] is True
    assert radial_metadata["valid_pixel_count"] == 12
    assert radial_metadata["masked_pixel_count"] == 4


def test_pipeline_auto_masks_beamstop_after_empty_cell_subtraction():
    shape = (64, 64)
    center = (31.5, 31.5)
    y_indices, x_indices = np.indices(shape, dtype=np.float64)
    distance = np.hypot(
        x_indices - center[0],
        y_indices - center[1],
    )
    sample_counts = np.full(shape, 120, dtype=np.int64)
    sample_counts[distance <= 5.5] = 5
    empty_counts = np.full(shape, 20, dtype=np.int64)
    empty_counts[distance <= 5.5] = 5
    configured_mask = np.ones(shape, dtype=np.bool_)
    configured_mask[:, 5] = False

    result = run_reduction(
        scan=make_scan(detector_data=sample_counts),
        empty_cell=make_scan(
            scan_id="empty",
            detector_data=empty_counts,
        ),
        valid_pixel_mask=configured_mask,
        config=make_config(
            beam_center_x_pixel=center[0],
            beam_center_y_pixel=center[1],
            q_bin_count=6,
            subtract_empty_cell=True,
            auto_mask_beamstop=True,
        ),
    )

    assert result.beamstop_detection is not None
    np.testing.assert_allclose(
        result.reduced_intensity[distance <= 5.5],
        0.0,
    )
    np.testing.assert_allclose(
        result.reduced_intensity[distance > 5.5],
        (
            100.0
            * result.solid_angle_correction
            .relative_correction_factor[distance > 5.5]
        ),
    )
    np.testing.assert_array_equal(
        result.configured_valid_pixel_mask,
        configured_mask,
    )
    expected_final = (
        configured_mask
        & ~result.beamstop_detection.beamstop_mask
    )
    np.testing.assert_array_equal(result.valid_pixel_mask, expected_final)
    assert not np.any(result.valid_pixel_mask[distance <= 5.5])
    assert not np.any(result.valid_pixel_mask[:, 5])
    assert result.provenance["beamstop_shadow_mask"]["status"] == "applied"
    assert result.provenance["reference_subtraction"][
        "beamstop_shadow_mask_status"
    ] == "applied"
    assert result.provenance["mask"]["valid_pixel_count"] == int(
        np.count_nonzero(expected_final)
    )


def test_pipeline_fails_when_enabled_beamstop_shadow_is_not_detectable():
    scan = make_scan(
        detector_data=np.full((64, 64), 10, dtype=np.int64),
    )

    with pytest.raises(BeamstopDetectionError, match="no stable"):
        run_reduction(
            scan=scan,
            config=make_config(
                beam_center_x_pixel=31.5,
                beam_center_y_pixel=31.5,
                auto_mask_beamstop=True,
            ),
        )


def test_reduction_inputs_detaches_mask_from_caller():
    valid_pixel_mask = np.ones((4, 4), dtype=bool)
    valid_pixel_mask[0, 0] = False
    inputs = ReductionInputs(
        make_scan(),
        valid_pixel_mask=valid_pixel_mask,
    )

    valid_pixel_mask[:] = False
    result = reduce_scan(inputs, make_config())

    assert np.count_nonzero(result.valid_pixel_mask) == 15
    assert result.valid_pixel_mask[0, 0] == np.bool_(False)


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


def test_pipeline_rejects_blocked_beam_until_implemented():
    inputs = ReductionInputs(
        sample_scattering=make_scan(),
        blocked_beam=make_scan(scan_id="blocked"),
    )

    with pytest.raises(NotImplementedError, match="blocked_beam"):
        reduce_scan(inputs, make_config())


def test_pipeline_requires_enabled_empty_cell_input():
    with pytest.raises(ValueError, match="empty_cell_scattering is required"):
        run_reduction(config=make_config(subtract_empty_cell=True))


def test_pipeline_rejects_disabled_empty_cell_input():
    with pytest.raises(ValueError, match="subtract_empty_cell is disabled"):
        run_reduction(empty_cell=make_scan(scan_id="empty"))


def test_pipeline_subtracts_empty_cell_and_adds_poisson_variances():
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=np.full((4, 4), 3, dtype=np.int64),
    )

    result = run_reduction(
        empty_cell=empty_cell,
        config=make_config(subtract_empty_cell=True),
    )

    assert result.empty_cell_scan.scan_id == "empty"
    assert result.empty_cell_normalization is not None
    assert result.empty_cell_solid_angle_correction is not None
    factor = result.solid_angle_correction.relative_correction_factor
    np.testing.assert_allclose(result.reduced_intensity, 7.0 * factor)
    np.testing.assert_allclose(result.reduced_variance, 13.0 * factor ** 2)
    np.testing.assert_allclose(
        result.iq_curve.intensity,
        bin_mean(result, 7.0 * factor),
    )
    np.testing.assert_allclose(
        result.iq_curve.uncertainty,
        np.sqrt(bin_mean_variance(result, 13.0 * factor ** 2)),
    )
    assert (
        result.provenance["reference_subtraction"]["empty_cell_status"]
        == "applied"
    )
    assert (
        result.provenance["reference_subtraction"]["empty_cell_scan_id"]
        == "empty"
    )
    assert result.provenance["reduction_pipeline"][
        "corrections_applied"
    ] is True


def test_pipeline_normalizes_final_intensity_by_thickness_in_mm():
    result = run_reduction(
        config=make_config(
            apply_thickness=True,
            sample_thickness_mm=2.0,
        ),
    )

    factor = result.solid_angle_correction.relative_correction_factor
    np.testing.assert_allclose(result.reduced_intensity, 5.0 * factor)
    np.testing.assert_allclose(
        result.reduced_variance,
        2.5 * factor ** 2,
    )
    assert result.thickness_correction.sample_thickness_mm == 2.0
    assert result.iq_curve.intensity_unit == "counts_per_mm"
    assert result.provenance["thickness_correction"]["status"] == "applied"


def test_pipeline_corrects_each_scan_before_empty_cell_subtraction():
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=np.full((4, 4), 3, dtype=np.int64),
    )

    result = run_reduction(
        empty_cell=empty_cell,
        config=make_config(
            apply_transmission=True,
            sample_transmission=0.5,
            sample_transmission_relative_uncertainty=0.0,
            subtract_empty_cell=True,
            empty_cell_transmission=0.75,
            empty_cell_transmission_relative_uncertainty=0.0,
        ),
    )

    assert result.transmission_correction is not None
    assert result.empty_cell_transmission_correction is not None
    factor = result.solid_angle_correction.relative_correction_factor
    sample_t = transmission_factors(result, 0.5)
    empty_t = transmission_factors(result, 0.75)
    sample_intensity = 10.0 * factor * sample_t
    empty_intensity = 3.0 * factor * empty_t
    np.testing.assert_allclose(
        result.transmission_correction.intensity,
        sample_intensity,
    )
    np.testing.assert_allclose(
        result.empty_cell_transmission_correction.intensity,
        empty_intensity,
    )
    np.testing.assert_allclose(
        result.reduced_intensity,
        sample_intensity - empty_intensity,
    )
    np.testing.assert_allclose(
        result.reduced_variance,
        10.0 * factor ** 2 * sample_t ** 2
        + 3.0 * factor ** 2 * empty_t ** 2,
    )
    np.testing.assert_allclose(
        result.iq_curve.intensity,
        bin_mean(result, sample_intensity - empty_intensity),
    )
    assert result.provenance["transmission_correction"][
        "empty_cell"
    ] == {
        "transmission": 0.75,
        "correction_factor": 1.0 / 0.75,
        "correction_factor_min": (
            result.empty_cell_transmission_correction.correction_factor_min
        ),
        "correction_factor_max": (
            result.empty_cell_transmission_correction.correction_factor_max
        ),
        "relative_scale_uncertainty": 0.0,
    }
    assert result.provenance["reference_subtraction"]["operation"] == (
        "transmission_corrected_sample_minus_"
        "transmission_corrected_empty_cell"
    )


def test_empty_cell_monitor_uncertainties_are_propagated_independently():
    sample = make_scan(
        detector_data=np.full((4, 4), 10, dtype=np.int64),
        monitor_counts=500_000,
    )
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=np.full((4, 4), 4, dtype=np.int64),
        monitor_counts=250_000,
    )

    result = run_reduction(
        scan=sample,
        empty_cell=empty_cell,
        config=make_config(
            normalization_mode="monitor",
            subtract_empty_cell=True,
        ),
    )
    curve = result.iq_curve

    factor = result.solid_angle_correction.relative_correction_factor
    sample_component = 10.0 * 2.0 * factor
    empty_component = 4.0 * 4.0 * factor
    expected_intensity = bin_mean(
        result,
        sample_component - empty_component,
    )
    expected_statistical_variance = bin_mean_variance(
        result,
        (10.0 * 2.0 ** 2 + 4.0 * 4.0 ** 2) * factor ** 2,
    )
    expected_scale_variance = (
        (bin_mean(result, sample_component) / np.sqrt(500_000)) ** 2
        + (bin_mean(result, empty_component) / np.sqrt(250_000)) ** 2
    )
    np.testing.assert_allclose(curve.intensity, expected_intensity)
    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(
            expected_statistical_variance
            + expected_scale_variance
        ),
    )
    components = curve.metadata["radial_average"][
        "scale_uncertainty_components"
    ]
    assert set(components) == {
        "sample_scattering",
        "empty_cell_scattering",
    }


def test_transmission_corrected_monitor_uncertainties_use_scaled_components():
    sample = make_scan(
        detector_data=np.full((4, 4), 10, dtype=np.int64),
        monitor_counts=500_000,
    )
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=np.full((4, 4), 4, dtype=np.int64),
        monitor_counts=250_000,
    )

    result = run_reduction(
        scan=sample,
        empty_cell=empty_cell,
        config=make_config(
            normalization_mode="monitor",
            apply_transmission=True,
            sample_transmission=0.5,
            sample_transmission_relative_uncertainty=0.0,
            subtract_empty_cell=True,
            empty_cell_transmission=0.8,
            empty_cell_transmission_relative_uncertainty=0.0,
        ),
    )
    curve = result.iq_curve

    factor = result.solid_angle_correction.relative_correction_factor
    sample_transmission = transmission_factors(result, 0.5)
    empty_transmission = transmission_factors(result, 0.8)
    sample_component = 20.0 * factor * sample_transmission
    empty_component = 16.0 * factor * empty_transmission
    expected_intensity = bin_mean(
        result,
        sample_component - empty_component,
    )
    expected_statistical_variance = bin_mean_variance(
        result,
        40.0 * factor ** 2 * sample_transmission ** 2
        + 64.0 * factor ** 2 * empty_transmission ** 2,
    )
    expected_scale_variance = (
        (bin_mean(result, sample_component) / np.sqrt(500_000)) ** 2
        + (bin_mean(result, empty_component) / np.sqrt(250_000)) ** 2
    )
    np.testing.assert_allclose(curve.intensity, expected_intensity)
    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(
            expected_statistical_variance
            + expected_scale_variance
        ),
    )


def test_transmission_and_monitor_uncertainties_form_four_components():
    sample = make_scan(
        detector_data=np.full((4, 4), 10, dtype=np.int64),
        monitor_counts=500_000,
    )
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=np.full((4, 4), 4, dtype=np.int64),
        monitor_counts=250_000,
    )

    result = run_reduction(
        scan=sample,
        empty_cell=empty_cell,
        config=make_config(
            normalization_mode="monitor",
            apply_transmission=True,
            sample_transmission=0.5,
            sample_transmission_relative_uncertainty=0.03,
            subtract_empty_cell=True,
            empty_cell_transmission=0.8,
            empty_cell_transmission_relative_uncertainty=0.06,
        ),
    )
    curve = result.iq_curve

    factor = result.solid_angle_correction.relative_correction_factor
    sample_transmission = transmission_factors(result, 0.5)
    empty_transmission = transmission_factors(result, 0.8)
    sample_component = 20.0 * factor * sample_transmission
    empty_component = 16.0 * factor * empty_transmission
    expected_statistical_variance = bin_mean_variance(
        result,
        40.0 * factor ** 2 * sample_transmission ** 2
        + 64.0 * factor ** 2 * empty_transmission ** 2,
    )
    expected_scale_variance = (
        bin_mean(result, sample_component) ** 2
        * (1.0 / 500_000 + 0.03 ** 2)
        + bin_mean(result, empty_component) ** 2
        * (1.0 / 250_000 + 0.06 ** 2)
    )
    np.testing.assert_allclose(
        curve.intensity,
        bin_mean(result, sample_component - empty_component),
    )
    np.testing.assert_allclose(
        curve.uncertainty,
        np.sqrt(
            expected_statistical_variance
            + expected_scale_variance
        ),
    )
    components = curve.metadata["radial_average"][
        "scale_uncertainty_components"
    ]
    assert set(components) == {
        "sample_scattering",
        "empty_cell_scattering",
        "sample_transmission",
        "empty_cell_transmission",
    }
    assert components["sample_transmission"][
        "relative_scale_uncertainty"
    ] == 0.03
    assert components["empty_cell_transmission"][
        "relative_scale_uncertainty"
    ] == 0.06


def test_empty_cell_scans_use_their_own_count_times():
    sample = make_scan(
        detector_data=np.full((4, 4), 10, dtype=np.int64),
        count_time=1_800,
    )
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=np.full((4, 4), 3, dtype=np.int64),
        count_time=900,
    )

    result = run_reduction(
        scan=sample,
        empty_cell=empty_cell,
        config=make_config(
            normalization_mode="time",
            subtract_empty_cell=True,
        ),
    )

    factor = result.solid_angle_correction.relative_correction_factor
    np.testing.assert_allclose(result.reduced_intensity, 8.0 * factor)
    np.testing.assert_allclose(result.reduced_variance, 88.0 * factor ** 2)
    np.testing.assert_allclose(
        result.iq_curve.intensity,
        bin_mean(result, 8.0 * factor),
    )
    np.testing.assert_allclose(
        result.iq_curve.uncertainty,
        np.sqrt(bin_mean_variance(result, 88.0 * factor ** 2)),
    )


def test_pipeline_requires_matching_empty_cell_detector_shape():
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=np.ones((2, 2), dtype=np.int64),
    )

    with pytest.raises(ValueError, match="detector shapes must match"):
        run_reduction(
            empty_cell=empty_cell,
            config=make_config(subtract_empty_cell=True),
        )


def test_pipeline_requires_matching_empty_cell_detector_position():
    empty_cell = make_scan(
        scan_id="empty",
        motor_positions=(501, 0),
    )

    with pytest.raises(ValueError, match="motor positions must match"):
        run_reduction(
            empty_cell=empty_cell,
            config=make_config(subtract_empty_cell=True),
        )


@pytest.mark.parametrize(
    ("detector_data", "error_type", "message"),
    [
        (np.array([[1.0, -1.0]]), ValueError, "non-negative"),
        (np.array([[1.0, np.nan]]), ValueError, "finite"),
        (np.array([[1.0 + 2.0j]]), TypeError, "real numeric"),
    ],
)
def test_pipeline_rejects_invalid_empty_cell_counts(
        detector_data, error_type, message
):
    sample = make_scan(detector_data=np.ones(detector_data.shape))
    empty_cell = make_scan(
        scan_id="empty",
        detector_data=detector_data,
    )

    with pytest.raises(error_type, match=message):
        run_reduction(
            scan=sample,
            empty_cell=empty_cell,
            config=make_config(subtract_empty_cell=True),
        )


def test_reduction_inputs_requires_sample_scan():
    with pytest.raises(TypeError, match="sample_scattering"):
        ReductionInputs(sample_scattering=None)


@pytest.mark.parametrize(
    ("mask", "error_type", "message"),
    [
        ([[True]], TypeError, "numpy array"),
        (np.ones(4, dtype=bool), ValueError, "two-dimensional"),
        (np.ones((3, 3), dtype=bool), ValueError, "detector shape"),
        (np.ones((4, 4), dtype=np.uint8), TypeError, "boolean"),
        (np.zeros((4, 4), dtype=bool), ValueError, "at least one"),
    ],
)
def test_reduction_inputs_rejects_invalid_masks(
        mask,
        error_type,
        message,
):
    with pytest.raises(error_type, match=message):
        ReductionInputs(make_scan(), valid_pixel_mask=mask)


@pytest.mark.parametrize(
    ("config_overrides", "field_name"),
    [
        ({"subtract_blocked_beam": True}, "subtract_blocked_beam"),
        ({"subtract_dark_current": True}, "subtract_dark_current"),
        ({"apply_sensitivity": True}, "apply_sensitivity"),
    ],
)
def test_pipeline_rejects_unimplemented_enabled_corrections(
        config_overrides, field_name
):
    with pytest.raises(NotImplementedError, match=field_name):
        run_reduction(config=make_config(**config_overrides))


def test_pipeline_applies_resolved_absolute_calibration():
    common = {
        "apply_transmission": True,
        "sample_transmission": 1.0,
        "sample_transmission_relative_uncertainty": 0.0,
        "apply_thickness": True,
        "sample_thickness_mm": 1.0,
    }
    baseline = run_reduction(config=make_config(**common))
    calibration = make_absolute_calibration(2.5)
    scaled = run_reduction(
        config=make_config(
            **common,
            apply_absolute_calibration=True,
        ),
        absolute_calibration=calibration,
    )

    assert scaled.absolute_calibration is not None
    assert scaled.absolute_calibration.method == "direct_beam_i0"
    assert scaled.absolute_calibration.scale_factor == pytest.approx(2.5)
    assert scaled.iq_curve.intensity_unit == "1/cm"
    np.testing.assert_allclose(
        scaled.reduced_intensity,
        baseline.reduced_intensity * 2.5,
    )
    np.testing.assert_allclose(
        scaled.reduced_variance,
        baseline.reduced_variance * 2.5 ** 2,
    )
    np.testing.assert_allclose(
        scaled.iq_curve.intensity,
        baseline.iq_curve.intensity * 2.5,
    )
    assert np.all(
        scaled.iq_curve.uncertainty
        >= baseline.iq_curve.uncertainty * 2.5
    )
    assert scaled.provenance["reduction_pipeline"][
        "absolute_calibrated"
    ] is True
    assert scaled.provenance["absolute_calibration"][
        "scale_factor"
    ] == pytest.approx(2.5)
    assert scaled.iq_curve.metadata["radial_average"][
        "absolute_calibrated"
    ] is True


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
