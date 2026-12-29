"""Write the three workflow YAML documents back to disk.

The writer reproduces the schema accepted by ``workflow_config_reader``; in
particular ``q_min_inv_angstrom`` and ``q_max_inv_angstrom`` use the literal
``auto`` instead of ``null``, and the transmission parameters stay in their
nested ``transmission`` mapping.
"""

from pathlib import Path
from typing import Any, Optional, Union

import yaml

from sans_reduction.models.workflow import (
    AbsoluteCalibrationConfig,
    BatchConfig,
    ExperimentalConditions,
    InstrumentConfig,
    MaskDefinition,
    MeasurementInfo,
    PositionCalibration,
    SampleInfo,
    ScanReference,
)


_AUTO = "auto"
_SCAN_ROLES = (
    "sample_scattering",
    "empty_cell_scattering",
    "sample_direct",
    "empty_cell_direct",
    "air_direct",
)


def write_instrument_config(
        config: InstrumentConfig,
        path: Union[str, Path],
        *,
        overwrite: bool = False,
) -> Path:
    """Write one instrument configuration YAML document."""

    _require(config, InstrumentConfig, "config")
    document = _instrument_document(config)
    if config.sensitivity_file is not None:
        document["detector"]["sensitivity_file"] = _relative_posix(
            Path(path).parent, Path(config.sensitivity_file),
        )
    return _write_document(document, path, overwrite=overwrite)


def write_batch_config(
        config: BatchConfig,
        path: Union[str, Path],
        *,
        overwrite: bool = False,
) -> Path:
    """Write one batch configuration YAML document."""

    _require(config, BatchConfig, "config")
    document = _batch_document(config)
    return _write_document(document, path, overwrite=overwrite)


def write_sample_info(
        config: SampleInfo,
        path: Union[str, Path],
        *,
        overwrite: bool = False,
        base_directory: Optional[Union[str, Path]] = None,
        scan_base_directory: Optional[Union[str, Path]] = None,
) -> Path:
    """Write one sample-information YAML document.

    ``scan_base_directory`` is the directory that relative scan references in
    ``config`` are currently interpreted against; it is normally the location
    of the sample-information document that was read.  When given, those
    references are resolved before writing, so the document stays valid after
    it is moved to another directory.

    ``base_directory`` is the directory the new document will live in.  Scan
    references that resolve inside it are written as relative paths, matching
    how ``resolve_scan_paths`` interprets them; others stay absolute.
    """

    _require(config, SampleInfo, "config")
    destination = Path(path)
    base = None if base_directory is None else Path(base_directory)
    current_scan_base = (
        None if scan_base_directory is None else Path(scan_base_directory)
    )
    document = _sample_info_document(
        config,
        base=base,
        scan_base=current_scan_base,
    )
    return _write_document(document, destination, overwrite=overwrite)


def _instrument_document(config: InstrumentConfig) -> dict[str, Any]:
    return {
        "schema_version": config.schema_version,
        "instrument_id": config.instrument_id,
        "detector": {
            "shape": list(config.detector_shape),
            "pixel_size_mm": [
                config.pixel_size_x_mm,
                config.pixel_size_y_mm,
            ],
            "detector_distance_offset_mm": (
                config.detector_distance_offset_mm
            ),
            "mask": {
                "regions": _mask_regions(config.mask_definition),
            },
        },
        "position_calibrations": [
            _position_calibration(item)
            for item in config.position_calibrations
        ],
    }


def _mask_regions(definition: MaskDefinition) -> list[dict[str, Any]]:
    return [region.to_dict() for region in definition.regions]


def _position_calibration(item: PositionCalibration) -> dict[str, Any]:
    return {
        "detector_motor_position_mm": item.detector_motor_position_mm,
        "beam_center_pixel": list(item.beam_center_pixel),
    }


def _batch_document(config: BatchConfig) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": config.schema_version,
        "instrument_id": config.instrument_id,
        "normalization_mode": config.normalization_mode,
        "q_binning": config.q_binning,
        "q_bin_count": config.q_bin_count,
        "q_min_inv_angstrom": _optional_auto(config.q_min_inv_angstrom),
        "q_max_inv_angstrom": _optional_auto(config.q_max_inv_angstrom),
        "auto_mask_beamstop": config.auto_mask_beamstop,
        "subtract_blocked_beam": config.subtract_blocked_beam,
        "subtract_dark_current": config.subtract_dark_current,
        "apply_sensitivity": config.apply_sensitivity,
        "apply_transmission": config.apply_transmission,
        "subtract_empty_cell": config.subtract_empty_cell,
        "apply_thickness": config.apply_thickness,
        "absolute_calibration": _absolute_calibration(
            config.absolute_calibration
        ),
        "transmission": {
            "threshold_ratio": config.transmission_threshold_ratio,
            "morphology_size": config.transmission_morphology_size,
            "smoothing_sigma_pixels": (
                config.transmission_smoothing_sigma_pixels
            ),
            "roi_dilation_iterations": (
                config.transmission_roi_dilation_iterations
            ),
        },
    }
    return document


