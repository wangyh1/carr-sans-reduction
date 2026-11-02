"""File-selection CLI adapter for the same task services used by the GUI."""

from dataclasses import replace
from pathlib import Path

from sans_reduction.models.task import MeasurementDraft, TaskDraft
from sans_reduction.io.task_config import read_settings, read_mask
from sans_reduction.app.tasks import run_calibration, apply_calibration, freeze_task
from sans_reduction.app import BatchRequest, BatchRunner


def add_file_command(subparsers):
    parser = subparsers.add_parser("reduce-files", help="Reduce selected files with current geometry calibration")
    parser.add_argument("--settings", required=True, type=Path)
    parser.add_argument("--mask", type=Path)
    for role in ("sample-scattering", "empty-cell-scattering", "sample-direct", "empty-cell-direct", "air-direct"):
        parser.add_argument("--" + role, nargs="+", required=role == "sample-scattering", default=())
    parser.add_argument("--sample-name", required=True)
    parser.add_argument("--thickness", type=float, required=True)
    parser.add_argument("--wavelength", type=float, required=True)
    parser.add_argument("--aperture", type=float, required=True)
    parser.add_argument("--attenuator-transmission", type=float)
    parser.add_argument("--attenuator-relative-uncertainty", type=float, default=0.)
    parser.add_argument("--center-method", choices=("ring_center", "direct_center"), required=True)
    parser.add_argument("--center-files", nargs="+", required=True)
    parser.add_argument("--roi", nargs=4, type=int)
    distance = parser.add_mutually_exclusive_group(required=True)
    distance.add_argument("--distance-offset", type=float)
    distance.add_argument("--distance-files", nargs="+")
    parser.add_argument("--offset-source", default="")
    parser.add_argument("--d-spacing", type=float)
    parser.add_argument("--ring-order", type=int, default=1)
    parser.add_argument("--ring-radius", nargs=2, type=float)
    parser.add_argument("--calibration-background", nargs="+", default=())
    parser.add_argument("--calibration-normalization", choices=("none", "time", "monitor"), default="none")
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--preflight-only", action="store_true")


def reduce_files(args):
    profile, options = read_settings(args.settings)
    row = MeasurementDraft(
        sample_name=args.sample_name, sample_thickness_mm=args.thickness,
        wavelength_angstrom=args.wavelength, sample_aperture_diameter_mm=args.aperture,
        **{role: tuple(getattr(args, role)) for role in
           ("sample_scattering", "empty_cell_scattering", "sample_direct", "empty_cell_direct", "air_direct")},
        air_direct_attenuator_transmission=args.attenuator_transmission,
        air_direct_attenuator_relative_standard_uncertainty=args.attenuator_relative_uncertainty,
    )
    task = TaskDraft(profile, options, (row,), read_mask(args.mask) if args.mask else None,
                     str(args.mask.resolve()) if args.mask else None)
    common = dict(radius_range=args.ring_radius, normalization_mode=args.calibration_normalization)
    center = run_calibration(task, row, args.center_method, paths=args.center_files,
                             background_paths=args.calibration_background if args.center_method == "ring_center" else (),
                             roi=args.roi, **common)
    task = apply_calibration(task, center, (row.id,))
    row = task.measurements[0]
    if args.distance_offset is not None:
        distance = run_calibration(task, row, "offset_plus_dtz", offset=args.distance_offset,
                                  offset_source=args.offset_source)
    else:
        distance = run_calibration(task, row, "ring_distance", paths=args.distance_files,
                                  background_paths=args.calibration_background, d_spacing=args.d_spacing,
                                  ring_order=args.ring_order, **common)
    task = apply_calibration(task, distance, (row.id,))
    runner = BatchRunner(BatchRequest(snapshot=freeze_task(task), output_dir=args.output_dir,
                                     overwrite=args.overwrite, command_line=tuple(args.command_line)))
    return runner.preflight() if args.preflight_only else runner.run()
