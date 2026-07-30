"""Tests for fixed-centre detector-distance offset calibration."""

import math
from pathlib import Path

import numpy as np
import pytest

from sans_reduction.calibration import (
    SILVER_BEHENATE_D_SPACING_ANGSTROM,
    DetectorDistanceOffsetCalibrationResult,
    calibrate_detector_distance_offset,
)
from sans_reduction.models import Scan


def make_distance_ring_scan(
        *,
        motor_position_mm=500,
        distance_offset_mm=1000.0,
        center=(63.4, 65.1),
        detector_shape=(128, 128),
        pixel_size=(5.0, 5.0),
        wavelength_angstrom=5.0,
        d_spacing_angstrom=SILVER_BEHENATE_D_SPACING_ANGSTROM,
        seed=20,
):
    scattering_angle = 2.0 * math.asin(
        wavelength_angstrom / (2.0 * d_spacing_angstrom)
    )
    detector_distance_mm = motor_position_mm + distance_offset_mm
    ring_radius_mm = (
        detector_distance_mm * math.tan(scattering_angle)
    )
    y_pixel, x_pixel = np.indices(detector_shape)
    radius_mm = np.hypot(
        (x_pixel - center[0]) * pixel_size[0],
        (y_pixel - center[1]) * pixel_size[1],
    )
    expected_counts = (
        70.0
        + 400.0
        * np.exp(-0.5 * ((radius_mm - ring_radius_mm) / 7.5) ** 2)
    )
    detector_data = np.random.default_rng(seed).poisson(
        expected_counts
    ).astype(np.float64)
    return Scan(
        scan_id=f"silver_{motor_position_mm}",
        source_file=f"silver_{motor_position_mm}.txt",
        motor_positions=(motor_position_mm, 0),
        detector_data=detector_data,
    )


def test_single_scan_recovers_detector_distance_offset():
    expected_offset = 1000.0
    center = (63.4, 65.1)
    scan = make_distance_ring_scan(
        motor_position_mm=500,
        distance_offset_mm=expected_offset,
        center=center,
    )

    result = calibrate_detector_distance_offset(
        scan,
        beam_center=center,
        wavelength_angstrom=5.0,
    )

    assert isinstance(result, DetectorDistanceOffsetCalibrationResult)
    assert result.detector_distance_offset_mm == pytest.approx(
        expected_offset,
        abs=0.5,
    )
    assert result.beam_center_x_pixel == center[0]
    assert result.beam_center_y_pixel == center[1]
    assert result.detector_shape == (128, 128)
    assert result.offset_standard_error_mm > 0
    assert result.ring_radius_standard_error_mm > 0
    assert result.source_scan_id == scan.scan_id


def test_distance_calibration_applies_normalized_background_and_mask():
    center = (63.4, 65.1)
    expected_offset = 1000.0
    baseline_scan = make_distance_ring_scan(
        distance_offset_mm=expected_offset,
        center=center,
    )
    background = np.linspace(
        5.0,
        55.0,
        baseline_scan.detector_data.size,
    ).reshape(baseline_scan.detector_shape)
    sample_scan = Scan(
        scan_id="silver_with_background",
        source_file="silver_with_background.txt",
        motor_positions=baseline_scan.motor_positions,
        count_time=1800,
        detector_data=0.5 * (
            baseline_scan.detector_data + background
        ),
    )
    empty_cell_scan = Scan(
        scan_id="empty_cell",
        source_file="empty_cell.txt",
        count_time=3600,
        detector_data=background,
    )
    valid_pixel_mask = np.ones(
        baseline_scan.detector_shape,
        dtype=np.bool_,
    )
    valid_pixel_mask[:, 20] = False
    sample_scan.detector_data[:, 20] = 1.0e12

    result = calibrate_detector_distance_offset(
        sample_scan,
        beam_center=center,
        wavelength_angstrom=5.0,
        empty_cell_scattering=empty_cell_scan,
        normalization_mode="time",
        valid_pixel_mask=valid_pixel_mask,
    )

    assert result.detector_distance_offset_mm == pytest.approx(
        expected_offset,
        abs=0.5,
    )
    assert result.normalization_mode == "time"
    assert result.sample_scale_factor == pytest.approx(2.0)
    assert result.empty_cell_scan_id == "empty_cell"
    assert result.empty_cell_scale_factor == pytest.approx(1.0)
    assert result.mask_provided is True
    assert result.valid_pixel_count == 128 * 127
    processing = result.to_mapping()["processing"]
    assert processing["background_subtraction"]["applied"] is True
    assert processing["mask"]["masked_pixel_count"] == 128


