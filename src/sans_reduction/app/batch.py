"""Batch reduction orchestration shared by the CLI and the desktop GUI."""

from collections.abc import Callable
from dataclasses import dataclass, replace, asdict
import json
import logging
from pathlib import Path
from typing import Any, Optional

import numpy as np

from sans_reduction.app.events import BatchEvent, BatchStage
from sans_reduction.app.output_paths import (
    preflight_outputs,
    resolve_output_paths,
    validate_scan_id_filename,
)
from sans_reduction.app.provenance import build_reduction_metadata
from sans_reduction.app.requests import BatchRequest
from sans_reduction.calibration import calculate_transmission
from sans_reduction.io import (
    load_workflow_context,
    prepare_workflow_measurement,
    resolve_workflow_reduction_config,
    write_iq_curve,
    write_reduction_snapshot,
)
from sans_reduction.models.workflow import MeasurementInfo
from sans_reduction.reduction import (
    ReductionInputs,
    ReductionResult,
    reduce_scan,
    resolve_absolute_calibration,
)


logger = logging.getLogger(__name__)

_NO_OP: Callable[[], bool] = lambda: False


class BatchCancelled(Exception):
    """Raised when a caller requested cancellation between measurements."""


@dataclass(frozen=True)
class MeasurementOutcome:
    """One measurement that was reduced and written to disk."""

    index: int
    measurement: MeasurementInfo
    output_stem: str
    user_output: Path
    snapshot_output: Path
    result: ReductionResult


@dataclass(frozen=True)
class BatchReport:
    """Completed measurements of one batch."""

    outcomes: tuple[MeasurementOutcome, ...]
    cancelled: bool = False


@dataclass(frozen=True)
class _PreparedMeasurement:
    index: int
    measurement: MeasurementInfo
    paths: dict[str, tuple[Path, ...]]
    sample_scan: Any
    empty_cell_scan: Optional[Any]
    motor_position: int
    output_stem: str
    user_output: Path
    snapshot_output: Path
    config: Any
    sample_transmission_result: Optional[Any]
    empty_cell_transmission_result: Optional[Any]
    absolute_calibration: Optional[Any]


