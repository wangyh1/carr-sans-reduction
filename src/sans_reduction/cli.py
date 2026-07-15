"""Command line interface for carr-sans-reduction.

Design principles:
- CLI only handles user interaction.
- Scientific processing is implemented elsewhere.
- Logging configuration is initialized here only once.

Current MVP:
    ascii txt -> Scan -> json

Future:
    ascii txt -> reduction -> I(q)
"""

import argparse
import logging
from pathlib import Path

from sans_reduction.logging_config import setup_logging

from sans_reduction.io import (
    read_ascii_scan,
    write_scan_json,
)

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sans-reduce",
        description="CARR SANS data reduction",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True
    )

    # ------------------------
    # MVP convert command
    # ------------------------

    convert_parser = subparsers.add_parser(
        "convert", help="Convert ASCII raw file into JSON Scan archive"
    )
    convert_parser.add_argument(
        "input", type=Path, help="Input raw data file"
    )
    convert_parser.add_argument(
        "-o", "--output", type=Path, required=True, help="Output JSON file"
    )

    # ------------------------
    # Future reduction command
    # ------------------------

    reduce_parser = subparsers.add_parser(
        "reduce", help="Reduce raw data into I(q) curve"
    )
    reduce_parser.add_argument(
        "input", type=Path, help="Input raw data file"
    )
    reduce_parser.add_argument(
        "-o", "--output", type=Path, required=True, help="Output I(q) file"
    )

    # global options

    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Enable DEBUG logging"
    )
    parser.add_argument(
        "--log-file", type=Path, default=None, help="Save log into file"
    )

    return parser


def convert_command(args):
    logger.info("Convert started: %s", args.input)

    if not args.input.exists():
        logger.error("Input file does not exist: %s", args.input)
        raise SystemExit(1)

    scan = read_ascii_scan(args.input)
    logger.info("Scan loaded: %s", scan.scan_id)

    write_scan_json(scan, args.output)
    logger.info("JSON written: %s", args.output)


def reduce_command(args):
    """
    Future reduction workflow.

    Placeholder only.
    """

    logger.info("Reduction started: %s",  args.input)

    logger.warning("Reduction pipeline not implemented yet.")


def main():
    parser = build_parser()
    args = parser.parse_args()

    setup_logging(verbose=args.verbose, log_file=args.log_file)

    if args.command == "convert":
        convert_command(args)
    elif args.command == "reduce":
        reduce_command(args)


if __name__ == "__main__":
    main()
