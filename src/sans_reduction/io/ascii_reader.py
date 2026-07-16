"""
ASCII reader for SANS raw data files.

This module converts instrument ASCII files
into internal Scan objects.
"""

from pathlib import Path
from typing import Dict, List, Union

import numpy as np

from sans_reduction.models import Scan


def read_ascii_scan(file_path: Union[str, Path]) -> Scan:
    """
    Read one ASCII SANS scan file.

    Parameters
    ----------
    file_path:
        Path to ASCII data file.

    Returns
    -------
    Scan
        Parsed scan object.
    """

    path = Path(file_path)

    if not path.exists():
        raise FileNotFoundError(
            f"File not found: {file_path}"
        )

    header, matrix = _parse_ascii_file(path)

    scan_id = path.stem

    scan = Scan(
        scan_id=scan_id,
        source_file=str(path),
        parameters=header,
        detector_data=matrix
    )

    scan.validate()

    return scan


def _parse_ascii_file(path: Path):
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

    header = _parse_header(header_lines)
    matrix = _parse_matrix(matrix_lines)

    return header, matrix


def _is_separator_line(line):

    stripped = line.strip()
    return (
        stripped.startswith("#")
        and len(stripped.replace("#","")) == 0
    )


def _parse_header(lines: List[str]) -> Dict[str, str]:
    """
    Parse key=value header lines.
    """

    parameters = {}
    for line in lines:
        line = line.lstrip("#").strip()
        if "=" not in line:
            continue

        key, value = line.split("=",maxsplit=1)
        parameters[key.strip()] = value.strip()

    return parameters


def _parse_matrix(lines: List[str]):
    """
    Convert detector text into numpy array.
    """

    rows = []

    for line in lines:
        values = line.split(",")
        row = [float(v.strip()) for v in values if v.strip()]
        rows.append(row)

    matrix = np.array(rows)

    return matrix
