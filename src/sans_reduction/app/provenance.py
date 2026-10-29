"""Snapshot provenance assembled from a resolved workflow measurement."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from sans_reduction.models.workflow import (
    ExperimentalConditions,
    InstrumentConfig,
    MeasurementInfo,
)


def build_reduction_metadata(
        *,
        instrument_config_path: Path,
        batch_config_path: Path,
        sample_info_path: Path,
        instrument: InstrumentConfig,
        conditions: ExperimentalConditions,
        measurement: MeasurementInfo,
        paths: Mapping[str, Sequence[Path]],
        motor_position: int,
        output_stem: str,
        user_output: Path,
        snapshot_output: Path,
        sample_transmission_result: Optional[Any],
        empty_cell_transmission_result: Optional[Any],
) -> dict[str, Any]:
    """Build workflow, geometry, naming, and file provenance."""

    resolved_paths = {
        role: [str(path.resolve()) for path in role_paths]
        for role, role_paths in paths.items()
    }
    return {
        "workflow_configuration": {
            "instrument": str(instrument_config_path.resolve()),
            "batch": str(batch_config_path.resolve()),
            "sample_information": str(sample_info_path.resolve()),
            "instrument_id": instrument.instrument_id,
        },
        "input_files": {
            **resolved_paths,
            "blocked_beam": None,
            "mask": "embedded_in_instrument_configuration",
        },
        "output_files": {
            "user_iq_curve": str(user_output.resolve()),
            "developer_snapshot": str(snapshot_output.resolve()),
        },
        "output_naming": {
            "stem": output_stem,
            "formula": (
                "{sample_name}_{sample_aperture_diameter_mm}mm_"
                "{wavelength_angstrom}A_"
                "{detector_motor_position_mm/1000}m"
            ),
            "components": {
                "sample_name": measurement.sample_name,
                "sample_aperture_diameter_mm": (
                    conditions.sample_aperture_diameter_mm
                ),
                "wavelength_angstrom": conditions.wavelength_angstrom,
                "detector_motor_position_mm": motor_position,
            },
        },
        "sample": {
            "sample_name": measurement.sample_name,
            "sample_thickness_mm": measurement.sample_thickness_mm,
        },
        "reference_subtraction": {
            "empty_cell_is_background": True,
            "empty_cell_status": (
                "requested"
                if measurement.empty_cell_scattering
                else "not_requested"
            ),
            "blocked_beam_status": "not_implemented",
        },
        "geometry": {
            "detector_motor_position_mm": motor_position,
            "detector_motor_position_source": (
                "sample_scattering_header"
            ),
            "detector_distance_offset_mm": (
                instrument.detector_distance_offset_mm
            ),
            "detector_distance_offset_source": (
                "instrument_configuration"
            ),
            "beam_center_source": (
                "instrument_position_calibration"
            ),
            "beam_center_pixel": list(
                instrument.beam_center_for(motor_position)
            ),
        },
        "transmission_measurements": {
            "sample": (
                None
                if sample_transmission_result is None
                else sample_transmission_result.to_mapping()
            ),
            "empty_cell": (
                None
                if empty_cell_transmission_result is None
                else empty_cell_transmission_result.to_mapping()
            ),
            "direct_beam_role": "air_direct",
        },
    }


__all__ = [
    "build_reduction_metadata",
]
