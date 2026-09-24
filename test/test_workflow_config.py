"""Tests for the three-level batch-reduction configuration."""

from pathlib import Path

import numpy as np
import pytest

from sans_reduction.io import (
    build_output_stem,
    combine_scans,
    read_batch_config,
    read_instrument_config,
    read_sample_info,
    resolve_workflow_reduction_config,
)
from sans_reduction.models import Scan


def write_instrument(path, *, calibrations=None, extra=""):
    if calibrations is None:
        calibrations = (
            "  - detector_motor_position_mm: 500\n"
            "    beam_center_pixel: [1.25, 1.75]\n"
        )
    path.write_text(
        "schema_version: 1\n"
        "instrument_id: carr-sans-30m\n"
        "detector:\n"
        "  shape: [4, 4]\n"
        "  pixel_size_mm: [5.0, 6.0]\n"
        "  detector_distance_offset_mm: 688.0\n"
        "  mask:\n"
        "    regions:\n"
        "      - name: corner\n"
        "        type: rectangle\n"
        "        x_range: [0, 0]\n"
        "        y_range: [0, 0]\n"
        "position_calibrations:\n"
        f"{calibrations}"
        f"{extra}",
        encoding="utf-8",
    )
    return path


def write_batch(path, *, extra=""):
    path.write_text(
        "schema_version: 2\n"
        "instrument_id: carr-sans-30m\n"
        "normalization_mode: none\n"
        "q_binning: linear\n"
        "q_bin_count: 2\n"
        "absolute_calibration:\n"
        "  enabled: false\n"
        f"{extra}",
        encoding="utf-8",
    )
    return path


def write_sample_info(path, *, extra=""):
    path.write_text(
        "schema_version: 1\n"
        "instrument_id: carr-sans-30m\n"
        "experimental_conditions:\n"
        "  sample_aperture_diameter_mm: 8\n"
        "  wavelength_angstrom: 6\n"
        "measurements:\n"
        "  - sample_name: GlassyCarbon\n"
        "    sample_thickness_mm: 1.07\n"
        "    sample_scattering: [sample.txt]\n"
        "    empty_cell_scattering: [empty.txt]\n"
        "    sample_direct: [sample_direct.txt]\n"
        "    empty_cell_direct: [empty_direct.txt]\n"
        "    air_direct: [air_direct.txt]\n"
        "    air_direct_attenuator_transmission: 1.0\n"
        "    air_direct_attenuator_relative_standard_uncertainty: 0.01\n"
        f"{extra}",
        encoding="utf-8",
    )
    return path


def make_scan(*, scan_id="sample", position=500, value=1):
    return Scan(
        scan_id=scan_id,
        motor_positions=(position, 55),
        count_time=60,
        monitor_counts=1000,
        detector_data=np.full((4, 4), value, dtype=np.int64),
    )


def test_reads_three_levels_and_embeds_unversioned_mask(tmp_path):
    instrument = read_instrument_config(
        write_instrument(tmp_path / "instrument.yaml")
    )
    batch = read_batch_config(write_batch(tmp_path / "batch.yaml"))
    sample_info = read_sample_info(
        write_sample_info(tmp_path / "sample.yaml")
    )

    assert instrument.instrument_id == "carr-sans-30m"
    assert instrument.beam_center_for(500) == (1.25, 1.75)
    assert instrument.to_mapping()["detector"]["mask"] == {
        "regions": [{
            "name": "corner",
            "type": "rectangle",
            "enabled": True,
            "x_range": [0, 0],
            "y_range": [0, 0],
        }],
    }
    assert batch.normalization_mode == "none"
    assert sample_info.experimental_conditions.wavelength_angstrom == 6.0
    assert (
        sample_info.measurements[0].sample_thickness_mm
        == pytest.approx(1.07)
    )


@pytest.mark.parametrize(
    ("original", "replacement", "error_text"),
    [
        (
            "    regions:\n",
            "    version: 1\n    regions:\n",
            "Unknown field",
        ),
        (
            "        type: rectangle\n",
            "        type: circle\n",
            "type must be one of",
        ),
        (
            "        x_range: [0, 0]\n",
            "        x_range: [4, 4]\n",
            "must lie within",
        ),
    ],
)
def test_instrument_rejects_invalid_embedded_mask(
        tmp_path,
        original,
        replacement,
        error_text,
):
    path = write_instrument(tmp_path / "instrument.yaml")
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace(original, replacement),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=error_text):
        read_instrument_config(path)


def test_instrument_rejects_duplicate_yaml_keys(tmp_path):
    path = write_instrument(tmp_path / "instrument.yaml")
    path.write_text(
        path.read_text(encoding="utf-8")
        + "instrument_id: carr-sans-30m\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate key"):
        read_instrument_config(path)


@pytest.mark.parametrize(
    "forbidden_field",
    [
        "wavelength_angstrom: 6",
        "detector_motor_position_mm: 500",
        "beam_center_pixel: [1.5, 1.5]",
    ],
)
def test_batch_rejects_measurement_and_calibration_fields(
        tmp_path,
        forbidden_field,
):
    path = write_batch(
        tmp_path / "batch.yaml",
        extra=f"{forbidden_field}\n",
    )

    with pytest.raises(ValueError, match="Unknown field"):
        read_batch_config(path)


def test_sample_info_rejects_detector_motor_position(tmp_path):
    path = write_sample_info(
        tmp_path / "sample.yaml",
        extra="    detector_motor_position_mm: 500\n",
    )

    with pytest.raises(ValueError, match="detector_motor_position_mm"):
        read_sample_info(path)


