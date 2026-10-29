"""Unit tests for the ReductionConfig data model."""

import json
from dataclasses import FrozenInstanceError, asdict

import pytest

from sans_reduction.reduction import ReductionConfig


def make_config(**overrides):
    """Create a valid minimal reduction configuration."""

    values = {
        "wavelength_angstrom": 5.0,
        "detector_distance_mm": 4000.0,
        "beam_center_x_pixel": 63.5,
        "beam_center_y_pixel": 63.5,
    }
    values.update(overrides)
    return ReductionConfig(**values)


def test_valid_minimal_config():
    config = make_config()

    assert config.wavelength_angstrom == 5.0
    assert config.beam_center_x_pixel == 63.5
    assert config.pixel_size_x_mm == 5.0
    assert config.pixel_size_y_mm == 5.0
    assert config.q_min_inv_angstrom is None
    assert config.q_max_inv_angstrom is None
    assert config.q_bin_count == 128
    assert config.q_binning == "log"
    assert config.normalization_mode == "monitor"
    assert config.auto_mask_beamstop is False
    assert config.subtract_dark_current is False
    assert config.apply_absolute_calibration is False
    assert config.sample_transmission is None


def test_numeric_values_and_choices_are_normalized():
    config = make_config(
        wavelength_angstrom=5,
        q_binning=" LOG ",
        normalization_mode=" Time ",
    )

    assert config.wavelength_angstrom == 5.0
    assert isinstance(config.wavelength_angstrom, float)
    assert config.q_binning == "log"
    assert config.normalization_mode == "time"


def test_config_is_frozen():
    config = make_config()

    with pytest.raises(FrozenInstanceError):
        config.wavelength_angstrom = 6.0


def test_config_snapshot_is_json_compatible():
    snapshot = asdict(make_config())

    encoded = json.dumps(snapshot)

    assert json.loads(encoded) == snapshot


@pytest.mark.parametrize(
    "field_name",
    [
        "wavelength_angstrom",
        "detector_distance_mm",
        "pixel_size_x_mm",
        "pixel_size_y_mm",
    ],
)
@pytest.mark.parametrize("invalid_value", [0, -1])
def test_required_geometry_values_must_be_positive(
        field_name, invalid_value
):
    with pytest.raises(ValueError, match=field_name):
        make_config(**{field_name: invalid_value})


@pytest.mark.parametrize(
    ("field_name", "invalid_value", "error_type"),
    [
        ("wavelength_angstrom", "5.0", TypeError),
        ("detector_distance_mm", True, TypeError),
        ("pixel_size_x_mm", float("nan"), ValueError),
        ("pixel_size_y_mm", float("inf"), ValueError),
        ("beam_center_x_pixel", float("nan"), ValueError),
        ("beam_center_y_pixel", float("-inf"), ValueError),
        ("q_min_inv_angstrom", float("nan"), ValueError),
        ("q_max_inv_angstrom", float("inf"), ValueError),
    ],
)
def test_required_numeric_values_reject_invalid_types_and_nonfinite_values(
        field_name, invalid_value, error_type
):
    with pytest.raises(error_type, match=field_name):
        make_config(**{field_name: invalid_value})


def test_beam_center_range_is_deferred_to_pipeline_validation():
    config = make_config(
        beam_center_x_pixel=-1.0,
        beam_center_y_pixel=128.0,
    )

    assert config.beam_center_x_pixel == -1.0
    assert config.beam_center_y_pixel == 128.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"q_min_inv_angstrom": 0.01},
        {"q_max_inv_angstrom": 0.2},
    ],
)
def test_manual_q_range_can_override_only_one_boundary(overrides):
    config = make_config(**overrides)

    for field_name, expected in overrides.items():
        assert getattr(config, field_name) == expected


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"q_min_inv_angstrom": -0.001}, "non-negative"),
        ({"q_max_inv_angstrom": 0.0}, "greater than zero"),
        (
            {
                "q_min_inv_angstrom": 0.3,
                "q_max_inv_angstrom": 0.2,
            },
            "greater than",
        ),
        (
            {"q_min_inv_angstrom": 0.0, "q_binning": "log"},
            "greater than zero for log binning",
        ),
    ],
)
def test_invalid_q_ranges_are_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        make_config(**overrides)


@pytest.mark.parametrize("invalid_value", [True, 10.5, "100"])
def test_q_bin_count_must_be_an_integer(invalid_value):
    with pytest.raises(TypeError, match="q_bin_count"):
        make_config(q_bin_count=invalid_value)


@pytest.mark.parametrize("invalid_value", [0, 1, -10])
def test_q_bin_count_must_be_at_least_two(invalid_value):
    with pytest.raises(ValueError, match="at least 2"):
        make_config(q_bin_count=invalid_value)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("q_binning", "geometric"),
        ("normalization_mode", "proton_charge"),
    ],
)
def test_unknown_choice_is_rejected(field_name, invalid_value):
    with pytest.raises(ValueError, match=field_name):
        make_config(**{field_name: invalid_value})


@pytest.mark.parametrize(
    "field_name",
    ["q_binning", "normalization_mode"],
)
def test_choice_fields_must_be_strings(field_name):
    with pytest.raises(TypeError, match=field_name):
        make_config(**{field_name: 1})


