"""
Scan data model.

This module defines the internal representation of
a single SANS measurement scan.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from numbers import Integral
from typing import ClassVar, Dict, Optional, Tuple

import numpy as np


@dataclass
class Scan:
    """
    Representation of one SANS measurement.

    Attributes
    ----------
    scan_id:
        Unique identifier of the scan.

    source_file:
        Original data file path.

    end_time:
        Experiment end time.  When present, it uses Beijing time (UTC+08:00).

    motor_positions:
        Two nominal motor positions in millimetres, parsed from the instrument
        header as integers.

    count_time:
        Counting duration in whole seconds, parsed from the instrument header.

    monitor_counts:
        Monitor counts parsed from the instrument header.

    parameters:
        Remaining metadata parsed from the file header.

    detector_data:
        2D detector intensity matrix.

    processing_info:
        Additional information generated during processing.
    """

    scan_id: str
    source_file: Optional[str] = None

    end_time: Optional[datetime] = None
    motor_positions: Optional[Tuple[int, int]] = None
    count_time: Optional[int] = None
    monitor_counts: Optional[int] = None

    parameters: Dict[str, str] = field(default_factory=dict)

    detector_data: Optional[np.ndarray] = None

    processing_info: Dict[str, str] = field(default_factory=dict)

    _RESERVED_PARAMETER_KEYS: ClassVar[frozenset] = frozenset({
        "date",
        "time",
        "motor positions",
        "count time",
        "monitor counts",
    })

    def validate(self) -> None:
        """
        Validate basic Scan data integrity.

        This method only checks data structure.
        It does not perform scientific validation.
        """

        if self.end_time is not None:
            if not isinstance(self.end_time, datetime):
                raise TypeError("End time must be a datetime object.")
            if self.end_time.utcoffset() != timedelta(hours=8):
                raise ValueError(
                    "End time must use Beijing time (UTC+08:00)."
                )

        if self.motor_positions is not None:
            if not isinstance(self.motor_positions, tuple):
                raise TypeError("Motor positions must be a tuple.")
            if len(self.motor_positions) != 2:
                raise ValueError(
                    "Motor positions must contain exactly two values."
                )
            if any(
                isinstance(position, bool)
                or not isinstance(position, Integral)
                for position in self.motor_positions
            ):
                raise ValueError(
                    "Motor positions must contain only integer millimetres."
                )

        if self.count_time is not None and (
            isinstance(self.count_time, bool)
            or not isinstance(self.count_time, Integral)
        ):
            raise ValueError("Count time must be an integer number of seconds.")

        if self.monitor_counts is not None and (
            isinstance(self.monitor_counts, bool)
            or not isinstance(self.monitor_counts, Integral)
        ):
            raise ValueError("Monitor counts must be an integer.")

        if self.detector_data is None:
            raise ValueError(
                "Detector data is missing."
            )

        if self.detector_data.ndim != 2:
            raise ValueError(
                "Detector data must be a 2D array."
            )

    @property
    def detector_shape(self):
        """
        Return detector matrix shape.
        """

        if self.detector_data is None:
            return None

        return self.detector_data.shape

    def add_parameter(
            self,
            key: str,
            value: str
    ) -> None:
        """
        Add one experimental parameter.

        Parameters
        ----------
        key:
            Parameter name.

        value:
            Parameter value.
        """

        if key.strip().casefold() in self._RESERVED_PARAMETER_KEYS:
            raise ValueError(
                f"{key!r} is a reserved Scan field and cannot be added "
                "to parameters."
            )

        self.parameters[key] = value

    def add_processing_info(
            self,
            key: str,
            value: str
    ) -> None:
        """
        Add processing information.

        This is only descriptive information,
        not a workflow state manager.
        """

        self.processing_info[key] = value
