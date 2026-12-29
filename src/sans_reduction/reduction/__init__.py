"""Core configuration and algorithms for SANS reduction."""

from .absolute_calibration import (
    ABSOLUTE_CALIBRATION_METHOD,
    ABSOLUTE_INTENSITY_UNIT,
    DEFAULT_ABSOLUTE_CALIBRATION_ROI_DILATION_ITERATIONS,
    AbsoluteCalibrationResult,
    ResolvedAbsoluteCalibration,
    apply_absolute_calibration,
    resolve_absolute_calibration,
)

from .beamstop_mask import (
    BeamstopDetectionError,
    BeamstopMaskResult,
    detect_beamstop_mask,
)
from .config import ReductionConfig
from .mask import (
    MaskDefinition,
    MaskRegion,
    compile_valid_pixel_mask,
)
from .reference_subtraction import (
    EmptyCellSubtractionResult,
    subtract_empty_cell,
)
from .sensitivity_correction import (
    SensitivityCorrectionResult,
    SensitivityMap,
    apply_sensitivity_correction,
)
from .solid_angle_correction import (
    SolidAngleCorrectionResult,
    apply_solid_angle_correction,
    calculate_solid_angle_map,
)
from .transmission_correction import (
    TransmissionCorrectionResult,
    apply_transmission_correction,
    calculate_exit_path_exponent_map,
)
from .thickness_correction import (
    ThicknessCorrectionResult,
    apply_thickness_correction,
)
from .normalization import (
    MONITOR_REFERENCE_COUNTS,
    TIME_REFERENCE_SECONDS,
    NormalizationResult,
    normalize_detector_data,
)
from .pipeline import SIMPLIFIED_PIPELINE_VERSION, reduce_scan
from .q_mapping import calculate_q_map
from .q_range import ResolvedQRange, create_q_bin_edges, resolve_q_range
from .radial_average import radial_average
from .result import ReductionInputs, ReductionResult, ScanSnapshot

__all__ = [
    "ABSOLUTE_CALIBRATION_METHOD",
    "ABSOLUTE_INTENSITY_UNIT",
    "DEFAULT_ABSOLUTE_CALIBRATION_ROI_DILATION_ITERATIONS",
    "AbsoluteCalibrationResult",
    "ResolvedAbsoluteCalibration",
    "BeamstopDetectionError",
    "BeamstopMaskResult",
    "MONITOR_REFERENCE_COUNTS",
    "MaskDefinition",
    "MaskRegion",
    "EmptyCellSubtractionResult",
    "NormalizationResult",
    "ReductionConfig",
    "ReductionInputs",
    "ReductionResult",
    "ResolvedQRange",
    "SIMPLIFIED_PIPELINE_VERSION",
    "ScanSnapshot",
    "SensitivityCorrectionResult",
    "SensitivityMap",
    "SolidAngleCorrectionResult",
    "TIME_REFERENCE_SECONDS",
    "ThicknessCorrectionResult",
    "TransmissionCorrectionResult",
    "apply_thickness_correction",
    "apply_sensitivity_correction",
    "apply_transmission_correction",
    "apply_solid_angle_correction",
    "apply_absolute_calibration",
    "calculate_exit_path_exponent_map",
    "calculate_q_map",
    "calculate_solid_angle_map",
    "compile_valid_pixel_mask",
    "create_q_bin_edges",
    "detect_beamstop_mask",
    "normalize_detector_data",
    "radial_average",
    "reduce_scan",
    "resolve_absolute_calibration",
    "resolve_q_range",
    "subtract_empty_cell",
]
