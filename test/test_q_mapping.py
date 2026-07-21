"""Unit tests for detector pixel-to-q mapping."""

import math

import numpy as np
import pytest

from sans_reduction.reduction import ReductionConfig, calculate_q_map


def make_config(**overrides):
    """Create a valid geometry configuration for q-map tests."""

    values = {
        "wavelength_angstrom": 5.0,
        "detector_distance_mm": 4000.0,
        "beam_center_x_pixel": 2.0,
        "beam_center_y_pixel": 2.0,
    }
    values.update(overrides)
    return ReductionConfig(**values)


def test_q_map_has_detector_shape_float_dtype_and_is_read_only():
    q_map = calculate_q_map((3, 5), make_config())

    assert q_map.shape == (3, 5)
    assert q_map.dtype == np.float64
    assert np.all(np.isfinite(q_map))
    assert np.all(q_map >= 0)
    assert q_map.flags.writeable is False

    with pytest.raises(ValueError):
        q_map[0, 0] = 1.0


def test_pixel_at_beam_center_has_zero_q():
    q_map = calculate_q_map((5, 5), make_config())

    assert q_map[2, 2] == pytest.approx(0.0, abs=0.0)


def test_q_matches_exact_flat_detector_geometry():
    config = make_config(
        beam_center_x_pixel=0.0,
        beam_center_y_pixel=0.0,
    )

    q_map = calculate_q_map((1, 2), config)

    radius_mm = config.pixel_size_x_mm
    two_theta = math.atan2(radius_mm, config.detector_distance_mm)
    expected = (
        4.0 * math.pi / config.wavelength_angstrom
    ) * math.sin(two_theta / 2.0)
    assert q_map[0, 1] == pytest.approx(expected)


def test_equal_physical_offsets_have_equal_q_with_rectangular_pixels():
    config = make_config(
        beam_center_x_pixel=0.0,
        beam_center_y_pixel=0.0,
        pixel_size_x_mm=5.0,
        pixel_size_y_mm=2.5,
    )

    q_map = calculate_q_map((3, 2), config)

    assert q_map[0, 1] == pytest.approx(q_map[2, 0])


def test_q_is_symmetric_and_increases_with_radius():
    q_map = calculate_q_map((5, 5), make_config())

    assert q_map[2, 1] == pytest.approx(q_map[2, 3])
    assert q_map[1, 2] == pytest.approx(q_map[3, 2])
    assert q_map[2, 2] < q_map[2, 1] < q_map[2, 0]


def test_subpixel_beam_center_produces_equal_central_values():
    config = make_config(
        beam_center_x_pixel=1.5,
        beam_center_y_pixel=1.5,
    )

    q_map = calculate_q_map((4, 4), config)

    central_values = q_map[1:3, 1:3]
    assert np.allclose(central_values, central_values[0, 0])
    assert central_values[0, 0] > 0


@pytest.mark.parametrize(
    ("beam_center_x", "beam_center_y"),
    [
        (-2.5, 1.0),
        (7.0, 8.0),
    ],
)
def test_beam_center_may_be_outside_detector(
        beam_center_x, beam_center_y
):
    config = make_config(
        beam_center_x_pixel=beam_center_x,
        beam_center_y_pixel=beam_center_y,
    )

    q_map = calculate_q_map((3, 4), config)

    assert q_map.shape == (3, 4)
    assert np.all(np.isfinite(q_map))
    assert np.all(q_map > 0)


@pytest.mark.parametrize(
    ("detector_shape", "error_type", "message"),
    [
        ([3, 4], TypeError, "tuple"),
        ((3,), ValueError, "exactly two"),
        ((3, 4, 5), ValueError, "exactly two"),
        ((0, 4), ValueError, "greater than zero"),
        ((3, -1), ValueError, "greater than zero"),
        ((3.0, 4), TypeError, "integers"),
        ((True, 4), TypeError, "integers"),
    ],
)
def test_invalid_detector_shapes_are_rejected(
        detector_shape, error_type, message
):
    with pytest.raises(error_type, match=message):
        calculate_q_map(detector_shape, make_config())


def test_config_must_be_reduction_config():
    with pytest.raises(TypeError, match="ReductionConfig"):
        calculate_q_map((3, 4), object())
