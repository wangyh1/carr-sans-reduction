"""Map detector pixels to scattering-vector magnitudes."""

from numbers import Integral
from typing import Tuple

import numpy as np

from .config import ReductionConfig


def calculate_q_map(
        detector_shape: Tuple[int, int],
        config: ReductionConfig,
) -> np.ndarray:
    """Calculate the scattering-vector magnitude for every detector pixel.

    The detector is modelled as a flat plane perpendicular to the incident
    beam.  Pixel coordinates follow the project convention
    ``detector_data[y,x]`` and integer coordinates identify pixel centres.
    The returned array has the same ``(height,width)`` shape as the detector,
    contains q in inverse angstrom, and is read-only.

    Parameters
    ----------
    detector_shape:
        Two positive integer values in ``(height,width)`` order.
    config:
        Resolved geometry and wavelength for one reduction.

    Returns
    -------
    numpy.ndarray
        A two-dimensional ``float64`` q-map in inverse angstrom.
    """

    if not isinstance(config, ReductionConfig):
        raise TypeError("config must be a ReductionConfig.")

    height, width = _validate_detector_shape(detector_shape)

    y_pixel, x_pixel = np.indices(
        (height, width),
        dtype=np.float64,
    )
    x_mm = (
        x_pixel - config.beam_center_x_pixel
    ) * config.pixel_size_x_mm
    y_mm = (
        y_pixel - config.beam_center_y_pixel
    ) * config.pixel_size_y_mm

    radius_mm = np.hypot(x_mm, y_mm)
    two_theta = np.arctan2(
        radius_mm,
        config.detector_distance_mm,
    )
    q_map = (
        4.0 * np.pi / config.wavelength_angstrom
    ) * np.sin(two_theta / 2.0)

    q_map.setflags(write=False)
    return q_map


def _validate_detector_shape(
        detector_shape: Tuple[int, int]
) -> Tuple[int, int]:
    """Return a normalized detector shape or raise a clear input error."""

    if not isinstance(detector_shape, tuple):
        raise TypeError("detector_shape must be a tuple.")
    if len(detector_shape) != 2:
        raise ValueError(
            "detector_shape must contain exactly two values."
        )

    normalized_shape = []
    for dimension in detector_shape:
        if isinstance(dimension, bool) or not isinstance(dimension, Integral):
            raise TypeError(
                "detector_shape dimensions must be integers."
            )
        dimension = int(dimension)
        if dimension <= 0:
            raise ValueError(
                "detector_shape dimensions must be greater than zero."
            )
        normalized_shape.append(dimension)

    return normalized_shape[0], normalized_shape[1]


__all__ = ["calculate_q_map"]
