"""Unit tests for explicit unified reduction YAML reading."""

from pathlib import Path
from textwrap import dedent

import numpy as np
import pytest

import sans_reduction.io.config_reader as config_reader
from sans_reduction.io.config_reader import (
    read_config_mapping,
    read_reduction_config,
)
from sans_reduction.models import Scan
from sans_reduction.reduction import (
    ReductionConfig,
    ReductionInputs,
    reduce_scan,
)


def write_yaml(path, content):
    path.write_text(dedent(content).strip(), encoding="utf-8")
    return path


def make_scan(motor_positions=(500, 55)):
    return Scan(
        scan_id="sample",
        motor_positions=motor_positions,
    )


def make_config(tmp_path, extra=""):
    content = dedent("""
        pixel_size_x_mm: 5.0
        pixel_size_y_mm: 5.0
        detector_distance_offset_mm: 3500.0
        q_binning: log
    """).strip()
    if extra:
        content += f"\n{dedent(extra).strip()}\n"
    return write_yaml(tmp_path / "config.yaml", content)


def test_read_config_mapping(tmp_path):
    path = write_yaml(
        tmp_path / "values.yaml",
        """
        q_bin_count: 128
        q_binning: log
        """,
    )

    values = read_config_mapping(path)

    assert values == {
        "q_bin_count": 128,
        "q_binning": "log",
    }


def test_empty_yaml_is_an_empty_mapping(tmp_path):
    path = tmp_path / "empty.yaml"
    path.write_text("", encoding="utf-8")

    assert read_config_mapping(path) == {}


def test_program_exposes_no_default_configuration_path():
    assert not hasattr(config_reader, "DEFAULT_CONFIG_PATH")
    assert not hasattr(config_reader, "DEFAULT_INSTRUMENT_CONFIG_PATH")


def test_resolve_reduction_config_from_one_selected_file(tmp_path):
    config = read_reduction_config(
        make_config(tmp_path),
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(-12.5, 63.5),
    )

    assert isinstance(config, ReductionConfig)
    assert config.wavelength_angstrom == 5.0
    assert config.detector_distance_mm == 4000.0
    assert config.pixel_size_x_mm == 5.0
    assert config.pixel_size_y_mm == 5.0
    assert config.beam_center_x_pixel == -12.5
    assert config.beam_center_y_pixel == 63.5
    assert config.q_bin_count == 128
    assert config.q_binning == "log"
    assert config.normalization_mode == "monitor"


def test_repository_legacy_config_uses_relative_solid_angle_correction():
    config_path = (
        Path(__file__).resolve().parents[1]
        / "config"
        / "DefaultConfig.yaml"
    )
    scan = Scan(
        scan_id="legacy_config_sample",
        motor_positions=(0, 0),
        count_time=1,
        monitor_counts=1_000_000,
        detector_data=np.full((3, 3), 10, dtype=np.int64),
    )
    config = read_reduction_config(
        config_path,
        scan=scan,
        wavelength_angstrom=5.0,
        beam_center=(1.0, 1.0),
        overrides={
            "subtract_empty_cell": False,
            "auto_mask_beamstop": False,
            "apply_transmission": False,
        },
    )

    result = reduce_scan(
        ReductionInputs(sample_scattering=scan),
        config,
    )

    assert result.iq_curve.intensity_unit == "counts_per_million_monitor"
    assert result.solid_angle_correction.intensity_unit == (
        result.normalization.intensity_unit
    )
    assert result.solid_angle_correction.relative_correction_factor[
        1, 1
    ] == pytest.approx(1.0)
    assert np.all(
        result.solid_angle_correction.relative_correction_factor >= 1.0
    )
    assert result.provenance["solid_angle_correction"]["mode"] == (
        "relative_to_beam_axis"
    )


@pytest.mark.parametrize(
    ("detector_shape", "expected_center"),
    [
        ((128, 128), (63.5, 63.5)),
        ((5, 7), (3.0, 2.0)),
    ],
)
def test_omitted_beam_center_uses_detector_geometric_center(
        tmp_path,
        detector_shape,
        expected_center,
):
    scan = make_scan()
    scan.detector_data = np.zeros(detector_shape)

    config = read_reduction_config(
        make_config(tmp_path),
        scan=scan,
        wavelength_angstrom=5.0,
    )

    assert config.beam_center_x_pixel == expected_center[0]
    assert config.beam_center_y_pixel == expected_center[1]


def test_omitted_beam_center_requires_detector_data(tmp_path):
    with pytest.raises(ValueError, match="detector_data"):
        read_reduction_config(
            make_config(tmp_path),
            scan=make_scan(),
            wavelength_angstrom=5.0,
        )


def test_negative_distance_offset_uses_defined_addition_rule(tmp_path):
    config_path = write_yaml(
        tmp_path / "negative.yaml",
        """
        pixel_size_x_mm: 5.0
        pixel_size_y_mm: 5.0
        detector_distance_offset_mm: -100.0
        """,
    )

    config = read_reduction_config(
        config_path,
        scan=make_scan(motor_positions=(500, 55)),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
    )

    assert config.detector_distance_mm == 400.0