class BatchRunner:
    """Reduce every measurement of one sample-information document.

    The runner emits ``BatchEvent`` objects through ``on_event`` and consults
    ``should_cancel`` between measurements.  It fails fast: the first error
    aborts the run, leaving earlier outputs in place and unwritten results
    absent from the returned report.
    """

    def __init__(
            self,
            request: BatchRequest,
            *,
            on_event: Optional[Callable[[BatchEvent], None]] = None,
            should_cancel: Optional[Callable[[], bool]] = None,
    ) -> None:
        if not isinstance(request, BatchRequest):
            raise TypeError("request must be a BatchRequest.")
        if on_event is not None and not callable(on_event):
            raise TypeError("on_event must be callable.")
        if should_cancel is not None and not callable(should_cancel):
            raise TypeError("should_cancel must be callable.")
        self._request = request
        self._on_event = on_event or (lambda event: None)
        self._should_cancel = should_cancel or _NO_OP
        self._completed: list[MeasurementOutcome] = []

    @property
    def outcomes(self) -> tuple[MeasurementOutcome, ...]:
        """Return the measurements written so far, even after a failure."""

        return tuple(self._completed)

    def run(self) -> BatchReport:
        """Reduce the whole batch and return the written measurements."""

        request = self._request
        logger.info(
            "Batch reduction started: instrument=%s batch=%s sample_info=%s "
            "output_dir=%s",
            request.instrument_config,
            request.batch_config,
            request.sample_info,
            request.output_dir,
        )
        if request.snapshot is None:
            context = load_workflow_context(
                request.instrument_config,
                request.batch_config,
                request.sample_info,
            )
        else:
            prepared = self.preflight()
            context = self._contexts[0]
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

        total = (len(sample_info.measurements) if request.snapshot is None
                 else len(request.snapshot.task.measurements))
        conditions = sample_info.experimental_conditions
        if request.snapshot is None:
            prepared = self._prepare_measurements(
                context, _required_roles(batch), total=total,
            )
        if self._should_cancel():
            raise BatchCancelled()

        for item in prepared:
            if request.snapshot is not None:
                context = self._contexts[item.index]
                instrument = context.instrument
                conditions = context.sample_info.experimental_conditions
                from sans_reduction.app.tasks import verify_sources
                verify_sources(request.snapshot)
            if self._should_cancel():
                raise BatchCancelled()
            self._on_event(_event(
                BatchStage.REDUCE, item, total,
            ))
            result = reduce_scan(
                ReductionInputs(
                    sample_scattering=item.sample_scan,
                    empty_cell_scattering=item.empty_cell_scan,
                    valid_pixel_mask=context.valid_pixel_mask,
                    sensitivity_map=context.sensitivity_map,
                ),
                item.config,
                metadata=build_reduction_metadata(
                    instrument_config_path=request.instrument_config,
                    batch_config_path=request.batch_config,
                    sample_info_path=request.sample_info,
                    instrument=instrument,
                    conditions=conditions,
                    measurement=item.measurement,
                    paths=item.paths,
                    motor_position=item.motor_position,
                    output_stem=item.output_stem,
                    user_output=item.user_output,
                    snapshot_output=item.snapshot_output,
                    sample_transmission_result=(
                        item.sample_transmission_result
                    ),
                    empty_cell_transmission_result=(
                        item.empty_cell_transmission_result
                    ),
                ) if request.snapshot is None else self._task_metadata(item),
                absolute_calibration=item.absolute_calibration,
            )
            self._log_reduced(item, result)
            self._write_outputs(
                request,
                item,
                result,
                instrument=instrument,
                mask_definition=mask_definition,
            )
            self._completed.append(MeasurementOutcome(
                index=item.index,
                measurement=item.measurement,
                output_stem=item.output_stem,
                user_output=item.user_output,
                snapshot_output=item.snapshot_output,
                result=result,
            ))
            self._on_event(_event(BatchStage.WRITE, item, total))

        logger.info(
            "Batch reduction completed: measurements=%d",
            len(self._completed),
        )
        return BatchReport(outcomes=tuple(self._completed))

    def _task_contexts(self):
        from sans_reduction.app.tasks import workflow_contexts
        self._contexts = workflow_contexts(self._request.snapshot)
        return self._contexts

    def preflight(self) -> list[_PreparedMeasurement]:
        """Prepare all selected inputs and output targets without writing."""
        if self._request.snapshot is None:
            context = load_workflow_context(self._request.instrument_config,
                                            self._request.batch_config,
                                            self._request.sample_info)
            return self._prepare_measurements(context, _required_roles(context.batch),
                                              total=len(context.sample_info.measurements))
        contexts = self._task_contexts()
        prepared = []
        for index, context in enumerate(contexts):
            items = self._prepare_measurements(context, _required_roles(context.batch),
                                               total=len(contexts), progress_offset=index)
            prepared.append(replace(items[0], index=index))
        stems = [item.output_stem.casefold() for item in prepared]
        if len(stems) != len(set(stems)):
            raise ValueError("所选测量产生了重复输出名称。")
        from sans_reduction.app.tasks import verify_sources
        verify_sources(self._request.snapshot)
        return prepared

    def _task_metadata(self, item):
        snapshot = self._request.snapshot
        row = snapshot.task.measurements[item.index]
        return {
            "task_format_version": 1,
            "measurement_id": row.id,
            "instrument_profile": asdict(snapshot.task.profile),
            "reduction_options": asdict(snapshot.task.options),
            "measurement": asdict(row),
            "source_sha256": dict(snapshot.source_hashes),
            "geometry": {"beam_center": json.loads(row.center.report_json),
                         "distance": json.loads(row.distance.report_json),
                         "beam_center_pixel": list(row.center.values),
                         "sample_detector_distance_mm": row.distance.values[0]},
            "input_files": {role: [str(p) for p in paths] for role, paths in item.paths.items()},
            "transmission_measurements": {
                "sample": (item.sample_transmission_result.to_mapping()
                           if item.sample_transmission_result is not None else None),
                "empty_cell": (item.empty_cell_transmission_result.to_mapping()
                               if item.empty_cell_transmission_result is not None else None),
                "direct_beam_role": "air_direct",
            },
            "output_files": {"user_iq_curve": str(item.user_output),
                             "developer_snapshot": str(item.snapshot_output)},
        }

    def _prepare_measurements(
            self,
            context,
            required_roles: list[str],
            *,
            total: int,
            progress_offset: int = 0,
    ) -> list[_PreparedMeasurement]:
        request = self._request
        batch = context.batch
        instrument = context.instrument
        valid_pixel_mask = context.valid_pixel_mask
        prepared: list[_PreparedMeasurement] = []
        scan_cache: dict[Path, Any] = {}
        output_stems: set[str] = set()

        for index, measurement in enumerate(
                context.sample_info.measurements
        ):
            if self._should_cancel():
                raise BatchCancelled()
            self._on_event(BatchEvent(
                stage=BatchStage.PREPARE,
                index=index + progress_offset,
                total=total,
                sample_name=measurement.sample_name,
            ))
            workflow_measurement = prepare_workflow_measurement(
                context,
                index,
                roles=required_roles,
                scan_cache=scan_cache,
                validate_all_paths=self._request.snapshot is None,
            )
            paths = workflow_measurement.paths
            sample_scan = workflow_measurement.scans["sample_scattering"]
            motor_position = (
                workflow_measurement.detector_motor_position_mm
            )
            output_stem = workflow_measurement.output_stem
            validate_scan_id_filename(output_stem)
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
                self._on_event(BatchEvent(
                    stage=BatchStage.TRANSMIT,
                    index=index + progress_offset,
                    total=total,
                    sample_name=measurement.sample_name,
                    output_stem=output_stem,
                ))
                air_direct_scan = workflow_measurement.scans["air_direct"]
                sample_direct_scan = workflow_measurement.scans[
                    "sample_direct"
                ]
                sample_transmission_result = calculate_transmission(
                    air_direct_scan,
                    sample_direct_scan,
                    normalization_mode=batch.normalization_mode,
                    valid_pixel_mask=valid_pixel_mask,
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
                if batch.subtract_empty_cell:
                    empty_cell_direct_scan = workflow_measurement.scans[
                        "empty_cell_direct"
                    ]
                    empty_cell_transmission_result = calculate_transmission(
                        air_direct_scan,
                        empty_cell_direct_scan,
                        normalization_mode=batch.normalization_mode,
                        valid_pixel_mask=valid_pixel_mask,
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

            conditions = (
                context.sample_info.experimental_conditions
            )
            shares_direct_reference = batch.absolute_calibration.enabled
            sample_transmission_uncertainty = None
            empty_cell_transmission_uncertainty = None
            if sample_transmission_result is not None:
                sample_transmission_uncertainty = (
                    sample_transmission_result
                    .independent_relative_uncertainty(
                        shared_direct_reference=shares_direct_reference,
                    )
                )
            if empty_cell_transmission_result is not None:
                empty_cell_transmission_uncertainty = (
                    empty_cell_transmission_result
                    .independent_relative_uncertainty(
                        shared_direct_reference=shares_direct_reference,
                    )
                )
            config = resolve_workflow_reduction_config(
                dtz_index=context.dtz_index,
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
                sample_transmission_relative_uncertainty=(
                    sample_transmission_uncertainty
                ),
                empty_cell_transmission_relative_uncertainty=(
                    empty_cell_transmission_uncertainty
                ),
            )
            absolute_calibration = None
            if batch.absolute_calibration.enabled:
                self._on_event(BatchEvent(
                    stage=BatchStage.CALIBRATE,
                    index=index + progress_offset,
                    total=total,
                    sample_name=measurement.sample_name,
                    output_stem=output_stem,
                ))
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
                    transmission_reference_is_shared=(
                        shares_direct_reference
                    ),
                    normalization_mode=batch.normalization_mode,
                    valid_pixel_mask=valid_pixel_mask,
                    sensitivity_map=context.sensitivity_map,
                    threshold_ratio=calibration_config.threshold_ratio,
                    morphology_size=calibration_config.morphology_size,
                    smoothing_sigma_pixels=(
                        calibration_config.smoothing_sigma_pixels
                    ),
                    roi_dilation_iterations=(
                        calibration_config.roi_dilation_iterations
                    ),
                )
            user_output, snapshot_output = resolve_output_paths(
                request.output_dir,
                output_stem,
            )
            preflight_outputs(
                user_output,
                snapshot_output,
                overwrite=request.overwrite,
            )
            logger.info(
                "Measurement prepared: index=%d sample=%s "
                "detector_motor_position_mm=%d output_stem=%s",
                index,
                measurement.sample_name,
                motor_position,
                output_stem,
            )
            prepared.append(_PreparedMeasurement(
                index=index,
                measurement=measurement,
                paths=paths,
                sample_scan=sample_scan,
                empty_cell_scan=empty_cell_scan,
                motor_position=motor_position,
                output_stem=output_stem,
                user_output=user_output,
                snapshot_output=snapshot_output,
                config=config,
                sample_transmission_result=sample_transmission_result,
                empty_cell_transmission_result=(
                    empty_cell_transmission_result
                ),
                absolute_calibration=absolute_calibration,
            ))
        return prepared

    @staticmethod
    def _log_reduced(
            item: _PreparedMeasurement,
            result: ReductionResult,
    ) -> None:
        logger.info(
            "Measurement reduced: output_stem=%s q_points=%d "
            "intensity_unit=%s",
            item.output_stem,
            len(result.iq_curve),
            result.iq_curve.intensity_unit,
        )
        if result.absolute_calibration is not None:
            logger.info(
                "Absolute calibration applied: output_stem=%s method=%s "
                "factor=%.12g incident_intensity=%.12g",
                item.output_stem,
                result.absolute_calibration.method,
                result.absolute_calibration.scale_factor,
                result.absolute_calibration.calibration.incident_intensity,
            )

    def _write_outputs(
            self,
            request: BatchRequest,
            item: _PreparedMeasurement,
            result: ReductionResult,
            *,
            instrument,
            mask_definition,
    ) -> None:
        resolved_mask_mapping = {
            "detector_shape": list(instrument.detector_shape),
            "regions": [
                region.to_dict() for region in mask_definition.regions
            ],
        }
        source_groups = {
            **item.paths,
            "instrument_configuration": (request.instrument_config,),
            "batch_configuration": (request.batch_config,),
            "sample_information": (request.sample_info,),
        }
        if request.snapshot is not None:
            from sans_reduction.app.tasks import verify_sources
            verify_sources(request.snapshot)
            row = request.snapshot.task.measurements[item.index]
            source_groups = {role: paths for role, paths in item.paths.items()
                             if role in _required_roles(request.snapshot.task.options)}
            source_groups["geometry_calibration"] = tuple(
                Path(p) for p in dict((*row.center.sources, *row.distance.sources))
                if p != instrument.sensitivity_file)
            if request.snapshot.task.mask_path:
                source_groups["mask"] = (Path(request.snapshot.task.mask_path),)
        write_reduction_snapshot(
            result,
            item.snapshot_output,
            raw_input_path=item.paths["sample_scattering"][0],
            empty_cell_input_path=(
                None
                if item.empty_cell_scan is None
                else item.paths["empty_cell_scattering"][0]
            ),
            config_path=request.batch_config,
            mask_definition=mask_definition,
            resolved_mask_mapping=resolved_mask_mapping,
            source_document_groups=source_groups,
            command_line=list(request.command_line),
            overwrite=request.overwrite,
            expected_source_hashes=(dict(request.snapshot.source_hashes)
                                    if request.snapshot is not None else None),
        )
        write_iq_curve(
            result,
            item.user_output,
            overwrite=request.overwrite,
        )
        logger.info(
            "Measurement outputs written: iq=%s snapshot=%s",
            item.user_output,
            item.snapshot_output,
        )


def _required_roles(batch) -> list[str]:
    required_roles = ["sample_scattering"]
    if batch.subtract_empty_cell:
        required_roles.append("empty_cell_scattering")
    if batch.apply_transmission:
        required_roles.extend(("air_direct", "sample_direct"))
        if batch.subtract_empty_cell:
            required_roles.append("empty_cell_direct")
    elif batch.absolute_calibration.enabled:
        required_roles.append("air_direct")
    return required_roles


def _event(
        stage: BatchStage,
        item: _PreparedMeasurement,
        total: int,
) -> BatchEvent:
    return BatchEvent(
        stage=stage,
        index=item.index,
        total=total,
        sample_name=item.measurement.sample_name,
        output_stem=item.output_stem,
    )


__all__ = [
    "BatchCancelled",
    "BatchReport",
    "BatchRunner",
    "MeasurementOutcome",
]
