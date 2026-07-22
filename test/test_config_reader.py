"""Unit tests for reduction YAML reading and source resolution."""

from pathlib import Path
from textwrap import dedent

import numpy as np
import pytest

from sans_reduction.io.config_reader import (
    DEFAULT_INSTRUMENT_CONFIG_PATH,
    read_config_mapping,
    read_reduction_config,
)
from sans_reduction.models import Scan
from sans_reduction.reduction import ReductionConfig


def write_yaml(path, content):
    path.write_text(dedent(content).strip(), encoding="utf-8")
    return path


def make_scan(motor_positions=(500, 55)):
    return Scan(
        scan_id="sample",
        motor_positions=motor_positions,
    )


def make_instrument_config(tmp_path, content=None):
    if content is None:
        content = """
        pixel_size_x_mm: 5.0
        pixel_size_y_mm: 5.0
        detector_distance_offset_mm: 3500.0
        """
    return write_yaml(tmp_path / "instrument.yaml", content)


def make_user_config(tmp_path, content=None):
    if content is None:
        content = "q_binning: log"
    return write_yaml(tmp_path / "reduction.yaml", content)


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


def test_default_instrument_config_contains_admin_managed_geometry():
    values = read_config_mapping(DEFAULT_INSTRUMENT_CONFIG_PATH)

    assert values == {
        "pixel_size_x_mm": 5.0,
        "pixel_size_y_mm": 5.0,
        "detector_distance_offset_mm": 1000.0,
    }


def test_user_config_template_has_current_workflow_defaults():
    config_path = (
        Path(__file__).resolve().parents[1]
        / "config"
        / "reduction.yaml"
    )

    values = read_config_mapping(config_path)

    assert "wavelength_angstrom" not in values
    assert "detector_distance_offset_mm" not in values
    assert values["q_min_inv_angstrom"] == "auto"
    assert values["q_max_inv_angstrom"] == "auto"


