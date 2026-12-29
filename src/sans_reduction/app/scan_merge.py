"""Prepare a standalone raw scan merge for review and export."""

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Optional, Sequence, Union

from sans_reduction.io.ascii_reader import read_ascii_scan
from sans_reduction.io.ascii_writer import validate_merge_scan
from sans_reduction.io.scan_group import ScanGeometryError, combine_scans
from sans_reduction.models import Scan
from sans_reduction.reduction import ScanSnapshot


_CONDITIONS = {
    "样品名": ("sample", "sample name", "样品名"),
    "波长": ("wavelength", "wavelength angstrom", "波长"),
    "光阑": (
        "aperture", "sample aperture", "aperture diameter", "sample aperture diameter",
        "aperture mm", "aperture diameter mm", "sample aperture diameter mm", "光阑",
    ),
    "束挡状态": (
        "beamstop", "beam stop", "beamstop state", "beamstop status",
        "beam stop state", "beam stop status", "束挡状态",
    ),
}
_CONDITION_LABELS = {name: label for label, names in _CONDITIONS.items() for name in names}


@dataclass(frozen=True)
class ScanMergeRow:
    path: Path
    title: str = ""
    motor_positions: Optional[tuple[int, int]] = None
    monitor_counts: Optional[int] = None
    count_time: Optional[int] = None
    error: str = ""


@dataclass(frozen=True)
class ScanMergePreview:
    rows: tuple[ScanMergeRow, ...]
    scan: Optional[ScanSnapshot]
    missing_conditions: tuple[str, ...] = ()


def _condition_value(label: str, value: str) -> Union[str, Decimal]:
    if label not in ("波长", "光阑"):
        return value
    try:
        number = Decimal(value)
    except InvalidOperation:
        # Values with an explicit unit are compared as recorded.
        return value
    if not number.is_finite():
        raise ValueError(f"{label}必须为有限值。")
    return number


def _check_conditions(
        scan: Scan, index: int, references: dict[str, tuple[int, str]],
) -> set[str]:
    """Compare each known field against its first available value."""
    present = set()
    for key, value in scan.parameters.items():
        name = " ".join(key.casefold().replace("_", " ").replace("-", " ").split())
        label = _CONDITION_LABELS.get(name)
        if not label or not value:
            continue
        current = _condition_value(label, value)
        other_index, other = references.setdefault(label, (index, value))
        if current != _condition_value(label, other):
            raise ValueError(f"{label}（{key}）为 {value}，与第 {other_index + 1} 行的 {other} 不符。")
        present.add(label)
    return present


def preview_scan_merge(
        paths: Sequence[Union[str, Path]],
        *,
        should_cancel: Optional[Callable[[], bool]] = None,
) -> ScanMergePreview:
    """Read each file once and retain only the merged matrix for saving."""
    if isinstance(paths, (str, bytes)) or not isinstance(paths, Sequence):
        raise TypeError("paths must be a sequence of scan files.")
    if len(paths) < 2:
        raise ValueError("请至少选择两份原始扫描。")
    rows = []
    scans = []
    seen = {}
    references = {}
    complete = set(_CONDITIONS)
    for index, path in enumerate(map(Path, paths)):
        if should_cancel is not None and should_cancel():
            raise InterruptedError("已取消合并预览。")
        row = ScanMergeRow(path)
        try:
            stat = path.stat()
            identity = (stat.st_dev, stat.st_ino) if stat.st_ino else path.resolve()
            if identity in seen:
                raise ValueError(f"与第 {seen[identity] + 1} 行重复。")
            seen[identity] = index
            scan = read_ascii_scan(path, strict=True)
            row = ScanMergeRow(
                path, scan.parameters.get("scan title", ""),
                scan.motor_positions, scan.monitor_counts, scan.count_time,
            )
            validate_merge_scan(scan)
            complete.intersection_update(_check_conditions(scan, index, references))
            scans.append(scan)
        except (OSError, ValueError) as error:
            row = replace(row, error=str(error))
        rows.append(row)
    if len(scans) != len(rows):
        return ScanMergePreview(tuple(rows), None)
    try:
        combined = combine_scans(scans, scan_id="merged", role="原始扫描")
    except ScanGeometryError as error:
        label = "电机位置 / mm" if error.field == "motor positions" else "矩阵尺寸"
        rows[error.index] = replace(
            rows[error.index],
            error=f"{label} 为 {error.actual}，与第 1 行的 {error.expected} 不符。",
        )
        return ScanMergePreview(tuple(rows), None)
    if should_cancel is not None and should_cancel():
        raise InterruptedError("已取消合并预览。")
    missing = tuple(label for label in _CONDITIONS if label not in complete)
    return ScanMergePreview(tuple(rows), ScanSnapshot.from_scan(combined), missing)
