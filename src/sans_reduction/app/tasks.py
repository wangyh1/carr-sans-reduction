"""Prepare editable tasks and bind independent calibrations to measurements."""

from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
from typing import Optional, Sequence, Union

from sans_reduction.models.task import (
    CalibrationRecord, InstrumentProfile, MeasurementDraft, ROLES,
    TaskDraft, TaskSnapshot, ValidationIssue,
)
from sans_reduction.models.workflow import (
    ExperimentalConditions, InstrumentConfig, PositionCalibration, SampleInfo,
)
from sans_reduction.io import (
    load_workflow_context, read_ascii_scan, read_batch_config, read_instrument_config, read_sample_info,
)
from sans_reduction.io.scan_group import read_scan_group, detector_motor_position_mm, resolve_scan_paths
from sans_reduction.io.sensitivity import load_sensitivity_map
from sans_reduction.io.workflow_loader import WorkflowContext
from sans_reduction.reduction.mask import MaskDefinition, compile_valid_pixel_mask
from sans_reduction.reduction.sensitivity_correction import SensitivityMap
from sans_reduction.calibration import calibrate_beam_center, calibrate_detector_distance_offset
from sans_reduction.calibration.direct_center import calibrate_direct_center


def file_hash(path: Union[str, Path]) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def mask_definition(task: TaskDraft) -> MaskDefinition:
    if task.profile is None:
        raise ValueError("请先确认探测器参数。")
    return task.mask or MaskDefinition(task.profile.detector_shape, ())


def mask_digest(task: TaskDraft) -> str:
    definition = mask_definition(task)
    compile_valid_pixel_mask(definition, detector_shape=task.profile.detector_shape)
    return hashlib.sha256(json.dumps(definition.to_dict(), sort_keys=True).encode()).hexdigest()


def position(scan, profile: InstrumentProfile) -> int:
    return detector_motor_position_mm(scan, role="测量", index=profile.dtz_index)


def calibration_mismatch(record: CalibrationRecord, task: TaskDraft) -> Optional[str]:
    """Check calibration settings without reading files on the GUI thread."""

    profile = task.profile
    if profile is None or record.profile != replace(profile, sensitivity_file=record.profile.sensitivity_file):
        return "探测器参数"
    if record.method != "offset_plus_dtz" and (
        record.apply_sensitivity != task.options.apply_sensitivity
        or (record.apply_sensitivity and record.profile.sensitivity_file != profile.sensitivity_file)
    ):
        return "探测器效率校正"
    return None


def check_record(record: Optional[CalibrationRecord], task: TaskDraft,
                 row: MeasurementDraft, motor: int) -> None:
    if record is None:
        raise ValueError("缺少已应用的标定。")
    mismatch = calibration_mismatch(record, task)
    if mismatch or record.motor_position_mm != motor:
        raise ValueError(f"标定的{mismatch or '电机位置'}不匹配，请重新标定。")
    if record.method != "offset_plus_dtz" and record.mask_digest != mask_digest(task):
        raise ValueError("MASK 已变化，标定失效。")
    if record.wavelength_angstrom is not None and record.wavelength_angstrom != row.wavelength_angstrom:
        raise ValueError("波长已变化，衍射环距离标定失效。")
    if record.beam_center_id is not None and (row.center is None or record.beam_center_id != row.center.id):
        raise ValueError("束心已变化，衍射环距离标定失效。")
    for path, digest in record.sources:
        if file_hash(path) != digest:
            raise ValueError(f"标定输入已变化：{path}")


def validate_task(task: TaskDraft, measurement_ids: Optional[Sequence[str]] = None) -> tuple[ValidationIssue, ...]:
    issues, _ = _validate_inputs(task, measurement_ids)
    return issues