def test_distance_calibration_rejects_background_shape_mismatch():
    empty_cell_scan = Scan(
        scan_id="empty_cell",
        detector_data=np.ones((64, 64)),
    )

    with pytest.raises(ValueError, match="detector shapes must match"):
        calibrate_detector_distance_offset(
            make_distance_ring_scan(),
            beam_center=(63.4, 65.1),
            wavelength_angstrom=5.0,
            empty_cell_scattering=empty_cell_scan,
        )


def test_distance_calibration_rejects_multiple_scans():
    scans = [
        make_distance_ring_scan(motor_position_mm=500),
        make_distance_ring_scan(motor_position_mm=1000),
    ]

    with pytest.raises(TypeError, match="scan must be a Scan"):
        calibrate_detector_distance_offset(
            scans,
            beam_center=(63.4, 65.1),
            wavelength_angstrom=5.0,
        )


def test_distance_report_records_fixed_center_and_offset_definition():
    result = calibrate_detector_distance_offset(
        make_distance_ring_scan(),
        beam_center=(63.4, 65.1),
        wavelength_angstrom=5.0,
    )

    report = result.to_mapping()

    assert (
        report["format"]
        == "carr-sans-detector-distance-offset-calibration"
    )
    assert report["detector"]["shape"] == [128, 128]
    assert report["beam_center"] == {
        "x_pixel": 63.4,
        "y_pixel": 65.1,
        "fitted_during_distance_calibration": False,
    }
    assert report["calibration"]["detector_distance_offset_mm"] == (
        result.detector_distance_offset_mm
    )
    calibration = report["calibration"]
    assert calibration["detector_distance_offset_mm"] == pytest.approx(
        calibration["sample_detector_distance_mm"]
        - calibration["detector_motor_position_mm"]
    )


def test_calibrate_repository_silver_scan_with_fixed_center():
    data_path = (
        Path(__file__).resolve().parents[1]
        / "data"
        / "Silver_8mm_500_4500rpm_18.5h.txt"
    )
    from sans_reduction.io import read_ascii_scan

    result = calibrate_detector_distance_offset(
        read_ascii_scan(data_path),
        beam_center=(59.90, 65.64),
        wavelength_angstrom=5.0,
    )

    assert result.ring_radius_mm == pytest.approx(147.39, abs=0.2)
    assert result.detector_distance_offset_mm == pytest.approx(
        1216.19,
        abs=2.0,
    )
    assert result.peak_signal_to_noise > 10


def test_distance_calibration_requires_a_detector_motor_position():
    scan = make_distance_ring_scan()
    scan.motor_positions = None

    with pytest.raises(ValueError, match="motor positions"):
        calibrate_detector_distance_offset(
            scan,
            beam_center=(63.4, 65.1),
            wavelength_angstrom=5.0,
        )


def test_uniform_detector_has_no_distance_calibration_ring():
    scan = Scan(
        scan_id="uniform",
        motor_positions=(500, 0),
        detector_data=np.full((64, 64), 10.0),
    )

    with pytest.raises(ValueError, match="diffraction peak"):
        calibrate_detector_distance_offset(
            scan,
            beam_center=(31.5, 31.5),
            wavelength_angstrom=5.0,
        )


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"wavelength_angstrom": 0}, "wavelength_angstrom"),
        ({"beam_center": (-1, 20)}, "inside the detector"),
        (
            {
                "wavelength_angstrom": 120.0,
                "reference_d_spacing_angstrom": (
                    SILVER_BEHENATE_D_SPACING_ANGSTROM
                ),
            },
            "real Bragg scattering angle",
        ),
        (
            {
                "wavelength_angstrom": 100.0,
                "reference_d_spacing_angstrom": (
                    SILVER_BEHENATE_D_SPACING_ANGSTROM
                ),
            },
            "forward-detector scattering angle",
        ),
        (
            {"ring_radius_range_mm": (100, 50)},
            "maximum must exceed",
        ),
        ({"border_pixels": 63}, "too little detector area"),
    ],
)
def test_distance_calibration_rejects_invalid_parameters(
        kwargs,
        message,
):
    arguments = {
        "beam_center": (63.4, 65.1),
        "wavelength_angstrom": 5.0,
        **kwargs,
    }
    with pytest.raises((TypeError, ValueError), match=message):
        calibrate_detector_distance_offset(
            make_distance_ring_scan(),
            **arguments,
        )
