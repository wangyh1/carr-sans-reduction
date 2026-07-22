"""Command-line interface for CARR SANS data conversion and reduction."""

import argparse
import logging
import sys
from pathlib import Path
from typing import Optional, Sequence

from sans_reduction.io import (
    DEFAULT_INSTRUMENT_CONFIG_PATH,
    read_ascii_scan,
    read_reduction_config,
    write_iq_curve,
    write_scan_json,
)
from sans_reduction.logging_config import setup_logging
from sans_reduction.models import Scan
from sans_reduction.reduction import ReductionConfig, reduce_scan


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

    convert_parser = subparsers.add_parser(
        "convert",
        help="Convert an ASCII raw file into a JSON Scan archive",
    )
    convert_parser.add_argument(
        "input",
        type=Path,
        help="Input ASCII raw data file",
    )
    convert_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Output JSON file",
    )

    reduce_parser = subparsers.add_parser(
        "reduce",
        help="Run the simplified reduction and write an I(q) file",
    )
    reduce_parser.add_argument(
        "input",
        type=Path,
        help="Input ASCII raw data file",
    )
    reduce_parser.add_argument(
        "-c",
        "--config",
        type=Path,
        required=True,
        help="User reduction YAML file",
    )
    reduce_parser.add_argument(
        "--instrument-config",
        type=Path,
        default=None,
        help="Instrument YAML file; defaults to the packaged CARR config",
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
        "--output",
        type=Path,
        required=True,
        help="Output I(q) text file",
    )
    reduce_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing I(q) output file",
    )

    return parser


def convert_command(args: argparse.Namespace) -> None:
    """Convert one ASCII scan to the JSON archive representation."""

    logger.info("Conversion started: input=%s", args.input)
    scan = read_ascii_scan(args.input)
    logger.info(
        "Scan loaded: id=%s detector_shape=%s",
        scan.scan_id,
        scan.detector_shape,
    )

    write_scan_json(scan, args.output)
    logger.info("JSON archive written: output=%s", args.output)


def reduce_command(args: argparse.Namespace) -> None:
    """Run the simplified ASCII-to-I(q) reduction workflow."""

    instrument_config_path = (
        DEFAULT_INSTRUMENT_CONFIG_PATH
        if args.instrument_config is None
        else args.instrument_config
    )
    logger.info(
        "Reduction started: input=%s config=%s output=%s",
        args.input,
        args.config,
        args.output,
    )
    logger.debug(
        "Reduction options: instrument_config=%s beam_center=%s "
        "overwrite=%s",
        instrument_config_path,
        args.beam_center,
        args.overwrite,
    )

    scan = read_ascii_scan(args.input)
    logger.info(
        "Scan loaded: id=%s detector_shape=%s count_time_s=%s "
        "monitor_counts=%s",
        scan.scan_id,
        scan.detector_shape,
        scan.count_time,
        scan.monitor_counts,
    )

    config = read_reduction_config(
        args.config,
        scan=scan,
        beam_center=args.beam_center,
        instrument_config_path=instrument_config_path,
    )
    logger.info(
        "Configuration resolved: normalization=%s q_binning=%s "
        "q_bins=%d distance_mm=%.6g beam_center=(%.6g, %.6g)",
        config.normalization_mode,
        config.q_binning,
        config.q_bin_count,
        config.detector_distance_mm,
        config.beam_center_x_pixel,
        config.beam_center_y_pixel,
    )

    curve = reduce_scan(
        scan,
        config,
        metadata=_build_cli_metadata(
            args=args,
            scan=scan,
            config=config,
            instrument_config_path=instrument_config_path,
        ),
    )
    logger.info(
        "Reduction completed: scan_id=%s q_points=%d "
        "q_range=[%.8g, %.8g] intensity_unit=%s",
        curve.source_scan_id,
        len(curve),
        curve.q[0],
        curve.q[-1],
        curve.intensity_unit,
    )

    write_iq_curve(
        curve,
        args.output,
        overwrite=args.overwrite,
    )
    logger.info("I(q) file written: output=%s", args.output)


def _build_cli_metadata(
        *,
        args: argparse.Namespace,
        scan: Scan,
        config: ReductionConfig,
        instrument_config_path: Path,
) -> dict:
    """Build file and geometry provenance known at the CLI boundary."""

    distance_offset = (
        config.detector_distance_mm - scan.motor_positions[0]
    )
    return {
        "input_files": {
            "raw_scan": str(args.input.resolve()),
            "user_config": str(args.config.resolve()),
            "instrument_config": str(instrument_config_path.resolve()),
        },
        "geometry": {
            "beam_center_source": (
                "detector_geometric_center"
                if args.beam_center is None
                else "explicit_cli"
            ),
            "detector_distance_offset_mm": distance_offset,
            "detector_distance_offset_source": "resolved_configuration",
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one CLI command and return a process exit code."""

    parser = build_parser()
    args = parser.parse_args(argv)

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
        if args.command == "convert":
            convert_command(args)
        else:
            reduce_command(args)
    except _EXPECTED_COMMAND_ERRORS as error:
        logger.error("Command '%s' failed: %s", args.command, error)
        logger.debug("Command failure details", exc_info=True)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
