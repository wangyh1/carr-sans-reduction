"""Immutable task values independent of persistence and GUI widgets."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Optional
from uuid import uuid4
import math

from sans_reduction.models.workflow import (
    BatchConfig, CARR_SANS_INSTRUMENT_ID, MeasurementInfo,
    _validate_sensitivity_file,
)
from sans_reduction.reduction.mask import MaskDefinition


ROLES = ("sample_scattering", "empty_cell_scattering", "sample_direct",
         "empty_cell_direct", "air_direct")


@dataclass(frozen=True)
class InstrumentProfile:
    detector_shape: tuple[int, int]
    pixel_size_x_mm: float
    pixel_size_y_mm: float
    source: str
    dtz_index: int
    instrument_id: str = CARR_SANS_INSTRUMENT_ID
    sensitivity_file: Optional[str] = None

    def __post_init__(self) -> None:
        _validate_sensitivity_file(self.sensitivity_file)
        shape = MaskDefinition(self.detector_shape, ()).detector_shape
        object.__setattr__(self, "detector_shape", shape)
        for name in ("pixel_size_x_mm", "pixel_size_y_mm"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{name} must be numeric.")
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive.")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("探测器参数必须填写来源。")
        if type(self.dtz_index) is not int or self.dtz_index != 0:
            raise ValueError("CARR dtz 对应 motor positions 第一项（索引 0）。")
        if self.instrument_id != CARR_SANS_INSTRUMENT_ID:
            raise ValueError("Unsupported instrument_id.")


@dataclass(frozen=True)
class CalibrationRecord:
    """Reviewed numerical result with immutable dependency fingerprints."""

    kind: str
    method: str
    values: tuple[float, ...]
    profile: InstrumentProfile
    mask_digest: str
    motor_position_mm: int
    sources: tuple[tuple[str, str], ...] = ()
    wavelength_angstrom: Optional[float] = None
    beam_center_id: Optional[str] = None
    report_json: str = "{}"
    id: str = field(default_factory=lambda: uuid4().hex)
    apply_sensitivity: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.profile, InstrumentProfile):
            raise TypeError("profile must be InstrumentProfile.")
        if not isinstance(self.apply_sensitivity, bool):
            raise TypeError("apply_sensitivity must be a boolean.")
        if self.apply_sensitivity and self.profile.sensitivity_file not in dict(self.sources):
            raise ValueError("Missing sensitivity calibration source.")
        if type(self.motor_position_mm) is not int:
            raise TypeError("motor_position_mm must be an integer in mm.")
        if not isinstance(self.report_json, str):
            raise TypeError("report_json must be JSON text.")
        if not isinstance(json.loads(self.report_json), dict):
            raise ValueError("report_json must describe a mapping.")
        if not isinstance(self.method, str) or not self.method.strip():
            raise ValueError("Calibration method must be named.")
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Calibration ID must be nonempty text.")
        if self.wavelength_angstrom is not None:
            value = self.wavelength_angstrom
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError("Calibration wavelength must be finite and positive.")
        if self.kind not in ("center", "distance"):
            raise ValueError("Unknown calibration kind.")
        values = tuple(self.values)
        if len(values) != (2 if self.kind == "center" else 1):
            raise ValueError("Calibration values have the wrong length.")
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not math.isfinite(v) for v in values):
            raise ValueError("Calibration values must be finite numbers.")
        if self.kind == "distance" and values[0] <= 0:
            raise ValueError("样探距必须大于零。")
        if self.kind == "center":
            h, w = self.profile.detector_shape
            if not (0 <= values[0] < w and 0 <= values[1] < h):
                raise ValueError("束心超出探测器。")
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "sources", tuple(tuple(v) for v in self.sources))


@dataclass(frozen=True)
class MeasurementDraft:
    sample_name: str = ""
    sample_thickness_mm: Optional[float] = None
    wavelength_angstrom: Optional[float] = None
    sample_aperture_diameter_mm: Optional[float] = None
    sample_scattering: tuple[str, ...] = ()
    empty_cell_scattering: tuple[str, ...] = ()
    sample_direct: tuple[str, ...] = ()
    empty_cell_direct: tuple[str, ...] = ()
    air_direct: tuple[str, ...] = ()
    air_direct_attenuator_transmission: Optional[float] = None
    air_direct_attenuator_relative_standard_uncertainty: float = 0.0
    center: Optional[CalibrationRecord] = None
    distance: Optional[CalibrationRecord] = None
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Measurement ID must be nonempty text.")
        for name in ("center", "distance"):
            record = getattr(self, name)
            if record is not None and (not isinstance(record, CalibrationRecord) or record.kind != name):
                raise TypeError(f"{name} requires a matching CalibrationRecord.")
        for role in ROLES:
            refs = getattr(self, role)
            if isinstance(refs, (str, bytes)):
                raise TypeError(f"{role} must be a sequence of file paths.")
            paths = tuple(str(Path(p).resolve()) for p in refs)
            if len(paths) != len(set(paths)):
                raise ValueError(f"{role}: 同一文件不能重复加入扫描组。")
            object.__setattr__(self, role, paths)

    def measurement_info(self) -> MeasurementInfo:
        return MeasurementInfo(
            sample_name=self.sample_name,
            sample_thickness_mm=self.sample_thickness_mm,
            **{role: getattr(self, role) for role in ROLES},
            air_direct_attenuator_transmission=self.air_direct_attenuator_transmission,
            air_direct_attenuator_relative_standard_uncertainty=(
                self.air_direct_attenuator_relative_standard_uncertainty),
        )


@dataclass(frozen=True)
class TaskDraft:
    profile: Optional[InstrumentProfile] = None
    options: BatchConfig = field(default_factory=lambda: BatchConfig(CARR_SANS_INSTRUMENT_ID))
    measurements: tuple[MeasurementDraft, ...] = ()
    mask: Optional[MaskDefinition] = None
    mask_path: Optional[str] = None

    def __post_init__(self) -> None:
        rows = tuple(self.measurements)
        if self.profile is not None and not isinstance(self.profile, InstrumentProfile):
            raise TypeError("profile must be InstrumentProfile or None.")
        if self.mask is not None and not isinstance(self.mask, MaskDefinition):
            raise TypeError("mask must be MaskDefinition or None.")
        if self.mask_path is not None:
            object.__setattr__(self, "mask_path", str(Path(self.mask_path).resolve()))
        if any(not isinstance(row, MeasurementDraft) for row in rows):
            raise TypeError("measurements must contain MeasurementDraft values.")
        if len({row.id for row in rows}) != len(rows):
            raise ValueError("Measurement IDs must be unique.")
        if not isinstance(self.options, BatchConfig):
            raise TypeError("options must be BatchConfig.")
        object.__setattr__(self, "measurements", rows)


@dataclass(frozen=True)
class TaskSnapshot:
    task: TaskDraft
    source_hashes: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.task, TaskDraft) or not self.task.measurements or self.task.profile is None:
            raise ValueError("Snapshot requires a populated task and instrument profile.")
        object.__setattr__(self, "source_hashes", tuple(tuple(v) for v in self.source_hashes))


@dataclass(frozen=True)
class ValidationIssue:
    measurement_id: str
    field: str
    message: str
