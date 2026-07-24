"""Tests for single-ring beam-centre calibration."""

from pathlib import Path

import numpy as np
import pytest

from sans_reduction.calibration import (
    BeamCenterCalibrationResult,
    calibrate_beam_center,
)
from sans_reduction.models import Scan


def make_ring_scan(
        *,
        center=(56.4, 70.7),
        detector_shape=(128, 128),
        pixel_size=(4.5, 5.5),
        ring_radius_mm=145.0,
        seed=7,
):
    height, width = detector_shape
    y_pixel, x_pixel = np.indices(detector_shape)
    pixel_size_x, pixel_size_y = pixel_size
    radius = np.hypot(
        (x_pixel - center[0]) * pixel_size_x,
        (y_pixel - center[1]) * pixel_size_y,
    )
    expected_counts = (
        80.0
        + 260.0
        * np.exp(-0.5 * ((radius - ring_radius_mm) / 11.0) ** 2)
    )
    random = np.random.default_rng(seed)
    detector_data = random.poisson(expected_counts).astype(np.float64)
    detector_data[radius < 45.0] = 2.0
    detector_data[:, width - 8] += 120.0
    return Scan(
        scan_id="synthetic_silver_stearate",
        source_file="synthetic.txt",
        detector_data=detector_data,
    )


def test_calibrate_beam_center_recovers_synthetic_physical_ring():
    expected_center = (56.4, 70.7)
    pixel_size = (4.5, 5.5)
    scan = make_ring_scan(
        center=expected_center,
        pixel_size=pixel_size,
    )

    result = calibrate_beam_center(
        scan,
        pixel_size_x_mm=pixel_size[0],
        pixel_size_y_mm=pixel_size[1],
    )

    assert isinstance(result, BeamCenterCalibrationResult)
    assert result.beam_center_x_pixel == pytest.approx(
        expected_center[0],
        abs=0.1,
    )
    assert result.beam_center_y_pixel == pytest.approx(
        expected_center[1],
        abs=0.1,
    )
    assert result.ring_radius_mm == pytest.approx(145.0, abs=1.0)
    assert result.fit_rmse_mm < 1.0
    assert result.valid_sector_count >= 32
    assert result.angular_coverage_degree >= 320.0
    assert result.converged is True
    assert result.center_standard_error_x_pixel >= 0
    assert result.center_standard_error_y_pixel >= 0


def test_beam_center_applies_normalized_background_and_mask():
    expected_center = (56.4, 70.7)
    baseline_scan = make_ring_scan(center=expected_center)
    background = np.linspace(
        10.0,
        70.0,
        baseline_scan.detector_data.size,
    ).reshape(baseline_scan.detector_shape)
    sample_scan = Scan(
        scan_id="silver_with_background",
        source_file="silver_with_background.txt",
        monitor_counts=2_000_000,
        detector_data=2.0 * (
            baseline_scan.detector_data + background
        ),
    )
    empty_cell_scan = Scan(
        scan_id="empty_cell",
        source_file="empty_cell.txt",
        monitor_counts=1_000_000,
        detector_data=background,
    )
    valid_pixel_mask = np.ones(
        baseline_scan.detector_shape,
        dtype=np.bool_,
    )
    valid_pixel_mask[:, 120] = False
    sample_scan.detector_data[:, 120] = 1.0e12

    result = calibrate_beam_center(
        sample_scan,
        pixel_size_x_mm=4.5,
        pixel_size_y_mm=5.5,
        empty_cell_scattering=empty_cell_scan,
        normalization_mode="monitor",
        valid_pixel_mask=valid_pixel_mask,
    )

    assert result.beam_center_x_pixel == pytest.approx(
        expected_center[0],
        abs=0.1,
    )
    assert result.beam_center_y_pixel == pytest.approx(
        expected_center[1],
        abs=0.1,
    )
    assert result.normalization_mode == "monitor"
    assert result.sample_scale_factor == pytest.approx(0.5)
    assert result.empty_cell_scan_id == "empty_cell"
    assert result.empty_cell_scale_factor == pytest.approx(1.0)
    assert result.mask_provided is True
    assert result.valid_pixel_count == 128 * 127
    processing = result.to_mapping()["processing"]
    assert processing["background_subtraction"]["applied"] is True
    assert processing["mask"]["masked_pixel_count"] == 128


def test_beam_center_rejects_mask_with_wrong_shape():
    with pytest.raises(ValueError, match="valid_pixel_mask shape"):
        calibrate_beam_center(
            make_ring_scan(),
            valid_pixel_mask=np.ones((64, 64), dtype=np.bool_),
        )


def test_calibrate_repository_silver_scan_from_single_strong_ring():
    data_path = (
        Path(__file__).resolve().parents[1]
        / "data"
        / "Silver_8mm_500_4500rpm_8h_20260513_172825.txt"
    )
    from sans_reduction.io import read_ascii_scan

    result = calibrate_beam_center(read_ascii_scan(data_path))

    assert result.beam_center_x_pixel == pytest.approx(59.90, abs=0.1)
    assert result.beam_center_y_pixel == pytest.approx(65.64, abs=0.1)
    assert result.ring_radius_mm == pytest.approx(147.52, abs=0.5)
    assert result.valid_sector_count == result.sector_count
    assert result.converged is True


def test_calibration_report_mapping_is_yaml_safe_and_separates_distance():
    result = calibrate_beam_center(make_ring_scan())

    report = result.to_mapping()

    assert report["format"] == "carr-sans-beam-center-calibration"
    assert report["beam_center"]["x_pixel"] == (
        result.beam_center_x_pixel
    )
    assert report["ring_fit"]["method"] == (
        "single_ring_sector_circle_fit"
    )
    assert "detector_distance_mm" not in report
    assert "detector_distance_offset_mm" not in report


def test_uniform_detector_has_no_calibration_ring():
    scan = Scan(
        scan_id="uniform",
        detector_data=np.full((64, 64), 10.0),
    )

    with pytest.raises(ValueError, match="diffraction ring"):
        calibrate_beam_center(scan)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"pixel_size_x_mm": 0}, "pixel_size_x_mm"),
        ({"initial_center": (-1, 20)}, "inside the detector"),
        ({"sector_count": 6}, "at least"),
        (
            {"ring_radius_range_mm": (100, 50)},
            "maximum must exceed",
        ),
    ],
)
def test_calibration_rejects_invalid_parameters(kwargs, message):
    with pytest.raises((TypeError, ValueError), match=message):
        calibrate_beam_center(make_ring_scan(), **kwargs)
