"""Load and prepare measurements from the three-level YAML workflow."""

from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass
from numbers import Integral, Real
from pathlib import Path
from typing import Mapping, Optional, Union

import numpy as np

from sans_reduction.models import Scan
from sans_reduction.models.workflow import (
    BatchConfig,
    ExperimentalConditions,
    InstrumentConfig,
    MeasurementInfo,
    SampleInfo,
)
from sans_reduction.reduction import ReductionConfig, SensitivityMap, compile_valid_pixel_mask

from .ascii_reader import read_ascii_scan
from .output_naming import build_output_stem
from .sensitivity import load_sensitivity_map
from .scan_group import (
    combine_scans,
    detector_motor_position_mm,
    resolve_scan_paths,
)
from .workflow_config_reader import (
    read_batch_config,
    read_instrument_config,
    read_sample_info,
)


_MEASUREMENT_ROLES = (
    "sample_scattering",
    "empty_cell_scattering",
    "sample_direct",
    "empty_cell_direct",
    "air_direct",
)


@dataclass(frozen=True)
class WorkflowContext:
    """Validated three-YAML documents and the compiled instrument mask."""

    instrument_config_path: Path
    batch_config_path: Path
    sample_info_path: Path
    instrument: InstrumentConfig
    batch: BatchConfig
    sample_info: SampleInfo
    valid_pixel_mask: np.ndarray
    dtz_index: int = 0
    sensitivity_map: Optional[SensitivityMap] = None


@dataclass(frozen=True)
class PreparedWorkflowMeasurement:
    """One selected measurement with resolved paths and loaded scan groups."""

    measurement_index: int
    measurement: MeasurementInfo
    experimental_conditions: ExperimentalConditions
    paths: Mapping[str, tuple[Path, ...]]
    scans: Mapping[str, Scan]
    detector_motor_position_mm: int
    output_stem: str


@dataclass(frozen=True)
class MeasurementGeometry:
    """Geometry derived from an instrument configuration and scan header."""

    detector_motor_position_mm: int
    detector_distance_mm: float
    beam_center_pixel: Optional[tuple[float, float]]


def load_workflow_context(
        instrument_config_path: Union[str, Path],
        batch_config_path: Union[str, Path],
        sample_info_path: Union[str, Path],
) -> WorkflowContext:
    """Read and cross-check the three workflow YAML documents."""

    instrument_path = Path(instrument_config_path)
    batch_path = Path(batch_config_path)
    sample_path = Path(sample_info_path)
    instrument = read_instrument_config(instrument_path)
    batch = read_batch_config(batch_path)
    sample_info = read_sample_info(sample_path)
    if batch.instrument_id != instrument.instrument_id:
        raise ValueError(
            "batch instrument_id does not match the instrument "
            "configuration."
        )
    if sample_info.instrument_id != instrument.instrument_id:
        raise ValueError(
            "sample-information instrument_id does not match the instrument "
            "configuration."
        )
    if batch.absolute_calibration.enabled:
        missing = [
            index
            for index, measurement in enumerate(sample_info.measurements)
            if measurement.air_direct_attenuator_transmission is None
        ]
        if missing:
            raise ValueError(
                "air_direct_attenuator_transmission is required for every "
                "measurement when absolute calibration is enabled; missing "
                f"measurement indices: {missing}."
            )

    valid_pixel_mask = compile_valid_pixel_mask(
        instrument.mask_definition,
        detector_shape=instrument.detector_shape,
    )
    valid_pixel_mask.setflags(write=False)
    return WorkflowContext(
        instrument_config_path=instrument_path,
        batch_config_path=batch_path,
        sample_info_path=sample_path,
        instrument=instrument,
        batch=batch,
        sample_info=sample_info,
        valid_pixel_mask=valid_pixel_mask,
        sensitivity_map=load_sensitivity_map(
            batch.apply_sensitivity, instrument.sensitivity_file, valid_pixel_mask,
        ),
    )


