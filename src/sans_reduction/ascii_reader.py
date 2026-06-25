"""
ASCII 格式 SANS 数据读取器。

支持：
  - CARR-SANS 原始 CSV/DAT 格式（逗号/制表符/空格分隔的 2D 矩阵 + 文件头）
  - 自动解析文件头中的元数据字段
"""

from __future__ import annotations

import os
import re
from typing import Optional

import numpy as np

from sans_reduction.scan_data import SANSData

# 分隔符模式：支持冒号(:)、中文冒号(：)、等号(=)
_SEP = r"[:：=]"

# 元数据关键词映射（中文/英文 → 内部键名）
_META_PATTERNS: list[tuple[str, str, type]] = [
    # 样品名称 / scan title
    (rf"(?:样品名称|sample\s*name|scan\s*title)\s*{_SEP}\s*(.+)", "sample_name", str),
    # 监控器计数
    (rf"(?:监控器计数|monitor\s*count[s]?)\s*{_SEP}\s*([\d.eE+\-]+)", "monitor", float),
    # 测量时长 / count time
    (rf"(?:测量时长|measure\s*time|count\s*time)\s*\(?s?\)?\s*{_SEP}\s*([\d.eE+\-]+)", "measure_time_s", float),
    # 波长
    (rf"(?:波长|wavelength)\s*\(?[ÅåA]?\)?\s*{_SEP}\s*([\d.eE+\-]+)", "wavelength_A", float),
    # 波长分辨率
    (rf"(?:波长分辨率|wavelength\s*spread|Δλ/λ)\s*\(?%?\)?\s*{_SEP}\s*([\d.eE+\-]+)", "wavelength_spread_pct", float),
    # 样品-探测器距离
    (rf"(?:样品.?探测器距离|SDD|sample.?detector\s*distance)\s*\(?cm\)?\s*{_SEP}\s*([\d.eE+\-]+)", "sdd_cm", float),
    # 准直距离
    (rf"(?:准直距离|collimation\s*distance)\s*\(?cm\)?\s*{_SEP}\s*([\d.eE+\-]+)", "collimation_distance_cm", float),
    # 样品厚度
    (rf"(?:样品厚度|sample\s*thickness)\s*\(?cm\)?\s*{_SEP}\s*([\d.eE+\-]+)", "thickness_cm", float),
    # 探测器类型
    (rf"(?:探测器类型|detector\s*type)\s*{_SEP}\s*(.+)", "detector_type", str),
    # 探测器像素数
    (rf"(?:探测器像素数|detector\s*pixels)\s*{_SEP}\s*(\d+)\s*[x×X]\s*(\d+)", "detector_pixels", str),
    # 像素尺寸
    (rf"(?:像素尺寸|pixel\s*size)\s*\(?mm\)?\s*{_SEP}\s*([\d.eE+\-]+)", "pixel_size_mm", float),
    # 透射率
    (rf"(?:透射率|transmission)\s*{_SEP}\s*([\d.eE+\-]+)", "transmission", float),
    # 测量时间 / date
    (rf"(?:测量时间|measure\s*date|date)\s*{_SEP}\s*(.+)", "measure_date", str),
    # 实验名称 / experiment (CARR 特有)
    (rf"(?:实验名称|experiment)\s*{_SEP}\s*(.+)", "experiment", str),
]


def _parse_header_line(line: str, metadata: dict):
    """尝试从单行注释中解析元数据。"""
    for pattern, key, dtype in _META_PATTERNS:
        m = re.search(pattern, line, re.IGNORECASE)
        if m:
            if key == "detector_pixels":
                metadata[key] = (int(m.group(1)), int(m.group(2)))
            elif dtype is float:
                metadata[key] = float(m.group(1))
            else:
                metadata[key] = m.group(1).strip()
            return


def _detect_delimiter(line: str) -> str:
    """自动检测分隔符。"""
    if "\t" in line:
        return "\t"
    if "," in line:
        return ","
    return None  # 空格/多空格


def _split_data_line(line: str, delimiter: Optional[str]) -> list[float]:
    """按分隔符拆分数据行。"""
    if delimiter:
        parts = line.split(delimiter)
    else:
        parts = line.split()
    values = []
    for p in parts:
        p = p.strip()
        if p:
            values.append(float(p))
    return values


def read_sans_ascii(file_path: str) -> SANSData:
    """
    读取 ASCII 格式的 SANS 2D 数据文件。

    返回 SANSData 对象（包含数据矩阵、泊松误差、解析的元数据）。
    """
    header_lines: list[str] = []
    data_lines: list[str] = []
    metadata: dict = {"filename": os.path.basename(file_path)}

    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        raw_lines = f.readlines()

    # 第一遍：分离表头和数据行
    delimiter = None
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            header_lines.append(line)
            continue
        if stripped.startswith(("#", "//", ";")):
            header_lines.append(line)
            _parse_header_line(stripped, metadata)
            continue
        if "####" in stripped:
            header_lines.append(line)
            continue

        # 尝试解析为数值行
        try:
            if delimiter is None:
                delimiter = _detect_delimiter(stripped)
            _split_data_line(stripped, delimiter)
            data_lines.append(stripped)
        except ValueError:
            header_lines.append(line)
            _parse_header_line(stripped, metadata)

    if not data_lines:
        raise ValueError(f"文件 '{file_path}' 中未找到有效的数值数据")

    # 解析数据矩阵
    rows = []
    for line in data_lines:
        values = _split_data_line(line, delimiter)
        if values:
            rows.append(values)

    # 对齐列数
    max_cols = max(len(r) for r in rows)
    aligned = []
    for row in rows:
        if len(row) < max_cols:
            row.extend([0.0] * (max_cols - len(row)))
        aligned.append(row)

    data_array = np.array(aligned, dtype=np.float64)
    data_array = np.nan_to_num(data_array, nan=0.0)

    # 保存原始表头文本
    metadata["raw_header"] = "".join(header_lines)

    return SANSData.from_array(data_array, metadata)


def read_sans_folder(folder_path: str, extensions: tuple[str, ...] = (".dat", ".txt", ".csv")) -> list[SANSData]:
    """批量读取文件夹中所有 SANS 数据文件。"""
    results = []
    files = sorted([
        f for f in os.listdir(folder_path)
        if os.path.isfile(os.path.join(folder_path, f)) and f.lower().endswith(extensions)
    ])
    for fname in files:
        try:
            sd = read_sans_ascii(os.path.join(folder_path, fname))
            results.append(sd)
        except Exception as e:
            print(f"[WARN] 跳过文件 '{fname}': {e}")
    return results
