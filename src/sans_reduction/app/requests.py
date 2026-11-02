"""Immutable description of one batch-reduction request."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from sans_reduction.models.task import TaskSnapshot


@dataclass(frozen=True)
class BatchRequest:
    """A task snapshot or legacy configuration paths plus execution options.

    ``command_line`` is recorded verbatim in the snapshot provenance; the CLI
    passes its own invocation, while the GUI passes a descriptive argv-like
    list or leaves it empty.
    """

    instrument_config: Optional[Path] = None
    batch_config: Optional[Path] = None
    sample_info: Optional[Path] = None
    output_dir: Path = Path("output")
    overwrite: bool = False
    command_line: tuple[str, ...] = field(default_factory=tuple)
    snapshot: Optional[TaskSnapshot] = None

    def __post_init__(self) -> None:
        for name in (
            "instrument_config",
            "batch_config",
            "sample_info",
            "output_dir",
        ):
            value = getattr(self, name)
            if self.snapshot is not None and name != "output_dir" and value is None:
                continue
            if not isinstance(value, Path):
                raise TypeError(f"{name} must be a pathlib.Path.")
        if self.snapshot is not None:
            if not isinstance(self.snapshot, TaskSnapshot):
                raise TypeError("snapshot must be TaskSnapshot.")
            if any(p is not None for p in (self.instrument_config, self.batch_config, self.sample_info)):
                raise ValueError("Specify a task snapshot or legacy paths, not both.")
        if not isinstance(self.overwrite, bool):
            raise TypeError("overwrite must be a boolean.")
        if isinstance(self.command_line, (str, bytes)) or not isinstance(
            self.command_line, Sequence
        ):
            raise TypeError(
                "command_line must be a sequence of strings."
            )
        command_line = tuple(self.command_line)
        if any(not isinstance(item, str) for item in command_line):
            raise TypeError(
                "command_line must contain only strings."
            )
        object.__setattr__(self, "command_line", command_line)


__all__ = [
    "BatchRequest",
]
