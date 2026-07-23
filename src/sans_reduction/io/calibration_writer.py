"""Write beam-centre calibration reports as UTF-8 YAML."""

import os
from pathlib import Path
import tempfile
from typing import Union

import yaml

from sans_reduction.calibration import BeamCenterCalibrationResult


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
    path = _as_yaml_path(output_path)
    if path.exists() and path.is_dir():
        raise ValueError(f"Output path is a directory: {path}")
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Output file already exists: {path}. "
            "Set overwrite=True to replace it."
        )

    text = format_beam_center_calibration(result)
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
            "beam-centre calibration output must use .yaml or .yml."
        )
    return path


__all__ = [
    "format_beam_center_calibration",
    "write_beam_center_calibration",
]