def _validate_inputs(
        task: TaskDraft, measurement_ids: Optional[Sequence[str]] = None,
) -> tuple[tuple[ValidationIssue, ...], Optional[SensitivityMap]]:
    ids = set(measurement_ids) if measurement_ids is not None else {r.id for r in task.measurements}
    issues = []
    if not ids or ids - {r.id for r in task.measurements}:
        return (ValidationIssue("", "measurements", "请选择有效测量。"),), None
    sensitivity = None
    if task.options.apply_sensitivity and task.profile is not None:
        try:
            mask = compile_valid_pixel_mask(mask_definition(task), detector_shape=task.profile.detector_shape)
            sensitivity = load_sensitivity_map(True, task.profile.sensitivity_file, mask)
        except (OSError, TypeError, ValueError) as error:
            issues.append(ValidationIssue("", "sensitivity_file", str(error)))
    for row in task.measurements:
        if row.id not in ids:
            continue
        try:
            mask_digest(task)
            row.measurement_info()
            ExperimentalConditions(row.sample_aperture_diameter_mm, row.wavelength_angstrom)
            scan = read_scan_group(tuple(Path(p) for p in row.sample_scattering),
                                   scan_id=row.sample_name, role="sample scattering")
            if scan.detector_shape != task.profile.detector_shape:
                raise ValueError("测量尺寸与探测器参数不符。")
            motor = position(scan, task.profile)
            check_record(row.center, task, row, motor)
            check_record(row.distance, task, row, motor)
            for name in ("subtract_blocked_beam", "subtract_dark_current"):
                if getattr(task.options, name):
                    raise NotImplementedError(f"{name} 尚未实现。")
        except (OSError, TypeError, ValueError, NotImplementedError) as error:
            issues.append(ValidationIssue(row.id, "inputs", str(error)))
    return tuple(issues), sensitivity


def freeze_task(task: TaskDraft, measurement_ids: Optional[Sequence[str]] = None) -> TaskSnapshot:
    issues, sensitivity = _validate_inputs(task, measurement_ids)
    if issues:
        raise ValueError("\n".join(f"{i.measurement_id}: {i.message}" for i in issues))
    ids = None if measurement_ids is None else set(measurement_ids)
    task = replace(task, measurements=tuple(r for r in task.measurements if ids is None or r.id in ids))
    from sans_reduction.app.batch import _required_roles
    hashes = {}
    if sensitivity is not None:
        hashes[sensitivity.source_file] = sensitivity.source_sha256
    for row in task.measurements:
        for role in _required_roles(task.options):
            for path in getattr(row, role):
                hashes[path] = file_hash(path)
        for record in (row.center, row.distance):
            hashes.update(record.sources)
    if task.mask_path:
        from sans_reduction.io.task_config import read_mask
        if read_mask(task.mask_path) != task.mask:
            raise ValueError("MASK 文件已变化，请重新加载。")
        hashes[task.mask_path] = file_hash(task.mask_path)
    return TaskSnapshot(task, tuple(sorted(hashes.items())))


def verify_sources(snapshot: TaskSnapshot) -> None:
    for path, expected in snapshot.source_hashes:
        if file_hash(path) != expected:
            raise ValueError(f"输入文件已变化，请重新预检：{path}")


def workflow_contexts(snapshot: TaskSnapshot) -> list[WorkflowContext]:
    """Adapt each resolved row to the common batch preparation pipeline."""
    verify_sources(snapshot)
    task = snapshot.task
    issues, sensitivity = _validate_inputs(task)
    if issues:
        raise ValueError("\n".join(f"{i.measurement_id}: {i.message}" for i in issues))
    if (sensitivity is not None
            and dict(snapshot.source_hashes).get(sensitivity.source_file) != sensitivity.source_sha256):
        raise ValueError("探测器效率校正矩阵已变化，请重新预检。")
    definition = mask_definition(task)
    mask = compile_valid_pixel_mask(definition)
    mask.setflags(write=False)
    contexts = []
    for row in task.measurements:
        profile = task.profile
        instrument = InstrumentConfig(
            profile.instrument_id, profile.detector_shape, profile.pixel_size_x_mm,
            profile.pixel_size_y_mm, row.distance.values[0] - row.center.motor_position_mm,
            definition, (PositionCalibration(row.center.motor_position_mm, row.center.values),),
            sensitivity_file=profile.sensitivity_file,
        )
        info = SampleInfo(profile.instrument_id,
                          ExperimentalConditions(row.sample_aperture_diameter_mm, row.wavelength_angstrom),
                          (row.measurement_info(),))
        contexts.append(WorkflowContext(None, None, Path(row.sample_scattering[0]),
                                        instrument, task.options, info, mask, profile.dtz_index,
                                        sensitivity_map=sensitivity))
    return contexts


