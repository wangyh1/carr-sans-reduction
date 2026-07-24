"""Write calibration reports as UTF-8 YAML."""

import os
from pathlib import Path
import tempfile
from typing import Union

import yaml

from sans_reduction.calibration import (
    BeamCenterCalibrationResult,
    DetectorDistanceOffsetCalibrationResult,
    TransmissionResult,
)


def format_beam_center_calibration(
        result: BeamCenterCalibrationResult,
) -> str:
    """Return one human-readable and machine-readable YAML report."""

    if not isinstance(result, BeamCenterCalibrationResult):
        raise TypeError(
            "result must be a BeamCenterCalibrationResult object."
        )
    return yaml.safe_dump(
        result.to_mapping(),
        allow_unicode=True,
        sort_keys=False,
    )


def write_beam_center_calibration(
        result: BeamCenterCalibrationResult,
        output_path: Union[str, Path],
        *,
        overwrite: bool = False,
) -> None:
    """Atomically write one beam-centre calibration YAML report."""

    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be a boolean.")
    text = format_beam_center_calibration(result)
    _write_calibration_report(
        text,
        output_path,
        overwrite=overwrite,
    )


def format_detector_distance_offset_calibration(
        result: DetectorDistanceOffsetCalibrationResult,
) -> str:
    """Return one detector-distance offset calibration YAML report."""

    if not isinstance(result, DetectorDistanceOffsetCalibrationResult):
        raise TypeError(
            "result must be a "
            "DetectorDistanceOffsetCalibrationResult object."
        )
    return yaml.safe_dump(
        result.to_mapping(),
        allow_unicode=True,
        sort_keys=False,
    )


def write_detector_distance_offset_calibration(
        result: DetectorDistanceOffsetCalibrationResult,
        output_path: Union[str, Path],
        *,
        overwrite: bool = False,
) -> None:
    """Atomically write one detector-distance offset YAML report."""

    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be a boolean.")
    text = format_detector_distance_offset_calibration(result)
    _write_calibration_report(
        text,
        output_path,
        overwrite=overwrite,
    )


def format_transmission_calculation(
        result: TransmissionResult,
) -> str:
    """Return one direct/transmitted-beam calculation YAML report."""

    if not isinstance(result, TransmissionResult):
        raise TypeError(
            "result must be a TransmissionResult object."
        )
    return yaml.safe_dump(
        result.to_mapping(),
        allow_unicode=True,
        sort_keys=False,
    )


def write_transmission_calculation(
        result: TransmissionResult,
        output_path: Union[str, Path],
        *,
        overwrite: bool = False,
) -> None:
    """Atomically write one transmission calculation YAML report."""

    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be a boolean.")
    text = format_transmission_calculation(result)
    _write_calibration_report(
        text,
        output_path,
        overwrite=overwrite,
    )


def _write_calibration_report(
        text: str,
        output_path: Union[str, Path],
        *,
        overwrite: bool,
) -> None:
    path = _as_yaml_path(output_path)
    if path.exists() and path.is_dir():
        raise ValueError(f"Output path is a directory: {path}")
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Output file already exists: {path}. "
            "Set overwrite=True to replace it."
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.",
        suffix=path.suffix,
        dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(
            file_descriptor,
            "w",
            encoding="utf-8",
            newline="\n",
        ) as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    except BaseException:
        try:
            os.close(file_descriptor)
        except OSError:
            pass
        temporary_path.unlink(missing_ok=True)
        raise


def _as_yaml_path(output_path: Union[str, Path]) -> Path:
    try:
        path = Path(output_path)
    except TypeError as error:
        raise TypeError(
            "output_path must be a string or pathlib.Path."
        ) from error
    if not path.name:
        raise ValueError("output_path must identify a file.")
    if path.suffix.casefold() not in {".yaml", ".yml"}:
        raise ValueError(
            "calibration output must use .yaml or .yml."
        )
    return path


__all__ = [
    "format_beam_center_calibration",
    "format_detector_distance_offset_calibration",
    "format_transmission_calculation",
    "write_beam_center_calibration",
    "write_detector_distance_offset_calibration",
    "write_transmission_calculation",
]
