"""Write a merged detector exposure in the instrument's ASCII scan format."""

import os
from pathlib import Path
import tempfile
from typing import Callable, Optional, TextIO, Union

import numpy as np

from sans_reduction.models import Scan
from sans_reduction.reduction import ScanSnapshot


def validate_merge_scan(scan: Union[Scan, ScanSnapshot]) -> None:
    """Require complete raw counts and references for an exportable scan."""
    if scan.motor_positions is None:
        raise ValueError("缺少电机位置（motor positions）。")
    for field, value in (("count time", scan.count_time), ("monitor counts", scan.monitor_counts)):
        if value is None:
            raise ValueError(f"缺少 {field}。")
        if value < 0:
            raise ValueError(f"{field} 不能为负数。")
    data = scan.detector_data
    if data is None or data.ndim != 2 or not data.size:
        raise ValueError("探测器计数必须为非空二维矩阵。")
    if not np.all(np.isfinite(data)) or np.any(data < 0):
        raise ValueError("原始像素计数必须为有限非负数。")


def _write_scan(stream: TextIO, scan: ScanSnapshot) -> None:
    end = scan.end_time
    if end is not None:
        stream.write(f"# date = {end.year:04d}/{end.month}/{end.day}\n")
        stream.write(f"# time = {end.hour}:{end.minute:02d}:{end.second:02d}\n")
    for key, value in scan.parameters.items():
        stream.write(f"# {key} = {value}\n")
    first, second = scan.motor_positions
    stream.write(f"# motor positions = {first}.000000,{second}.000000\n")
    stream.write(f"# count time = {scan.count_time}.000\n")
    stream.write(f"# monitor counts = {scan.monitor_counts}\n")
    stream.write("##############################\n")
    np.savetxt(stream, scan.detector_data, delimiter=",", fmt="%.17g")


def write_merged_scan(
        scan: ScanSnapshot,
        output_path: Union[str, Path],
        *,
        should_cancel: Optional[Callable[[], bool]] = None,
) -> Path:
    """Publish the previewed snapshot atomically under a new name."""
    if not isinstance(scan, ScanSnapshot):
        raise TypeError("scan must be a ScanSnapshot.")
    validate_merge_scan(scan)
    path = Path(output_path)
    if not path.suffix:
        path = path.with_suffix(".txt")
    if path.suffix.lower() != ".txt":
        raise ValueError("合并扫描的文件扩展名应为 .txt。")
    if path.exists():
        raise FileExistsError(f"文件已存在，请另选文件名：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            _write_scan(stream, scan)
        if should_cancel is not None and should_cancel():
            raise InterruptedError("已取消保存合并扫描。")
        # Windows rename and POSIX link both fail if another writer won the name.
        if os.name == "nt":
            os.rename(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path