def run_calibration(task: TaskDraft, row: MeasurementDraft, method: str, *, paths=(), background_paths=(), roi=None,
                    radius_range=None, d_spacing=None, ring_order=1, offset=None,
                    offset_source="", normalization_mode="none") -> CalibrationRecord:
    profile = task.profile
    digest = mask_digest(task)
    mask = compile_valid_pixel_mask(mask_definition(task))
    sources = tuple(str(Path(p).resolve()) for p in (*paths, *background_paths))
    hashes = tuple((p, file_hash(p)) for p in sources)
    scan = read_scan_group(tuple(Path(p) for p in paths), scan_id="calibration", role="calibration") if paths else None
    background = read_scan_group(tuple(Path(p) for p in background_paths), scan_id="background", role="calibration background") if background_paths else None
    sensitivity = None
    if method == "offset_plus_dtz":
        if isinstance(offset, bool) or not isinstance(offset, (float, int)) or not offset_source.strip():
            raise ValueError("请输入已核准 offset 及其来源。")
        if not row.sample_scattering:
            raise ValueError("请先选择样品散射文件，以读取 dtz。")
        sample = read_ascii_scan(row.sample_scattering[0])
        motor = position(sample, profile)
        values = (motor + offset,)
        report = {"format": "carr-sans-distance-from-offset", "format_version": 1,
                  "method": method, "offset_mm": offset, "offset_source": offset_source,
                  "dtz_mm": motor, "dtz_index": profile.dtz_index}
        kind, wavelength, center_id = "distance", None, None
    else:
        if scan is None or scan.detector_shape != profile.detector_shape:
            raise ValueError("标定文件缺失或探测器尺寸不匹配。")
        motor = position(scan, profile)
        sensitivity = load_sensitivity_map(task.options.apply_sensitivity, profile.sensitivity_file, mask)
        if sensitivity is not None:
            hashes += ((sensitivity.source_file, sensitivity.source_sha256),)
        common = dict(pixel_size_x_mm=profile.pixel_size_x_mm,
                      pixel_size_y_mm=profile.pixel_size_y_mm, valid_pixel_mask=mask,
                      sensitivity_map=sensitivity,
                      empty_cell_scattering=background, normalization_mode=normalization_mode)
        wavelength, center_id = None, None
        if method == "ring_center":
            result = calibrate_beam_center(scan, ring_radius_range_mm=radius_range, **common)
            if not result.converged:
                raise ValueError("束心拟合未收敛，不能应用。")
            values = (result.beam_center_x_pixel, result.beam_center_y_pixel)
            kind = "center"
        elif method == "direct_center":
            if background is not None:
                raise ValueError("直射束计数质心法不执行背景扣除，请使用背景可忽略的完整束斑 ROI。")
            result = calibrate_direct_center(scan, roi=roi, valid_pixel_mask=mask,
                                             sensitivity_map=sensitivity)
            values = (result.beam_center_x_pixel, result.beam_center_y_pixel)
            kind = "center"
        elif method == "ring_distance":
            check_record(row.center, task, row, motor)
            result = calibrate_detector_distance_offset(
                scan, beam_center=row.center.values, wavelength_angstrom=row.wavelength_angstrom,
                reference_d_spacing_angstrom=d_spacing, ring_order=ring_order,
                ring_radius_range_mm=radius_range, **common)
            values = (result.sample_detector_distance_mm,)
            kind, wavelength, center_id = "distance", row.wavelength_angstrom, row.center.id
        else:
            raise ValueError(f"Unknown calibration method: {method}")
        report = result.to_mapping()
        report["selected_dtz_mm"] = motor
        report["selected_dtz_index"] = profile.dtz_index
        if method == "ring_distance":
            report["selected_distance_offset_mm"] = values[0] - motor
            report["reference"]["material"] = "user_supplied_reference"
        for p, expected in hashes:
            if file_hash(p) != expected:
                raise ValueError(f"标定过程中输入变化：{p}")
    report["dependencies"] = {
        "instrument": asdict(profile), "dtz_mm": motor,
        "mask": mask_definition(task).to_dict() if method != "offset_plus_dtz" else None,
        "mask_sha256": digest if method != "offset_plus_dtz" else None,
        "source_sha256": dict(hashes), "wavelength_angstrom": wavelength,
        "beam_center_id": center_id,
    }
    return CalibrationRecord(kind, method, values, profile, digest, motor, hashes,
                             wavelength, center_id, json.dumps(report, ensure_ascii=False),
                             apply_sensitivity=sensitivity is not None)


