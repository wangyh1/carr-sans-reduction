"""Command-line interface for the CARR SANS reduction workflow."""

import argparse
import logging
from pathlib import Path
import sys
from typing import Optional, Sequence

from sans_reduction.app import BatchRequest, BatchRunner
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
    write_beam_center_calibration,
    write_detector_distance_offset_calibration,
    write_transmission_calculation,
)
from sans_reduction.logging_config import setup_logging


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
    from sans_reduction.app.file_command import add_file_command
    add_file_command(subparsers)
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
    """Reduce every measurement through the shared batch runner."""

    BatchRunner(
        BatchRequest(
            instrument_config=args.instrument_config,
            batch_config=args.batch_config,
            sample_info=args.sample_info,
            output_dir=args.output_dir,
            overwrite=args.overwrite,
            command_line=tuple(args.command_line),
        ),
    ).run()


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
        sensitivity_map=context.sensitivity_map,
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
        sensitivity_map=context.sensitivity_map,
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
        sensitivity_map=context.sensitivity_map,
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
        elif args.command == "reduce-files":
            from sans_reduction.app.file_command import reduce_files
            reduce_files(args)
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
