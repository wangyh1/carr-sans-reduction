"""Command-line interface for the CARR SANS reduction workflow."""

import argparse
import logging
from pathlib import Path
import sys
from typing import Optional, Sequence

import numpy as np

from sans_reduction.calibration import (
    DEFAULT_BEAM_CENTER_SECTOR_COUNT,
    SILVER_BEHENATE_D_SPACING_ANGSTROM,
    calibrate_beam_center,
    calibrate_detector_distance_offset,
    calculate_transmission,
)
from sans_reduction.io import (
    format_beam_center_calibration,
    format_detector_distance_offset_calibration,
    format_transmission_calculation,
    load_workflow_context,
    prepare_workflow_measurement,
    resolve_measurement_geometry,
    resolve_workflow_reduction_config,
    write_beam_center_calibration,
    write_detector_distance_offset_calibration,
    write_iq_curve,
    write_reduction_snapshot,
    write_transmission_calculation,
)
from sans_reduction.logging_config import setup_logging
from sans_reduction.models.workflow import MeasurementInfo
from sans_reduction.reduction import (
    ReductionInputs,
    reduce_scan,
    resolve_absolute_calibration,
)


logger = logging.getLogger(__name__)

_EXPECTED_COMMAND_ERRORS = (
    FileNotFoundError,
    FileExistsError,
    NotImplementedError,
    TypeError,
    ValueError,
    OSError,
)