def apply_calibration(task: TaskDraft, record: CalibrationRecord,
                      measurement_ids: Sequence[str]) -> TaskDraft:
    ids = set(measurement_ids)
    if not ids or ids - {r.id for r in task.measurements}:
        raise ValueError("请选择标定应用范围。")
    rows = []
    for row in task.measurements:
        if row.id in ids:
            if not row.sample_scattering:
                raise ValueError("请先选择标定应用对象的样品散射文件。")
            sample = read_ascii_scan(row.sample_scattering[0])
            if sample.detector_shape != task.profile.detector_shape:
                raise ValueError("样品尺寸与标定不符。")
            check_record(record, task, row, position(sample, task.profile))
            row = replace(row, **{record.kind: record})
        rows.append(row)
    return replace(task, measurements=tuple(rows))


def _legacy_profile(instrument: InstrumentConfig, path: Union[str, Path]) -> InstrumentProfile:
    return InstrumentProfile(instrument.detector_shape, instrument.pixel_size_x_mm,
                             instrument.pixel_size_y_mm, str(Path(path).resolve()), 0,
                             instrument.instrument_id, sensitivity_file=instrument.sensitivity_file)


def _legacy_measurements(info: SampleInfo, path: Union[str, Path]) -> tuple[MeasurementDraft, ...]:
    conditions = asdict(info.experimental_conditions)
    rows = []
    for measurement in info.measurements:
        values = asdict(measurement)
        for role in ROLES:
            values[role] = resolve_scan_paths(getattr(measurement, role), sample_info_path=path)
        rows.append(MeasurementDraft(**values, **conditions))
    return tuple(rows)


def import_legacy_instrument(task: TaskDraft, path: Union[str, Path]) -> TaskDraft:
    """Apply detector parameters and fixed mask from an instrument YAML."""
    instrument = read_instrument_config(path)
    compile_valid_pixel_mask(instrument.mask_definition)
    return replace(task, profile=_legacy_profile(instrument, path),
                   mask=instrument.mask_definition, mask_path=None)


def import_legacy_batch(task: TaskDraft, path: Union[str, Path]) -> TaskDraft:
    """Apply reduction options from a batch YAML."""
    return replace(task, options=read_batch_config(path))


def import_legacy_sample_info(task: TaskDraft, path: Union[str, Path]) -> TaskDraft:
    """Replace the measurement table with rows from a sample-information YAML."""
    return replace(task, measurements=_legacy_measurements(read_sample_info(path), path))


def import_legacy(instrument_path: Union[str, Path], batch_path: Union[str, Path],
                  sample_path: Union[str, Path]) -> TaskDraft:
    context = load_workflow_context(instrument_path, batch_path, sample_path)
    return TaskDraft(_legacy_profile(context.instrument, instrument_path), context.batch,
                     _legacy_measurements(context.sample_info, sample_path), context.instrument.mask_definition)
