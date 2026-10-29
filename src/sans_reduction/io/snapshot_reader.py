"""Read the HDF5 reduction snapshot produced by ``write_reduction_snapshot``."""

from pathlib import Path
from typing import Any, Union

import h5py
import numpy as np

from sans_reduction.models.iq_curve import IqCurve


REDUCTION_SNAPSHOT_FORMAT = "carr-sans-reduction-snapshot"


def read_iq_curve(snapshot_path: Union[str, Path]) -> IqCurve:
    """Return the one-dimensional curve stored in one snapshot."""

    path = _as_snapshot_path(snapshot_path)
    with h5py.File(path, "r") as archive:
        _validate_format(archive, path)
        if "result" not in archive:
            raise ValueError(
                f"Snapshot contains no result group: {path}"
            )
        group = archive["result"]
        metadata_text = group["curve_metadata_json"][()]
        metadata = _decode_json(metadata_text)
        return IqCurve(
            source_scan_id=str(archive.attrs.get("sample_scan_id", "")),
            q=np.asarray(group["q"][()], dtype=float),
            intensity=np.asarray(group["intensity"][()], dtype=float),
            uncertainty=np.asarray(
                group["uncertainty"][()],
                dtype=float,
            ),
            n_pixels=np.asarray(group["n_pixels"][()]),
            q_unit=str(group.attrs.get("q_unit", "1/angstrom")),
            intensity_unit=str(
                group.attrs.get("intensity_unit", "relative")
            ),
            metadata=metadata,
        )


def read_measurement_summary(
        snapshot_path: Union[str, Path],
) -> dict[str, Any]:
    """Return the archive attributes and geometry of one snapshot."""

    path = _as_snapshot_path(snapshot_path)
    with h5py.File(path, "r") as archive:
        _validate_format(archive, path)
        summary: dict[str, Any] = {
            "path": str(path),
            "title": str(archive.attrs.get("title", "")),
            "sample_scan_id": str(
                archive.attrs.get("sample_scan_id", "")
            ),
            "format_version": int(
                archive.attrs.get("format_version", 0)
            ),
            "reduction_completed_at": str(
                archive.attrs.get("reduction_completed_at", "")
            ),
        }
        if "result" in archive:
            group = archive["result"]
            summary["q_unit"] = str(
                group.attrs.get("q_unit", "1/angstrom")
            )
            summary["intensity_unit"] = str(
                group.attrs.get("intensity_unit", "relative")
            )
            summary["q_point_count"] = int(group["q"].shape[0])
        if "groups" in archive:
            summary["source_groups"] = sorted(archive["groups"].keys())
        return summary


def _as_snapshot_path(value: Union[str, Path]) -> Path:
    path = Path(value)
    if not path.exists():
        raise FileNotFoundError(f"Snapshot file not found: {path}")
    if not path.is_file():
        raise ValueError(f"Snapshot path is not a file: {path}")
    return path


def _validate_format(archive: h5py.File, path: Path) -> None:
    format_name = archive.attrs.get("format")
    if format_name != REDUCTION_SNAPSHOT_FORMAT:
        raise ValueError(
            f"Not a CARR SANS reduction snapshot: {path} "
            f"(format={format_name!r})"
        )


def _decode_json(value: Any) -> dict[str, Any]:
    import json

    if isinstance(value, bytes):
        value = value.decode("utf-8")
    text = str(value)
    if not text:
        return {}
    decoded = json.loads(text)
    if not isinstance(decoded, dict):
        raise TypeError("curve metadata must decode to a JSON object.")
    return decoded


__all__ = [
    "REDUCTION_SNAPSHOT_FORMAT",
    "read_iq_curve",
    "read_measurement_summary",
]
