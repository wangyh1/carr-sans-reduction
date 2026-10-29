"""Tests for background-free direct-beam transmission calculation."""

import math

import numpy as np
import pytest
import yaml

from sans_reduction.calibration import (
    TransmissionResult,
    calculate_transmission,
)
from sans_reduction.io import (
    format_transmission_calculation,
    write_transmission_calculation,
)
from sans_reduction.models import Scan


def make_scan(
        scan_id,
        detector_data,
        *,
        monitor_counts=None,
        count_time=None,
):
    return Scan(
        scan_id=scan_id,
        source_file=f"{scan_id}.txt",
        monitor_counts=monitor_counts,
        count_time=count_time,
        detector_data=np.asarray(detector_data, dtype=np.float64),
    )


def make_beam_pair(*, direct_monitor=2000, transmitted_monitor=1000):
    direct = np.zeros((12, 12), dtype=np.float64)
    direct[3:8, 4:9] = 100.0
    transmitted = np.zeros_like(direct)
    transmitted[3:8, 4:9] = 50.0
    transmitted[0, 0] = 1.0e6
    return (
        make_scan(
            "direct",
            direct,
            monitor_counts=direct_monitor,
            count_time=20,
        ),
        make_scan(
            "transmitted",
            transmitted,
            monitor_counts=transmitted_monitor,
            count_time=10,
        ),
    )


def test_monitor_normalization_uses_one_shared_direct_beam_roi():
    direct, transmitted = make_beam_pair()

    result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="monitor",
        morphology_size=1,
    )

    assert isinstance(result, TransmissionResult)
    assert result.transmission == pytest.approx(1.0)
    assert result.direct_raw_integral > 0
    assert result.transmitted_raw_integral > 0
    assert result.roi_pixel_count > 0
    assert result.roi_mask[0, 0] == np.bool_(False)
    assert result.roi_mask.flags.writeable is False
    expected_relative_uncertainty = math.sqrt(
        1.0 / result.transmitted_raw_integral
        + 1.0 / result.direct_raw_integral
        + 1.0 / 1000.0
        + 1.0 / 2000.0
    )
    assert result.relative_statistical_uncertainty == pytest.approx(
        expected_relative_uncertainty
    )
    assert result.statistical_standard_uncertainty == pytest.approx(
        expected_relative_uncertainty
    )


def test_shared_direct_reference_removes_beam_terms_from_uncertainty():
    direct, transmitted = make_beam_pair()

    result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="monitor",
        morphology_size=1,
    )

    expected_independent = math.sqrt(
        1.0 / result.transmitted_raw_integral
        + 1.0 / 1000.0
    )
    independent = result.independent_relative_uncertainty(
        shared_direct_reference=True
    )

    assert independent == pytest.approx(expected_independent)
    assert independent < result.relative_statistical_uncertainty
    assert result.independent_relative_uncertainty(
        shared_direct_reference=False
    ) == pytest.approx(result.relative_statistical_uncertainty)


def test_independent_uncertainty_omits_monitor_term_for_time_mode():
    direct, transmitted = make_beam_pair()

    result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="time",
        morphology_size=1,
    )

    assert result.independent_relative_uncertainty(
        shared_direct_reference=True
    ) == pytest.approx(math.sqrt(1.0 / result.transmitted_raw_integral))


def test_independent_uncertainty_requires_a_boolean_flag():
    direct, transmitted = make_beam_pair()
    result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="monitor",
        morphology_size=1,
    )

    with pytest.raises(TypeError, match="shared_direct_reference"):
        result.independent_relative_uncertainty(
            shared_direct_reference="yes"
        )


def test_time_and_none_modes_apply_the_selected_scalar_normalization():
    direct, transmitted = make_beam_pair()

    time_result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="time",
        morphology_size=1,
    )
    none_result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="none",
        morphology_size=1,
    )

    assert time_result.transmission == pytest.approx(1.0)
    assert time_result.direct_reference_value == 20
    assert time_result.transmitted_reference_value == 10
    assert none_result.transmission == pytest.approx(0.5)
    assert none_result.normalization_reference_target is None
    assert none_result.direct_reference_value is None