def _add_workflow_selection_arguments(
        parser: argparse.ArgumentParser,
) -> None:
    """Add the shared three-YAML measurement-selection arguments."""

    parser.add_argument(
        "--instrument-config",
        type=Path,
        required=True,
        help="Stable instrument YAML with detector geometry and mask",
    )
    parser.add_argument(
        "--batch-config",
        type=Path,
        required=True,
        help="Batch-wide normalization and subtraction settings",
    )
    parser.add_argument(
        "--sample-info",
        type=Path,
        required=True,
        help="Sample-information YAML containing calibration scan groups",
    )
    parser.add_argument(
        "--measurement-index",
        type=int,
        required=True,
        metavar="INDEX",
        help="Zero-based measurement index in the sample-information YAML",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the complete command-line argument parser."""

    parser = argparse.ArgumentParser(
        prog="sans-reduce",
        description="CARR SANS data reduction",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable DEBUG logging",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Append logs to a UTF-8 file",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )
    reduce_parser = subparsers.add_parser(
        "reduce",
        help="Reduce every measurement declared in one sample-info file",
    )
    reduce_parser.add_argument(
        "--instrument-config",
        type=Path,
        required=True,
        help="Stable instrument YAML with detector geometry and mask",
    )
    reduce_parser.add_argument(
        "--batch-config",
        type=Path,
        required=True,
        help="Batch-wide reduction-parameter YAML",
    )
    reduce_parser.add_argument(
        "--sample-info",
        type=Path,
        required=True,
        help="Sample/empty-cell/direct-beam file groups and thicknesses",
    )
    reduce_parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("output"),
        help=(
            "Output directory (default: output); snapshots are stored in "
            "its snapshots subdirectory"
        ),
    )
    reduce_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing outputs for every measurement in the batch",
    )

    center_parser = subparsers.add_parser(
        "calibrate-beam-center",
        help="Fit the beam centre from one strong diffraction ring",
    )
    _add_workflow_selection_arguments(center_parser)
    center_parser.add_argument(
        "--initial-center",
        type=float,
        nargs=2,
        metavar=("X_PIXEL", "Y_PIXEL"),
        default=None,
        help="Initial centre; defaults to the detector geometric centre",
    )
    center_parser.add_argument(
        "--ring-radius-range-mm",
        type=float,
        nargs=2,
        metavar=("MIN_MM", "MAX_MM"),
        default=None,
        help="Optional physical-radius search range for the strong ring",
    )
    center_parser.add_argument(
        "--sectors",
        type=int,
        default=DEFAULT_BEAM_CENTER_SECTOR_COUNT,
        help=(
            "Azimuthal sector count "
            f"(default: {DEFAULT_BEAM_CENTER_SECTOR_COUNT})"
        ),
    )
    center_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write a YAML report instead of printing it to stdout",
    )
    center_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing calibration YAML report",
    )

    distance_parser = subparsers.add_parser(
        "calibrate-detector-distance",
        help=(
            "Fit the sample-to-detector distance motor offset from "
            "silver-behenate rings"
        ),
    )
    _add_workflow_selection_arguments(distance_parser)
    distance_parser.add_argument(
        "--d-spacing",
        type=float,
        default=SILVER_BEHENATE_D_SPACING_ANGSTROM,
        metavar="ANGSTROM",
        help=(
            "Reference d-spacing in angstrom "
            f"(default: {SILVER_BEHENATE_D_SPACING_ANGSTROM})"
        ),
    )
    distance_parser.add_argument(
        "--ring-order",
        type=int,
        default=1,
        metavar="N",
        help="Reference diffraction-ring order (default: 1)",
    )
    distance_parser.add_argument(
        "--ring-radius-range-mm",
        type=float,
        nargs=2,
        metavar=("MIN_MM", "MAX_MM"),
        default=None,
        help="Optional physical-radius search range for the reference ring",
    )
    distance_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write a YAML report instead of printing it to stdout",
    )
    distance_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing calibration YAML report",
    )

    transmission_parser = subparsers.add_parser(
        "calculate-transmission",
        help=(
            "Calculate sample or empty-cell transmission selected from "
            "the three-level YAML workflow"
        ),
    )
    _add_workflow_selection_arguments(transmission_parser)
    transmission_parser.add_argument(
        "--target",
        choices=("sample", "empty-cell"),
        required=True,
        help=(
            "Transmission target: sample_direct or empty_cell_direct"
        ),
    )
    transmission_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write a YAML report instead of printing it to stdout",
    )
    transmission_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing transmission YAML report",
    )
    return parser


def reduce_command(args: argparse.Namespace) -> None:
    """Reduce every measurement selected by the three YAML documents."""

    logger.info(
        "Batch reduction started: instrument=%s batch=%s sample_info=%s "
        "output_dir=%s",
        args.instrument_config,
        args.batch_config,
        args.sample_info,
        args.output_dir,
    )
    context = load_workflow_context(
        args.instrument_config,
        args.batch_config,
        args.sample_info,
    )
    instrument = context.instrument
    batch = context.batch
    sample_info = context.sample_info
    mask_definition = instrument.mask_definition
    valid_pixel_mask = context.valid_pixel_mask
    valid_pixel_count = int(np.count_nonzero(valid_pixel_mask))
    logger.info(
        "Instrument configuration loaded: instrument_id=%s "
        "detector_shape=%s valid_pixels=%d masked_pixels=%d",
        instrument.instrument_id,
        instrument.detector_shape,
        valid_pixel_count,
        valid_pixel_mask.size - valid_pixel_count,
    )

    scan_cache = {}
    prepared = []
    output_stems = set()
    conditions = sample_info.experimental_conditions
    required_roles = ["sample_scattering"]
    if batch.subtract_empty_cell:
        required_roles.append("empty_cell_scattering")
    if batch.apply_transmission:
        required_roles.extend(("air_direct", "sample_direct"))
        if batch.subtract_empty_cell:
            required_roles.append("empty_cell_direct")
    elif batch.absolute_calibration.enabled:
        required_roles.append("air_direct")
    for index, measurement in enumerate(sample_info.measurements):
        workflow_measurement = prepare_workflow_measurement(
            context,
            index,
            roles=required_roles,
            scan_cache=scan_cache,
            validate_all_paths=True,
        )
        paths = workflow_measurement.paths
        sample_scan = workflow_measurement.scans["sample_scattering"]
        motor_position = (
            workflow_measurement.detector_motor_position_mm
        )
        output_stem = workflow_measurement.output_stem
        _validate_scan_id_filename(output_stem)
        if output_stem in output_stems:
            raise ValueError(
                "Multiple measurements generate the same output stem "
                f"{output_stem!r}; group repeated scans into one "
                "measurement."
            )
        output_stems.add(output_stem)
        empty_cell_scan = workflow_measurement.scans.get(
            "empty_cell_scattering"
        )

        sample_transmission_result = None
        empty_cell_transmission_result = None
        if batch.apply_transmission:
            air_direct_scan = workflow_measurement.scans["air_direct"]
            sample_direct_scan = workflow_measurement.scans["sample_direct"]
            sample_transmission_result = calculate_transmission(
                air_direct_scan,
                sample_direct_scan,
                normalization_mode=batch.normalization_mode,
                valid_pixel_mask=valid_pixel_mask,
                threshold_ratio=batch.transmission_threshold_ratio,
                morphology_size=batch.transmission_morphology_size,
                smoothing_sigma_pixels=(
                    batch.transmission_smoothing_sigma_pixels
                ),
                roi_dilation_iterations=(
                    batch.transmission_roi_dilation_iterations
                ),
            )
            if batch.subtract_empty_cell:
                empty_cell_direct_scan = workflow_measurement.scans[
                    "empty_cell_direct"
                ]
                empty_cell_transmission_result = calculate_transmission(
                    air_direct_scan,
                    empty_cell_direct_scan,
                    normalization_mode=batch.normalization_mode,
                    valid_pixel_mask=valid_pixel_mask,
                    threshold_ratio=batch.transmission_threshold_ratio,
                    morphology_size=batch.transmission_morphology_size,
                    smoothing_sigma_pixels=(
                        batch.transmission_smoothing_sigma_pixels
                    ),
                    roi_dilation_iterations=(
                        batch.transmission_roi_dilation_iterations
                    ),
                )

        config = resolve_workflow_reduction_config(
            instrument=instrument,
            batch=batch,
            scan=sample_scan,
            wavelength_angstrom=conditions.wavelength_angstrom,
            sample_thickness_mm=measurement.sample_thickness_mm,
            sample_transmission=(
                None
                if sample_transmission_result is None
                else sample_transmission_result.transmission
            ),
            empty_cell_transmission=(
                None
                if empty_cell_transmission_result is None
                else empty_cell_transmission_result.transmission
            ),
        )
        absolute_calibration = None
        if batch.absolute_calibration.enabled:
            calibration_config = batch.absolute_calibration
            absolute_calibration = resolve_absolute_calibration(
                workflow_measurement.scans["air_direct"],
                detector_distance_mm=config.detector_distance_mm,
                pixel_size_x_mm=config.pixel_size_x_mm,
                pixel_size_y_mm=config.pixel_size_y_mm,
                attenuator_transmission=(
                    measurement.air_direct_attenuator_transmission
                ),
                attenuator_relative_standard_uncertainty=(
                    measurement
                    .air_direct_attenuator_relative_standard_uncertainty
                ),
                normalization_mode=batch.normalization_mode,
                valid_pixel_mask=valid_pixel_mask,
                threshold_ratio=calibration_config.threshold_ratio,
                morphology_size=calibration_config.morphology_size,
                smoothing_sigma_pixels=(
                    calibration_config.smoothing_sigma_pixels
                ),
                roi_dilation_iterations=(
                    calibration_config.roi_dilation_iterations
                ),
            )
        user_output, snapshot_output = _resolve_output_paths(
            args.output_dir,
            output_stem,
        )
        _preflight_outputs(
            user_output,
            snapshot_output,
            overwrite=args.overwrite,
        )
        logger.info(
            "Measurement prepared: index=%d sample=%s "
            "detector_motor_position_mm=%d output_stem=%s",
            index,
            measurement.sample_name,
            motor_position,
            output_stem,
        )
        prepared.append({
            "measurement": measurement,
            "paths": paths,
            "sample_scan": sample_scan,
            "empty_cell_scan": empty_cell_scan,
            "motor_position": motor_position,
            "output_stem": output_stem,
            "user_output": user_output,
            "snapshot_output": snapshot_output,
            "config": config,
            "sample_transmission_result": sample_transmission_result,
            "empty_cell_transmission_result": (
                empty_cell_transmission_result
            ),
            "absolute_calibration": absolute_calibration,
        })

    completed = []
    for item in prepared:
        result = reduce_scan(
            ReductionInputs(
                sample_scattering=item["sample_scan"],
                empty_cell_scattering=item["empty_cell_scan"],
                valid_pixel_mask=valid_pixel_mask,
            ),
            item["config"],
            metadata=_build_batch_cli_metadata(
                args=args,
                instrument=instrument,
                conditions=conditions,
                measurement=item["measurement"],
                paths=item["paths"],
                motor_position=item["motor_position"],
                output_stem=item["output_stem"],
                user_output=item["user_output"],
                snapshot_output=item["snapshot_output"],
                sample_transmission_result=(
                    item["sample_transmission_result"]
                ),
                empty_cell_transmission_result=(
                    item["empty_cell_transmission_result"]
                ),
            ),
            absolute_calibration=item["absolute_calibration"],
        )
        completed.append((item, result))
        logger.info(
            "Measurement reduced: output_stem=%s q_points=%d "
            "intensity_unit=%s",
            item["output_stem"],
            len(result.iq_curve),
            result.iq_curve.intensity_unit,
        )
        if result.absolute_calibration is not None:
            logger.info(
                "Absolute calibration applied: output_stem=%s method=%s "
                "factor=%.12g incident_intensity=%.12g",
                item["output_stem"],
                result.absolute_calibration.method,
                result.absolute_calibration.scale_factor,
                result.absolute_calibration.calibration.incident_intensity,
            )

    resolved_mask_mapping = {
        "detector_shape": list(instrument.detector_shape),
        "regions": [
            region.to_dict() for region in mask_definition.regions
        ],
    }
    for item, result in completed:
        source_groups = {
            **item["paths"],
            "instrument_configuration": (args.instrument_config,),
            "batch_configuration": (args.batch_config,),
            "sample_information": (args.sample_info,),
        }
        write_reduction_snapshot(
            result,
            item["snapshot_output"],
            raw_input_path=item["paths"]["sample_scattering"][0],
            empty_cell_input_path=(
                None
                if item["empty_cell_scan"] is None
                else item["paths"]["empty_cell_scattering"][0]
            ),
            config_path=args.batch_config,
            mask_definition=mask_definition,
            resolved_mask_mapping=resolved_mask_mapping,
            source_document_groups=source_groups,
            command_line=args.command_line,
            overwrite=args.overwrite,
        )
        write_iq_curve(
            result,
            item["user_output"],
            overwrite=args.overwrite,
        )
        logger.info(
            "Measurement outputs written: iq=%s snapshot=%s",
            item["user_output"],
            item["snapshot_output"],
        )
    logger.info(
        "Batch reduction completed: measurements=%d",
        len(completed),
    )


def calibrate_beam_center_command(args: argparse.Namespace) -> None:
    """Calibrate a beam centre without changing distance configuration."""

    logger.info(
        "Beam-centre calibration started: instrument=%s batch=%s "
        "sample_info=%s measurement_index=%d",
        args.instrument_config,
        args.batch_config,
        args.sample_info,
        args.measurement_index,
    )
    context = load_workflow_context(
        args.instrument_config,
        args.batch_config,
        args.sample_info,
    )
    roles = ["sample_scattering"]
    if context.batch.subtract_empty_cell:
        roles.append("empty_cell_scattering")
    measurement = prepare_workflow_measurement(
        context,
        args.measurement_index,
        roles=roles,
    )
    scan = measurement.scans["sample_scattering"]
    empty_cell_scan = measurement.scans.get("empty_cell_scattering")
    instrument = context.instrument

    result = calibrate_beam_center(
        scan,
        pixel_size_x_mm=instrument.pixel_size_x_mm,
        pixel_size_y_mm=instrument.pixel_size_y_mm,
        empty_cell_scattering=empty_cell_scan,
        normalization_mode=context.batch.normalization_mode,
        valid_pixel_mask=context.valid_pixel_mask,
        initial_center=args.initial_center,
        sector_count=args.sectors,
        ring_radius_range_mm=args.ring_radius_range_mm,
    )
    logger.info(
        "Beam-centre calibration completed: scan_id=%s "
        "detector_motor_position_mm=%d "
        "center=(%.6f, %.6f) ring_radius_mm=%.6f "
        "fit_rmse_mm=%.6f sectors=%d/%d converged=%s",
        result.source_scan_id,
        measurement.detector_motor_position_mm,
        result.beam_center_x_pixel,
        result.beam_center_y_pixel,
        result.ring_radius_mm,
        result.fit_rmse_mm,
        result.valid_sector_count,
        result.sector_count,
        result.converged,
    )
    if args.output is None:
        print(
            format_beam_center_calibration(result),
            end="",
        )
    else:
        write_beam_center_calibration(
            result,
            args.output,
            overwrite=args.overwrite,
        )
        logger.info(
            "Beam-centre calibration report written: output=%s",
            args.output,
        )


def calibrate_detector_distance_command(
        args: argparse.Namespace,
) -> None:
    """Calibrate the detector-distance motor offset at a fixed centre."""

    logger.info(
        "Detector-distance offset calibration started: instrument=%s "
        "batch=%s sample_info=%s measurement_index=%d",
        args.instrument_config,
        args.batch_config,
        args.sample_info,
        args.measurement_index,
    )
    context = load_workflow_context(
        args.instrument_config,
        args.batch_config,
        args.sample_info,
    )
    roles = ["sample_scattering"]
    if context.batch.subtract_empty_cell:
        roles.append("empty_cell_scattering")
    measurement = prepare_workflow_measurement(
        context,
        args.measurement_index,
        roles=roles,
    )
    scan = measurement.scans["sample_scattering"]
    empty_cell_scan = measurement.scans.get("empty_cell_scattering")
    geometry = resolve_measurement_geometry(context.instrument, scan)
    beam_center = geometry.beam_center_pixel
    if beam_center is None:
        raise RuntimeError("Distance calibration requires a beam centre.")
    conditions = measurement.experimental_conditions
    instrument = context.instrument

    result = calibrate_detector_distance_offset(
        scan,
        beam_center=beam_center,
        wavelength_angstrom=conditions.wavelength_angstrom,
        pixel_size_x_mm=instrument.pixel_size_x_mm,
        pixel_size_y_mm=instrument.pixel_size_y_mm,
        empty_cell_scattering=empty_cell_scan,
        normalization_mode=context.batch.normalization_mode,
        valid_pixel_mask=context.valid_pixel_mask,
        reference_d_spacing_angstrom=args.d_spacing,
        ring_order=args.ring_order,
        ring_radius_range_mm=args.ring_radius_range_mm,
    )
    logger.info(
        "Detector-distance offset calibration completed: "
        "scan_id=%s detector_motor_position_mm=%d "
        "beam_center=(%.6f, %.6f) wavelength_angstrom=%.6g "
        "offset_mm=%.6f standard_error_mm=%.6f ring_radius_mm=%.6f",
        result.source_scan_id,
        geometry.detector_motor_position_mm,
        beam_center[0],
        beam_center[1],
        conditions.wavelength_angstrom,
        result.detector_distance_offset_mm,
        result.offset_standard_error_mm,
        result.ring_radius_mm,
    )
    if args.output is None:
        print(
            format_detector_distance_offset_calibration(result),
            end="",
        )
    else:
        write_detector_distance_offset_calibration(
            result,
            args.output,
            overwrite=args.overwrite,
        )
        logger.info(
            "Detector-distance offset calibration report written: "
            "output=%s",
            args.output,
        )


def calculate_transmission_command(args: argparse.Namespace) -> None:
    """Calculate a background-free direct-beam transmission ratio."""

    logger.info(
        "Transmission calculation started: instrument=%s batch=%s "
        "sample_info=%s measurement_index=%d target=%s",
        args.instrument_config,
        args.batch_config,
        args.sample_info,
        args.measurement_index,
        args.target,
    )
    context = load_workflow_context(
        args.instrument_config,
        args.batch_config,
        args.sample_info,
    )
    transmitted_role = (
        "sample_direct"
        if args.target == "sample"
        else "empty_cell_direct"
    )
    measurement = prepare_workflow_measurement(
        context,
        args.measurement_index,
        roles=("air_direct", transmitted_role),
    )
    direct_scan = measurement.scans["air_direct"]
    transmitted_scan = measurement.scans[transmitted_role]
    batch = context.batch

    result = calculate_transmission(
        direct_scan,
        transmitted_scan,
        normalization_mode=batch.normalization_mode,
        valid_pixel_mask=context.valid_pixel_mask,
        threshold_ratio=batch.transmission_threshold_ratio,
        morphology_size=batch.transmission_morphology_size,
        smoothing_sigma_pixels=(
            batch.transmission_smoothing_sigma_pixels
        ),
        roi_dilation_iterations=(
            batch.transmission_roi_dilation_iterations
        ),
    )
    logger.info(
        "Transmission calculation completed: direct=%s transmitted=%s "
        "transmission=%.8g uncertainty=%.3g roi_pixels=%d "
        "normalization=%s",
        result.direct_scan_id,
        result.transmitted_scan_id,
        result.transmission,
        result.statistical_standard_uncertainty,
        result.roi_pixel_count,
        result.normalization_mode,
    )
    if args.output is None:
        print(
            format_transmission_calculation(result),
            end="",
        )
    else:
        write_transmission_calculation(
            result,
            args.output,
            overwrite=args.overwrite,
        )
        logger.info(
            "Transmission calculation report written: output=%s",
            args.output,
        )


def _resolve_output_paths(
        output_dir: Path,
        scan_id: str,
) -> tuple[Path, Path]:
    """Return the two fixed output locations derived from sample scan ID."""

    if not isinstance(output_dir, Path):
        raise TypeError("output_dir must be a pathlib.Path.")
    _validate_scan_id_filename(scan_id)
    return (
        output_dir / f"{scan_id}.dat",
        output_dir / "snapshots" / f"{scan_id}.h5",
    )


def _validate_scan_id_filename(scan_id: str) -> None:
    """Prevent a scientific identifier from changing output directories."""

    if not isinstance(scan_id, str):
        raise TypeError("scan_id must be a string.")
    if not scan_id or scan_id in {".", ".."}:
        raise ValueError("scan_id must be a non-empty file name.")
    if any(character in scan_id for character in '<>:"/\\|?*'):
        raise ValueError(
            "scan_id contains a character that is unsafe in an output name."
        )
    if any(ord(character) < 32 for character in scan_id):
        raise ValueError("scan_id contains a control character.")


def _preflight_outputs(
        user_output: Path,
        snapshot_output: Path,
        *,
        overwrite: bool,
) -> None:
    """Check both destinations before creating either result file."""

    for path in (user_output, snapshot_output):
        if path.exists() and path.is_dir():
            raise ValueError(f"Output path is a directory: {path}")
        if path.exists() and not overwrite:
            raise FileExistsError(
                f"Output file already exists: {path}. "
                "Use --overwrite to replace both outputs."
            )


def _build_batch_cli_metadata(
        *,
        args: argparse.Namespace,
        instrument,
        conditions,
        measurement: MeasurementInfo,
        paths: dict[str, tuple[Path, ...]],
        motor_position: int,
        output_stem: str,
        user_output: Path,
        snapshot_output: Path,
        sample_transmission_result,
        empty_cell_transmission_result,
) -> dict:
    """Build workflow, geometry, naming, and file provenance."""

    resolved_paths = {
        role: [str(path.resolve()) for path in role_paths]
        for role, role_paths in paths.items()
    }
    return {
        "workflow_configuration": {
            "instrument": str(args.instrument_config.resolve()),
            "batch": str(args.batch_config.resolve()),
            "sample_information": str(args.sample_info.resolve()),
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


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one CLI command and return a process exit code."""

    command_arguments = list(sys.argv[1:] if argv is None else argv)
    if not command_arguments and sys.stdin.isatty():
        from sans_reduction.interactive import run_interactive

        application_directory = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path.cwd()
        )
        return run_interactive(
            main,
            application_directory=application_directory,
        )

    parser = build_parser()
    args = parser.parse_args(command_arguments)
    args.command_line = ["sans-reduce", *command_arguments]

    try:
        setup_logging(
            verbose=args.verbose,
            log_file=args.log_file,
        )
    except OSError as error:
        print(
            f"Failed to configure logging: {error}",
            file=sys.stderr,
        )
        return 1

    logger.debug("CLI command selected: %s", args.command)
    try:
        if args.command == "reduce":
            reduce_command(args)
        elif args.command == "calibrate-beam-center":
            calibrate_beam_center_command(args)
        elif args.command == "calibrate-detector-distance":
            calibrate_detector_distance_command(args)
        elif args.command == "calculate-transmission":
            calculate_transmission_command(args)
        else:
            raise ValueError(f"Unknown command: {args.command}")
    except _EXPECTED_COMMAND_ERRORS as error:
        logger.error("Command '%s' failed: %s", args.command, error)
        logger.debug("Command failure details", exc_info=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