def test_resolved_geometry_uses_sample_header_and_instrument_calibration(
        tmp_path,
):
    instrument = read_instrument_config(
        write_instrument(tmp_path / "instrument.yaml")
    )
    batch = read_batch_config(write_batch(tmp_path / "batch.yaml"))

    config = resolve_workflow_reduction_config(
        instrument=instrument,
        batch=batch,
        scan=make_scan(position=500),
        wavelength_angstrom=6,
        sample_thickness_mm=1.07,
    )

    assert config.detector_distance_mm == pytest.approx(1188.0)
    assert config.beam_center_x_pixel == pytest.approx(1.25)
    assert config.beam_center_y_pixel == pytest.approx(1.75)
    assert config.sample_thickness_mm == pytest.approx(1.07)


def test_batch_reads_absolute_calibration_roi_settings(tmp_path):
    path = write_batch(tmp_path / "batch.yaml")
    text = path.read_text(encoding="utf-8").replace(
        "absolute_calibration:\n  enabled: false\n",
        (
            "apply_transmission: true\n"
            "apply_thickness: true\n"
            "absolute_calibration:\n"
            "  enabled: true\n"
            "  threshold_ratio: 0.4\n"
            "  morphology_size: 3\n"
            "  smoothing_sigma_pixels: 0.75\n"
            "  roi_dilation_iterations: 4\n"
        ),
    )
    path.write_text(text, encoding="utf-8")
    batch = read_batch_config(path)

    calibration = batch.absolute_calibration
    assert calibration.enabled is True
    assert calibration.threshold_ratio == pytest.approx(0.4)
    assert calibration.morphology_size == 3
    assert calibration.smoothing_sigma_pixels == pytest.approx(0.75)
    assert calibration.roi_dilation_iterations == 4


def test_batch_rejects_legacy_absolute_scale_fields(tmp_path):
    path = write_batch(
        tmp_path / "batch.yaml",
        extra="absolute_scale_factor: 0.01\n",
    )

    with pytest.raises(ValueError, match="Unknown field"):
        read_batch_config(path)


@pytest.mark.parametrize(
    ("missing_flag", "message"),
    [
        ("apply_transmission", "apply_transmission must be enabled"),
        ("apply_thickness", "apply_thickness must be enabled"),
    ],
)
def test_batch_absolute_calibration_requires_prerequisites(
        tmp_path,
        missing_flag,
        message,
):
    path = write_batch(tmp_path / "batch.yaml")
    text = path.read_text(encoding="utf-8").replace(
        "absolute_calibration:\n  enabled: false\n",
        (
            "apply_transmission: true\n"
            "apply_thickness: true\n"
            "absolute_calibration:\n"
            "  enabled: true\n"
        ),
    )
    path.write_text(
        text.replace(f"{missing_flag}: true", f"{missing_flag}: false"),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=message):
        read_batch_config(path)


def test_batch_rejects_old_schema_version(tmp_path):
    path = write_batch(tmp_path / "batch.yaml")
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "schema_version: 2",
            "schema_version: 1",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="schema_version must be 2"):
        read_batch_config(path)


def test_missing_position_calibration_is_rejected(tmp_path):
    instrument = read_instrument_config(
        write_instrument(tmp_path / "instrument.yaml")
    )
    batch = read_batch_config(write_batch(tmp_path / "batch.yaml"))

    with pytest.raises(ValueError, match="No beam-centre calibration"):
        resolve_workflow_reduction_config(
            instrument=instrument,
            batch=batch,
            scan=make_scan(position=2000),
            wavelength_angstrom=6,
            sample_thickness_mm=1,
        )


@pytest.mark.parametrize(
    ("position_mm", "expected"),
    [
        (0, "GlassyCarbon_8mm_6A_0m"),
        (500, "GlassyCarbon_8mm_6A_0.5m"),
        (2000, "GlassyCarbon_8mm_6A_2m"),
        (8000, "GlassyCarbon_8mm_6A_8m"),
    ],
)
def test_output_name_matches_excel_convention(position_mm, expected):
    assert build_output_stem(
        sample_name="GlassyCarbon",
        sample_aperture_diameter_mm=8.0,
        wavelength_angstrom=6.0,
        detector_motor_position_mm=position_mm,
    ) == expected


def test_combine_scans_sums_counts_monitor_and_time():
    combined = combine_scans(
        (
            make_scan(scan_id="1", value=2),
            make_scan(scan_id="2", value=3),
        ),
        scan_id="combined",
        role="sample_scattering",
    )

    np.testing.assert_array_equal(
        combined.detector_data,
        np.full((4, 4), 5.0),
    )
    assert combined.monitor_counts == 2000
    assert combined.count_time == 120
    assert combined.motor_positions == (500, 55)


def test_combine_scans_rejects_mixed_detector_positions():
    with pytest.raises(ValueError, match="motor positions must match"):
        combine_scans(
            (
                make_scan(scan_id="1", position=0),
                make_scan(scan_id="2", position=500),
            ),
            scan_id="combined",
            role="sample_scattering",
        )


def test_repository_workflow_examples_are_valid():
    repository = Path(__file__).resolve().parents[1]

    instrument = read_instrument_config(
        repository / "config" / "carr-sans-30m.yaml"
    )
    batch = read_batch_config(repository / "config" / "batch.yaml")
    sample_info = read_sample_info(
        repository / "config" / "sample_info_example.yaml"
    )

    assert instrument.instrument_id == batch.instrument_id
    assert batch.instrument_id == sample_info.instrument_id

    absolute_batch = read_batch_config(
        repository / "config" / "batch_glassy_carbon_absolute.yaml"
    )
    assert absolute_batch.absolute_calibration.enabled is True
    assert absolute_batch.absolute_calibration.roi_dilation_iterations == 2