def prepare_workflow_measurement(
        context: WorkflowContext,
        measurement_index: int,
        *,
        roles: Optional[Sequence[str]] = None,
        scan_cache: Optional[MutableMapping[Path, Scan]] = None,
        validate_all_paths: bool = False,
) -> PreparedWorkflowMeasurement:
    """Resolve and load the scan groups needed for one measurement."""

    if not isinstance(context, WorkflowContext):
        raise TypeError("context must be a WorkflowContext.")
    if (
        isinstance(measurement_index, bool)
        or not isinstance(measurement_index, Integral)
    ):
        raise TypeError("measurement_index must be an integer.")
    if not isinstance(validate_all_paths, bool):
        raise TypeError("validate_all_paths must be a boolean.")
    index = int(measurement_index)
    measurement_count = len(context.sample_info.measurements)
    if index < 0 or index >= measurement_count:
        raise ValueError(
            "measurement_index is out of range: "
            f"{index}; sample information contains {measurement_count} "
            "measurement(s)."
        )
    selected_roles = _normalize_roles(roles)
    measurement = context.sample_info.measurements[index]
    paths = {
        role: resolve_scan_paths(
            getattr(measurement, role),
            sample_info_path=context.sample_info_path,
        )
        for role in _MEASUREMENT_ROLES
    }
    _validate_measurement_paths(
        paths,
        measurement_index=index,
        roles=(
            _MEASUREMENT_ROLES
            if validate_all_paths
            else selected_roles
        ),
    )

    cache = {} if scan_cache is None else scan_cache
    sample_scan = _read_cached_scan_group(
        paths["sample_scattering"],
        scan_id=measurement.sample_name,
        role=f"measurements[{index}].sample_scattering",
        cache=cache,
    )
    _validate_scan_shape(
        sample_scan,
        context.instrument,
        role=f"measurements[{index}].sample_scattering",
    )
    motor_position = detector_motor_position_mm(
        sample_scan,
        role=f"measurements[{index}].sample_scattering",
        index=context.dtz_index,
    )
    conditions = context.sample_info.experimental_conditions
    output_stem = build_output_stem(
        sample_name=measurement.sample_name,
        sample_aperture_diameter_mm=(
            conditions.sample_aperture_diameter_mm
        ),
        wavelength_angstrom=conditions.wavelength_angstrom,
        detector_motor_position_mm=motor_position,
    )
    sample_scan.scan_id = output_stem
    scans = {"sample_scattering": sample_scan}

    scan_ids = {
        "empty_cell_scattering": f"{output_stem}__empty_cell",
        "sample_direct": f"{output_stem}__sample_direct",
        "empty_cell_direct": f"{output_stem}__empty_cell_direct",
        "air_direct": f"{output_stem}__air_direct",
    }
    for role in selected_roles:
        if role == "sample_scattering":
            continue
        scan = _read_cached_scan_group(
            paths[role],
            scan_id=scan_ids[role],
            role=f"measurements[{index}].{role}",
            cache=cache,
        )
        _validate_scan_shape(
            scan,
            context.instrument,
            role=f"measurements[{index}].{role}",
        )
        scans[role] = scan

    empty_cell_scan = scans.get("empty_cell_scattering")
    if empty_cell_scan is not None:
        empty_cell_position = detector_motor_position_mm(
            empty_cell_scan,
            role=f"measurements[{index}].empty_cell_scattering",
            index=context.dtz_index,
        )
        if empty_cell_position != motor_position:
            raise ValueError(
                f"measurements[{index}] sample and empty-cell detector "
                "motor positions must match: "
                f"sample={motor_position} mm, "
                f"empty_cell={empty_cell_position} mm."
            )

    return PreparedWorkflowMeasurement(
        measurement_index=index,
        measurement=measurement,
        experimental_conditions=conditions,
        paths=paths,
        scans=scans,
        detector_motor_position_mm=motor_position,
        output_stem=output_stem,
    )


def resolve_measurement_geometry(
        instrument: InstrumentConfig,
        scan: Scan,
        *,
        require_beam_center: bool = True,
        dtz_index: int = 0,
) -> MeasurementGeometry:
    """Resolve detector position, distance, and optionally beam centre."""

    if not isinstance(instrument, InstrumentConfig):
        raise TypeError("instrument must be an InstrumentConfig.")
    if not isinstance(scan, Scan):
        raise TypeError("scan must be a Scan.")
    if not isinstance(require_beam_center, bool):
        raise TypeError("require_beam_center must be a boolean.")
    _validate_scan_shape(scan, instrument, role="sample scattering")
    motor_position = detector_motor_position_mm(
        scan,
        role="sample scattering",
        index=dtz_index,
    )
    beam_center = (
        instrument.beam_center_for(motor_position)
        if require_beam_center
        else None
    )
    return MeasurementGeometry(
        detector_motor_position_mm=motor_position,
        detector_distance_mm=(
            motor_position + instrument.detector_distance_offset_mm
        ),
        beam_center_pixel=beam_center,
    )