def test_robust_roi_rejects_isolated_hot_pixel_and_honours_detector_mask():
    direct, transmitted = make_beam_pair()
    valid_pixel_mask = np.ones((12, 12), dtype=np.bool_)
    valid_pixel_mask[5, 6] = False
    baseline = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="none",
        valid_pixel_mask=valid_pixel_mask,
        morphology_size=1,
    )
    direct.detector_data[10, 10] = 1.0e9
    transmitted.detector_data[10, 10] = 1.0e9

    result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="none",
        valid_pixel_mask=valid_pixel_mask,
        morphology_size=1,
    )

    assert result.mask_provided is True
    assert result.valid_pixel_count == 143
    np.testing.assert_array_equal(result.roi_mask, baseline.roi_mask)
    assert result.direct_raw_integral == baseline.direct_raw_integral
    assert (
        result.transmitted_raw_integral
        == baseline.transmitted_raw_integral
    )
    assert result.roi_mask[5, 6] == np.bool_(False)
    assert result.roi_mask[10, 10] == np.bool_(False)


def test_report_contains_only_applicable_transmission_processing_fields():
    direct, transmitted = make_beam_pair()
    result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="monitor",
        morphology_size=1,
    )

    report = yaml.safe_load(format_transmission_calculation(result))

    assert report["format"] == "carr-sans-transmission-calculation"
    assert "background_subtraction" not in report["processing"]
    assert report["roi"]["shared_by_both_measurements"] is True
    assert report["transmission"]["value"] == pytest.approx(1.0)
    assert report["roi"]["median_filter_size"] == 3
    assert report["roi"]["smoothing_sigma_pixels"] == 0.5
    assert report["roi"]["dilation_iterations"] == 0
    assert "beam_center_x_pixel" not in report["roi"]
    assert "beam_center_y_pixel" not in report["roi"]
    assert len(report["roi"]["coordinates_yx"]) == result.roi_pixel_count


def test_transmission_writer_is_atomic_and_protects_existing_report(tmp_path):
    direct, transmitted = make_beam_pair()
    result = calculate_transmission(
        direct,
        transmitted,
        normalization_mode="monitor",
        morphology_size=1,
    )
    output_path = tmp_path / "transmission.yaml"

    write_transmission_calculation(result, output_path)

    report = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    assert report["transmission"]["value"] == pytest.approx(1.0)
    with pytest.raises(FileExistsError, match="overwrite=True"):
        write_transmission_calculation(result, output_path)
    write_transmission_calculation(
        result,
        output_path,
        overwrite=True,
    )


@pytest.mark.parametrize("threshold_ratio", [0, -0.1, 1.1, float("nan")])
def test_invalid_threshold_ratio_is_rejected(threshold_ratio):
    direct, transmitted = make_beam_pair()

    with pytest.raises(ValueError, match="threshold_ratio"):
        calculate_transmission(
            direct,
            transmitted,
            normalization_mode="none",
            threshold_ratio=threshold_ratio,
        )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"smoothing_sigma_pixels": -0.1}, "smoothing_sigma_pixels"),
        ({"smoothing_sigma_pixels": float("nan")}, "smoothing_sigma_pixels"),
        ({"roi_dilation_iterations": -1}, "roi_dilation_iterations"),
        ({"roi_dilation_iterations": 1.5}, "roi_dilation_iterations"),
        ({"roi_dilation_iterations": 13}, "roi_dilation_iterations"),
    ],
)
def test_invalid_robust_roi_parameters_are_rejected(overrides, message):
    direct, transmitted = make_beam_pair()

    with pytest.raises((TypeError, ValueError), match=message):
        calculate_transmission(
            direct,
            transmitted,
            normalization_mode="none",
            **overrides,
        )


def test_mismatched_detector_shapes_are_rejected():
    direct, transmitted = make_beam_pair()
    transmitted.detector_data = np.ones((13, 12), dtype=np.float64)

    with pytest.raises(ValueError, match="shapes must match"):
        calculate_transmission(
            direct,
            transmitted,
            normalization_mode="none",
        )


def test_monitor_mode_requires_both_monitor_values():
    direct, transmitted = make_beam_pair()
    transmitted.monitor_counts = None

    with pytest.raises(ValueError, match="monitor_counts"):
        calculate_transmission(
            direct,
            transmitted,
            normalization_mode="monitor",
        )


def test_zero_direct_or_transmitted_roi_integral_is_rejected():
    direct, transmitted = make_beam_pair()
    direct.detector_data.fill(0.0)
    with pytest.raises(ValueError, match="no positive count"):
        calculate_transmission(
            direct,
            transmitted,
            normalization_mode="none",
        )

    direct, transmitted = make_beam_pair()
    transmitted.detector_data.fill(0.0)
    with pytest.raises(
            ValueError,
            match="transmitted raw ROI integral",
    ):
        calculate_transmission(
            direct,
            transmitted,
            normalization_mode="none",
            morphology_size=1,
        )