def _absolute_calibration(
        config: AbsoluteCalibrationConfig,
) -> dict[str, Any]:
    return {
        "enabled": config.enabled,
        "threshold_ratio": config.threshold_ratio,
        "morphology_size": config.morphology_size,
        "smoothing_sigma_pixels": config.smoothing_sigma_pixels,
        "roi_dilation_iterations": config.roi_dilation_iterations,
    }


def _sample_info_document(
        config: SampleInfo,
        *,
        base: Optional[Path],
        scan_base: Optional[Path] = None,
) -> dict[str, Any]:
    return {
        "schema_version": config.schema_version,
        "instrument_id": config.instrument_id,
        "experimental_conditions": _conditions(
            config.experimental_conditions
        ),
        "measurements": [
            _measurement(item, base=base, scan_base=scan_base)
            for item in config.measurements
        ],
    }


def _conditions(conditions: ExperimentalConditions) -> dict[str, Any]:
    return {
        "sample_aperture_diameter_mm": (
            conditions.sample_aperture_diameter_mm
        ),
        "wavelength_angstrom": conditions.wavelength_angstrom,
    }


def _measurement(
        measurement: MeasurementInfo,
        *,
        base: Optional[Path],
        scan_base: Optional[Path] = None,
) -> dict[str, Any]:
    document: dict[str, Any] = {
        "sample_name": measurement.sample_name,
        "sample_thickness_mm": measurement.sample_thickness_mm,
    }
    for role in _SCAN_ROLES:
        document[role] = [
            _scan_reference(item, base=base, scan_base=scan_base)
            for item in getattr(measurement, role)
        ]
    document["air_direct_attenuator_transmission"] = (
        measurement.air_direct_attenuator_transmission
    )
    document["air_direct_attenuator_relative_standard_uncertainty"] = (
        measurement.air_direct_attenuator_relative_standard_uncertainty
    )
    return document


def _scan_reference(
        reference: ScanReference,
        *,
        base: Optional[Path],
        scan_base: Optional[Path] = None,
) -> Any:
    if isinstance(reference, int):
        return reference
    text = reference
    if scan_base is not None:
        candidate = Path(text)
        if not candidate.is_absolute():
            candidate = scan_base / candidate
        text = str(candidate.resolve())
    if base is None:
        return text
    return _relative_posix(base, Path(text))


def _relative_posix(base: Path, target: Path) -> str:
    """Return ``target`` relative to ``base`` using forward slashes.

    ``Path.relative_to`` only expresses descendants; a scan file that lives in
    a sibling directory of the document has to be reached through ``..``, so
    the common prefix is computed explicitly.  Paths on another drive stay
    absolute.
    """

    try:
        base_parts = base.resolve().parts
        target_parts = target.resolve().parts
    except OSError:
        return target.as_posix()
    if base_parts[:1] != target_parts[:1]:
        return target.as_posix()
    common = 0
    for left, right in zip(base_parts, target_parts):
        if left != right:
            break
        common += 1
    if common == 1 and len(target_parts) == 1:
        return target.as_posix()
    parts = [".." for _ in base_parts[common:]]
    parts.extend(target_parts[common:])
    if not parts:
        return "."
    return "/".join(parts)


def _optional_auto(value: Optional[float]) -> Any:
    return _AUTO if value is None else value


def _write_document(
        document: dict[str, Any],
        path: Union[str, Path],
        *,
        overwrite: bool,
) -> Path:
    destination = Path(path)
    if destination.exists() and not overwrite:
        raise FileExistsError(
            f"Configuration file already exists: {destination}"
        )
    if destination.parent and not destination.parent.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(
        document,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    destination.write_text(text, encoding="utf-8")
    return destination


def _require(value: Any, expected: type, name: str) -> None:
    if not isinstance(value, expected):
        raise TypeError(f"{name} must be a {expected.__name__}.")


__all__ = [
    "write_batch_config",
    "write_instrument_config",
    "write_sample_info",
]