def test_resolve_reduction_config(tmp_path):
    config = read_reduction_config(
        make_user_config(tmp_path),
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(-12.5, 63.5),
        instrument_config_path=make_instrument_config(tmp_path),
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


@pytest.mark.parametrize(
    ("detector_shape", "expected_center"),
    [
        ((128, 128), (63.5, 63.5)),
        ((5, 7), (3.0, 2.0)),
    ],
)
def test_missing_beam_center_uses_detector_geometric_center(
        tmp_path, detector_shape, expected_center
):
    scan = make_scan()
    scan.detector_data = np.zeros(detector_shape)

    config = read_reduction_config(
        make_user_config(tmp_path),
        scan=scan,
        wavelength_angstrom=5.0,
        instrument_config_path=make_instrument_config(tmp_path),
    )

    assert config.beam_center_x_pixel == expected_center[0]
    assert config.beam_center_y_pixel == expected_center[1]


def test_default_beam_center_requires_detector_data(tmp_path):
    with pytest.raises(ValueError, match="detector_data"):
        read_reduction_config(
            make_user_config(tmp_path),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            instrument_config_path=make_instrument_config(tmp_path),
        )


def test_negative_distance_offset_uses_defined_addition_rule(tmp_path):
    instrument_config = make_instrument_config(
        tmp_path,
        """
        pixel_size_x_mm: 5.0
        pixel_size_y_mm: 5.0
        detector_distance_offset_mm: -100.0
        """,
    )

    config = read_reduction_config(
        make_user_config(tmp_path),
        scan=make_scan(motor_positions=(500, 55)),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
        instrument_config_path=instrument_config,
    )

    assert config.detector_distance_mm == 400.0


def test_source_priority_is_overrides_then_user_then_instrument(tmp_path):
    instrument_config = make_instrument_config(
        tmp_path,
        """
        pixel_size_x_mm: 5.0
        pixel_size_y_mm: 5.0
        detector_distance_offset_mm: 3500.0
        q_bin_count: 64
        normalization_mode: none
        """,
    )
    user_config = make_user_config(
        tmp_path,
        """
        q_bin_count: 96
        normalization_mode: time
        """,
    )

    config = read_reduction_config(
        user_config,
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
        instrument_config_path=instrument_config,
        overrides={
            "q_bin_count": 200,
            "normalization_mode": "monitor",
        },
    )

    assert config.q_bin_count == 200
    assert config.normalization_mode == "monitor"
    assert config.pixel_size_x_mm == 5.0


def test_auto_clears_lower_priority_q_boundary(tmp_path):
    instrument_config = make_instrument_config(
        tmp_path,
        """
        pixel_size_x_mm: 5.0
        pixel_size_y_mm: 5.0
        detector_distance_offset_mm: 3500.0
        q_min_inv_angstrom: 0.01
        """,
    )
    user_config = make_user_config(
        tmp_path,
        """
        q_min_inv_angstrom: auto
        """,
    )

    config = read_reduction_config(
        user_config,
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
        instrument_config_path=instrument_config,
    )

    assert config.q_min_inv_angstrom is None


@pytest.mark.parametrize(
    "field_name",
    ["q_min_inv_angstrom", "q_max_inv_angstrom"],
)
def test_null_q_boundary_must_use_auto(tmp_path, field_name):
    user_config = make_user_config(tmp_path, f"{field_name}: null")

    with pytest.raises(ValueError, match="'auto' instead of null"):
        read_reduction_config(
            user_config,
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
            instrument_config_path=make_instrument_config(tmp_path),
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
    user_config = make_user_config(
        tmp_path,
        """
        wave_length_angstrom: 6.0
        """,
    )

    with pytest.raises(ValueError, match="wave_length_angstrom"):
        read_reduction_config(
            user_config,
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
            instrument_config_path=make_instrument_config(tmp_path),
        )


@pytest.mark.parametrize(
    "derived_field",
    [
        "detector_distance_mm",
        "beam_center_x_pixel",
        "beam_center_y_pixel",
    ],
)
def test_derived_fields_cannot_be_overridden_in_yaml(
        tmp_path, derived_field
):
    user_config = make_user_config(
        tmp_path,
        f"""
        {derived_field}: 1.0
        """,
    )

    with pytest.raises(ValueError, match=derived_field):
        read_reduction_config(
            user_config,
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
            instrument_config_path=make_instrument_config(tmp_path),
        )


def test_distance_offset_is_required(tmp_path):
    instrument_config = make_instrument_config(
        tmp_path,
        "pixel_size_x_mm: 5.0\npixel_size_y_mm: 5.0",
    )

    with pytest.raises(ValueError, match="detector_distance_offset_mm"):
        read_reduction_config(
            make_user_config(tmp_path),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
            instrument_config_path=instrument_config,
        )


@pytest.mark.parametrize(
    "motor_positions",
    [None, (), (500,), (500, 55, 0), (500.0, 55)],
)
def test_detector_motor_position_is_required(tmp_path, motor_positions):
    with pytest.raises(ValueError, match="motor_positions"):
        read_reduction_config(
            make_user_config(tmp_path),
            scan=make_scan(motor_positions=motor_positions),
            wavelength_angstrom=5.0,
            beam_center=(63.5, 63.5),
            instrument_config_path=make_instrument_config(tmp_path),
        )


@pytest.mark.parametrize(
    "beam_center",
    [(1.0,), (1.0, 2.0, 3.0), (float("nan"), 2.0)],
)
def test_invalid_beam_center_is_rejected(tmp_path, beam_center):
    with pytest.raises((TypeError, ValueError), match="beam_center"):
        read_reduction_config(
            make_user_config(tmp_path),
            scan=make_scan(),
            wavelength_angstrom=5.0,
            beam_center=beam_center,
            instrument_config_path=make_instrument_config(tmp_path),
        )


def test_invalid_resolved_reduction_config_keeps_context(tmp_path):
    with pytest.raises(TypeError, match="Invalid resolved reduction"):
        read_reduction_config(
            make_user_config(tmp_path),
            scan=make_scan(),
            wavelength_angstrom=None,
            beam_center=(63.5, 63.5),
            instrument_config_path=make_instrument_config(tmp_path),
        )


def test_input_override_mapping_is_not_modified(tmp_path):
    overrides = {"q_bin_count": 256}

    read_reduction_config(
        make_user_config(tmp_path),
        scan=make_scan(),
        wavelength_angstrom=5.0,
        beam_center=(63.5, 63.5),
        instrument_config_path=make_instrument_config(tmp_path),
        overrides=overrides,
    )

    assert overrides == {"q_bin_count": 256}