def test_explicit_overrides_have_priority_over_selected_config(tmp_path):
    config = read_reduction_config(
        make_config(
            tmp_path,
            """
            q_bin_count: 96
            normalization_mode: time
            """,
        ),
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
        overrides={
            "q_bin_count": 200,
            "normalization_mode": "monitor",
            "detector_distance_offset_mm": 4000.0,
        },
    )

    assert config.q_bin_count == 200
    assert config.normalization_mode == "monitor"
    assert config.detector_distance_mm == 4500.0


def test_auto_q_boundary_is_normalized(tmp_path):
    config = read_reduction_config(
        make_config(tmp_path, "q_min_inv_angstrom: auto"),
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
    )

    assert config.q_min_inv_angstrom is None


@pytest.mark.parametrize(
    "field_name",
    ["q_min_inv_angstrom", "q_max_inv_angstrom"],
)
def test_null_q_boundary_must_use_auto(tmp_path, field_name):
    with pytest.raises(ValueError, match="'auto' instead of null"):
        read_reduction_config(
            make_config(tmp_path, f"{field_name}: null"),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
        )


def test_missing_config_file_is_rejected(tmp_path):
    with pytest.raises(FileNotFoundError, match="not found"):
        read_config_mapping(tmp_path / "missing.yaml")


def test_non_yaml_extension_is_rejected(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match=".yaml or .yml"):
        read_config_mapping(path)


def test_invalid_yaml_is_rejected(tmp_path):
    path = write_yaml(tmp_path / "invalid.yaml", "q_bin_count: [1, 2")

    with pytest.raises(ValueError, match="Invalid YAML"):
        read_config_mapping(path)


def test_yaml_root_must_be_a_mapping(tmp_path):
    path = write_yaml(tmp_path / "list.yaml", "- one\n- two")

    with pytest.raises(TypeError, match="top level"):
        read_config_mapping(path)


def test_unknown_field_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="wave_length_angstrom"):
        read_reduction_config(
            make_config(tmp_path, "wave_length_angstrom: 6.0"),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
        )


@pytest.mark.parametrize("value", ["true", "false"])
def test_solid_angle_flag_is_rejected_as_unknown(tmp_path, value):
    with pytest.raises(ValueError, match="apply_solid_angle"):
        read_reduction_config(
            make_config(tmp_path, f"apply_solid_angle: {value}"),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
        )


@pytest.mark.parametrize(
    "derived_field",
    [
        "detector_distance_mm",
        "beam_center_x_pixel",
        "beam_center_y_pixel",
    ],
)
def test_derived_fields_cannot_be_supplied_in_yaml(
        tmp_path,
        derived_field,
):
    with pytest.raises(ValueError, match=derived_field):
        read_reduction_config(
            make_config(tmp_path, f"{derived_field}: 1.0"),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
        )


@pytest.mark.parametrize(
    ("content", "missing_field"),
    [
        (
            """
            pixel_size_y_mm: 5.0
            detector_distance_offset_mm: 3500.0
            """,
            "pixel_size_x_mm",
        ),
        (
            """
            pixel_size_x_mm: 5.0
            detector_distance_offset_mm: 3500.0
            """,
            "pixel_size_y_mm",
        ),
        (
            """
            pixel_size_x_mm: 5.0
            pixel_size_y_mm: 5.0
            """,
            "detector_distance_offset_mm",
        ),
    ],
)
def test_unified_config_requires_geometry_fields(
        tmp_path,
        content,
        missing_field,
):
    config_path = write_yaml(tmp_path / "incomplete.yaml", content)

    with pytest.raises(ValueError, match=missing_field):
        read_reduction_config(
            config_path,
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
        )


@pytest.mark.parametrize(
    "motor_positions",
    [None, (), (500,), (500, 55, 0), (500.0, 55)],
)
def test_detector_motor_position_is_required(tmp_path, motor_positions):
    with pytest.raises(ValueError, match="motor_positions"):
        read_reduction_config(
            make_config(tmp_path),
            scan=make_scan(motor_positions=motor_positions),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
        )


@pytest.mark.parametrize(
    "beam_center",
    [(1.0,), (1.0, 2.0, 3.0), (float("nan"), 2.0)],
)
def test_invalid_beam_center_is_rejected(tmp_path, beam_center):
    with pytest.raises((TypeError, ValueError), match="beam_center"):
        read_reduction_config(
            make_config(tmp_path),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=beam_center,
        )


def test_invalid_resolved_reduction_config_keeps_context(tmp_path):
    with pytest.raises(TypeError, match="Invalid resolved reduction"):
        read_reduction_config(
            make_config(tmp_path),
            scan=make_scan(),
            wavelength_angstrom=None,
            beam_center=(63.5, 63.5),
        )


def test_input_override_mapping_is_not_modified(tmp_path):
    overrides = {"q_bin_count": 256}

    read_reduction_config(
        make_config(tmp_path),
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
        overrides=overrides,
    )

    assert overrides == {"q_bin_count": 256}
