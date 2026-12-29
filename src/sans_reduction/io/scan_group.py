"""Resolve and combine repeated ASCII scans declared in sample information."""

from collections.abc import Sequence
from datetime import datetime
import json
from numbers import Integral
from pathlib import Path
from typing import Optional, Union

import numpy as np

from sans_reduction.models import Scan
from sans_reduction.models.workflow import ScanReference

from .ascii_reader import read_ascii_scan


class ScanGeometryError(ValueError):
    """Identify the incompatible scan and the two geometry values."""

    def __init__(
            self, role: str, index: int, field: str,
            expected: Optional[tuple[int, int]], actual: Optional[tuple[int, int]],
    ) -> None:
        super().__init__(
            f"{role} scan detector {field} must match; scan 0 has "
            f"{expected}, scan {index} has {actual}."
        )
        self.index = index
        self.field = field
        self.expected = expected
        self.actual = actual


def resolve_scan_paths(
        references: Sequence[ScanReference],
        *,
        sample_info_path: Union[str, Path],
) -> tuple[Path, ...]:
    """Resolve scan references relative to the sample-information document."""

    source_path = Path(sample_info_path)
    base_directory = source_path.resolve().parent
    paths = []
    for reference in references:
        raw_path = (
            Path(f"{reference}.txt")
            if isinstance(reference, int)
            else Path(reference)
        )
        path = (
            raw_path
            if raw_path.is_absolute()
            else base_directory / raw_path
        )
        paths.append(path)
    return tuple(paths)


def read_scan_group(
        paths: Sequence[Union[str, Path]],
        *,
        scan_id: str,
        role: str,
) -> Scan:
    """Read repeated scans and sum compatible counts and references."""

    if isinstance(paths, (str, bytes)) or not isinstance(paths, Sequence):
        raise TypeError("paths must be a sequence.")
    resolved_paths = tuple(Path(path) for path in paths)
    if not resolved_paths:
        raise ValueError(f"{role} must contain at least one scan file.")
    if len({path.resolve() for path in resolved_paths}) != len(resolved_paths):
        raise ValueError(f"{role} must not contain duplicate scan files.")
    scans = tuple(read_ascii_scan(path) for path in resolved_paths)
    return combine_scans(scans, scan_id=scan_id, role=role)


def combine_scans(
        scans: Sequence[Scan],
        *,
        scan_id: str,
        role: str,
) -> Scan:
    """Sum repeated measurements after strict geometry validation."""

    if isinstance(scans, (str, bytes)) or not isinstance(scans, Sequence):
        raise TypeError("scans must be a sequence.")
    values = tuple(scans)
    if not values:
        raise ValueError(f"{role} must contain at least one scan.")
    if any(not isinstance(scan, Scan) for scan in values):
        raise TypeError("scans must contain only Scan objects.")
    for scan in values:
        scan.validate()

    first = values[0]
    for index, scan in enumerate(values[1:], start=1):
        if scan.detector_shape != first.detector_shape:
            raise ScanGeometryError(
                role, index, "shapes", first.detector_shape, scan.detector_shape
            )
        if scan.motor_positions != first.motor_positions:
            raise ScanGeometryError(
                role, index, "motor positions", first.motor_positions, scan.motor_positions
            )

    with np.errstate(over="ignore", invalid="ignore"):
        detector_data = np.sum(
            [
                np.asarray(scan.detector_data, dtype=np.float64)
                for scan in values
            ],
            axis=0,
            dtype=np.float64,
        )
    if not np.all(np.isfinite(detector_data)):
        raise ValueError(f"{role} scan summation produced non-finite counts.")

    source_files = [
        scan.source_file for scan in values if scan.source_file is not None
    ]
    combined = Scan(
        scan_id=scan_id,
        source_file=(source_files[0] if len(values) == 1 else None),
        end_time=_latest_end_time(values),
        motor_positions=first.motor_positions,
        count_time=_sum_optional_integers(
            values,
            "count_time",
        ),
        monitor_counts=_sum_optional_integers(
            values,
            "monitor_counts",
        ),
        parameters=_shared_parameters(values),
        detector_data=detector_data,
        processing_info={
            "combined_scan_count": str(len(values)),
            "combined_scan_ids_json": json.dumps(
                [scan.scan_id for scan in values],
                ensure_ascii=False,
            ),
            "combined_source_files_json": json.dumps(
                source_files,
                ensure_ascii=False,
            ),
        },
    )
    combined.validate()
    return combined


def detector_motor_position_mm(scan: Scan, *, role: str, index: int = 0) -> int:
    """Return the selected integer motor position from an experimental header."""

    positions = scan.motor_positions
    if positions is None:
        raise ValueError(
            f"{role} data header is missing 'motor positions'."
        )
    if not isinstance(positions, tuple) or len(positions) != 2:
        raise ValueError(
            f"{role} data header must contain exactly two motor positions."
        )
    if any(
        isinstance(position, bool)
        or not isinstance(position, Integral)
        for position in positions
    ):
        raise ValueError(
            f"{role} data header motor positions must be integer "
            "millimetres."
        )
    if type(index) is not int or index not in (0, 1):
        raise ValueError("motor position index must be 0 or 1.")
    return int(positions[index])


def _sum_optional_integers(
        scans: tuple[Scan, ...],
        field_name: str,
) -> Optional[int]:
    values = [getattr(scan, field_name) for scan in scans]
    if any(value is None for value in values):
        return None
    return int(sum(values))


def _latest_end_time(scans: tuple[Scan, ...]) -> Optional[datetime]:
    values = [scan.end_time for scan in scans if scan.end_time is not None]
    return None if not values else max(values)


def _shared_parameters(scans: tuple[Scan, ...]) -> dict[str, str]:
    first = scans[0].parameters
    return {
        key: value
        for key, value in first.items()
        if all(scan.parameters.get(key) == value for scan in scans[1:])
    }


__all__ = [
    "ScanGeometryError",
    "combine_scans",
    "detector_motor_position_mm",
    "read_scan_group",
    "resolve_scan_paths",
]
