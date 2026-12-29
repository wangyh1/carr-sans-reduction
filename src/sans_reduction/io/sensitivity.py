"""Read the ASCII detector efficiency multipliers in raw detector order."""

import hashlib
from io import StringIO
from pathlib import Path
from typing import Optional, Union

import numpy as np

from sans_reduction.reduction import SensitivityMap


def resolve_sensitivity_file(value: str, document: Path) -> str:
    """Resolve a detector calibration relative to its YAML file."""

    if not isinstance(value, str):
        raise TypeError(f"{document}: sensitivity_file must be a string.")
    if not value.strip() or Path(value).suffix.lower() != ".mask":
        raise ValueError(f"{document}: sensitivity_file must name a .mask file.")
    return str((document.parent / value).resolve())


def read_sensitivity_map(
        path: Union[str, Path],
        *,
        valid_pixel_mask: Optional[np.ndarray] = None,
) -> SensitivityMap:
    """Read and hash the same bytes, optionally checking the fixed mask."""

    source = Path(path).resolve()
    if source.suffix.lower() != ".mask":
        raise ValueError(f"sensitivity_file must name a .mask file: {source}")
    content = source.read_bytes()
    try:
        text = content.decode("ascii")
        if not text.strip():
            raise ValueError("empty matrix.")
        values = np.loadtxt(StringIO(text), comments=None, ndmin=2)
        calibration = SensitivityMap(
            values, source_file=str(source),
            source_sha256=hashlib.sha256(content).hexdigest(),
        )
        if valid_pixel_mask is not None:
            calibration.combine_mask(valid_pixel_mask)
    except ValueError as error:
        raise ValueError(f"Invalid sensitivity_file {source}: {error}") from error
    return calibration


def load_sensitivity_map(
        enabled: bool,
        path: Optional[str],
        valid_pixel_mask: np.ndarray,
) -> Optional[SensitivityMap]:
    """Only require and load the file when the batch requests correction."""

    if not enabled:
        return None
    if path is None:
        raise ValueError("启用探测器效率校正 (apply_sensitivity) 需要指定 sensitivity_file。")
    return read_sensitivity_map(path, valid_pixel_mask=valid_pixel_mask)
