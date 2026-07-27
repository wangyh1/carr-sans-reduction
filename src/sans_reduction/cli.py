"""Command-line interface for the CARR SANS reduction workflow."""

import argparse
import logging
from pathlib import Path
import sys
from typing import Optional, Sequence

import numpy as np

from sans_reduction.calibration import (
    DEFAULT_BEAM_CENTER_SECTOR_COUNT,
    DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE,
    DEFAULT_TRANSMISSION_ROI_DILATION_ITERATIONS,
    DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS,
    DEFAULT_TRANSMISSION_THRESHOLD_RATIO,
    SILVER_STEARATE_D_SPACING_ANGSTROM,
    calibrate_beam_center,
    calibrate_detector_distance_offset,
    calculate_transmission,
)
from sans_reduction.io import (
    format_beam_center_calibration,
    format_detector_distance_offset_calibration,
    format_transmission_calculation,
    read_ascii_scan,
    read_config_mapping,
    read_mask_definition,
    read_reduction_config,
    write_beam_center_calibration,
    write_detector_distance_offset_calibration,
    write_iq_curve,
    write_reduction_snapshot,
    write_transmission_calculation,
)
from sans_reduction.logging_config import setup_logging
from sans_reduction.models import Scan
from sans_reduction.reduction import (
    ReductionConfig,
    ReductionInputs,
    compile_valid_pixel_mask,
    reduce_scan,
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
        help="Run reduction and write user plus developer outputs",
    )
    reduce_parser.add_argument(
        "input",
        type=Path,
        help="Sample-scattering ASCII raw data file",
    )
    reduce_parser.add_argument(
        "--empty-cell",
        type=Path,
        default=None,
        help=(
            "Empty-cell/background ASCII raw data file; requires "
            "subtract_empty_cell: true in the reduction config"
        ),
    )
    reduce_parser.add_argument(
        "--mask",
        type=Path,
        default=None,
        help=(
            "Versioned YAML detector-mask definition"
        ),
    )
    reduce_parser.add_argument(
        "-c",
        "--config",
        type=Path,
        required=True,
        help="Complete reduction configuration YAML file",
    )
    reduce_parser.add_argument(
        "--wavelength",
        type=float,
        required=True,
        metavar="ANGSTROM",
        help="Incident neutron wavelength in angstrom",
    )
    reduce_parser.add_argument(
        "--beam-center",
        type=float,
        nargs=2,
        metavar=("X_PIXEL", "Y_PIXEL"),
        default=None,
        help="Explicit beam centre in pixel coordinates",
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
        help="Replace both existing outputs for this scan",
    )

    center_parser = subparsers.add_parser(
        "calibrate-beam-center",
        help="Fit the beam centre from one strong diffraction ring",
    )
    center_parser.add_argument(
        "input",
        type=Path,
        help="Silver-stearate ASCII scattering data file",
    )
    center_parser.add_argument(
        "--empty-cell",
        type=Path,
        default=None,
        help=(
            "Empty-cell/background ASCII raw data file; requires "
            "subtract_empty_cell: true in the calibration config"
        ),
    )
    center_parser.add_argument(
        "--mask",
        type=Path,
        default=None,
        help="Versioned YAML detector-mask definition",
    )
    center_parser.add_argument(
        "-c",
        "--config",
        type=Path,
        required=True,
        help="Complete reduction configuration YAML file",
    )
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
            "silver-stearate rings"
        ),
    )
    distance_parser.add_argument(
        "input",
        type=Path,
        help="Silver-stearate ASCII scattering data file",
    )
    distance_parser.add_argument(
        "--empty-cell",
        type=Path,
        default=None,
        help=(
            "Empty-cell/background ASCII raw data file; requires "
            "subtract_empty_cell: true in the calibration config"
        ),
    )
    distance_parser.add_argument(
        "--mask",
        type=Path,
        default=None,
        help="Versioned YAML detector-mask definition",
    )
    distance_parser.add_argument(
        "--wavelength",
        type=float,
        required=True,
        metavar="ANGSTROM",
        help="Incident neutron wavelength in angstrom",
    )
    distance_parser.add_argument(
        "--beam-center",
        type=float,
        nargs=2,
        required=True,
        metavar=("X_PIXEL", "Y_PIXEL"),
        help="Fixed calibrated beam centre in pixel coordinates",
    )
    distance_parser.add_argument(
        "-c",
        "--config",
        type=Path,
        required=True,
        help="Complete reduction configuration YAML file",
    )
    distance_parser.add_argument(
        "--d-spacing",
        type=float,
        default=SILVER_STEARATE_D_SPACING_ANGSTROM,
        metavar="ANGSTROM",
        help=(
            "Reference d-spacing in angstrom "
            f"(default: {SILVER_STEARATE_D_SPACING_ANGSTROM})"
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
            "Calculate sample or empty-cell transmission from direct and "
            "transmitted beams"
        ),
    )
    transmission_parser.add_argument(
        "direct",
        type=Path,
        help="Beamstop-removed direct-beam ASCII raw data file",
    )
    transmission_parser.add_argument(
        "transmitted",
        type=Path,
        help=(
            "Beamstop-removed sample or empty-cell transmitted-beam ASCII "
            "raw data file"
        ),
    )
    transmission_parser.add_argument(
        "--mask",
        type=Path,
        default=None,
        help="Optional versioned YAML detector-mask definition",
    )
    transmission_parser.add_argument(
        "-c",
        "--config",
        type=Path,
        required=True,
        help=(
            "Configuration YAML supplying normalization_mode "
            "(default within the file: monitor)"
        ),
    )
    transmission_parser.add_argument(
        "--threshold-ratio",
        type=float,
        default=DEFAULT_TRANSMISSION_THRESHOLD_RATIO,
        metavar="RATIO",
        help=(
            "Fraction from the valid-pixel median baseline to the robust "
            "direct-beam peak "
            f"(default: {DEFAULT_TRANSMISSION_THRESHOLD_RATIO})"
        ),
    )
    transmission_parser.add_argument(
        "--morphology-size",
        type=int,
        default=DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE,
        metavar="PIXELS",
        help=(
            "Square closing-kernel size in pixels "
            f"(default: {DEFAULT_TRANSMISSION_MORPHOLOGY_SIZE})"
        ),
    )
    transmission_parser.add_argument(
        "--smoothing-sigma-pixels",
        type=float,
        default=DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS,
        metavar="SIGMA",
        help=(
            "Gaussian smoothing sigma used only for ROI detection "
            f"(default: {DEFAULT_TRANSMISSION_SMOOTHING_SIGMA_PIXELS})"
        ),
    )
    transmission_parser.add_argument(
        "--roi-dilation-iterations",
        type=int,
        default=DEFAULT_TRANSMISSION_ROI_DILATION_ITERATIONS,
        metavar="N",
        help=(
            "One-pixel ROI expansion iterations after component selection "
            f"(default: {DEFAULT_TRANSMISSION_ROI_DILATION_ITERATIONS})"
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
    """Run sample ASCII to user I(q) and developer-snapshot reduction."""

    logger.info(
        "Reduction started: sample=%s config=%s wavelength_angstrom=%.6g "
        "output_dir=%s",
        args.input,
        args.config,
        args.wavelength,
        args.output_dir,
    )
    logger.debug(
        "Reduction options: beam_center=%s empty_cell=%s mask=%s "
        "overwrite=%s",
        args.beam_center,
        args.empty_cell,
        args.mask,
        args.overwrite,
    )

    scan = read_ascii_scan(args.input)
    logger.info(
        "Sample scattering loaded: id=%s detector_shape=%s count_time_s=%s "
        "monitor_counts=%s",
        scan.scan_id,
        scan.detector_shape,
        scan.count_time,
        scan.monitor_counts,
    )
    empty_cell_scan = (
        None
        if args.empty_cell is None
        else read_ascii_scan(args.empty_cell)
    )
    if empty_cell_scan is not None:
        logger.info(
            "Empty-cell scattering loaded: id=%s detector_shape=%s "
            "count_time_s=%s monitor_counts=%s",
            empty_cell_scan.scan_id,
            empty_cell_scan.detector_shape,
            empty_cell_scan.count_time,
            empty_cell_scan.monitor_counts,
        )
    mask_definition = (
        None
        if args.mask is None
        else read_mask_definition(args.mask)
    )
    valid_pixel_mask = (
        None
        if mask_definition is None
        else compile_valid_pixel_mask(
            mask_definition,
            detector_shape=scan.detector_shape,
        )
    )
    if valid_pixel_mask is not None:
        valid_pixel_count = int(valid_pixel_mask.sum())
        logger.info(
            "Valid-pixel mask loaded: detector_shape=%s valid_pixels=%d "
            "masked_pixels=%d",
            valid_pixel_mask.shape,
            valid_pixel_count,
            valid_pixel_mask.size - valid_pixel_count,
        )
    user_output, snapshot_output = _resolve_output_paths(
        args.output_dir, scan.scan_id
    )
    _preflight_outputs(
        user_output,
        snapshot_output,
        overwrite=args.overwrite,
    )

    config = read_reduction_config(
        args.config,
        scan=scan,
        wavelength_angstrom=args.wavelength,
        beam_center=args.beam_center,
    )
    logger.info(
        "Configuration resolved: normalization=%s q_binning=%s "
        "q_bins=%d distance_mm=%.6g beam_center=(%.6g, %.6g) "
        "auto_mask_beamstop=%s",
        config.normalization_mode,
        config.q_binning,
        config.q_bin_count,
        config.detector_distance_mm,
        config.beam_center_x_pixel,
        config.beam_center_y_pixel,
        config.auto_mask_beamstop,
    )

    result = reduce_scan(
        ReductionInputs(
            sample_scattering=scan,
            empty_cell_scattering=empty_cell_scan,
            valid_pixel_mask=valid_pixel_mask,
        ),
        config,
        metadata=_build_cli_metadata(
            args=args,
            scan=scan,
            config=config,
            user_output=user_output,
            snapshot_output=snapshot_output,
        ),
    )
    curve = result.iq_curve
    if result.beamstop_detection is not None:
        logger.info(
            "Beamstop shadow masked: pixels=%d radius_pixels=%.3f "
            "contrast_sigma=%.3f",
            result.beamstop_detection.masked_pixel_count,
            result.beamstop_detection.detected_radius_pixels,
            result.beamstop_detection.contrast_sigma,
        )
    logger.info(
        "Reduction completed: scan_id=%s q_points=%d "
        "q_range=[%.8g, %.8g] intensity_unit=%s completed_at=%s",
        curve.source_scan_id,
        len(curve),
        curve.q[0],
        curve.q[-1],
        curve.intensity_unit,
        result.completed_at.isoformat(timespec="seconds"),
    )

    write_reduction_snapshot(
        result,
        snapshot_output,
        raw_input_path=args.input,
        empty_cell_input_path=args.empty_cell,
        config_path=args.config,
        mask_input_path=args.mask,
        mask_definition=mask_definition,
        command_line=args.command_line,
        overwrite=args.overwrite,
    )
    logger.info("Developer snapshot written: output=%s", snapshot_output)
    write_iq_curve(
        result,
        user_output,
        overwrite=args.overwrite,
    )
    logger.info("User I(q) curve written: output=%s", user_output)


def calibrate_beam_center_command(args: argparse.Namespace) -> None:
    """Calibrate a beam centre without changing distance configuration."""

    logger.info(
        "Beam-centre calibration started: input=%s config=%s",
        args.input,
        args.config,
    )
    scan = read_ascii_scan(args.input)
    config_values = read_config_mapping(args.config)
    missing_pixel_fields = [
        name
        for name in ("pixel_size_x_mm", "pixel_size_y_mm")
        if name not in config_values
    ]
    if missing_pixel_fields:
        names = ", ".join(missing_pixel_fields)
        raise ValueError(
            f"Configuration is missing: {names}."
        )
    (
        empty_cell_scan,
        valid_pixel_mask,
        normalization_mode,
    ) = _load_calibration_corrections(
        args,
        scan=scan,
        config_values=config_values,
    )

    result = calibrate_beam_center(
        scan,
        pixel_size_x_mm=config_values["pixel_size_x_mm"],
        pixel_size_y_mm=config_values["pixel_size_y_mm"],
        empty_cell_scattering=empty_cell_scan,
        normalization_mode=normalization_mode,
        valid_pixel_mask=valid_pixel_mask,
        initial_center=args.initial_center,
        sector_count=args.sectors,
        ring_radius_range_mm=args.ring_radius_range_mm,
    )
    logger.info(
        "Beam-centre calibration completed: scan_id=%s "
        "center=(%.6f, %.6f) ring_radius_mm=%.6f "
        "fit_rmse_mm=%.6f sectors=%d/%d converged=%s",
        result.source_scan_id,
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
        "Detector-distance offset calibration started: input=%s "
        "wavelength_angstrom=%.6g beam_center=(%.6g, %.6g) "
        "config=%s",
        args.input,
        args.wavelength,
        args.beam_center[0],
        args.beam_center[1],
        args.config,
    )
    scan = read_ascii_scan(args.input)
    config_values = read_config_mapping(args.config)
    missing_pixel_fields = [
        name
        for name in ("pixel_size_x_mm", "pixel_size_y_mm")
        if name not in config_values
    ]
    if missing_pixel_fields:
        names = ", ".join(missing_pixel_fields)
        raise ValueError(
            f"Configuration is missing: {names}."
        )
    (
        empty_cell_scan,
        valid_pixel_mask,
        normalization_mode,
    ) = _load_calibration_corrections(
        args,
        scan=scan,
        config_values=config_values,
    )

    result = calibrate_detector_distance_offset(
        scan,
        beam_center=args.beam_center,
        wavelength_angstrom=args.wavelength,
        pixel_size_x_mm=config_values["pixel_size_x_mm"],
        pixel_size_y_mm=config_values["pixel_size_y_mm"],
        empty_cell_scattering=empty_cell_scan,
        normalization_mode=normalization_mode,
        valid_pixel_mask=valid_pixel_mask,
        reference_d_spacing_angstrom=args.d_spacing,
        ring_order=args.ring_order,
        ring_radius_range_mm=args.ring_radius_range_mm,
    )
    logger.info(
        "Detector-distance offset calibration completed: "
        "scan_id=%s offset_mm=%.6f standard_error_mm=%.6f "
        "ring_radius_mm=%.6f",
        result.source_scan_id,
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
        "Transmission calculation started: direct=%s transmitted=%s "
        "config=%s",
        args.direct,
        args.transmitted,
        args.config,
    )
    direct_scan = read_ascii_scan(args.direct)
    transmitted_scan = read_ascii_scan(args.transmitted)
    config_values = read_config_mapping(args.config)
    normalization_mode = config_values.get(
        "normalization_mode",
        "monitor",
    )
    mask_definition = (
        None
        if args.mask is None
        else read_mask_definition(args.mask)
    )
    valid_pixel_mask = (
        None
        if mask_definition is None
        else compile_valid_pixel_mask(
            mask_definition,
            detector_shape=direct_scan.detector_shape,
        )
    )

    result = calculate_transmission(
        direct_scan,
        transmitted_scan,
        normalization_mode=normalization_mode,
        valid_pixel_mask=valid_pixel_mask,
        threshold_ratio=args.threshold_ratio,
        morphology_size=args.morphology_size,
        smoothing_sigma_pixels=args.smoothing_sigma_pixels,
        roi_dilation_iterations=args.roi_dilation_iterations,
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


def _load_calibration_corrections(
        args: argparse.Namespace,
        *,
        scan: Scan,
        config_values: dict,
) -> tuple[Optional[Scan], Optional[np.ndarray], str]:
    """Load and validate shared background/mask calibration inputs."""

    subtract_empty_cell = config_values.get(
        "subtract_empty_cell",
        False,
    )
    if not isinstance(subtract_empty_cell, bool):
        raise TypeError(
            "subtract_empty_cell in the configuration must be a boolean."
        )
    if subtract_empty_cell and args.empty_cell is None:
        raise ValueError(
            "--empty-cell is required when subtract_empty_cell is enabled."
        )
    if not subtract_empty_cell and args.empty_cell is not None:
        raise ValueError(
            "--empty-cell was provided but subtract_empty_cell is disabled."
        )

    empty_cell_scan = (
        None
        if args.empty_cell is None
        else read_ascii_scan(args.empty_cell)
    )
    if empty_cell_scan is not None:
        logger.info(
            "Calibration background loaded: id=%s detector_shape=%s "
            "count_time_s=%s monitor_counts=%s",
            empty_cell_scan.scan_id,
            empty_cell_scan.detector_shape,
            empty_cell_scan.count_time,
            empty_cell_scan.monitor_counts,
        )

    mask_definition = (
        None
        if args.mask is None
        else read_mask_definition(args.mask)
    )
    valid_pixel_mask = (
        None
        if mask_definition is None
        else compile_valid_pixel_mask(
            mask_definition,
            detector_shape=scan.detector_shape,
        )
    )
    if valid_pixel_mask is not None:
        valid_pixel_count = int(np.count_nonzero(valid_pixel_mask))
        logger.info(
            "Calibration mask loaded: detector_shape=%s valid_pixels=%d "
            "masked_pixels=%d",
            valid_pixel_mask.shape,
            valid_pixel_count,
            valid_pixel_mask.size - valid_pixel_count,
        )

    normalization_mode = config_values.get(
        "normalization_mode",
        "monitor",
    )
    return empty_cell_scan, valid_pixel_mask, normalization_mode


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


def _build_cli_metadata(
        *,
        args: argparse.Namespace,
        scan: Scan,
        config: ReductionConfig,
        user_output: Path,
        snapshot_output: Path,
) -> dict:
    """Build file, output, and geometry provenance at the CLI boundary."""

    distance_offset = (
        config.detector_distance_mm - scan.motor_positions[0]
    )
    return {
        "input_files": {
            "sample_scattering": str(args.input.resolve()),
            "empty_cell_scattering": (
                None
                if args.empty_cell is None
                else str(args.empty_cell.resolve())
            ),
            "blocked_beam": None,
            "configuration": str(args.config.resolve()),
            "mask": (
                None
                if args.mask is None
                else str(args.mask.resolve())
            ),
        },
        "output_files": {
            "user_iq_curve": str(user_output.resolve()),
            "developer_snapshot": str(snapshot_output.resolve()),
        },
        "reference_subtraction": {
            "empty_cell_is_background": True,
            "empty_cell_status": (
                "requested"
                if args.empty_cell is not None
                else "not_requested"
            ),
            "blocked_beam_status": "not_implemented",
        },
        "geometry": {
            "beam_center_source": (
                "detector_geometric_center"
                if args.beam_center is None
                else "explicit_cli"
            ),
            "detector_distance_offset_mm": distance_offset,
            "detector_distance_offset_source": "selected_configuration",
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one CLI command and return a process exit code."""

    parser = build_parser()
    command_arguments = list(sys.argv[1:] if argv is None else argv)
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
