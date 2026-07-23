"""Tests for beam-centre calibration YAML output."""

import yaml
import pytest

from sans_reduction.calibration import BeamCenterCalibrationResult
from sans_reduction.io import (
    format_beam_center_calibration,
    write_beam_center_calibration,
)


def make_result():
    return BeamCenterCalibrationResult(
        source_scan_id="silver",
        source_file="silver.txt",
        detector_shape=(128, 128),
        pixel_size_x_mm=5.0,
        pixel_size_y_mm=5.0,
        initial_center_x_pixel=63.5,
        initial_center_y_pixel=63.5,
        beam_center_x_pixel=59.9,
        beam_center_y_pixel=65.6,
        center_standard_error_x_pixel=0.02,
        center_standard_error_y_pixel=0.02,
        ring_radius_mm=147.5,
        ring_fwhm_mm=24.0,
        fit_rmse_mm=0.4,
        peak_signal_to_noise=6.0,
        valid_sector_count=36,
        sector_count=36,
        angular_coverage_degree=360.0,
        iteration_count=3,
        converged=True,
    )


def test_format_beam_center_calibration_returns_safe_yaml():
    report = yaml.safe_load(format_beam_center_calibration(make_result()))

    assert report["source"]["scan_id"] == "silver"
    assert report["beam_center"]["x_pixel"] == 59.9
    assert report["ring_fit"]["radius_mm"] == 147.5


def test_write_beam_center_calibration_protects_existing_file(tmp_path):
    output_path = tmp_path / "beam_center.yaml"

    write_beam_center_calibration(make_result(), output_path)

    assert output_path.is_file()
    report = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    assert report["beam_center"]["y_pixel"] == 65.6
    with pytest.raises(FileExistsError, match="overwrite=True"):
        write_beam_center_calibration(make_result(), output_path)
    write_beam_center_calibration(
        make_result(),
        output_path,
        overwrite=True,
    )


def test_write_beam_center_calibration_requires_yaml_extension(tmp_path):
    with pytest.raises(ValueError, match=".yaml"):
        write_beam_center_calibration(
            make_result(),
            tmp_path / "beam_center.json",
        )