def resolve_workflow_reduction_config(
        *,
        instrument: InstrumentConfig,
        batch: BatchConfig,
        scan: Scan,
        wavelength_angstrom: Real,
        sample_thickness_mm: Real,
        sample_transmission: Optional[Real] = None,
        empty_cell_transmission: Optional[Real] = None,
        sample_transmission_relative_uncertainty: Optional[Real] = None,
        empty_cell_transmission_relative_uncertainty: Optional[Real] = None,
        dtz_index: int = 0,
) -> ReductionConfig:
    """Resolve one reduction config from the three-level workflow."""

    if not isinstance(instrument, InstrumentConfig):
        raise TypeError("instrument must be an InstrumentConfig.")
    if not isinstance(batch, BatchConfig):
        raise TypeError("batch must be a BatchConfig.")
    if not isinstance(scan, Scan):
        raise TypeError("scan must be a Scan.")
    if batch.instrument_id != instrument.instrument_id:
        raise ValueError(
            "batch instrument_id must match the instrument configuration."
        )
    geometry = resolve_measurement_geometry(instrument, scan, dtz_index=dtz_index)
    beam_center = geometry.beam_center_pixel
    if beam_center is None:
        raise RuntimeError("Resolved workflow geometry has no beam centre.")
    beam_center_x, beam_center_y = beam_center
    values = batch.reduction_values()
    values.update({
        "wavelength_angstrom": wavelength_angstrom,
        "detector_distance_mm": geometry.detector_distance_mm,
        "beam_center_x_pixel": beam_center_x,
        "beam_center_y_pixel": beam_center_y,
        "pixel_size_x_mm": instrument.pixel_size_x_mm,
        "pixel_size_y_mm": instrument.pixel_size_y_mm,
        "sample_transmission": sample_transmission,
        "empty_cell_transmission": empty_cell_transmission,
        "sample_transmission_relative_uncertainty": (
            sample_transmission_relative_uncertainty
        ),
        "empty_cell_transmission_relative_uncertainty": (
            empty_cell_transmission_relative_uncertainty
        ),
        "sample_thickness_mm": sample_thickness_mm,
    })
    try:
        return ReductionConfig(**values)
    except (TypeError, ValueError) as error:
        raise type(error)(
            f"Invalid resolved workflow reduction configuration: {error}"
        ) from error


def _normalize_roles(
        roles: Optional[Sequence[str]],
) -> tuple[str, ...]:
    if roles is None:
        return _MEASUREMENT_ROLES
    if isinstance(roles, (str, bytes)) or not isinstance(roles, Sequence):
        raise TypeError("roles must be a sequence of measurement role names.")
    requested = tuple(roles)
    if any(not isinstance(role, str) for role in requested):
        raise TypeError("roles must contain only strings.")
    unknown = sorted(set(requested) - set(_MEASUREMENT_ROLES))
    if unknown:
        names = ", ".join(unknown)
        raise ValueError(f"Unknown measurement role(s): {names}.")
    selected = {"sample_scattering", *requested}
    return tuple(role for role in _MEASUREMENT_ROLES if role in selected)


def _validate_measurement_paths(
        paths: Mapping[str, tuple[Path, ...]],
        *,
        measurement_index: int,
        roles: Sequence[str],
) -> None:
    for role in roles:
        for path in paths[role]:
            if not path.exists():
                raise FileNotFoundError(
                    f"measurements[{measurement_index}].{role} file not "
                    f"found: {path}"
                )
            if not path.is_file():
                raise ValueError(
                    f"measurements[{measurement_index}].{role} path is not "
                    f"a file: {path}"
                )


def _read_cached_scan_group(
        paths: tuple[Path, ...],
        *,
        scan_id: str,
        role: str,
        cache: MutableMapping[Path, Scan],
) -> Scan:
    scans = []
    for path in paths:
        cache_key = path.resolve()
        if cache_key not in cache:
            cache[cache_key] = read_ascii_scan(path)
        scans.append(cache[cache_key])
    return combine_scans(scans, scan_id=scan_id, role=role)


def _validate_scan_shape(
        scan: Scan,
        instrument: InstrumentConfig,
        *,
        role: str,
) -> None:
    if scan.detector_shape != instrument.detector_shape:
        raise ValueError(
            f"{role} detector shape does not match the instrument "
            f"configuration: scan={scan.detector_shape}, "
            f"instrument={instrument.detector_shape}."
        )


__all__ = [
    "MeasurementGeometry",
    "PreparedWorkflowMeasurement",
    "WorkflowContext",
    "load_workflow_context",
    "prepare_workflow_measurement",
    "resolve_measurement_geometry",
    "resolve_workflow_reduction_config",
]
