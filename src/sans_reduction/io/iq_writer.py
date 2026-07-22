"""Write the compact, plotting-oriented user I(q) file."""

import logging
import os
from pathlib import Path
import tempfile
from typing import Union

from sans_reduction.reduction import ReductionResult


logger = logging.getLogger(__name__)


def write_iq_curve(
        result: ReductionResult,
        output_path: Union[str, Path],
        *,
        overwrite: bool = False,
) -> None:
    """Write only final I(q), title, units, and completion time as ``.dat``.

    The first three lines deliberately avoid key-value metadata and comment
    prefixes so Origin and similar plotting programs can read the file with a
    simple three-line header.  Detailed provenance belongs in the companion
    HDF5 snapshot, not in this user-facing curve file.
    """

    if not isinstance(result, ReductionResult):
        raise TypeError("result must be a ReductionResult object.")
    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be a boolean.")

    path = _as_dat_path(output_path)
    _validate_destination(path, overwrite)
    text = _serialize_iq_curve(result)
    logger.debug(
        "Writing user I(q) curve: path=%s points=%d overwrite=%s",
        path,
        len(result.iq_curve),
        overwrite,
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.",
        suffix=".dat",
        dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(
                file_descriptor,
                "w",
                encoding="utf-8",
                newline="\n",
        ) as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)
    except BaseException:
        try:
            os.close(file_descriptor)
        except OSError:
            pass
        temporary_path.unlink(missing_ok=True)
        raise
    logger.debug("User I(q) curve written: path=%s", path)


def _as_dat_path(output_path: Union[str, Path]) -> Path:
    """Return a validated ``.dat`` destination path."""

    try:
        path = Path(output_path)
    except TypeError as error:
        raise TypeError(
            "output_path must be a string or pathlib.Path."
        ) from error
    if not path.name:
        raise ValueError("output_path must identify a file.")
    if path.suffix.casefold() != ".dat":
        raise ValueError("user I(q) output_path must use the .dat suffix.")
    return path


def _validate_destination(path: Path, overwrite: bool) -> None:
    """Protect an existing destination unless replacement was requested."""

    if path.exists() and path.is_dir():
        raise ValueError(f"Output path is a directory: {path}")
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Output file already exists: {path}. "
            "Set overwrite=True to replace it."
        )


def _serialize_iq_curve(result: ReductionResult) -> str:
    """Return the compact, whitespace-delimited user representation."""

    curve = result.iq_curve
    completed_at = result.completed_at.isoformat(
        sep=" ", timespec="seconds"
    )
    lines = [
        f"{result.title}, reduction completed at {completed_at}",
        "Q\tI(Q)\tSigma I(Q)",
        f"{curve.q_unit}\t{curve.intensity_unit}\t"
        f"{curve.intensity_unit}",
    ]
    for q, intensity, uncertainty in zip(
            curve.q,
            curve.intensity,
            curve.uncertainty,
    ):
        lines.append(
            "\t".join((
                format(float(q), ".10e"),
                format(float(intensity), ".10e"),
                format(float(uncertainty), ".10e"),
            ))
        )
    return "\n".join(lines) + "\n"


__all__ = ["write_iq_curve"]
