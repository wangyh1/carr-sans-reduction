"""Tests for parameter-free central beamstop shadow detection."""

import numpy as np
import pytest

from sans_reduction.reduction import (
    BeamstopDetectionError,
    BeamstopMaskResult,
    detect_beamstop_mask,
)


def make_shadow(
        *,
        shape=(64, 64),
        center=(31.5, 31.5),
        radius=5.5,
        shadow_intensity=2.0,
        outside_intensity=100.0,
):
    y_indices, x_indices = np.indices(shape, dtype=np.float64)
    distance = np.hypot(
        x_indices - center[0],
        y_indices - center[1],
    )
    intensity = np.full(shape, outside_intensity, dtype=np.float64)
    intensity[distance <= radius] = shadow_intensity
    variance = np.maximum(np.abs(intensity), 1.0)
    return intensity, variance, distance


@pytest.mark.parametrize("radius", [5.5, 10.5])
def test_detects_both_instrument_beamstop_sizes_without_size_input(radius):
    intensity, variance, distance = make_shadow(radius=radius)

    result = detect_beamstop_mask(
        intensity,
        variance,
        beam_center_x_pixel=31.5,
        beam_center_y_pixel=31.5,
    )

    assert isinstance(result, BeamstopMaskResult)
    assert result.method == "adaptive_central_dark_component"
    assert result.contrast_sigma >= 5.0
    assert result.detected_radius_pixels == pytest.approx(
        np.max(distance[distance <= radius]),
    )
    assert np.all(result.beamstop_mask[distance <= radius])
    assert np.any(result.beamstop_mask[
        (distance > radius) & (distance <= radius + 1.5)
    ])
    assert not np.any(result.beamstop_mask[distance > radius + 2.0])
    assert result.beamstop_mask.flags.writeable is False


def test_detects_negative_shadow_after_empty_cell_subtraction():
    intensity, variance, distance = make_shadow(
        radius=6.0,
        shadow_intensity=-3.0,
        outside_intensity=20.0,
    )
    variance[:] = 30.0

    result = detect_beamstop_mask(
        intensity,
        variance,
        beam_center_x_pixel=31.5,
        beam_center_y_pixel=31.5,
    )

    assert result.shadow_median_intensity == pytest.approx(-3.0)
    assert result.halo_median_intensity == pytest.approx(20.0)
    assert np.all(result.beamstop_mask[distance <= 6.0])


def test_configured_mask_is_excluded_from_detection_statistics():
    intensity, variance, distance = make_shadow(radius=5.5)
    configured_mask = np.ones(intensity.shape, dtype=np.bool_)
    configured_mask[:, 5] = False
    intensity[:, 5] = -10_000.0

    result = detect_beamstop_mask(
        intensity,
        variance,
        beam_center_x_pixel=31.5,
        beam_center_y_pixel=31.5,
        configured_valid_pixel_mask=configured_mask,
    )

    assert np.all(result.beamstop_mask[distance <= 5.5])
    assert not result.beamstop_mask[31, 5]


def test_hot_central_pixel_is_suppressed_by_detection_only_median_filter():
    intensity, variance, distance = make_shadow(radius=5.5)
    intensity[31, 31] = 10_000.0
    original = intensity.copy()

    result = detect_beamstop_mask(
        intensity,
        variance,
        beam_center_x_pixel=31.5,
        beam_center_y_pixel=31.5,
    )

    assert result.beamstop_mask[31, 31]
    np.testing.assert_array_equal(intensity, original)
    assert np.all(result.beamstop_mask[distance <= 5.5])


def test_uniform_detector_fails_instead_of_guessing_a_shadow():
    intensity = np.full((64, 64), 10.0)
    variance = np.full((64, 64), 10.0)

    with pytest.raises(
        BeamstopDetectionError,
        match="no stable.*beamstop shadow",
    ):
        detect_beamstop_mask(
            intensity,
            variance,
            beam_center_x_pixel=31.5,
            beam_center_y_pixel=31.5,
        )


@pytest.mark.parametrize("seed", [74, 83])
def test_uniform_poisson_noise_is_not_mistaken_for_large_shadow(seed):
    random = np.random.default_rng(seed)
    intensity = random.poisson(100, size=(64, 64)).astype(np.float64)

    with pytest.raises(BeamstopDetectionError, match="no stable"):
        detect_beamstop_mask(
            intensity,
            intensity,
            beam_center_x_pixel=31.5,
            beam_center_y_pixel=31.5,
        )


def test_beam_center_outside_detector_is_rejected():
    intensity = np.ones((64, 64))

    with pytest.raises(BeamstopDetectionError, match="on the detector"):
        detect_beamstop_mask(
            intensity,
            intensity,
            beam_center_x_pixel=-2.0,
            beam_center_y_pixel=31.5,
        )


def test_configured_mask_must_leave_a_central_seed():
    intensity, variance, distance = make_shadow()
    configured_mask = np.ones(intensity.shape, dtype=np.bool_)
    configured_mask[distance <= 2.0] = False

    with pytest.raises(BeamstopDetectionError, match="beam-centre seed"):
        detect_beamstop_mask(
            intensity,
            variance,
            beam_center_x_pixel=31.5,
            beam_center_y_pixel=31.5,
            configured_valid_pixel_mask=configured_mask,
        )


@pytest.mark.parametrize(
    ("name", "value", "error_type", "message"),
    [
        ("intensity", [[1.0]], TypeError, "numpy array"),
        ("intensity", np.ones(4), ValueError, "two-dimensional"),
        (
            "variance",
            np.ones((32, 32)),
            ValueError,
            "same shape",
        ),
        (
            "variance",
            np.full((64, 64), -1.0),
            ValueError,
            "non-negative",
        ),
    ],
)
def test_invalid_detector_inputs_are_rejected(
        name,
        value,
        error_type,
        message,
):
    intensity, variance, _ = make_shadow()
    arguments = {
        "intensity": intensity,
        "variance": variance,
    }
    arguments[name] = value

    with pytest.raises(error_type, match=message):
        detect_beamstop_mask(
            **arguments,
            beam_center_x_pixel=31.5,
            beam_center_y_pixel=31.5,
        )