@pytest.mark.parametrize(
    "field_name",
    [
        "auto_mask_beamstop",
        "subtract_blocked_beam",
        "subtract_dark_current",
        "apply_sensitivity",
        "apply_transmission",
        "subtract_empty_cell",
        "apply_thickness",
        "apply_absolute_calibration",
    ],
)
def test_correction_flags_must_be_booleans(field_name):
    with pytest.raises(TypeError, match=field_name):
        make_config(**{field_name: 1})


def test_solid_angle_correction_has_no_configuration_flag():
    config = make_config()

    assert not hasattr(config, "apply_solid_angle")
    assert "apply_solid_angle" not in asdict(config)
    with pytest.raises(TypeError, match="apply_solid_angle"):
        make_config(apply_solid_angle=False)


@pytest.mark.parametrize(
    ("overrides", "required_field"),
    [
        ({"apply_transmission": True}, "sample_transmission"),
        (
            {
                "apply_transmission": True,
                "sample_transmission": 0.9,
            },
            "sample_transmission_relative_uncertainty",
        ),
        (
            {
                "apply_transmission": True,
                "sample_transmission": 0.9,
                "sample_transmission_relative_uncertainty": 0.01,
                "subtract_empty_cell": True,
            },
            "empty_cell_transmission",
        ),
        (
            {
                "apply_transmission": True,
                "sample_transmission": 0.9,
                "sample_transmission_relative_uncertainty": 0.01,
                "subtract_empty_cell": True,
                "empty_cell_transmission": 0.95,
            },
            "empty_cell_transmission_relative_uncertainty",
        ),
        ({"apply_thickness": True}, "sample_thickness_mm"),
    ],
)
def test_enabled_corrections_require_their_scalar_parameters(
        overrides, required_field
):
    with pytest.raises(ValueError, match=required_field):
        make_config(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"sample_transmission_relative_uncertainty": 0.01},
        {"empty_cell_transmission_relative_uncertainty": 0.01},
        {
            "apply_transmission": True,
            "sample_transmission": 0.9,
            "sample_transmission_relative_uncertainty": 0.01,
            "empty_cell_transmission_relative_uncertainty": 0.02,
        },
    ],
)
def test_transmission_uncertainties_require_their_correction(overrides):
    with pytest.raises(
        ValueError,
        match=(
            "transmission relative uncertainties require apply_transmission|"
            "subtract_empty_cell is disabled"
        ),
    ):
        make_config(**overrides)


@pytest.mark.parametrize(
    "field_name",
    [
        "sample_transmission_relative_uncertainty",
        "empty_cell_transmission_relative_uncertainty",
    ],
)
@pytest.mark.parametrize("invalid_value", [-0.1, float("nan"), float("inf")])
def test_transmission_uncertainties_must_be_non_negative_and_finite(
        field_name, invalid_value
):
    with pytest.raises(ValueError, match=field_name):
        make_config(**{field_name: invalid_value})


def test_consistent_correction_parameters_are_accepted():
    config = make_config(
        apply_transmission=True,
        sample_transmission=0.92,
        sample_transmission_relative_uncertainty=0.02,
        subtract_empty_cell=True,
        empty_cell_transmission=0.96,
        empty_cell_transmission_relative_uncertainty=0.03,
        apply_thickness=True,
        sample_thickness_mm=1.0,
        apply_absolute_calibration=True,
    )

    assert config.sample_transmission == 0.92
    assert config.sample_transmission_relative_uncertainty == 0.02
    assert config.empty_cell_transmission == 0.96
    assert config.empty_cell_transmission_relative_uncertainty == 0.03
    assert config.sample_thickness_mm == 1.0
    assert config.apply_absolute_calibration is True


@pytest.mark.parametrize(
    ("overrides", "required_flag"),
    [
        (
            {
                "apply_absolute_calibration": True,
                "apply_thickness": True,
                "sample_thickness_mm": 1.0,
            },
            "apply_transmission",
        ),
        (
            {
                "apply_absolute_calibration": True,
                "apply_transmission": True,
                "sample_transmission": 0.9,
                "sample_transmission_relative_uncertainty": 0.01,
            },
            "apply_thickness",
        ),
    ],
)
def test_absolute_calibration_requires_transmission_and_thickness(
        overrides, required_flag
):
    with pytest.raises(ValueError, match=required_flag):
        make_config(**overrides)


@pytest.mark.parametrize(
    "field_name",
    [
        "sample_transmission",
        "empty_cell_transmission",
        "sample_thickness_mm",
    ],
)
@pytest.mark.parametrize("invalid_value", [0, -1, float("nan"), float("inf")])
def test_optional_scalar_parameters_must_be_positive_and_finite(
        field_name, invalid_value
):
    with pytest.raises(ValueError, match=field_name):
        make_config(**{field_name: invalid_value})


def test_transmission_greater_than_one_is_preserved():
    config = make_config(
        apply_transmission=True,
        sample_transmission=1.01,
        sample_transmission_relative_uncertainty=0.005,
    )

    assert config.sample_transmission == 1.01
