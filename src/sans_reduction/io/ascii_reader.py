"""
ASCII reader for SANS raw data files.

This module converts instrument ASCII files
into internal Scan objects.
"""

import logging
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import numpy as np

from sans_reduction.models import Scan


logger = logging.getLogger(__name__)

_BEIJING_TIMEZONE = timezone(timedelta(hours=8))
_MOTOR_POSITION_TOLERANCE_MM = 0.01
_COUNT_TIME_TOLERANCE_S = 1e-6


def read_ascii_scan(file_path: Union[str, Path], *, strict: bool = False) -> Scan:
    """
    Read one ASCII SANS scan file.

    Parameters
    ----------
    file_path:
        Path to ASCII data file.
    strict:
        Reject duplicate header keys and missing detector cells before merging.

    Returns
    -------
    Scan
        Parsed scan object.
    """

    if not isinstance(strict, bool):
        raise TypeError("strict must be a boolean.")
    path = Path(file_path)
    logger.debug("Reading ASCII scan: path=%s", path)

    if not path.exists():
        raise FileNotFoundError(
            f"File not found: {file_path}"
        )

    header, matrix = _parse_ascii_file(path, strict=strict)

    end_time = _pop_end_time(header)
    motor_positions = _pop_motor_positions(header)
    count_time = _pop_near_integer_parameter(
        header,
        "count time",
        tolerance=_COUNT_TIME_TOLERANCE_S,
        unit="s",
    )
    monitor_counts = _pop_integer_parameter(header, "monitor counts")

    scan_id = path.stem

    scan = Scan(
        scan_id=scan_id,
        source_file=str(path),
        end_time=end_time,
        motor_positions=motor_positions,
        count_time=count_time,
        monitor_counts=monitor_counts,
        parameters=header,
        detector_data=matrix
    )

    scan.validate()

    logger.debug(
        "ASCII scan parsed: id=%s detector_shape=%s header_fields=%d",
        scan.scan_id,
        scan.detector_shape,
        len(scan.parameters),
    )

    return scan


def _parse_ascii_file(path: Path, *, strict: bool):
    """
    Parse ASCII file into header and matrix.

    Returns
    -------
    header:
        Dictionary of parameters.

    matrix:
        Detector matrix.
    """

    header_lines = []
    matrix_lines = []

    reading_matrix = False

    with path.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            if _is_separator_line(line):
                reading_matrix = True
                continue
            if not reading_matrix:
                header_lines.append(line)
            else:
                matrix_lines.append(line)

    header = _parse_header(header_lines, strict=strict)
    matrix = _parse_matrix(matrix_lines, strict=strict)

    return header, matrix


def _is_separator_line(line):

    stripped = line.strip()
    return (
        stripped.startswith("#")
        and len(stripped.replace("#","")) == 0
    )


def _parse_header(lines: List[str], *, strict: bool) -> Dict[str, str]:
    """
    Parse key=value header lines.
    """

    parameters = {}
    for line in lines:
        line = line.lstrip("#").strip()
        if "=" not in line:
            continue

        key, value = line.split("=", maxsplit=1)
        key = key.strip()
        if strict and key in parameters:
            raise ValueError(f"扫描头字段重复：{key}。")
        parameters[key] = value.strip()

    return parameters


def _pop_end_time(parameters: Dict[str, str]) -> Optional[datetime]:
    """Combine the header date and time as a Beijing end time."""

    date_value = parameters.get("date")
    time_value = parameters.get("time")

    if date_value is None and time_value is None:
        return None
    if date_value is None or time_value is None:
        missing_key = "date" if date_value is None else "time"
        raise ValueError(
            f"Header parameter {missing_key!r} is required when the other "
            "end-time component is present."
        )

    try:
        end_time = datetime.strptime(
            f"{date_value} {time_value}",
            "%Y/%m/%d %H:%M:%S",
        ).replace(tzinfo=_BEIJING_TIMEZONE)
    except ValueError as error:
        raise ValueError(
            "Header parameters 'date' and 'time' must use "
            "YYYY/M/D and H:MM:SS formats."
        ) from error

    parameters.pop("date")
    parameters.pop("time")
    return end_time


def _pop_motor_positions(
        parameters: Dict[str, str]
) -> Optional[Tuple[int, int]]:
    """Extract two nominal integer motor positions in millimetres."""

    raw_value = parameters.get("motor positions")
    if raw_value is None:
        return None

    raw_positions = raw_value.split(",")
    if len(raw_positions) != 2:
        raise ValueError(
            "Header parameter 'motor positions' must contain exactly two "
            "comma-separated values."
        )

    positions = tuple(
        _as_near_integer(
            value.strip(),
            name=f"motor positions[{index}]",
            tolerance=_MOTOR_POSITION_TOLERANCE_MM,
            unit="mm",
        )
        for index, value in enumerate(raw_positions)
    )

    parameters.pop("motor positions")
    return positions


def _pop_near_integer_parameter(
        parameters: Dict[str, str],
        key: str,
        *,
        tolerance: float,
        unit: str,
) -> Optional[int]:
    """Extract an optional value that is within tolerance of an integer."""

    raw_value = parameters.get(key)
    if raw_value is None:
        return None

    value = _as_near_integer(
        raw_value,
        name=key,
        tolerance=tolerance,
        unit=unit,
    )
    parameters.pop(key)
    return value


def _as_near_integer(
        raw_value: str,
        *,
        name: str,
        tolerance: float,
        unit: str,
) -> int:
    """Normalize an instrument readback that is close to an integer."""

    try:
        value = float(raw_value)
    except ValueError as error:
        raise ValueError(
            f"Header parameter {name!r} must be a number."
        ) from error

    if not math.isfinite(value):
        raise ValueError(
            f"Header parameter {name!r} must be a finite number."
        )

    nearest_integer = int(round(value))
    if not math.isclose(
        value,
        nearest_integer,
        rel_tol=0.0,
        abs_tol=tolerance,
    ):
        raise ValueError(
            f"Header parameter {name!r} must be within {tolerance:g} "
            f"{unit} of an integer."
        )

    return nearest_integer


def _pop_integer_parameter(
        parameters: Dict[str, str],
        key: str
) -> Optional[int]:
    """Extract one optional integer header parameter."""

    raw_value = parameters.get(key)
    if raw_value is None:
        return None

    try:
        value = int(raw_value)
    except ValueError as error:
        raise ValueError(
            f"Header parameter {key!r} must be an integer."
        ) from error

    parameters.pop(key)
    return value


def _parse_matrix(lines: List[str], *, strict: bool):
    """
    Convert detector text into numpy array.
    """

    rows = []

    for index, line in enumerate(lines, start=1):
        values = line.split(",")
        if strict:
            if values[-1] == "":
                values.pop()
            if not values or any(not value.strip() for value in values):
                raise ValueError(f"探测器矩阵第 {index} 行缺少像素计数。")
            if rows and len(values) != len(rows[0]):
                raise ValueError(f"探测器矩阵第 {index} 行与首行的像素数不一致。")
        row = [float(v.strip()) for v in values if v.strip()]
        rows.append(row)

    matrix = np.array(rows)

    return matrix
