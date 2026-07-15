"""
Scan data model.

This module defines the internal representation of
a single SANS measurement scan.
"""

from dataclasses import dataclass, field
from typing import Dict, Optional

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

    parameters:
        Metadata parsed from the file header.

    detector_data:
        2D detector intensity matrix.

    processing_info:
        Additional information generated during processing.
    """

    scan_id: str

    source_file: Optional[str] = None

    parameters: Dict[str, str] = field(default_factory=dict)

    detector_data: Optional[np.ndarray] = None

    processing_info: Dict[str, str] = field(default_factory=dict)

    def validate(self) -> None:
        """
        Validate basic Scan data integrity.

        This method only checks data structure.
        It does not perform scientific validation.
        """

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
