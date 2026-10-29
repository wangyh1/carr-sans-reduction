"""Output naming and destination checks for batch reduction."""

from pathlib import Path


def resolve_output_paths(
        output_dir: Path,
        scan_id: str,
) -> tuple[Path, Path]:
    """Return the two fixed output locations derived from a sample scan ID."""

    if not isinstance(output_dir, Path):
        raise TypeError("output_dir must be a pathlib.Path.")
    validate_scan_id_filename(scan_id)
    return (
        output_dir / f"{scan_id}.dat",
        output_dir / "snapshots" / f"{scan_id}.h5",
    )


def validate_scan_id_filename(scan_id: str) -> None:
    """Prevent a scientific identifier from changing output directories."""

    if not isinstance(scan_id, str):
        raise TypeError("scan_id must be a string.")
    if not scan_id or scan_id in {".", ".."}:
        raise ValueError("scan_id must be a non-empty file name.")
    if any(character in scan_id for character in '<>:"/\\|?*'):
        raise ValueError(
            "scan_id contains a character that is unsafe in an output name."
        )
    if any(ord(character) < 32 for character in scan_id):
        raise ValueError("scan_id contains a control character.")


def preflight_outputs(
        user_output: Path,
        snapshot_output: Path,
        *,
        overwrite: bool,
) -> None:
    """Check both destinations before creating either result file."""

    for path in (user_output, snapshot_output):
        if path.exists() and path.is_dir():
            raise ValueError(f"Output path is a directory: {path}")
        if path.exists() and not overwrite:
            raise FileExistsError(
                f"Output file already exists: {path}. "
                "Use --overwrite to replace both outputs."
            )


__all__ = [
    "preflight_outputs",
    "resolve_output_paths",
    "validate_scan_id_filename",
]
