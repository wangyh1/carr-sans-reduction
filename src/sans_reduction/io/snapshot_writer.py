"""Write the complete developer reduction snapshot as HDF5."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import tempfile
from typing import Any, Optional, Union

import h5py
import numpy as np

from sans_reduction import __version__
from sans_reduction.reduction import (
    MaskDefinition,
    ReductionResult,
    ScanSnapshot,
    compile_valid_pixel_mask,
)


logger = logging.getLogger(__name__)

REDUCTION_SNAPSHOT_FORMAT_VERSION = 13
_UTF8 = h5py.string_dtype(encoding="utf-8")


def write_reduction_snapshot(
        result: ReductionResult,
        output_path: Union[str, Path],
        *,
        raw_input_path: Optional[Union[str, Path]] = None,
        empty_cell_input_path: Optional[Union[str, Path]] = None,
        config_path: Optional[Union[str, Path]] = None,
        mask_input_path: Optional[Union[str, Path]] = None,
        mask_definition: Optional[MaskDefinition] = None,
        resolved_mask_mapping: Optional[Mapping[str, Any]] = None,
        source_document_groups: Optional[
            Mapping[str, Sequence[Union[str, Path]]]
        ] = None,
        command_line: Optional[Sequence[str]] = None,
        overwrite: bool = False,
        expected_source_hashes: Optional[Mapping[str, str]] = None,
) -> None:
    """Persist raw inputs, resolved state, intermediates, and final I(q)."""

    if not isinstance(result, ReductionResult):
        raise TypeError("result must be a ReductionResult object.")
    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be a boolean.")
    if (
        mask_definition is not None
        and not isinstance(mask_definition, MaskDefinition)
    ):
        raise TypeError(
            "mask_definition must be a MaskDefinition object or None."
        )
    if mask_definition is not None:
        compiled_mask = compile_valid_pixel_mask(
            mask_definition,
            detector_shape=result.configured_valid_pixel_mask.shape,
        )
        if not np.array_equal(
            compiled_mask,
            result.configured_valid_pixel_mask,
        ):
            raise ValueError(
                "mask_definition does not match "
                "result.configured_valid_pixel_mask."
            )
    if (
        resolved_mask_mapping is not None
        and not isinstance(resolved_mask_mapping, Mapping)
    ):
        raise TypeError("resolved_mask_mapping must be a mapping or None.")
    normalized_document_groups = _as_source_document_groups(
        source_document_groups
    )
    if command_line is not None and (
        isinstance(command_line, (str, bytes))
        or not isinstance(command_line, Sequence)
        or any(not isinstance(item, str) for item in command_line)
    ):
        raise TypeError("command_line must be a sequence of strings or None.")

    path = _as_hdf5_path(output_path)
    _validate_destination(path, overwrite)
    source_paths = {
        "raw_scan": _as_optional_file(
            raw_input_path,
            "raw_input_path"
        ),
        "empty_cell_scan": _as_optional_file(
            empty_cell_input_path,
            "empty_cell_input_path",
        ),
        "configuration": _as_optional_file(
            config_path,
            "config_path",
        ),
        "mask": _as_optional_file(
            mask_input_path,
            "mask_input_path",
        ),
    }

    logger.debug(
        "Writing reduction snapshot: path=%s overwrite=%s",
        path,
        overwrite,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.",
        suffix=".h5",
        dir=path.parent,
    )
    os.close(file_descriptor)
    temporary_path = Path(temporary_name)
    try:
        with h5py.File(temporary_path, "w") as archive:
            _write_snapshot(
                archive,
                result,
                source_paths=source_paths,
                mask_definition=mask_definition,
                resolved_mask_mapping=resolved_mask_mapping,
                source_document_groups=normalized_document_groups,
                command_line=command_line,
                expected_source_hashes=expected_source_hashes,
            )
            archive.flush()
        os.replace(temporary_path, path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise
    logger.debug("Reduction snapshot written: path=%s", path)


def _write_snapshot(
        archive: h5py.File,
        result: ReductionResult,
        *,
        source_paths: Mapping[str, Optional[Path]],
        mask_definition: Optional[MaskDefinition],
        resolved_mask_mapping: Optional[Mapping[str, Any]],
        source_document_groups: Mapping[str, tuple[Path, ...]],
        command_line: Optional[Sequence[str]],
        expected_source_hashes=None,
) -> None:
    """Populate one already-open HDF5 archive."""

    archive.attrs["format"] = "carr-sans-reduction-snapshot"
    archive.attrs["format_version"] = REDUCTION_SNAPSHOT_FORMAT_VERSION
    archive.attrs["sample_scan_id"] = result.sample_scan.scan_id
    archive.attrs["title"] = result.title
    archive.attrs["reduction_completed_at"] = (
        result.completed_at.isoformat(timespec="seconds")
    )

    inputs = archive.create_group("inputs", track_order=True)
    _write_scan_group(
        inputs.create_group("sample_scattering", track_order=True),
        result.sample_scan,
        role="sample_scattering",
    )
    _write_reference_group(
        inputs.create_group("empty_cell_scattering", track_order=True),
        result.empty_cell_scan,
        role="background_empty_cell_scattering",
        subtraction_status=(
            "applied"
            if result.empty_cell_scan is not None
            else "not_requested"
        ),
    )
    _write_reference_group(
        inputs.create_group("blocked_beam", track_order=True),
        result.blocked_beam_scan,
        role="blocked_beam",
        subtraction_status="not_implemented",
    )

    documents = inputs.create_group("source_documents", track_order=True)
    for name, source_path in source_paths.items():
        _write_source_document(documents, name, source_path, expected_source_hashes)
    groups = documents.create_group("groups", track_order=True)
    sensitivity = result.sensitivity_correction
    if sensitivity is not None:
        calibration = sensitivity.sensitivity_map
        if calibration.source_file is not None:
            _write_source_document(
                groups.create_group("sensitivity", track_order=True),
                "0000",
                Path(calibration.source_file),
                {calibration.source_file: calibration.source_sha256},
            )
    for role, paths in source_document_groups.items():
        role_group = groups.create_group(role, track_order=True)
        for index, source_path in enumerate(paths):
            _write_source_document(
                role_group,
                f"{index:04d}",
                source_path,
                expected_source_hashes,
            )

    configuration = archive.create_group(
        "configuration", track_order=True
    )
    _write_json_dataset(
        configuration,
        "resolved_reduction_config_json",
        asdict(result.config),
    )
    _write_json_dataset(
        configuration,
        "resolved_mask_definition_json",
        (
            (
                None
                if mask_definition is None
                else mask_definition.to_dict()
            )
            if resolved_mask_mapping is None
            else resolved_mask_mapping
        ),
    )

    intermediate = archive.create_group("intermediate", track_order=True)
    _write_array(intermediate, "raw_counts", result.raw_counts)
    _write_array(intermediate, "raw_variance", result.raw_variance)
    if sensitivity is not None:
        _write_array(intermediate, "sensitivity_coefficients", calibration.coefficients)
        intermediate["sensitivity_coefficients"].attrs["semantics"] = (
            "multipliers_y_x_nan_excluded"
        )
        _write_array(intermediate, "sensitivity_valid_pixel_mask", calibration.valid_pixel_mask)
        intermediate["sensitivity_valid_pixel_mask"].attrs["semantics"] = "true_is_valid"
        _write_json_dataset(intermediate, "sensitivity_correction_json", calibration.to_metadata())
        for prefix, stage in (("", sensitivity), ("empty_cell_", result.empty_cell_sensitivity_correction)):
            if stage is not None:
                name = prefix + "sensitivity_corrected_"
                _write_array(intermediate, name + "intensity", stage.intensity)
                intermediate[name + "intensity"].attrs["unit"] = stage.intensity_unit
                _write_array(intermediate, name + "variance", stage.variance)
                intermediate[name + "variance"].attrs["unit"] = f"{stage.intensity_unit}^2"
    _write_array(
        intermediate,
        "normalized_intensity",
        result.normalization.intensity,
    )
    _write_array(
        intermediate,
        "normalized_variance",
        result.normalization.variance,
    )
    _write_array(
        intermediate,
        "solid_angle_sr",
        result.solid_angle_correction.solid_angle_sr,
    )
    intermediate["solid_angle_sr"].attrs["unit"] = "sr"
    _write_array(
        intermediate,
        "relative_solid_angle_correction_factor",
        result.solid_angle_correction.relative_correction_factor,
    )
    intermediate[
        "relative_solid_angle_correction_factor"
    ].attrs["unit"] = "1"
    _write_array(
        intermediate,
        "solid_angle_corrected_intensity",
        result.solid_angle_correction.intensity,
    )
    intermediate["solid_angle_corrected_intensity"].attrs["unit"] = (
        result.solid_angle_correction.intensity_unit
    )
    _write_array(
        intermediate,
        "solid_angle_corrected_variance",
        result.solid_angle_correction.variance,
    )
    intermediate["solid_angle_corrected_variance"].attrs["unit"] = (
        f"{result.solid_angle_correction.intensity_unit}^2"
    )
    _write_json_dataset(
        intermediate,
        "solid_angle_correction_json",
        {
            "status": "always_applied",
            "mode": "relative_to_beam_axis",
            "operation": (
                "detector_intensity_multiplied_by_reference_to_"
                "pixel_solid_angle_ratio"
            ),
            "geometry_model": "flat_rectangular_detector",
            "pixel_approximation": "pixel_center_differential_area",
            "solid_angle_formula": (
                "A*L/(L^2+x^2+y^2)^(3/2)"
            ),
            "reference_solid_angle_formula": "A/L^2",
            "relative_correction_formula": (
                "Omega_reference/Omega_pixel="
                "(L^2+x^2+y^2)^(3/2)/L^3"
            ),
            "solid_angle_unit": "sr",
            "reference_solid_angle_sr": (
                result.solid_angle_correction.reference_solid_angle_sr
            ),
            "relative_correction_factor_unit": "1",
            "input_intensity_unit": (
                result.solid_angle_correction.input_intensity_unit
            ),
            "output_intensity_unit": (
                result.solid_angle_correction.intensity_unit
            ),
            "variance_model": (
                "input_variance_multiplied_by_relative_"
                "correction_factor_squared"
            ),
        },
    )
    if result.transmission_correction is not None:
        _write_array(
            intermediate,
            "transmission_corrected_intensity",
            result.transmission_correction.intensity,
        )
        _write_array(
            intermediate,
            "transmission_corrected_variance",
            result.transmission_correction.variance,
        )
        _write_json_dataset(
            intermediate,
            "transmission_correction_json",
            {
                "transmission": (
                    result.transmission_correction.transmission
                ),
                "correction_factor": (
                    result.transmission_correction.correction_factor
                ),
                "correction_factor_min": (
                    result.transmission_correction.correction_factor_min
                ),
                "correction_factor_max": (
                    result.transmission_correction.correction_factor_max
                ),
                "exponent_model": (
                    "flat_sample_perpendicular_beam_"
                    "(1_plus_sec_2theta)_over_2"
                ),
                "exponent_min": float(
                    np.min(result.transmission_correction.exponent_map)
                ),
                "exponent_max": float(
                    np.max(result.transmission_correction.exponent_map)
                ),
                "relative_scale_uncertainty": (
                    result.transmission_correction
                    .relative_scale_uncertainty
                ),
                "transmission_uncertainty_model": (
                    "independent_part_propagated_as_correlated_scale_"
                    "component"
                ),
            },
        )
    if result.empty_cell_normalization is not None:
        _write_array(
            intermediate,
            "empty_cell_normalized_intensity",
            result.empty_cell_normalization.intensity,
        )
        _write_array(
            intermediate,
            "empty_cell_normalized_variance",
            result.empty_cell_normalization.variance,
        )
        _write_json_dataset(
            intermediate,
            "empty_cell_normalization_json",
            {
                "mode": result.empty_cell_normalization.mode,
                "scale_factor": (
                    result.empty_cell_normalization.scale_factor
                ),
                "reference_value": (
                    result.empty_cell_normalization.reference_value
                ),
                "reference_target": (
                    result.empty_cell_normalization.reference_target
                ),
                "intensity_unit": (
                    result.empty_cell_normalization.intensity_unit
                ),
                "relative_scale_uncertainty": (
                    result.empty_cell_normalization
                    .relative_scale_uncertainty
                ),
            },
        )
        _write_array(
            intermediate,
            "empty_cell_solid_angle_corrected_intensity",
            result.empty_cell_solid_angle_correction.intensity,
        )
        intermediate[
            "empty_cell_solid_angle_corrected_intensity"
        ].attrs["unit"] = (
            result.empty_cell_solid_angle_correction.intensity_unit
        )
        _write_array(
            intermediate,
            "empty_cell_solid_angle_corrected_variance",
            result.empty_cell_solid_angle_correction.variance,
        )
        intermediate[
            "empty_cell_solid_angle_corrected_variance"
        ].attrs["unit"] = (
            f"{result.empty_cell_solid_angle_correction.intensity_unit}^2"
        )
    if result.empty_cell_transmission_correction is not None:
        _write_array(
            intermediate,
            "empty_cell_transmission_corrected_intensity",
            result.empty_cell_transmission_correction.intensity,
        )
        _write_array(
            intermediate,
            "empty_cell_transmission_corrected_variance",
            result.empty_cell_transmission_correction.variance,
        )
        _write_json_dataset(
            intermediate,
            "empty_cell_transmission_correction_json",
            {
                "transmission": (
                    result.empty_cell_transmission_correction.transmission
                ),
                "correction_factor": (
                    result.empty_cell_transmission_correction
                    .correction_factor
                ),
                "correction_factor_min": (
                    result.empty_cell_transmission_correction
                    .correction_factor_min
                ),
                "correction_factor_max": (
                    result.empty_cell_transmission_correction
                    .correction_factor_max
                ),
                "relative_scale_uncertainty": (
                    result.empty_cell_transmission_correction
                    .relative_scale_uncertainty
                ),
                "transmission_uncertainty_model": (
                    "independent_part_propagated_as_correlated_scale_"
                    "component"
                ),
            },
        )
    if result.thickness_correction is not None:
        _write_array(
            intermediate,
            "thickness_normalized_intensity",
            result.thickness_correction.intensity,
        )
        intermediate["thickness_normalized_intensity"].attrs["unit"] = (
            result.thickness_correction.intensity_unit
        )
        _write_array(
            intermediate,
            "thickness_normalized_variance",
            result.thickness_correction.variance,
        )
        intermediate["thickness_normalized_variance"].attrs["unit"] = (
            f"{result.thickness_correction.intensity_unit}^2"
        )
        _write_json_dataset(
            intermediate,
            "thickness_correction_json",
            {
                "sample_thickness_mm": (
                    result.thickness_correction.sample_thickness_mm
                ),
                "correction_factor_per_mm": (
                    result.thickness_correction.correction_factor_per_mm
                ),
                "input_intensity_unit": (
                    result.thickness_correction.input_intensity_unit
                ),
                "output_intensity_unit": (
                    result.thickness_correction.intensity_unit
                ),
                "variance_model": (
                    "input_variance_divided_by_"
                    "sample_thickness_mm_squared"
                ),
            },
        )
    if result.absolute_calibration is not None:
        _write_array(
            intermediate,
            "absolute_calibrated_intensity",
            result.absolute_calibration.intensity,
        )
        intermediate["absolute_calibrated_intensity"].attrs["unit"] = (
            result.absolute_calibration.intensity_unit
        )
        _write_array(
            intermediate,
            "absolute_calibrated_variance",
            result.absolute_calibration.variance,
        )
        intermediate["absolute_calibrated_variance"].attrs["unit"] = (
            f"{result.absolute_calibration.intensity_unit}^2"
        )
        _write_array(
            intermediate,
            "absolute_calibration_roi_mask",
            result.absolute_calibration.calibration.roi_mask,
        )
        intermediate["absolute_calibration_roi_mask"].attrs["semantics"] = (
            "true_is_integrated"
        )
        _write_json_dataset(
            intermediate,
            "absolute_calibration_json",
            result.absolute_calibration.to_metadata(),
        )
    _write_array(
        intermediate,
        "reduced_intensity",
        result.reduced_intensity,
    )
    _write_array(
        intermediate,
        "reduced_variance",
        result.reduced_variance,
    )
    _write_array(
        intermediate,
        "configured_valid_pixel_mask",
        result.configured_valid_pixel_mask,
    )
    intermediate["configured_valid_pixel_mask"].attrs["semantics"] = (
        "true_is_valid"
    )
    beamstop_mask = (
        np.zeros(
            result.configured_valid_pixel_mask.shape,
            dtype=np.bool_,
        )
        if result.beamstop_detection is None
        else result.beamstop_detection.beamstop_mask
    )
    _write_array(
        intermediate,
        "beamstop_shadow_mask",
        beamstop_mask,
    )
    intermediate["beamstop_shadow_mask"].attrs["semantics"] = (
        "true_is_beamstop_shadow"
    )
    _write_json_dataset(
        intermediate,
        "beamstop_detection_json",
        (
            None
            if result.beamstop_detection is None
            else result.beamstop_detection.to_metadata()
        ),
    )
    _write_array(
        intermediate,
        "valid_pixel_mask",
        result.valid_pixel_mask,
    )
    intermediate["valid_pixel_mask"].attrs["semantics"] = "true_is_valid"
    _write_array(intermediate, "q_map", result.q_map)
    _write_array(intermediate, "q_bin_edges", result.q_bin_edges)
    _write_json_dataset(
        intermediate,
        "normalization_json",
        {
            "mode": result.normalization.mode,
            "scale_factor": result.normalization.scale_factor,
            "reference_value": result.normalization.reference_value,
            "reference_target": result.normalization.reference_target,
            "intensity_unit": result.normalization.intensity_unit,
            "relative_scale_uncertainty": (
                result.normalization.relative_scale_uncertainty
            ),
        },
    )
    _write_json_dataset(
        intermediate,
        "resolved_q_range_json",
        asdict(result.q_range),
    )

    curve_group = archive.create_group("result", track_order=True)
    _write_array(curve_group, "q", result.iq_curve.q)
    _write_array(curve_group, "intensity", result.iq_curve.intensity)
    _write_array(
        curve_group, "uncertainty", result.iq_curve.uncertainty
    )
    _write_array(curve_group, "n_pixels", result.iq_curve.n_pixels)
    curve_group.attrs["q_unit"] = result.iq_curve.q_unit
    curve_group.attrs["intensity_unit"] = result.iq_curve.intensity_unit
    _write_json_dataset(
        curve_group,
        "curve_metadata_json",
        result.iq_curve.metadata,
    )

    provenance = archive.create_group("provenance", track_order=True)
    _write_json_dataset(
        provenance,
        "reduction_provenance_json",
        result.provenance,
    )
    _write_json_dataset(
        provenance,
        "software_versions_json",
        {
            "carr_sans_reduction": _package_version(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "h5py": h5py.__version__,
            "hdf5": h5py.version.hdf5_version,
        },
    )
    _write_text_dataset(
        provenance,
        "command_line_json",
        json.dumps(
            [] if command_line is None else list(command_line),
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    )


def _write_scan_group(
        group: h5py.Group,
        scan: ScanSnapshot,
        *,
        role: str,
) -> None:
    """Write one detached scan and its complete detector matrix."""

    group.attrs["role"] = role
    group.attrs["provided"] = True
    _write_json_dataset(
        group,
        "scan_metadata_json",
        {
            "scan_id": scan.scan_id,
            "source_file": scan.source_file,
            "end_time": scan.end_time,
            "motor_positions": scan.motor_positions,
            "count_time": scan.count_time,
            "monitor_counts": scan.monitor_counts,
            "parameters": scan.parameters,
            "processing_info": scan.processing_info,
        },
    )
    _write_array(group, "detector_data", scan.detector_data)


def _write_reference_group(
        group: h5py.Group,
        scan: Optional[ScanSnapshot],
        *,
        role: str,
        subtraction_status: str,
) -> None:
    """Record reference-input state without hiding missing science."""

    group.attrs["role"] = role
    group.attrs["subtraction_status"] = subtraction_status
    group.attrs["provided"] = scan is not None
    if scan is not None:
        _write_scan_group(group, scan, role=role)


def _write_source_document(
        group: h5py.Group,
        name: str,
        path: Optional[Path],
        expected_source_hashes=None,
) -> None:
    """Archive one exact UTF-8 source file plus its identity."""

    item = group.create_group(name, track_order=True)
    item.attrs["provided"] = path is not None
    if path is None:
        return
    content = path.read_bytes()
    if expected_source_hashes is not None:
        expected = expected_source_hashes.get(str(path.resolve()))
        if expected is None or hashlib.sha256(content).hexdigest() != expected:
            raise ValueError(f"Source changed since task preparation: {path}")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"Source document is not UTF-8: {path}") from error
    item.attrs["path"] = str(path.resolve())
    item.attrs["sha256"] = hashlib.sha256(content).hexdigest()
    item.attrs["size_bytes"] = len(content)
    _write_text_dataset(item, "text", text)


def _write_array(group: h5py.Group, name: str, values: np.ndarray) -> None:
    """Write a numeric array with integrity and compression filters."""

    group.create_dataset(
        name,
        data=np.asarray(values),
        compression="gzip",
        shuffle=True,
        fletcher32=True,
    )


def _write_json_dataset(
        group: h5py.Group,
        name: str,
        value: Any,
) -> None:
    """Store deterministic strict JSON in a UTF-8 scalar dataset."""

    text = json.dumps(
        _jsonable(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    _write_text_dataset(group, name, text)


def _write_text_dataset(group: h5py.Group, name: str, text: str) -> None:
    group.create_dataset(name, data=text, dtype=_UTF8)


def _jsonable(value: Any) -> Any:
    """Convert common immutable project values to plain JSON values."""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    if is_dataclass(value) and not isinstance(value, type):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    raise TypeError(
        f"Value of type {type(value).__name__} is not JSON serializable."
    )


def _as_hdf5_path(output_path: Union[str, Path]) -> Path:
    try:
        path = Path(output_path)
    except TypeError as error:
        raise TypeError(
            "output_path must be a string or pathlib.Path."
        ) from error
    if not path.name:
        raise ValueError("output_path must identify a file.")
    if path.suffix.casefold() not in {".h5", ".hdf5"}:
        raise ValueError("snapshot output_path must use .h5 or .hdf5.")
    return path


def _as_optional_file(
        value: Optional[Union[str, Path]],
        name: str,
) -> Optional[Path]:
    if value is None:
        return None
    try:
        path = Path(value)
    except TypeError as error:
        raise TypeError(f"{name} must be a path or None.") from error
    if not path.exists():
        raise FileNotFoundError(f"Source document not found: {path}")
    if not path.is_file():
        raise ValueError(f"Source document path is not a file: {path}")
    return path


def _as_source_document_groups(
        value: Optional[
            Mapping[str, Sequence[Union[str, Path]]]
        ],
) -> dict[str, tuple[Path, ...]]:
    """Validate optional role-grouped source documents."""

    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError(
            "source_document_groups must be a mapping or None."
        )
    result = {}
    for role, paths in value.items():
        if not isinstance(role, str) or not role:
            raise ValueError(
                "source document group names must be non-empty strings."
            )
        if "/" in role:
            raise ValueError(
                "source document group names must not contain '/'."
            )
        if (
            isinstance(paths, (str, bytes))
            or not isinstance(paths, Sequence)
        ):
            raise TypeError(
                f"source document group {role!r} must be a sequence."
            )
        resolved = tuple(
            _as_optional_file(path, f"source_document_groups[{role!r}]")
            for path in paths
        )
        if any(path is None for path in resolved):
            raise TypeError(
                f"source document group {role!r} must not contain None."
            )
        result[role] = resolved
    return result


def _validate_destination(path: Path, overwrite: bool) -> None:
    if path.exists() and path.is_dir():
        raise ValueError(f"Output path is a directory: {path}")
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Output file already exists: {path}. "
            "Set overwrite=True to replace it."
        )


def _package_version() -> str:
    """Report the single package version published by the top level."""

    return __version__


__all__ = [
    "REDUCTION_SNAPSHOT_FORMAT_VERSION",
    "write_reduction_snapshot",
]
