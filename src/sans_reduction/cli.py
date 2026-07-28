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
    build_output_stem,
    combine_scans,
    detector_motor_position_mm,
    format_beam_center_calibration,
    format_detector_distance_offset_calibration,
    format_transmission_calculation,
    read_ascii_scan,
    read_batch_config,
    read_config_mapping,
    read_instrument_config,
    read_mask_definition,
    read_reduction_config,
    read_sample_info,
    resolve_scan_paths,
    resolve_workflow_reduction_config,
    write_beam_center_calibration,
    write_detector_distance_offset_calibration,
    write_iq_curve,
    write_reduction_snapshot,
    write_transmission_calculation,
)
from sans_reduction.logging_config import setup_logging
from sans_reduction.models import Scan
from sans_reduction.models.workflow import MeasurementInfo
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
    """Reduce every measurement selected by the three YAML documents."""

    logger.info(
        "Batch reduction started: instrument=%s batch=%s sample_info=%s "
        "output_dir=%s",
        args.instrument_config,
        args.batch_config,
        args.sample_info,
        args.output_dir,
    )
    instrument = read_instrument_config(args.instrument_config)
    batch = read_batch_config(args.batch_config)
    sample_info = read_sample_info(args.sample_info)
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

    mask_definition = instrument.mask_definition
    valid_pixel_mask = compile_valid_pixel_mask(
        mask_definition,
        detector_shape=instrument.detector_shape,
    )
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
    for index, measurement in enumerate(sample_info.measurements):
        paths = _resolve_measurement_paths(
            measurement,
            sample_info_path=args.sample_info,
        )
        _validate_measurement_paths(paths, measurement_index=index)
        sample_scan = _read_cached_scan_group(
            paths["sample_scattering"],
            scan_id=measurement.sample_name,
            role=f"measurements[{index}].sample_scattering",
            cache=scan_cache,
        )
        motor_position = detector_motor_position_mm(
            sample_scan,
            role=f"measurements[{index}].sample_scattering",
        )
        output_stem = build_output_stem(
            sample_name=measurement.sample_name,
            sample_aperture_diameter_mm=(
                conditions.sample_aperture_diameter_mm
            ),
            wavelength_angstrom=conditions.wavelength_angstrom,
            detector_motor_position_mm=motor_position,
        )
        _validate_scan_id_filename(output_stem)
        if output_stem in output_stems:
            raise ValueError(
                "Multiple measurements generate the same output stem "
                f"{output_stem!r}; group repeated scans into one "
                "measurement."
            )
        output_stems.add(output_stem)
        sample_scan.scan_id = output_stem

        empty_cell_scan = None
        if batch.subtract_empty_cell:
            empty_cell_scan = _read_cached_scan_group(
                paths["empty_cell_scattering"],
                scan_id=f"{output_stem}__empty_cell",
                role=f"measurements[{index}].empty_cell_scattering",
                cache=scan_cache,
            )
            empty_cell_position = detector_motor_position_mm(
                empty_cell_scan,
                role=f"measurements[{index}].empty_cell_scattering",
            )
            if empty_cell_position != motor_position:
                raise ValueError(
                    f"measurements[{index}] sample and empty-cell detector "
                    "motor positions must match: "
                    f"sample={motor_position} mm, "
                    f"empty_cell={empty_cell_position} mm."
                )

        sample_transmission_result = None
        empty_cell_transmission_result = None
        if batch.apply_transmission:
            air_direct_scan = _read_cached_scan_group(
                paths["air_direct"],
                scan_id=f"{output_stem}__air_direct",
                role=f"measurements[{index}].air_direct",
                cache=scan_cache,
            )
            sample_direct_scan = _read_cached_scan_group(
                paths["sample_direct"],
                scan_id=f"{output_stem}__sample_direct",
                role=f"measurements[{index}].sample_direct",
                cache=scan_cache,
            )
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
                empty_cell_direct_scan = _read_cached_scan_group(
                    paths["empty_cell_direct"],
                    scan_id=f"{output_stem}__empty_cell_direct",
                    role=f"measurements[{index}].empty_cell_direct",
                    cache=scan_cache,
                )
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
        )
        completed.append((item, result))
        logger.info(
            "Measurement reduced: output_stem=%s q_points=%d "
            "intensity_unit=%s",
            item["output_stem"],
            len(result.iq_curve),
            result.iq_curve.intensity_unit,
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


def _resolve_measurement_paths(
        measurement: MeasurementInfo,
        *,
        sample_info_path: Path,
) -> dict[str, tuple[Path, ...]]:
    """Resolve every measurement file group relative to sample-info YAML."""

    return {
        field_name: resolve_scan_paths(
            getattr(measurement, field_name),
            sample_info_path=sample_info_path,
        )
        for field_name in (
            "sample_scattering",
            "empty_cell_scattering",
            "sample_direct",
            "empty_cell_direct",
            "air_direct",
        )
    }


def _read_cached_scan_group(
        paths: tuple[Path, ...],
        *,
        scan_id: str,
        role: str,
        cache: dict,
) -> Scan:
    """Read source scans once and combine each requested role independently."""

    scans = []
    for path in paths:
        cache_key = path.resolve()
        if cache_key not in cache:
            cache[cache_key] = read_ascii_scan(path)
        scans.append(cache[cache_key])
    return combine_scans(scans, scan_id=scan_id, role=role)


def _validate_measurement_paths(
        paths: dict[str, tuple[Path, ...]],
        *,
        measurement_index: int,
) -> None:
    """Require every file declared by one sample-information row."""

    for role, role_paths in paths.items():
        for path in role_paths:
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
