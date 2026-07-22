"""Write :class:`IqCurve` results in a stable text format."""

import json
import logging
from pathlib import Path
from typing import Union

from sans_reduction.models import IqCurve


logger = logging.getLogger(__name__)

IQ_ASCII_FORMAT_VERSION = 1


def write_iq_curve(
        curve: IqCurve,
        output_path: Union[str, Path],
        *,
        overwrite: bool = False,
) -> None:
    """Write an ``IqCurve`` as UTF-8, tab-separated ASCII text.

    The comment header records the format version, scan identifier, units,
    point count, and compact JSON metadata.  Data rows contain ``q``,
    ``intensity``, ``uncertainty``, and ``n_pixels``.  Missing parent
    directories are created automatically.

    Existing files are protected by default.  Set ``overwrite=True`` only
    when replacing the destination is intentional.
    """

    if not isinstance(curve, IqCurve):
        raise TypeError("curve must be an IqCurve object.")
    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be a boolean.")

    path = _as_output_path(output_path)
    text = _serialize_iq_curve(curve)
    logger.debug(
        "Writing I(q) curve: path=%s points=%d overwrite=%s",
        path,
        len(curve),
        overwrite,
    )

    if path.exists() and path.is_dir():
        raise ValueError(f"Output path is a directory: {path}")
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Output file already exists: {path}. "
            "Set overwrite=True to replace it."
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "w" if overwrite else "x"
    with path.open(mode, encoding="utf-8", newline="\n") as file:
        file.write(text)
    logger.debug("I(q) curve written: path=%s", path)


def _as_output_path(output_path: Union[str, Path]) -> Path:
    """Return a validated output path."""

    try:
        path = Path(output_path)
    except TypeError as error:
        raise TypeError(
            "output_path must be a string or pathlib.Path."
        ) from error

    if not path.name:
        raise ValueError("output_path must identify a file.")
    return path


def _serialize_iq_curve(curve: IqCurve) -> str:
    """Return the complete versioned I(q) text representation."""

    metadata_json = _serialize_metadata(curve)
    lines = [
        "# format: carr-sans-reduction-iq-ascii",
        f"# format_version: {IQ_ASCII_FORMAT_VERSION}",
        f"# source_scan_id: {_json_string(curve.source_scan_id)}",
        f"# q_unit: {_json_string(curve.q_unit)}",
        f"# intensity_unit: {_json_string(curve.intensity_unit)}",
        f"# point_count: {len(curve)}",
        f"# metadata_json: {metadata_json}",
        "# columns: q\tintensity\tuncertainty\tn_pixels",
    ]

    for q, intensity, uncertainty, n_pixels in zip(
            curve.q,
            curve.intensity,
            curve.uncertainty,
            curve.n_pixels,
    ):
        lines.append(
            "\t".join((
                format(float(q), ".17g"),
                format(float(intensity), ".17g"),
                format(float(uncertainty), ".17g"),
                str(int(n_pixels)),
            ))
        )

    return "\n".join(lines) + "\n"


def _serialize_metadata(curve: IqCurve) -> str:
    """Serialize curve metadata as strict, deterministic JSON."""

    try:
        return json.dumps(
            dict(curve.metadata),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except TypeError as error:
        raise TypeError(
            "curve.metadata must contain only JSON-serializable values."
        ) from error
    except ValueError as error:
        raise ValueError(
            "curve.metadata must not contain non-finite numeric values."
        ) from error


def _json_string(value: str) -> str:
    """Return one safely escaped JSON string for a header value."""

    return json.dumps(value, ensure_ascii=False)


__all__ = ["IQ_ASCII_FORMAT_VERSION", "write_iq_curve"]
