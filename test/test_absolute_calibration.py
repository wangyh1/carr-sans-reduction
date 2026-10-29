"""Tests for incident-beam absolute calibration."""

import importlib.util
import math

import numpy as np
import pytest

from sans_reduction.models import Scan
from sans_reduction.reduction import (
    ABSOLUTE_CALIBRATION_METHOD,
    apply_absolute_calibration,
    resolve_absolute_calibration,
)


def test_legacy_absolute_scale_module_is_removed():
    assert importlib.util.find_spec(
        "sans_reduction.reduction.absolute_scale"
    ) is None


def make_direct_scan() -> Scan:
    counts = np.ones((32, 32), dtype=np.int64)
    counts[14:19, 14:19] = 1_000
    return Scan(
        scan_id="air_direct",
        source_file="air_direct.txt",
        motor_positions=(2_000, 0),
        count_time=60,
        monitor_counts=1_000_000,
        detector_data=counts,
    )


def test_resolves_scale_from_incident_beam_and_attenuator():
    calibration = resolve_absolute_calibration(
        make_direct_scan(),
        detector_distance_mm=1_000.0,
        pixel_size_x_mm=5.0,
        pixel_size_y_mm=5.0,
        attenuator_transmission=0.5,
        attenuator_relative_standard_uncertainty=0.01,
        normalization_mode="monitor",
        roi_dilation_iterations=0,
    )

    expected_solid_angle = 25.0 / 1_000.0 ** 2
    expected_factor = (
        10.0 * 0.5
        / (calibration.measured_incident_intensity * expected_solid_angle)
    )
    expected_relative_uncertainty = math.sqrt(
        1.0 / calibration.direct_raw_integral
        + 1.0 / 1_000_000
        + 0.01 ** 2
    )

    assert calibration.method == ABSOLUTE_CALIBRATION_METHOD
    assert calibration.reference_solid_angle_sr == pytest.approx(
        expected_solid_angle
    )
    assert calibration.incident_intensity == pytest.approx(
        calibration.measured_incident_intensity / 0.5
    )
    assert calibration.scale_factor == pytest.approx(expected_factor)
    assert calibration.relative_scale_uncertainty == pytest.approx(
        expected_relative_uncertainty
    )
    assert calibration.statistical_relative_uncertainty == pytest.approx(
        expected_relative_uncertainty
    )
    assert calibration.reference_is_shared_with_transmission is False
    assert calibration.roi_pixel_count > 0
    assert calibration.to_metadata()["method"] == "direct_beam_i0"


def test_shared_transmission_reference_removes_beam_terms_from_the_factor():
    calibration = resolve_absolute_calibration(
        make_direct_scan(),
        detector_distance_mm=1_000.0,
        pixel_size_x_mm=5.0,
        pixel_size_y_mm=5.0,
        attenuator_transmission=0.5,
        attenuator_relative_standard_uncertainty=0.01,
        transmission_reference_is_shared=True,
        normalization_mode="monitor",
        roi_dilation_iterations=0,
    )

    expected_statistical = math.sqrt(
        1.0 / calibration.direct_raw_integral
        + 1.0 / 1_000_000
        + 0.01 ** 2
    )

    assert calibration.reference_is_shared_with_transmission is True
    assert calibration.statistical_relative_uncertainty == pytest.approx(
        expected_statistical
    )
    assert calibration.relative_scale_uncertainty == pytest.approx(0.01)
    assert calibration.incident_intensity_standard_uncertainty == pytest.approx(
        calibration.incident_intensity * expected_statistical
    )
    metadata = calibration.to_metadata()
    assert metadata["reference_is_shared_with_transmission"] is True
    assert metadata["relative_scale_uncertainty"] == pytest.approx(0.01)
    assert metadata["statistical_relative_uncertainty"] == pytest.approx(
        expected_statistical
    )


def test_rejects_non_boolean_shared_reference_flag():
    with pytest.raises(TypeError, match="transmission_reference_is_shared"):
        resolve_absolute_calibration(
            make_direct_scan(),
            detector_distance_mm=1_000.0,
            pixel_size_x_mm=5.0,
            pixel_size_y_mm=5.0,
            attenuator_transmission=1.0,
            transmission_reference_is_shared="yes",
        )


def test_applies_resolved_calibration_to_intensity_and_variance():
    calibration = resolve_absolute_calibration(
        make_direct_scan(),
        detector_distance_mm=1_000.0,
        pixel_size_x_mm=5.0,
        pixel_size_y_mm=5.0,
        attenuator_transmission=1.0,
        normalization_mode="monitor",
        roi_dilation_iterations=0,
    )
    result = apply_absolute_calibration(
        np.array([[1.0, -2.0]]),
        np.array([[0.25, 1.0]]),
        calibration=calibration,
        input_intensity_unit="counts_per_million_monitor_per_mm",
    )

    np.testing.assert_allclose(
        result.intensity,
        np.array([[1.0, -2.0]]) * calibration.scale_factor,
    )
    np.testing.assert_allclose(
        result.variance,
        np.array([[0.25, 1.0]]) * calibration.scale_factor ** 2,
    )
    assert result.intensity_unit == "1/cm"
    assert result.method == "direct_beam_i0"


@pytest.mark.parametrize("attenuator", [0, -1, 1.01])
def test_rejects_invalid_attenuator_transmission(attenuator):
    with pytest.raises(ValueError, match="attenuator_transmission"):
        resolve_absolute_calibration(
            make_direct_scan(),
            detector_distance_mm=1_000.0,
            pixel_size_x_mm=5.0,
            pixel_size_y_mm=5.0,
            attenuator_transmission=attenuator,
        )
